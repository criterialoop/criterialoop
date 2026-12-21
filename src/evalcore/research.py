"""Offline, resumable study authoring. Never contact providers or start a run."""

import json
import shutil
import tempfile
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_serializer,
    model_validator,
)

from evalcore.adapters.registry import get_adapter
from evalcore.config import ASSETS_DIR, build_matrix, load_yaml
from evalcore.evidence import regular_tree
from evalcore.scheduler.provider import atomic_write_json
from evalcore.verifier import LEADS, TASKS, VERIFY, add_change, source, task_package

Name = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Profile(Strict):
    provider: Name
    id: Text
    effort: Name = "medium"


class Arm(Strict):
    id: Name
    description: Text
    method: Literal["plain", "sdd", "instruction", "verifier"]
    instruction: str = ""


class RuntimeBound(Strict):
    seconds: float = Field(ge=0.001, le=1e9)
    evidence: Text = Field(min_length=12, max_length=2000)


class DesignSettings(Strict):
    runtime_bound: RuntimeBound | None = None
    max_success_loss_pp: float | None = Field(default=None, ge=0, lt=100)
    max_regression_increase_pp: float | None = Field(default=None, ge=0, lt=100)
    minimum_seconds: float | None = Field(default=None, gt=0)
    power: float = Field(default=0.8, ge=0.5, le=0.99)
    alpha: float = Field(default=0.05, ge=0.001, le=0.1)
    max_repeats: int = Field(default=12, ge=2, le=100)
    families: dict[Name, Text] = {}


class Plan(Strict):
    version: Literal[1, 2] = 2
    name: Name
    topic: Text
    hypothesis: Text
    primary: Text
    minimum_gain_pp: float = Field(ge=0, le=100)
    task_ids: list[Name] = Field(min_length=1)
    profiles: list[Profile] = []
    arms: list[Arm] = Field(min_length=2)
    pilot_repeats: int = Field(default=1, ge=1)
    # An absent scope on existing versioned plans preserves their full matrix and gate.
    pilot_scope: Literal["standard", "full"] | None = None
    main_repeats: int = Field(ge=1)
    max_runs: int = Field(ge=1, le=100000)
    max_judge_calls: int = Field(default=0, ge=0)
    timeout_seconds: int = Field(ge=1)
    max_turns: int = Field(ge=1)
    seed: int = 17
    revision: int = Field(default=1, ge=1)
    judge: Literal["jev-1.14.0"] | None = None
    qualitative: bool = False
    scoring: Literal["requirements"] | None = None
    functional_pilot: bool = False
    package: Text = "builtin"
    questions: dict[Name, Text] = {}
    followups: dict[Name, Text] = {}
    design: DesignSettings = Field(default_factory=DesignSettings)

    @model_serializer(mode="wrap")
    def serialize_plan(self, handler):
        data = handler(self)
        if not self.functional_pilot:
            data.pop("functional_pilot", None)
        if self.scoring is None:
            data.pop("scoring")
        if self.pilot_scope is None:
            data.pop("pilot_scope")
        if self.version == 1:
            # Preserve the original simulation inputs and saved ledger keys.
            data.pop("qualitative", None)
        return data

    @property
    def needs_review(self):
        return self.version == 2 and (
            self.qualitative or (self.scoring is None and self.judge is not None)
        )

    @model_validator(mode="after")
    def validate_design(self):
        if self.version == 1 and (not self.judge or self.qualitative or not self.profiles):
            raise ValueError("Legacy plans require their original judge and profiles")
        if self.version == 1 and (self.pilot_scope is not None or self.scoring):
            raise ValueError("Legacy pilot scope is frozen")
        if self.functional_pilot and not (
            self.sdd and self.judge and self.scoring == "requirements"
        ):
            raise ValueError("Separate functional pilot requires SDD, requirement scoring and Jev")
        for seq in (
            self.task_ids,
            [a.id for a in self.arms],
            [(p.provider, p.id, p.effort) for p in self.profiles],
        ):
            if len(seq) != len(set(seq)):
                raise ValueError("Duplicate task, profile or arm")
        if len({(a.method, a.instruction.strip()) for a in self.arms}) != len(self.arms):
            raise ValueError("Identical interventions")
        for arm in self.arms:
            if (arm.method == "instruction") != bool(arm.instruction.strip()):
                raise ValueError("Only instruction arms require an instruction")
        if self.sdd and [a.method for a in self.arms] != ["plain", "sdd"]:
            raise ValueError("SDD requires matched direct and plan-first arms")
        for p in self.profiles:
            try:
                get_adapter(p.provider)
            except KeyError as exc:
                raise ValueError("Unknown provider") from exc
        if self.package == "builtin" and set(self.task_ids) - TASKS.keys():
            raise ValueError("Unknown built-in task. Supply a weekly task package.")
        if self.design.families.keys() - set(self.task_ids):
            raise ValueError("Unknown task family mapping")
        if self.design.runtime_bound and not self.sdd:
            raise ValueError("Only SDD studies can declare a total duration bound")
        if self.followups and not self.sdd:
            raise ValueError("Delayed questions require the SDD design")
        if (self.questions.keys() | self.followups.keys()) - set(self.task_ids):
            raise ValueError("Prompt overrides must name selected tasks")
        if self.profiles and (
            self.costs["runs"] > self.max_runs or self.costs["judge_calls"] > self.max_judge_calls
        ):
            raise ValueError(f"Plan exceeds the declared budget: {self.costs}")
        return self

    @property
    def sdd(self):
        return any(a.method == "sdd" for a in self.arms)

    def pilot_arm(self, task, profile):
        # Cycle across profiles and rotate the starting arm on successive complete rows.
        m, a = len(self.profiles), len(self.arms)
        return (task * (m % a or 1) + profile) % a

    def pilot_count(self, q, profile, arm):
        if self.pilot_scope != "standard":
            return q
        cycles, tail = divmod(q, len(self.arms))
        return sum(
            cycles + (t < tail) for t in range(len(self.arms)) if self.pilot_arm(t, profile) == arm
        )

    def workload(self, q, pilot_k, main_k):
        pairs = q * len(self.profiles)
        cells = pairs * len(self.arms)
        pilot = (pairs if self.pilot_scope == "standard" else cells) * pilot_k
        main = cells * main_k
        runs = pilot + main
        steps = runs
        if self.sdd:
            # Direct uses two turns, plan-first uses three, even for an odd pilot.
            prepared = pairs // 2 if self.pilot_scope == "standard" else pairs
            steps = 2 * runs + prepared * pilot_k + pairs * main_k
        return {
            "pilot": pilot,
            "main": main,
            "runs": runs,
            "agent_steps": steps,
            "judge_calls": 2 * runs + 8 * q if self.judge else 0,
        }

    @property
    def costs(self):
        if not self.profiles:
            return {
                "cells": None,
                "pilot": None,
                "main": None,
                "runs": None,
                "agent_steps": None,
                "judge_calls": None if self.judge else 0,
                "usd": None,
            }
        cells = len(self.profiles) * len(self.arms) * len(self.task_ids)
        return {
            "cells": cells,
            **self.workload(len(self.task_ids), self.pilot_repeats, self.main_repeats),
            "usd": None,
        }

    @property
    def pilot(self):
        return f"calibration-v{self.revision}"

    @property
    def main(self):
        return f"main-v{self.revision}"


def example(template, *, judge=None):
    verifier = template == "verifier"
    return Plan(
        name="verifier-eval" if verifier else "sdd-eval",
        topic="Verifier" if verifier else "Spec-Driven Development",
        hypothesis=(
            "Açık örnekleri otomatik sınayan aracın sunulması doğrulanmış başarıyı değiştirir."
            if verifier
            else "Koddan önce spec, teknik plan ve görev listesi hazırlamak, sonraki oturumdaki değişiklikte ilk süre maliyetini mevcut davranışı bozmadan geri kazandırıyor mu?"
        ),
        primary="Her görev ve profil içinde B ile A arasındaki ilk deneme başarı oranı farkı"
        if verifier
        else "Görev ve profil başına A toplam süresi eksi B toplam süresi. Yeni talep başarısı ve eski davranışın korunması birlikte raporlanır",
        minimum_gain_pp=10.0,
        task_ids=["dates", "keys"],
        profiles=[
            {"provider": "claude", "id": "claude-sonnet-5-5"},
            {"provider": "codex", "id": "gpt-6.1-sol"},
        ],
        arms=[
            {"id": "A", "description": "Doğal uygulama akışı", "method": "plain"},
            {
                "id": "B",
                "description": "Açık örnek doğrulayıcısı"
                if verifier
                else "Kod öncesi SPEC.md, PLAN.md ve TASKS.md",
                "method": "verifier" if verifier else "sdd",
            },
        ],
        pilot_repeats=4,
        main_repeats=4,
        max_runs=64,
        judge=judge,
        max_judge_calls=144 if judge else 0,
        timeout_seconds=900,
        max_turns=45,
    )


def new_draft(template):
    # Keep example() as the original full-size reference for reproducible simulations.
    return example(template).model_copy(
        update={"pilot_scope": "standard", "pilot_repeats": 1, "scoring": "requirements"}
    )


def wizard(path, template, interactive):
    if path.exists():
        data = yaml.safe_load(path.read_text())
        if not isinstance(data, dict) or data.get("version") not in (1, 2):
            raise ValueError("Expected a versioned research draft")
    else:
        data = new_draft(template).model_dump()
        atomic_write_json(path, yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
    if interactive:
        for key, label in [
            ("name", "Proje adı"),
            ("topic", "Konu"),
            ("hypothesis", "Hipotez"),
            ("primary", "Birincil ölçüt"),
            ("minimum_gain_pp", "Anlamlı fark (yüzde puan)"),
            ("package", "Görev dizini veya builtin"),
            ("task_ids", "Görev kimlikleri (virgülle ayırın)"),
            ("arms", "Kollar ve müdahaleler (JSON)"),
            ("questions", "Göreve göre soru metni değişiklikleri"),
            ("followups", "Göreve göre ikinci oturum talepleri (SDD)"),
            ("profiles", "Sağlayıcı, model ve efor"),
            ("pilot_scope", "Pilot kapsamı (standard / full)"),
            ("pilot_repeats", "Pilot tekrarları"),
            ("main_repeats", "Ana tekrarlar"),
            ("design", "İstatistik hedefleri"),
            ("max_runs", "Toplam model koşusu sınırı"),
            ("qualitative", "Zorunlu nitel insan incelemesi (true/false)"),
            ("judge", "Jev desteği (jev-1.14.0 veya -)"),
            ("functional_pilot", "SDD işlevsel pilotunu kalite kararından ayır (true/false)"),
            ("max_judge_calls", "Jev çağrı sınırı"),
            ("timeout_seconds", "Süre sınırı (sn)"),
            ("max_turns", "Tur sınırı"),
            ("seed", "Karıştırma tohumu"),
            ("revision", "Sürüm"),
        ]:
            if key == "functional_pilot":
                data.setdefault(key, False)
                if not (
                    data.get("judge")
                    and data.get("scoring")
                    and any(a["method"] == "sdd" for a in data["arms"])
                ):
                    data[key] = False
                    continue
            if key == "max_judge_calls" and not data.get("judge"):
                data[key] = 0
                atomic_write_json(path, yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
                continue
            current = data.get(key)
            if key == "design":
                settings = data.setdefault("design", DesignSettings().model_dump())
                for field, desc in [
                    ("minimum_seconds", "SDD için anlamlı zaman farkı (sn, boş bırakılabilir)"),
                    ("max_success_loss_pp", "SDD · kabul edilebilir tam başarı kaybı (yüzde puan)"),
                    (
                        "max_regression_increase_pp",
                        "SDD · kabul edilebilir gerileme artışı (yüzde puan)",
                    ),
                    (
                        "runtime_bound",
                        "SDD · bağımsız süre sınırı ve dayanağı (JSON, seconds ve evidence, yoksa boş)",
                    ),
                    ("power", "Hedef güç (0.80 veya 0.90 gibi)"),
                    ("alpha", "Yanlış alarm sınırı (0.05 gibi)"),
                    ("max_repeats", "Değerlendirilecek en yüksek tekrar"),
                ]:
                    if field in {
                        "runtime_bound",
                        "minimum_seconds",
                        "max_success_loss_pp",
                        "max_regression_increase_pp",
                    } and not any(a["method"] == "sdd" for a in data["arms"]):
                        continue
                    answer = input(f"{desc} [{settings.get(field)}] > ").strip()
                    if answer:
                        settings[field] = json.loads(answer)
                        atomic_write_json(
                            path, yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
                        )
                continue
            if key == "max_runs":
                print(
                    "Hücre sayısı",
                    len(data["task_ids"]) * len(data["profiles"]) * len(data["arms"]),
                )
            if key == "profiles":
                print(
                    "Modelsiz taslak için [] yazın. Model başına sağlayıcı/model/efor girin. Birden fazla profil için virgül kullanın."
                )
            if key in {"questions", "followups"}:
                if key == "followups" and not any(a["method"] == "sdd" for a in data["arms"]):
                    continue
                overrides = data.setdefault(key, {})
                for removed in set(overrides) - set(data["task_ids"]):
                    overrides.pop(removed)
                for task in data["task_ids"]:
                    new = input(
                        f"{label} · {task} [{overrides.get(task, 'paketteki metin')}] > "
                    ).strip()
                    if new:
                        if new == "-":
                            overrides.pop(task, None)
                        else:
                            overrides[task] = new
                        atomic_write_json(
                            path, yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
                        )
                continue
            value = input(f"{label} [{json.dumps(current, ensure_ascii=False)}] > ").strip()
            if value:
                if key == "profiles" and not value.startswith("["):
                    profiles = []
                    for v in value.split(","):
                        provider, rest = v.strip().split("/", 1)
                        model, effort = rest.rsplit("/", 1)
                        profiles.append(
                            Profile(provider=provider, id=model, effort=effort).model_dump()
                        )
                    value = json.dumps(profiles)
                if key == "task_ids" and not value.startswith("["):
                    value = json.dumps([v.strip() for v in value.split(",")])
                data[key] = (
                    None
                    if key == "judge" and value == "-"
                    else (
                        value
                        if key
                        in {
                            "name",
                            "topic",
                            "hypothesis",
                            "primary",
                            "package",
                            "judge",
                            "pilot_scope",
                        }
                        else json.loads(value)
                    )
                )
                atomic_write_json(path, yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
    return Plan.model_validate(data)


def condition(arm):
    spec = {"injector": "none"}
    if arm.method == "verifier":
        spec = {
            "injector": "context_rules",
            "params": {"files": [{"src": "rules/verify.py", "dest": "verify.py"}]},
        }
    if arm.method == "sdd":
        spec["plan_before_code"] = True
    if arm.method == "instruction":
        spec["prompt_suffix"] = arm.instruction
    return spec


def specification(plan):
    arms = {a.id: condition(a) for a in plan.arms}

    gate = {
        "minimum_repeats": plan.pilot_repeats if plan.pilot_scope else 4,
        "required_conditions": {key: list(arms) for key in plan.task_ids},
        "revisions": dict.fromkeys(plan.task_ids, plan.revision - 1),
    }
    if plan.pilot_scope:
        gate["pilot_scope"] = plan.pilot_scope
        gate["planned_profiles"] = [[p.provider, p.id, p.effort] for p in plan.profiles]
        if plan.pilot_scope == "standard":
            gate["assignment"] = {
                task: [plan.arms[plan.pilot_arm(i, j)].id for j in range(len(plan.profiles))]
                for i, task in enumerate(plan.task_ids)
            }

    def study(phase, seed, k):
        return {
            "execution_mode": "two_stage" if plan.sdd else "single_turn",
            "stage2": {"sdd": True, "role": "change", "prompt_file": "change.md"}
            if plan.sdd
            else None,
            "phase": phase,
            "seed": seed,
            "repetitions": k,
            "conditions": list(arms),
            "models": [p.model_dump() for p in plan.profiles],
            "tasks": list(plan.task_ids),
        }

    return {
        "schema_version": 1,
        "research": {"pilot": plan.pilot, "main": plan.main},
        "tasks": [{"id": tid, "target_mechanism": "research"} for tid in plan.task_ids],
        "conditions_spec": arms,
        "runtime": {
            "docker_image": "evalcore-base:latest",
            "default_timeout_seconds": plan.timeout_seconds,
            "default_max_turns": plan.max_turns,
        },
        **(
            {
                "evaluation": {
                    "scoring": plan.scoring or "local_checks",
                    "human": plan.needs_review,
                    **({"functional_pilot": True} if plan.functional_pilot else {}),
                }
            }
            if plan.version == 2
            else {}
        ),
        "judge": {
            "model": plan.judge,
            "passes": 2,
            "min_probability": 0.8,
            "reverse_pass_two": True,
            "endpoint": "https://api.typesafe.ai/v1/systemone",
        }
        if plan.judge
        else None,
        "calibration_gate": gate,
        "studies": {
            plan.pilot: study("calibration", plan.seed, plan.pilot_repeats),
            plan.main: study("main", plan.seed + 1, plan.main_repeats),
        },
    }


def pilot_summary(plan):
    if not plan.pilot_scope:
        return ""
    scope = "Standart" if plan.pilot_scope == "standard" else "Tam kapsamlı"
    lines = [
        f"Pilot · {scope} · {plan.pilot_repeats} tekrar. Ana aşama · {plan.main_repeats} tekrar."
    ]
    if plan.pilot_repeats == 1:
        lines.append("Tek tekrarla tutarlılık ölçülmez.")
    if plan.pilot_scope == "standard":
        for i, task in enumerate(plan.task_ids):
            for j, p in enumerate(plan.profiles):
                arm = plan.arms[plan.pilot_arm(i, j)].id
                omitted = ", ".join(a.id for a in plan.arms if a.id != arm)
                lines.append(
                    f"- {task} · {p.provider}/{p.id}/{p.effort} · {arm} denenir. Pilot dışında kalanlar · {omitted}"
                )
    return "\n".join(lines)


def scoring_text(plan):
    if not plan.scoring:
        return "Her benzersiz yerel test bir kez sayılır. Ürün puanı 10 × geçen test sayısı / test sayısıdır."
    if not plan.judge:
        return "Her gereksinim bir kez sayılır. Ürün puanı 10 × karşılanan gereksinim oranıdır."
    return (
        (
            "İşlevsel pilot yerel davranışları ayrı raporlar. Jev yalnız yerel testlerden bağımsız kod kalitesi ölçütlerine puan verir. "
            "Kalibrasyon geçmeden kalite ve toplam puan bekler, ana aşama açılmaz. "
            if plan.functional_pilot
            else ""
        )
        + "Yerel gereksinimler 8,5 puanı, Jev ölçütleri 1,5 puanı kendi içinde eşit paylaşır. "
        "Aynı gereksinime bağlı testler tek puana girer. Bir karşı örnek o gereksinimi sıfırlar. "
        "Yalnız doğrulama için işaretli testler puan getirmez. "
        "İki sırada aynı etiketin olasılığı ayrı ayrı en az %80 ise otomatik tam veya sıfır puan verilir. "
        "Diğer geçerli teslimlerde iki geçti olasılığının ortalaması kullanılır. "
        "Bilinen örneklerde iki geçiş de doğru ve en az %80 olmalıdır."
    )


def protocol(plan):
    rows = "\n".join(f"- {a.id} · {a.description} ({a.method})" for a in plan.arms)
    costs = plan.costs
    change_text = (
        f"""## SDD ölçümü

{plan.arms[0].id} doğal akışta uygular. {plan.arms[1].id} ilk oturumda önce SPEC.md, PLAN.md ve TASKS.md yazar.
Aynı oturumda kodlama devam eder. Planlama için ek CLI çağrısı süreye dahildir.
İkinci oturum yalnız çalışma ağacını devralır. İki kola aynı değişiklik talebi gelir.
TDD serbesttir. Dosyaların yazılması içeriğin kalitesini veya okunduğunu kanıtlamaz.
İlk aşama maliyeti ikinci kol eksi ilk kol, değişiklik tasarrufu ilk kol eksi ikinci koldur. Net kazanç tasarruf eksi maliyettir.
Her görev ve profilde tüm geçerli tekrarların aritmetik ortalamalarını kullan.
Pozitif net süreyi ancak ilk gereksinimleri karşılayan, yeni talebi geçen ve eski
kontrolleri koruyan teslim oranıyla birlikte yorumla. Bir koşudaki kaybı diğer
koşudaki kazanımla gizleme. Süreye CLI ve konteyner açılışı ile kimlik erişimi dahildir. İnsan zamanı ölçülmez.\nAyrı planlama çağrısı ek araç bütçesi sağlar. Sonuç bu süreç paketine aittir.
Süre kararını ayrıca ±{plan.timeout_seconds} × (1 − {plan.design.alpha:g}^(1/q)) saniyelik kaymayla sına.
q bağımsız soru sayısıdır. Bu varsayımsal kontrol tek çağrı büyüklüğünde seyrek bir etkiyi sınar.
Tekrarlanan hassas süre kayıtlarında bağımsızlık incelemesi gerekir.
"""
        if plan.sdd
        else ""
    )

    if bound := plan.design.runtime_bound:
        change_text = change_text.split("Süre kararını ayrıca")[0] + (
            f"Her iki yöntemde de toplam sürenin kesin üst sınırı {bound.seconds:g} saniye. "
            f"Dayanak · {bound.evidence}\n"
            "Sınırlı ortalama aralığı kullanılır. Tek bir aşım kararı durdurur.\n"
            "Tekrarlanan hassas süre kayıtlarında bağımsızlık incelemesi gerekir.\n"
        )

    def threshold(v, unit):
        return f"{v:g} {unit}" if v is not None else "belirlenmedi"

    criteria = (
        f"Önemli süre farkı · {threshold(plan.design.minimum_seconds, 'saniye')}\n"
        f"Kabul edilebilir tam başarı kaybı · {threshold(plan.design.max_success_loss_pp, 'yüzde puan')}\n"
        f"Kabul edilebilir gerileme artışı · {threshold(plan.design.max_regression_increase_pp, 'yüzde puan')}"
        if plan.sdd
        else f"Önemli başarı farkı · {plan.minimum_gain_pp:g} yüzde puan"
    )
    return f"""# {plan.topic} · v{plan.revision}

{plan.hypothesis}

## Karşılaştırma

{rows}

{plan.primary}. Başarı oranında ayrıca izlenecek pratik fark {plan.minimum_gain_pp:g} yüzde puan.
İlk iki kol ana karşılaştırmadır. Diğerleri keşifseldir. Müdahalenin sunulmasını ölç.
Kullanımını, tüm geliştirme sürecine etkisini veya model üstünlüğünü buradan çıkarma.
Süre ve tüketimi ayrı raporla. Görev ve profil bazında geçerli koşul sayılarını ver.
Altyapı hatalarını ayır. Süre ve tur sınırında tamamlanmayan koşuları başarısız say.
Pilotu ana veriye katma. Pilot bu görevleri genellemek için yeterli değildir.

{change_text}
## Ana deney karar kuralları

{criteria}

Aile düzeyinde yanlış alarm sınırı %{100 * plan.design.alpha:g}.
İlk iki yöntem her model profilinde aynı sorularla karşılaştırılır.
Her soruya eşit ağırlık verilir. Oran kararları tek tek soru çıkarıldığında da korunmalıdır. Tüm profiller ve karar ölçütleri birlikte düzeltilir.
Karar sınırları pilot öncesinde seçilir. Eksik sınırlar sonradan doldurulmaz.

## Kapsam

{pilot_summary(plan)}

{costs["cells"]} hücre, {costs["pilot"]} pilot ve {costs["main"]} ana koşu.
{f"Dört kontrol örneği ve iki geçiş dahil {costs['judge_calls']} planlı Jev isteği." if plan.judge else "Jev kapalı. Hakem kalibrasyonu uygulanmıyor. Jev isteği ve maliyeti sıfır."}
Ek tekrarlar ve yeniden denemeler hariçtir. Fiyat ve canlı model erişimi doğrulanmadı.
{costs["agent_steps"]} ajan adımı. CLI çağrısı başına {plan.timeout_seconds} saniye ve {plan.max_turns} tur yapılandırıldı.
İki kol aynı doğal araç ve ağ profiline sahiptir. Özel kontroller ağsız çalışır.
{scoring_text(plan)}
Başarı için üç zorunlu kapı ve en az 7/10 gerekir. Kapı başarısızsa puan en fazla 5 olur.
{"Nitel inceleme için her ölçütte gerekçeli insan onayı gerekir." if plan.needs_review else "Teslim başına insan incelemesi kapalı."}
Pilot sonrası gerekçeli araştırma kararı her durumda zorunludur.
Ölçütleri ve gizli yanıtları araştırma bitene kadar özel tut.
"""


def create(plan: Plan, dest: Path, base: Path):
    from evalcore.evaluation import prepare_task

    plan = Plan.model_validate(plan.model_dump())
    if plan.version != 2:
        raise ValueError("Use a new plan for a new study. Legacy plans are read-only.")
    if not plan.profiles:
        raise ValueError("Taslak kaydedildi. Ajan deneyi için model profili seç.")
    if dest.exists() or dest.is_symlink():
        raise FileExistsError("Choose a fresh research directory")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as staging:
        root = Path(staging) / "project"
        (root / "specs").mkdir(parents=True)

        def save(filename, obj):
            (root / filename).write_text(yaml.safe_dump(obj, allow_unicode=True, sort_keys=False))

        save("specs/plan.yaml", plan.model_dump())
        save("specs/study.yaml", specification(plan))
        save("specs/pricing.yaml", {"models": {}})
        rubric = load_yaml(ASSETS_DIR / "rubric-global.yaml")
        product = rubric["product_scoring"]
        product["method"] = plan.scoring or "local_checks"
        if plan.scoring:
            product["jev_points"] = 1.5 if plan.judge else 0
        del product["default_weights"], product["visual_artifact_weights"]
        save("specs/rubric-global.yaml", rubric)
        if any(a.method == "verifier" for a in plan.arms):
            (root / "rules").mkdir()
            (root / "rules/verify.py").write_text(VERIFY)
        for tid in plan.task_ids:
            task = root / "tasks" / tid
            if plan.package == "builtin":
                task_package(task, tid)
                if plan.sdd:
                    add_change(task, tid)
            else:
                folder = base / plan.package / tid
                regular_tree(folder)
                shutil.copytree(folder, task)
            if tid in plan.questions:
                (task / "prompt.md").write_text(plan.questions[tid] + "\n")
            if tid in plan.followups:
                (task / "change.md").write_text(plan.followups[tid] + "\n")
            if plan.sdd:
                cases = json.loads((task / "grader/cases.json").read_text())["cases"]
                if not (task / "change.md").read_text().strip() or not any(
                    c["id"].startswith("change_") for c in cases
                ):
                    raise ValueError("Provide a delayed request and change_ cases")
            desc = load_yaml(task / "task.yaml")
            if (
                not (task / "prompt.md").read_text().strip()
                or not (task / "grader/cases.json").is_file()
                or desc.get("turns")
                or (task / "turns").exists()
                or (task / "starter/verify.py").exists()
            ):
                raise ValueError("Expected single-turn private cases and prompts")
            prepare_task(task, plan)
        if plan.package == "builtin":
            sources = [
                "# Vaka taraması",
                "",
                "Kaynaklar hata bildirimleridir. Görevler bağımsız sentetik uyarlamalardır. Kaynak kod taşınmadı. Açık çözümle karşılaşma riski var.",
                "",
            ]
            for num, date, title in LEADS:
                matches = [t for t in plan.task_ids if TASKS[t]["issue"] == num]
                sources.append(
                    f"- [{title}]({source(num)}) · {date} · "
                    + (", ".join(matches) if matches else "aday")
                )
            (root / "SOURCES.md").write_text("\n".join(sources) + "\n")
        if plan.package in {"cases-tr", "cases-en"}:
            sources = ["# Vaka kaynakları", "", "Soru dili · " + plan.package[-2:].upper(), ""]
            for tid in plan.task_ids:
                item = load_yaml(root / "tasks" / tid / "provenance.yaml")
                sources.extend(
                    [f"## {tid} · {item['title']}", item["problem"], item["adaptation"], ""]
                )
                for src in item["sources"]:
                    sources.extend(
                        [f"- {src['title']} · {src['opened']} · {src['url']}", src["note"]]
                    )
                sources.extend(["", "Vaka özeti · " + item["version"], ""])
            (root / "SOURCES.md").write_text("\n".join(sources) + "\n")
        (root / "PROTOCOL.md").write_text(protocol(plan))
        (root / ".gitignore").write_text("artifacts/\nreports/\n.env\n.venv/\n__pycache__/\n")
        (root / "README.md").write_text(runbook(plan))
        for sid, key in ((plan.pilot, "pilot"), (plan.main, "main")):
            rows = build_matrix(root, sid)
            if len(rows) != plan.costs[key]:
                raise ValueError("Plan count mismatch")
        root.rename(dest)


def runbook(plan):
    def assessment(sid):
        commands = []
        if plan.functional_pilot and sid == plan.pilot:
            commands.extend(
                [
                    f"evalcore report --study {sid} --functional",
                    "# Ayrı ücret ve aktarım onayı alın. Kalibrasyon geçmezse burada durun.",
                    "evalcore calibrate-anchors || exit 1",
                ]
            )
        if plan.judge:
            commands.append(f"evalcore judge --study {sid}")
        if plan.needs_review:
            commands.extend(
                [
                    f"evalcore review-ui --study {sid}",
                    f"# Gerekçeli karar dosyasını artifacts/{sid}/review/human-decisions.json olarak kaydedin.",
                ]
            )
        return "".join(cmd + "\n" for cmd in commands)

    return f"""# {plan.name}

Aynı agent-eval-core sürümüyle bu klasörden çalıştırın. Önce PROTOCOL.md,
specs/plan.yaml ve görevleri inceleyin. Model adları geçmiş çalışmalardan örnektir.
Pilot ve ana sürüm aynı girdilere bağlıdır. Değişiklikte yeni dizin ve sürüm kullanın.

## Yerel ön kontrol

```sh
evalcore validate --strict-tasks
evalcore research-smoke
evalcore freeze --study {plan.pilot}
```

## Canlı pilot

Bu bölüm ve ana koşu ücret doğurabilir. Model erişimini, gerçek CLI sürümlerini,
hesapları, fiyatları ve bütçeyi ayrıca doğrulayın. İlk koşudan sonra kaydı inceleyin.

```sh
{("evalcore calibrate-anchors" + chr(10)) if plan.judge and not plan.functional_pilot else ""}evalcore run --study {plan.pilot} --limit 1
evalcore run --study {plan.pilot} --resume
evalcore grade --study {plan.pilot}
evalcore trace --study {plan.pilot}
{assessment(plan.pilot)}evalcore report --study {plan.pilot}
evalcore check-calibration --study {plan.pilot} --verify-references --format markdown
evalcore research-design --html tasarim.html
```

Her görev için rapordaki kimliği ve gerçek gerekçeyi kullanın. Normal onay
approve, gerekçeli istisna exception, ret reject, düzeltme revise, tekrar repeat,
çıkarma exclude. Son dört seçim yeni karara kadar ana çalışmayı durdurur.

```sh
evalcore review-calibration --task TASK --report SHA256 --decision DECISION --reviewer NAME --reason REASON
```

## Onay sonrası ana çalışma

```sh
evalcore freeze --study {plan.main}
evalcore run --study {plan.main}
evalcore grade --study {plan.main}
evalcore trace --study {plan.main}
{assessment(plan.main)}evalcore report --study {plan.main}
```
"""
