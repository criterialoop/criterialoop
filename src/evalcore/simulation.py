"""Seeded validation of the public paired analysis on known populations. No study I/O."""

import argparse
import hashlib
import json
import math
import platform
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from evalcore import reliability
from evalcore.research import Plan, example

SEED = 20261217
DRAWS = 2000
DECISIONS = ("benefit", "harm", "equivalent", "uncertain")
BUNDLE = Path(__file__).parent / "assets" / "simulation.json"


@dataclass(frozen=True)
class Case:
    key: str
    title: str
    target: str
    mean: float
    why: str
    advice: str
    q: int = 160
    repeats: int = 1
    shock: int = 0
    loss: int = 0
    copies: int = 1
    declared: bool = False
    rate: bool = False
    stream: str = ""

    @property
    def truth(self):
        if self.rate:
            return [self.mean]
        return [self.mean + self.shock / 100, -self.loss, -self.loss]


# Expected verdicts are specified before any data are drawn. Boundary means no
# strict population claim is supported. A withheld decision is never an error.
CASES = (
    Case(
        "rare",
        "Seyrek uzun gecikme",
        "harm",
        29,
        "B genelde 29 sn kazandırıyor. Soruların %1’inde ek 4.800 sn kaybediyor. Bu olay örneğe hiç girmezse süre aralığı dar ve iyimser kalabiliyor.",
        "Uzun sürebilecek işleri örnekleme planına dahil et. Kuyruk riskini ayrıca raporla.",
        shock=-4800,
        stream="tail",
    ),
    Case(
        "rare-more",
        "Aynı risk, dört kat soru",
        "harm",
        29,
        "Aynı %1 gecikme riski 640 bağımsız soruda daha sık görünür. Az sayıdaki büyük gecikme aralığı genişletebilir.",
        "Karar verilemeyen deneyleri de incele. Soru sayısını artırmak tek başına yeterli olmayabilir.",
        q=640,
        shock=-4800,
        stream="tail",
    ),
    Case(
        "rare-reverse",
        "Seyrek büyük kazanç",
        "benefit",
        -29,
        "B çoğunlukla 29 sn kaybediyor. %1 olasılıkla ek 4.800 sn kazanması beklenen sonucu tersine çeviriyor.",
        "Nadir kazançların sıklığını ve büyüklüğünü ayrı ölç. Yalnız ortalamaya dayanma.",
        shock=4800,
    ),
    Case(
        "rare-equal",
        "Görünürde eşdeğer",
        "harm",
        0,
        "Gündelik fark sıfıra yakın. %1 olasılıkla 3.000 sn ek gecikme var. Bu olay görülmezse yöntemler eşdeğer görünebilir.",
        "Eşdeğerlik iddiasından önce uç durumların temsilini kontrol et.",
        shock=-3000,
    ),
    Case(
        "copies",
        "Gizli soru akrabalığı",
        "equivalent",
        14,
        "20 ayrı vakanın her biri sekiz kez kopyalandı. Motor bunları 160 bağımsız soru sanınca aralık gereğinden daralabiliyor.",
        "Aynı kökten türeyen soruları aynı aileye kaydet. Bağımsız vaka sayısını artır.",
        copies=8,
        stream="cluster",
    ),
    Case(
        "declared",
        "Aileler işaretlendi",
        "equivalent",
        14,
        "Gizli akrabalık örneğindeki veriler aynen kullanılıyor. Aileler kaydedilince motor karar vermeyi durduruyor.",
        "Aile başına bağımsız bir vaka seçip araştırmayı yeniden planla.",
        copies=8,
        declared=True,
        stream="cluster",
    ),
    Case(
        "edge",
        "Tam karar sınırı",
        "boundary",
        15,
        "Gerçek kazanç 15 sn ile eşiğe tam eşit. Rastgele örnekler eşiğin iki yanında da kalabilir. Burada her kesin karar hatadır.",
        "Sınırdaki sonucu kesin bir kazanç olarak yayımlama.",
    ),
    Case(
        "almost",
        "Eşiğin hemen altında",
        "equivalent",
        14.9,
        "Gerçek kazanç eşikten yalnızca 0,1 sn küçük. Örnek ortalaması rastlantıyla yüksek çıkabilir.",
        "Pratik eşiği veri toplamadan önce seç. Eşik çevresindeki belirsizliği belirt.",
    ),
    Case(
        "almost-loss",
        "Zarar sınırının yakınında",
        "equivalent",
        -14.9,
        "Gerçek kayıp 14,9 sn. Örneklemdeki küçük bir sapma zararı abartabilir.",
        "Belirsizliği raporla. Tek bir ortalamadan zarar sonucu çıkarma.",
    ),
    Case(
        "small",
        "Az bağımsız soru",
        "benefit",
        29,
        "20 soruda kalite kaybı görülmese bile 5 puandan büyük kayıp dışlanamayabilir.",
        "Aynı soruyu tekrarlamak yerine farklı bağımsız vakalar topla.",
        q=20,
    ),
    Case(
        "loss",
        "Hızlı ama kalite düşüyor",
        "harm",
        29,
        "B ortalama 29 sn kazandırıyor. Soruların %20’sinde eski kontrol bozuluyor ve tam başarı düşüyor.",
        "Süreyle birlikte tam başarı ve gerileme sınırlarına bak.",
        loss=20,
    ),
    Case(
        "guard",
        "Kalite sınırında",
        "boundary",
        29,
        "Tam başarı kaybı ve gerileme artışı tam 5 puan. Örnekte nadir hatalar görünmezse güvenli sanılabilir.",
        "Başarı ve gerileme oranlarının aralıklarını birlikte incele.",
        loss=5,
    ),
    Case(
        "gain",
        "Düzenli süre kazancı",
        "benefit",
        29,
        "Süre farkları normal dağılıyor. Kalite değişmiyor ve kazanç 15 sn sınırının üzerinde.",
        "Bu örneğin sonucunu farklı süre dağılımlarına genelleme.",
    ),
    Case(
        "neutral",
        "Sürede fark yok",
        "equivalent",
        0,
        "Süre farkı sıfır etrafında simetrik. Kalite aynı. Aralığın tamamı iki eşik arasına girebilir.",
        "Eşdeğerlik için iki sınırı ve kalite koşullarını birlikte doğrula.",
    ),
    Case(
        "slow",
        "Düzenli süre kaybı",
        "harm",
        -29,
        "İkinci yöntem ortalama 29 sn daha yavaş. İki yöntemin kalitesi aynı.",
        "Zaman kaybı eşiğini ve aralığın üst ucunu karşılaştır.",
    ),
    Case(
        "rate",
        "Başarı oranı artıyor",
        "benefit",
        25,
        "Başarı A’da %50, B’de %75. Soru başına tek deneme oran farkında yüksek oynaklık yaratabilir.",
        "Aynı sorularla dört tekrar senaryosundaki belirsizlikle karşılaştır.",
        rate=True,
        stream="rate",
    ),
    Case(
        "repeat",
        "Başarı için dört tekrar",
        "benefit",
        25,
        "Aynı başarı olasılıklarıyla her soruda dört bağımsız deneme var. İlk deneme tek tekrarlı örnekle ortak.",
        "Tekrarların belirsizliği ne kadar azalttığına bak. Bağımsız soru sayısı hâlâ 160.",
        rate=True,
        repeats=4,
        stream="rate",
    ),
    Case(
        "null-rate",
        "Başarı oranları eşit",
        "equivalent",
        0,
        "İki yöntemin başarı olasılığı %50. Gerçek fark sıfır olsa bile aralık ±10 puan içine sığmayabilir.",
        "Karar çıkmamasını eşdeğerlik olarak yazma.",
        rate=True,
    ),
    Case(
        "boundary-rate",
        "Başarı farkı sınırda",
        "boundary",
        10,
        "Gerçek başarı farkı 10 puanlık eşiğe eşit. İki yöndeki kesin kararlar da sayılıyor.",
        "Eşik çevresinde geniş aralıklar bekle.",
        rate=True,
    ),
    Case(
        "rate-loss",
        "Başarı oranı düşüyor",
        "harm",
        -25,
        "A’nın başarı olasılığı %50, B’nin %25. Tekrarlar sorunun içinde ortalanıyor.",
        "Zarar kararını başarı düşüşünün belirsizlik aralığıyla birlikte oku.",
        rate=True,
        repeats=4,
    ),
)


def plan_for(c):
    draft = example("verifier" if c.rate else "sdd").model_dump()
    tasks = [f"q{i}" for i in range(c.q)]
    draft.update(
        # Replay the original experimental design, including its explicit judge budget.
        version=1,
        judge="jev-1.14.0",
        package="simulation",
        task_ids=tasks,
        profiles=draft["profiles"][:1],
        main_repeats=c.repeats,
        minimum_gain_pp=10.0,
        timeout_seconds=7200,
        max_runs=50000,
        max_judge_calls=150000,
        design={
            "minimum_seconds": 15.0,
            "max_success_loss_pp": 5.0,
            "max_regression_increase_pp": 5.0,
            "alpha": 0.05,
            "families": {t: f"f{i // c.copies}" for i, t in enumerate(tasks)} if c.declared else {},
        },
    )
    return Plan.model_validate(draft)


def draw(c, plan, seed, index):
    import numpy as np

    stream = int.from_bytes(hashlib.sha256((c.stream or c.key).encode()).digest()[:8], "big")
    rng = np.random.Generator(np.random.PCG64([seed, stream, index]))
    profile = plan.profiles[0]
    key = (profile.provider, profile.id, profile.effort)
    rows = []
    trial = reliability.Trial
    if c.rate:
        a, b = rng.random((c.repeats, 2, c.q)).transpose(1, 0, 2)
        a, b = a < 0.5, b < (0.5 + c.mean / 100)
        for j in range(c.repeats):
            for i, t in enumerate(plan.task_ids):
                rows.append(trial(t, key, "A", j + 1, bool(a[j, i])))
                rows.append(trial(t, key, "B", j + 1, bool(b[j, i])))
        return rows, [100 * (b.mean(axis=0) - a.mean(axis=0))], None
    # Interleave noise and rare-event uniforms so larger paired designs
    # preserve the entire smaller sample as a prefix.
    from scipy.special import ndtri

    u, v = rng.random((c.q // c.copies, 2)).T
    event = v < 0.01
    savings = np.repeat(c.mean + 25 * ndtri(np.maximum(u, 1e-15)) + c.shock * event, c.copies)
    failures = np.repeat(v < c.loss / 100, c.copies).tolist()
    for i, (t, d) in enumerate(zip(plan.task_ids, savings.tolist(), strict=True)):
        rows.append(trial(t, key, "A", 1, True, 100 + max(0, d), False))
        rows.append(trial(t, key, "B", 1, not failures[i], 100 + max(0, -d), failures[i]))
    quality = -100.0 * np.asarray(failures)
    return rows, [savings, quality, quality], int(event.sum()) if c.shock else None


@lru_cache(maxsize=4096)
def exceeds(counts, boundary, sign, k, single=False):
    """Direct product at a specified boundary, independent of CI inversion."""
    wealth = 0
    fractions = (
        (0.1, 0.2, 0.25, 0.3, 0.35, 0.4, 0.50, 0.75, 0.999)
        if single
        else (0.05, 0.1, 0.2, 0.4, 0.6, 0.8, 0.95, 0.999)
    )
    for f in fractions:
        wealth += math.prod(
            (1 + f * sign * (d - boundary) / (100 + sign * boundary)) ** n for d, n in counts
        )
    return wealth / len(fractions) > 40 * k


@lru_cache
def critical(q):
    from scipy.stats import t

    return float(t.ppf(1 - 0.05 / 6, q - 1))


def stable(counts, boundary, sign, k, legacy, single=False):
    if not exceeds(counts, boundary, sign, k, single):
        return False
    if legacy:
        return True
    # Check every distinct deletion directly, independent of the extrema shortcut.
    for i, (d, n) in enumerate(counts):
        if n and not exceeds(
            counts[:i] + ((d, n - 1),) + counts[i + 1 :], boundary, sign, k, single
        ):
            return False
    return True


def reference(c, data, *, legacy=False, v2=False):
    """Compute strict boundary tests from raw arrays, without production decisions."""
    if c.declared:
        return "uncertain"
    if c.rate:
        single = c.repeats == 1 and not (legacy or v2)
        counts = tuple(sorted(Counter(data[0].tolist()).items()))
        if stable(counts, 10, 1, 1, legacy, single):
            return "benefit"
        if stable(counts, -10, -1, 1, legacy, single):
            return "harm"
        if stable(counts, -10, 1, 1, legacy, single) and stable(counts, 10, -1, 1, legacy, single):
            return "equivalent"
        return "uncertain"
    if not legacy:
        observed = [100 + abs(float(d)) for d in data[0]]
        repeated = Counter(
            (x, d > 0) for x, d in zip(observed, data[0], strict=True) if x != round(x, 3)
        )
        if sum(v > 1 for v in repeated.values()) >= 2:
            return "uncertain"
    avg = float(data[0].mean())
    radius = critical(c.q) * float(data[0].std(ddof=1)) / math.sqrt(c.q)
    if not legacy:
        radius += 7200 * (1 - 0.05 ** (1 / c.q))
    # Both quality outcomes have identical paired differences in these populations.
    failures = int((data[1] < 0).sum())
    counts = ((-100, failures), (0, c.q - failures))
    if avg + radius < -15 or stable(counts, -5, -1, 3, legacy):
        return "harm"
    if not stable(counts, -5, 1, 3, legacy) or failures == c.q:
        return "uncertain"
    if avg - radius > 15:
        return "benefit"
    if abs(avg) + radius < 15:
        return "equivalent"
    return "uncertain"


def simulate(c, draws, seed):
    from scipy.stats import binomtest

    plan = plan_for(c)
    inputs = hashlib.sha256(plan.model_dump_json(exclude={"design": {"runtime_bound"}}).encode())
    codes = []
    transitions = Counter()
    changes = {}
    counts = dict.fromkeys(DECISIONS, 0)
    examples = {}
    missed = tested = absent = wrong_absent = 0
    for index in range(draws):
        rows, data, events = draw(c, plan, seed, index)
        inputs.update(repr([tuple(vars(r).values()) for r in rows]).encode())
        result = reliability.analyze(plan, rows, synthetic=True)
        verdict = result["verdict"]
        metrics = result["profiles"][0]["metrics"]
        if verdict != reference(c, data) or any(
            not math.isclose(m["effect"], float(x.mean()), abs_tol=1e-9)
            for m, x in zip(metrics, data, strict=True)
        ):
            raise ValueError(f"Reference mismatch {c.key} {seed} {index}")
        before = reference(c, data, legacy=True)
        codes.append(str(DECISIONS.index(before)))
        transitions[before + "-" + verdict] += 1
        if before != verdict and before not in changes:
            changes[before] = {
                "index": index,
                "after": verdict,
                "reason": result["reason"],
                "effect": metrics[0]["effect"],
                "events": events,
            }
        counts[verdict] += 1
        wrong = verdict not in ("uncertain", c.target)
        if events == 0:
            absent += 1
            wrong_absent += int(wrong)
        if all(m["interval"] for m in metrics):
            tested += 1
            missed += int(
                any(
                    not (m["interval"][0] <= v <= m["interval"][1])
                    for m, v in zip(metrics, c.truth, strict=True)
                )
            )
        if verdict not in examples:
            examples[verdict] = {
                "index": index,
                "events": events,
                "reason": result["reason"],
                "metrics": [
                    {
                        k: m.get(k)
                        for k in (
                            "title",
                            "unit",
                            "effect",
                            "interval",
                            "margin",
                            "reason",
                            "tail",
                            "deletion_range",
                        )
                    }
                    for m in metrics
                ],
            }
    wrong = sum(v for k, v in counts.items() if k not in ("uncertain", c.target))
    ci = binomtest(wrong, draws).proportion_ci(method="exact")
    return {
        **asdict(c),
        "inputs": inputs.hexdigest(),
        "codes": "".join(codes),
        "transitions": dict(transitions),
        "changes": changes,
        "truth": c.truth,
        "counts": counts,
        "wrong": wrong,
        "interval": list(ci),
        "tested": tested,
        "missed": missed,
        "examples": examples,
        "absent": absent,
        "wrong_absent": wrong_absent,
    }


def fingerprint():
    h = hashlib.sha256()
    for module in ("simulation", "reliability", "research", "design"):
        h.update(Path(__file__).with_name(module + ".py").read_bytes())
    return h.hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def baseline(replication):
    folder = Path(__file__).parent / "assets"
    filename = "simulation-v1-check.json" if replication else "simulation-v1.json"
    old = json.loads((folder / filename).read_text())
    index = (folder / "simulation-v1-index.json").read_bytes()
    if (
        hashlib.sha256(index).hexdigest()
        != "4439ba915fa83e7f64a5c6bbd0e62238ca3e29a88ec89b4e9a088d65c45a5bca"
    ):
        raise ValueError("Eski deney kayıtları değişti.")
    pair = json.loads(index)[str(old["seed"])]
    checksum = old.pop("checksum")
    if pair["original"] != checksum or digest(old) != checksum:
        raise ValueError("Eski rapor doğrulanamadı.")
    return old, pair["cases"]


def verify_pair(report, replication):
    old, archived = baseline(replication)
    if any(old[k] != report[k] for k in ("seed", "draws", "numpy", "scipy", "python")):
        raise ValueError("Simülasyon ortamları eşleşmiyor.")
    for a, b in zip(old["cases"], report["cases"], strict=True):
        expected = archived[a["key"]]
        if (
            any(a[k] != b[k] for k in (*asdict(CASES[0]), "truth", "absent"))
            or expected["inputs"] != b["inputs"]
            or expected["codes"] != b["codes"]
            or b["previous"]
            != {
                k: a[k] for k in ("counts", "wrong", "interval", "missed", "tested", "wrong_absent")
            }
            or sum(b["transitions"].values()) != report["draws"]
        ):
            raise ValueError("Deney eşleştirmesi doğrulanamadı.")
    return old["engine"]


def build(draws=DRAWS, seed=SEED, workers=1):
    import numpy
    import scipy

    if not (1 <= draws <= 100000 and 1 <= workers <= 8 and 0 <= seed < 2**32):
        raise ValueError("Invalid simulation settings")
    if workers == 1:
        cases = [simulate(c, draws, seed) for c in CASES]
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            jobs = [pool.submit(simulate, c, draws, seed) for c in CASES]
            cases = [job.result() for job in jobs]
    report = {
        "schema": 2,
        "seed": seed,
        "draws": draws,
        "source": "synthetic",
        "engine": fingerprint(),
        "cases": cases,
        "python": platform.python_version(),
        "numpy": numpy.__version__,
        "scipy": scipy.__version__,
    }
    if (seed, draws) in {(SEED, DRAWS), (47931, 1000)}:
        replication = seed == 47931
        old, _ = baseline(replication)
        for a, b in zip(old["cases"], cases, strict=True):
            b["previous"] = {
                k: a[k] for k in ("counts", "wrong", "interval", "missed", "tested", "wrong_absent")
            }
        report["baseline"] = verify_pair(report, replication)
    return {**report, "checksum": digest(report)}


def load_report(*, replication=False):
    path = BUNDLE.with_name("simulation-check.json") if replication else BUNDLE
    report = json.loads(path.read_text())
    signed = report.pop("checksum")
    if (
        signed != digest(report)
        # These two historical archives are immutable V1 → V2 evidence.
        or signed
        != (
            "68aa5003bfb69f210658a2df4ecfe713f83edc4bc8f5fec9d97437537d7fab5c"
            if replication
            else "3c23ba011b2604a5dadcccf9ab9e2654bd82cfc32ae9ac2e5ec16fbde2f2dbd1"
        )
        or report["source"] != "synthetic"
        or report.get("schema") != 2
        or report.get("baseline") != verify_pair(report, replication)
        or report["draws"] != (1000 if replication else DRAWS)
        or report["seed"] != (47931 if replication else SEED)
        or [r["key"] for r in report["cases"]] != [c.key for c in CASES]
    ):
        raise ValueError("Simülasyon raporu güncel kodla eşleşmiyor. Doğrulamayı yenile.")
    return {**report, "checksum": signed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--draws", type=int, default=DRAWS)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--case", choices=[c.key for c in CASES])
    parser.add_argument("--index", type=int, help="Replay one zero-based trial of --case")
    args = parser.parse_args()
    if args.index is not None:
        if not args.case or args.index < 0:
            parser.error("Use --case and a nonnegative index")
        c = next(c for c in CASES if c.key == args.case)
        p = plan_for(c)
        rows, data, events = draw(c, p, args.seed, args.index)
        report = {
            "truth": c.truth,
            "target": c.target,
            "events": events,
            "reference": reference(c, data),
            "result": reliability.analyze(p, rows, synthetic=True),
        }
    elif args.case:
        if not 1 <= args.draws <= 100000:
            parser.error("Invalid draw count")
        c = next(c for c in CASES if c.key == args.case)
        report = simulate(c, args.draws, args.seed)
    else:
        report = build(args.draws, args.seed, args.workers)
    print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
