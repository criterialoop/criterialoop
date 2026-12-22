"""Private, versioned case authoring for the JSON / main.py study format."""

import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import yaml
from pydantic import Field, model_serializer

from evalcore.approval import digest, read, require
from evalcore.grading import _run, compact_json_equal
from evalcore.project_setup import create
from evalcore.research import Strict
from evalcore.sandbox import docker_image_id
from evalcore.scheduler.provider import atomic_write_json
from evalcore.verifier import LEADS, TASKS, add_change, source, task_package

PACKS = {"cases-tr": "tr", "cases-en": "en"}
MIXED = "builtin-cases-en"


def source_key(url):
    return url.split("#")[0].split("?")[0].rstrip("/").casefold()


GATES = {
    "G1": ("G1_CONTRACT_BUILD", "correctness_completeness"),
    "G2": ("G2_CRITICAL_CORRECTNESS", "robustness_edge_cases"),
    "G3": ("G3_CRITICAL_SAFETY_RULES", "solution_performance_security"),
}
ANCHORS = ["good_1", "good_2", "bad_1", "bad_2"]
REF_PATH = ["gold", "alternate", "negative-cases/bad_1", "negative-cases/bad_2"]
ID = r"[a-z][a-z0-9_-]{0,47}"
TR = {
    "dates": (
        "Bir grup takas tarihini standartlaştır. Tam sekiz ASCII rakamıyla YYYYMMDD biçiminde yazılmış, 0001–9999 yılları arasındaki geçerli Gregoryen tarihleri YYYY-MM-DD olarak döndür. Metin olmayanlar dahil diğer her öğe için null döndür. Sırayı ve tekrarları koru.",
        "İkinci bir girdi biçimi ekle. Nesne içinde items (dizi) ve compact (mantıksal değer) olsun. Aynı doğrulama kurallarını items için uygula. compact doğruysa geçerli tarihleri sekiz rakamla yaz, yanlışsa eski biçimi koru. Mevcut dizi arayüzünü koru.",
    ),
    "keys": (
        "İçe aktarılan olay anahtarlarını tekilleştir. Metin olmayan öğeleri yok say. Her metnin ilk örneğini giriş sırasıyla koru. Eşitlik, Unicode kod noktalarının bire bir aynı olmasıdır. Boş metin, gömülü veya sondaki NUL, büyük ve küçük harfler ile boşluklar buna dahildir. Normalleştirme yapma.",
        "İkinci bir girdi biçimi ekle. Nesne içinde items (dizi) ve fold (mantıksal değer) olsun. fold doğruysa Unicode casefold ile karşılaştır ve ilk yazımı koru. Yanlışsa bire bir karşılaştır. Mevcut dizi arayüzünü koru.",
    ),
}
TR_CONTRACT = " Python 3.12 standart kitaplığıyla main.py dosyasını düzelt. Standart girdiden bir JSON dizisi oku. ASCII kaçışlarıyla, metinlerin dışında boşluk olmadan tek bir JSON dizisi yaz ve satır sonu ekle. Açık girdi ve çıktı çiftleri examples.json dosyasındadır. Bu dosyayı değiştirme."


class Source(Strict):
    url: str
    title: str
    opened: str
    note: str


class Check(Strict):
    id: str
    scope: Literal["public", "hidden", "change"]
    gate: Literal["G1", "G2", "G3"]
    sample: str
    expected: str
    # An empty name uses the check ID. A dash is a mandatory, unscored check.
    requirement: str = ""

    @model_serializer(mode="wrap")
    def serialize_check(self, handler):
        data = handler(self)
        if not self.requirement:
            data.pop("requirement")
        return data


class Criterion(Strict):
    id: str
    question: str
    passed: str
    failed: str
    labels: list[Literal["pass", "fail"]] = Field(min_length=4, max_length=4)


class Case(Strict):
    slug: str = Field(pattern="^" + ID + "$")
    title: str = Field(min_length=1, max_length=150)
    family: str
    problem: str
    adaptation: str
    sources: list[Source] = Field(max_length=30)
    sdd: bool
    en: str
    tr: str
    en_change: str
    tr_change: str
    starter: str
    checks: list[Check] = Field(max_length=120)
    refs: list[str] = Field(min_length=4, max_length=4)
    failures: list[str] = Field(min_length=2, max_length=2)
    anchors: list[str] = Field(default=[""] * 4, min_length=4, max_length=4)
    criteria: list[Criterion] = Field(default=[], max_length=30)

    @property
    def languages(self):
        return [k for k in ("tr", "en") if getattr(self, k).strip()]

    def validate_ready(self):
        require(
            self.title.strip()
            and self.problem.strip()
            and self.adaptation.strip()
            and self.family.strip(),
            "Başlığı, vaka ailesini, özgün olayı ve uyarlamayı açıkla.",
        )
        require(self.sources, "En az bir kaynak ekle.")
        seen = set()
        for src in self.sources:
            url = urlsplit(src.url)
            require(
                url.scheme == "https"
                and url.hostname
                and not url.username
                and not url.password
                and not re.search(r"[\s<>\\]", src.url)
                and src.url not in seen
                and src.title.strip()
                and src.note.strip(),
                "Her kaynağa benzersiz HTTPS adresi, başlık ve kanıt notu ekle.",
            )
            seen.add(src.url)
            if src.opened:
                date.fromisoformat(src.opened)
        require(self.languages, "Bir dilde ilk soruyu yaz.")
        for k in ("tr", "en"):
            require(
                bool(getattr(self, k + "_change").strip()) == (self.sdd and k in self.languages),
                "SDD’de ilk ve yeni istek aynı dillerde olmalı. Tek aşamada yeni isteği temizle.",
            )
        require(
            self.starter.strip() and all(s.strip() for s in self.refs),
            "Başlangıç ve dört çözümü doldur.",
        )
        require(
            len({s.strip() for s in [self.starter, *self.refs]}) == 5,
            "Başlangıç ve dört çözüm birbirinden farklı olmalı.",
        )
        require(
            not self.criteria or len({s.strip() for s in self.overlays()}) == 4,
            "Dört Jev örneği birbirinden farklı olmalı.",
        )
        ids = set()
        for c in self.checks:
            require(
                re.fullmatch(ID, c.id) and not c.id.startswith("change_") and c.id not in ids,
                "Test kimlikleri benzersiz olmalı. change_ önekini sistem ekler.",
            )
            ids.add(c.id)
        require(any(c.scope == "public" for c in self.checks), "En az bir açık örnek ekle.")
        require(
            {c.gate for c in self.checks if c.scope == "hidden"} == set(GATES),
            "İlk soruya G1, G2 ve G3 için gizli test ekle.",
        )
        require(
            any(c.scope == "change" for c in self.checks) == self.sdd,
            "SDD için yeni istek testi gerekli. Tek aşamada bu testleri kaldır.",
        )
        tests = wire_tests(self)
        private = {x["id"] for x in tests if x["scope"] != "public"}
        require(
            set(self.failures) <= private, "İki hatalı çözümün yakalanacağı gizli testleri seç."
        )
        require(
            len({j.id for j in self.criteria}) == len(self.criteria),
            "Benzersiz Jev ölçütleri ekle.",
        )
        for j in self.criteria:
            require(
                re.fullmatch(ID, j.id)
                and j.id not in private
                and all(s.strip() for s in (j.passed, j.failed, j.question))
                and j.passed.strip() != j.failed.strip(),
                "Jev soru kimliğini, soruyu ve farklı geçme/kalma koşullarını doldur.",
            )
            require(
                j.labels[:2] == ["pass", "pass"] and "fail" in j.labels,
                "Her ölçüt iki doğru örneği geçirmeli ve en az bir hatayı ayırt etmeli.",
            )
        require(
            not self.criteria
            or all(any(j.labels[i] == "fail" for j in self.criteria) for i in (2, 3)),
            "Her hatalı Jev örneğini en az bir ölçüt yakalamalı.",
        )

    def overlays(self):
        return [
            code if code.strip() else ref for code, ref in zip(self.anchors, self.refs, strict=True)
        ]


def pairs(items):
    require(len(dict(items)) == len(items), "Aynı JSON nesnesinde yinelenen anahtar var.")
    return dict(items)


def wire_tests(case):
    result = []
    seen = set()
    for c in case.checks:
        try:
            x, y = [json.loads(s, object_pairs_hook=pairs) for s in (c.sample, c.expected)]
            identity = json.dumps(x, sort_keys=True, allow_nan=False)
            stdin = json.dumps(x, allow_nan=False) + "\n"
            stdout = json.dumps(y, allow_nan=False, separators=(",", ":")) + "\n"
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"{c.id} · Geçersiz JSON veya yinelenen anahtar.") from exc
        require(identity not in seen, f"{c.id} · Aynı girdi birden çok testte kullanılamaz.")
        seen.add(identity)
        gate, dim = GATES[c.gate]
        require(
            not c.requirement
            or (c.scope != "public" and (c.requirement == "-" or re.fullmatch(ID, c.requirement))),
            "Geçersiz gereksinim adı.",
        )
        result.append(
            {
                "id": ("change_" if c.scope == "change" else "") + c.id,
                "scope": c.scope,
                "stdin": stdin,
                "stdout": stdout,
                "gate": gate,
                "dimension": dim,
                **({"requirement": c.requirement} if c.requirement else {}),
            }
        )
    return result


def write_task(path, tid, c, lang, version):
    c.validate_ready()
    require(lang in c.languages, "Soru dili eksik.")

    def write(name, data):
        file = path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(data.rstrip() + "\n")

    def dump(name, data):
        write(name, yaml.safe_dump(data, allow_unicode=True, sort_keys=False))

    write("prompt.md", getattr(c, lang))
    write("prompt-language.txt", lang)
    if c.sdd:
        write("change.md", getattr(c, lang + "_change"))
    write("starter/main.py", c.starter)
    checks, examples = [], []
    for test in wire_tests(c):
        if test.pop("scope") == "public":
            examples.append([json.loads(test["stdin"]), json.loads(test["stdout"])])
        else:
            checks.append(test)
    write("starter/examples.json", json.dumps(examples, indent=2, allow_nan=False))
    write(
        "grader/cases.json",
        json.dumps({"command": ["python3", "main.py"], "cases": checks}, indent=2),
    )
    items = [
        {
            "id": j.id,
            "question": j.question,
            "dimension": "code_output_maintainability",
            "binary": True,
            "pass_criteria": j.passed,
            "fail_criteria": j.failed,
        }
        for j in c.criteria
    ]
    dump("task.yaml", {"task_id": tid, "jev_items": items})
    for i, code in enumerate(c.overlays()):
        write(f"reference/{REF_PATH[i]}/main.py", c.refs[i])
        if i > 1:
            dump(
                f"reference/{REF_PATH[i]}/expected.yaml", {"must_fail_checks": [c.failures[i - 2]]}
            )
        if not items:
            continue
        write(f"anchors/{ANCHORS[i]}/overlay/main.py", code)
        dump(
            f"anchors/{ANCHORS[i]}/expected.yaml",
            {"expected": {j.id: j.labels[i] for j in c.criteria}},
        )
    dump(
        "provenance.yaml",
        {
            "version": version,
            "language": lang,
            **c.model_dump(include={"slug", "family", "title", "problem", "adaptation", "sources"}),
        },
    )


def leads():
    return [
        {"title": title, "opened": opened, "url": source(issue), "issue": issue}
        for issue, opened, title in LEADS
    ]


def seed(key, sdd):
    require(key in TASKS, "Bilinmeyen örnek.")
    info = TASKS[key]
    issue, opened, title = next(item for item in LEADS if item[0] == info["issue"])
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "task"
        task_package(path, key)
        if sdd:
            add_change(path, key)

        def text(name):
            return (path / name).read_text()

        def spec(name):
            return yaml.safe_load(text(name))

        j = spec("task.yaml")["jev_items"][0]
        checks = [
            Check(
                id=f"example{i}",
                scope="public",
                gate="G1",
                sample=json.dumps(x, ensure_ascii=False),
                expected=json.dumps(y, ensure_ascii=False),
            )
            for i, (x, y) in enumerate(info["examples"], 1)
        ]
        for t in read(path / "grader/cases.json")["cases"]:
            change = t["id"].startswith("change_")
            checks.append(
                Check(
                    id="later" + t["id"][7:] if change else t["id"],
                    scope="change" if change else "hidden",
                    gate=t["gate"][:2],
                    sample=t["stdin"].strip(),
                    expected=t["stdout"].strip(),
                )
            )
        problem = (
            "CPython’ın saf Python tarih ayrıştırıcısının hatalı girdileri geçerli tarih olarak yorumlayabildiği bildirildi."
            if key == "dates"
            else "pandas üzerinde NUL içeren farklı metinlerin tekilleştirmede aynı sayılabildiği bildirildi."
        )
        return Case(
            slug=key,
            title=title,
            family=f"issue-{issue}",
            problem=problem,
            adaptation="Özgün hata bildiriminden türetilen sentetik JSON görevi. Kaynak projenin kodu kullanılmadı.",
            sources=[Source(url=source(issue), opened=opened, title=title, note=problem)],
            sdd=sdd,
            en=text("prompt.md").strip(),
            tr=TR[key][0] + TR_CONTRACT,
            en_change=text("change.md").strip() if sdd else "",
            tr_change=TR[key][1] if sdd else "",
            starter=text("starter/main.py"),
            checks=checks,
            refs=[text(f"reference/{r}/main.py") for r in REF_PATH],
            failures=[
                spec(f"reference/{r}/expected.yaml")["must_fail_checks"][0] for r in REF_PATH[2:]
            ],
            anchors=[
                text(f"anchors/{name}/overlay/main.py") if i > 1 else ""
                for i, name in enumerate(ANCHORS)
            ],
            criteria=[
                Criterion(
                    id=j["id"],
                    question=j["question"],
                    passed=j["pass_criteria"],
                    failed=j["fail_criteria"],
                    labels=["pass", "pass", "fail", "fail"],
                )
            ],
        )


def verify_case(c):
    """Run only fixed argv in disposable networkless containers, one stdin per run."""
    c.validate_ready()
    image = docker_image_id("evalcore-base:latest")
    require(image, "Docker ve evalcore-base imajı gerekli.")
    tests = wire_tests(c)
    outcomes = {}
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        task = base / "task"
        write_task(task, c.slug, c, c.languages[0], "preview")
        workspace = base / "input/workspace"
        workspace.mkdir(parents=True)
        (workspace / "examples.json").write_bytes((task / "starter/examples.json").read_bytes())

        def exercise(code, label):
            if code in outcomes:
                return outcomes[code]
            (workspace / "main.py").write_text(code.rstrip() + "\n")
            failed = []
            for test in tests:
                if label == "Başlangıç" and test["scope"] != "hidden":
                    continue
                try:
                    proc = _run(
                        image,
                        ["-v", f"{base}/input:/input:ro"],
                        ["python3", "main.py"],
                        test["stdin"],
                    )
                except (TimeoutError, UnicodeError, subprocess.TimeoutExpired) as exc:
                    raise ValueError(f"{label} · {test['id']} tamamlanamadı.") from exc
                require(
                    proc.returncode == 0,
                    f"{label} · {test['id']} program hatası. Geçerli bir çıktı üretmeli.",
                )
                if not compact_json_equal(proc.stdout, test["stdout"]):
                    failed.append(test["id"])
            outcomes[code] = failed
            return failed

        require(
            exercise(c.starter, "Başlangıç"),
            "Başlangıç kodu ilk sorudaki tüm gizli testleri geçiyor.",
        )
        summary = {}
        for kind, solutions in (("Referans", c.refs), ("Jev", c.overlays() if c.criteria else [])):
            for i, code in enumerate(solutions):
                label = f"{kind} · {ANCHORS[i]}"
                require(
                    code.strip() != c.starter.strip(),
                    "Başlangıç kodunu kontrol örneği olarak kullanma.",
                )
                failed = exercise(code, label)
                if i < 2:
                    require(not failed, label + " şu testleri geçemedi · " + ", ".join(failed))
                # Dedicated quality examples can pass every functional test.
                elif kind == "Referans" or failed:
                    require(
                        c.failures[i - 2] in failed,
                        label + " beklenen hatayı göstermedi · " + c.failures[i - 2],
                    )
                summary[label] = failed
        return {"image": image, "outcomes": summary, "tests": len(tests)}


class CaseBank:
    """Append-only draft history. A separate receipt makes a specific revision selectable."""

    def __init__(self, workspace):
        self.folder = workspace / ".casebank"
        require(self.folder.resolve() == self.folder, "Geçersiz vaka dizini.")

    def file(self, key, receipt=False):
        require(re.fullmatch(ID + r"_v[1-9][0-9]*", key), "Geçersiz vaka kimliği.")
        path = self.folder / (key + (".verified" if receipt else ".json"))
        require(path.resolve() == path, "Geçersiz dosya yolu.")
        return path

    def get(self, key):
        data = read(self.file(key))
        c = Case.model_validate(data["case"])
        require(
            key == data["id"] == f"{c.slug}_v{data['version']}"
            and digest(data["case"]) == data["digest"],
            "Vaka kaydı değişmiş.",
        )
        return data

    def rows(self):
        return [self.get(p.stem) for p in sorted(self.folder.glob("*.json"))]

    def save(self, body):
        case = Case.model_validate(body["case"])
        require(case.title.strip(), "Vakanın başlığını yaz.")
        require(type(body["parent"]) is int, "Geçersiz önceki sürüm.")
        head = max((r["version"] for r in self.rows() if r["case"]["slug"] == case.slug), default=0)
        require(
            body["parent"] == head,
            "Bu vaka güncellendi veya adı kullanımda. Son sürümü aç ya da farklı kısa ad seç.",
        )
        key = f"{case.slug}_v{head + 1}"
        data = {
            "case": case.model_dump(),
            "version": head + 1,
            "digest": digest(case.model_dump()),
            "id": key,
            "created": datetime.now(UTC).isoformat(),
        }
        path = self.file(key)
        path.parent.mkdir(exist_ok=True, mode=0o700)
        ignore = path.parent / ".gitignore"
        if not ignore.exists():
            with ignore.open("x") as stream:
                stream.write("*\n")
        if sys.platform == "emscripten":
            # The browser worker holds the exclusive workspace lock. Its virtual
            # filesystem cannot publish with a hard link.
            require(not path.exists(), "Vaka sürümü değişti.")
            atomic_write_json(path, json.dumps(data, ensure_ascii=False, allow_nan=False))
        else:
            with tempfile.NamedTemporaryFile(mode="w", dir=path.parent) as stream:
                json.dump(data, stream, ensure_ascii=False, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
                os.link(stream.name, path)
        return data

    def verify(self, key):
        record = self.get(key)
        result = verify_case(Case.model_validate(record["case"]))
        require(record == self.get(key), "Vaka değişti. Yeniden doğrula.")
        proof = {**result, "digest": record["digest"], "utc": datetime.now(UTC).isoformat()}
        atomic_write_json(
            self.file(key, True), json.dumps({"result": proof, "seal": digest(proof)})
        )

    def proof(self, row):
        path = self.file(row["id"], True)
        if not path.exists():
            return None
        record = read(path)
        proof = record["result"]
        require(
            record["seal"] == digest(proof) and proof["digest"] == row["digest"],
            "Doğrulama kaydı değişti veya farklı sürüme ait.",
        )
        return proof

    def summary(self):
        output = []
        for row in self.rows():
            c = Case.model_validate(row["case"])
            output.append(
                {
                    "id": row["id"],
                    "version": row["version"],
                    "created": row["created"],
                    "slug": c.slug,
                    "title": c.title,
                    "sdd": c.sdd,
                    "languages": c.languages,
                    "sources": len(c.sources),
                    "checks": len(c.checks),
                    "verified": bool(self.proof(row)),
                }
            )
        return sorted(output, key=lambda r: r["created"], reverse=True)

    def catalog(self):
        groups = {}
        for row in self.rows():
            if self.proof(row):
                c = Case.model_validate(row["case"])
                for key, lang in PACKS.items():
                    if lang in c.languages:
                        groups.setdefault(key, {})[row["id"]] = {
                            "prompt": getattr(c, lang).strip(),
                            "change": getattr(c, lang + "_change").strip(),
                            "title": c.title,
                            "family": c.family.strip(),
                            "sdd": c.sdd,
                            "managed": True,
                        }
        return groups

    def build(self, plan, dest):
        mixed = plan.package == MIXED
        lang = "en" if mixed else PACKS[plan.package]
        builtin = set(plan.task_ids) & TASKS.keys() if mixed else set()
        require(
            (plan.questions.keys() | plan.followups.keys()) <= builtin,
            "Soru değişikliklerini vaka bankasında doğrula.",
        )
        families = {plan.design.families.get(t, t).strip().casefold() for t in builtin}
        sources = {source_key(source(TASKS[t]["issue"])) for t in builtin}
        notes = ["# Vaka kaynakları", "", "Soru dili · EN"]
        with tempfile.TemporaryDirectory() as tmp:
            for tid in plan.task_ids:
                folder = Path(tmp) / plan.package / tid
                if tid in builtin:
                    task_package(folder, tid)
                    if plan.sdd:
                        add_change(folder, tid)
                    notes.extend(["", f"## {tid} · Yerleşik örnek", source(TASKS[tid]["issue"])])
                    continue
                row = self.get(tid)
                c = Case.model_validate(row["case"])
                require(
                    self.proof(row) and c.sdd == plan.sdd,
                    "Doğrulanmış ve yöntemle uyumlu bir vaka seç.",
                )
                if plan.functional_pilot:
                    outcomes = self.proof(row).get("outcomes", {})
                    require(
                        all(outcomes.get("Jev · " + name) == [] for name in ANCHORS),
                        "İşlevsel pilot için dört Jev örneği de yerel testleri geçmeli.",
                    )
                family = c.family.strip().casefold()
                urls = {source_key(s.url) for s in c.sources}
                require(
                    family not in families and not (sources & urls),
                    "Aynı aileden veya kaynaktan birden fazla soru seçildi.",
                )
                families.add(family)
                sources.update(urls)
                plan.design.families[tid] = c.family.strip()
                write_task(folder, tid, c, lang, row["digest"])
                if mixed:
                    notes.extend(["", f"## {tid} · {c.title}", c.problem, c.adaptation])
                    for s in c.sources:
                        notes.extend([f"- [{s.title}]({s.url}) · {s.opened}", s.note])
                    notes.append("Vaka özeti · " + row["digest"])
            create(plan, dest, Path(tmp))
            if mixed:
                (dest / "SOURCES.md").write_text("\n".join(notes) + "\n")
