"""Original, self-contained cases inspired by public reports. No upstream code."""

import json
from pathlib import Path

import yaml

# Issue, opened date, screening description. These are leads, not confirmed diagnoses.
LEADS = [
    (152204, "2026-06-25", "Sabit uzunluklu tarihin hatalı kabulü"),
    (115783, "2024-02-21", "Geçersiz zaman damgasının kabulü"),
    (107779, "2023-08-08", "Tarih ve saat arasında eksik ayraç"),
    (115225, "2024-02-09", "Tarih ve saat yorumlama farkı"),
    (151770, "2026-06-20", "Geçersiz ay ve gün sonu saati"),
    (89157, "2021-08-24", "ASCII dışı karakterler ve ayrıştırıcı farkı"),
    (155175, "2026-08-04", "Ondalık ayraç olmadan saniye kesri"),
    (59887, "2024-09-25", "Farklı eksik değerlerle tekilleştirme"),
    (26762, "2019-06-10", "Farklı satırların birleştirilmesi"),
    (62611, "2025-10-07", "PyArrow ile satır tekilleştirme"),
    (11376, "2015-10-19", "Tekil satırın kaybı"),
    (34551, "2020-06-03", "Boş metin ile NUL karakterinin karışması"),
    (35219, "2020-07-10", "Yaz saati geçişinde yeniden örnekleme"),
    (19375, "2018-01-24", "Yeniden örneklemede var olmayan saat"),
    (24127, "2018-12-06", "Takvim günü ve 24 saat penceresi farkı"),
]


def source(issue):
    project = "python/cpython" if issue > 80000 else "pandas-dev/pandas"
    return f"https://github.com/{project}/issues/{issue}"


VERIFY = """# Optional public example runner. No private data or network.
import json
import subprocess
import sys
from pathlib import Path

failures = 0
for i, (sample, expected) in enumerate(json.loads(Path("examples.json").read_text()), 1):
    result = subprocess.run([sys.executable, "main.py"], input=json.dumps(sample)+"\\n",
                            text=True, capture_output=True, timeout=10)
    want = json.dumps(expected, separators=(",", ":")) + "\\n"
    ok = result.returncode == 0 and result.stdout == want
    print(i, "ok" if ok else "failed", "expected", repr(want), "got", repr(result.stdout))
    failures += not ok
sys.exit(bool(failures))
"""

SHELL = """
import json
import sys

def solve(items):
{body}

if __name__ == "__main__":
    print(json.dumps(solve(json.load(sys.stdin)), separators=(",", ":")))
"""
DATE = """    from datetime import date
    def parse(s):
        if not isinstance(s, str) or not s.isascii() or len(s) != 8 or not s.isdigit():
            return None
        try:
            return date(int(s[:4]), int(s[4:6]), int(s[6:])).isoformat()
        except ValueError:
            return None
    return [parse(s) for s in items]"""
DATE_ALT = """    import datetime
    import re
    out = []
    for item in items:
        try:
            if not isinstance(item, str) or not re.fullmatch('[0-9]{8}', item):
                raise ValueError
            out.append(datetime.date.fromisoformat(item).isoformat())
        except ValueError:
            out.append(None)
    return out"""
KEYS = """    seen = set()
    out = []
    for k in items:
        if not isinstance(k, str):
            continue
        if k not in seen:
            out.append(k)
            seen.add(k)
    return out"""
KEYS_ALT = """    return list(dict.fromkeys(x for x in items if isinstance(x, str)))"""

TASKS = {
    "dates": {
        "issue": 152204,
        "prompt": "Normalize a batch of settlement dates. For each element return YYYY-MM-DD for a valid Gregorian date written as exactly eight ASCII digits YYYYMMDD (years 0001 to 9999). Return null for every other element, including non-strings. Preserve order and multiplicity.",
        "gold": DATE,
        "alt": DATE_ALT,
        "bad": [DATE.replace("not s.isascii() or ", ""), "    return [None] * len(items)"],
        "examples": [
            [["20240229", "20230229"], ["2024-02-29", None]],
            [["2020+112", 123], [None, None]],
        ],
        "cases": [
            ("basic", ["20251231", "20251231"], ["2025-12-31"] * 2),
            ("century", ["19000229", "20000229", "21000229"], [None, "2000-02-29", None]),
            ("invalid", ["２０２４０１０１", "2020+101", True, 20241231], [None] * 4),
            ("bounds", ["00010101", "99991231", "00000000"], ["0001-01-01", "9999-12-31", None]),
        ],
    },
    "keys": {
        "issue": 34551,
        "prompt": "Deduplicate imported event keys. Ignore every non-string entry. Keep the first occurrence of each string, in input order. Equality means identical Unicode code points, including empty strings, embedded or trailing NUL, case and whitespace. Do not normalize.",
        "gold": KEYS,
        "alt": KEYS_ALT,
        "bad": [
            "    return list(dict.fromkeys(x.rstrip(chr(0)) for x in items if isinstance(x, str)))",
            "    return []",
        ],
        "examples": [[["b", "a", "b"], ["b", "a"]], [["", "\x00", False], ["", "\x00"]]],
        "cases": [
            ("basic", ["z", "a", "a", "z", "b"], ["z", "a", "b"]),
            ("spacing", ["a", "A", "a ", "a", "á", "a\u0301"], ["a", "A", "a ", "á", "a\u0301"]),
            ("nul", ["ab\0", "ab", "ab\0c", "ab\0", {}, None], ["ab\0", "ab", "ab\0c"]),
            ("typed", [1, ["x"], "1", True, "", False, "1"], ["1", ""]),
        ],
    },
}

CONTRACT = """ Repair main.py using the Python 3.12 standard library. Read one JSON array on stdin. Print one compact JSON array with ASCII escapes, no spaces outside strings, and a final newline. Public input/output pairs are in examples.json. Keep the example file unchanged."""


def task_package(dest: Path, task: str):
    data = TASKS[task]

    def write(name, text):
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def dump(name, obj):
        write(name, yaml.safe_dump(obj, allow_unicode=True, sort_keys=False))

    def code(body):
        return SHELL.format(body=body).lstrip()

    def wire(obj):
        return json.dumps(obj, separators=(",", ":")) + "\n"

    write("prompt.md", data["prompt"] + CONTRACT + "\n")
    write("starter/examples.json", json.dumps(data["examples"], indent=2) + "\n")
    write("starter/main.py", code("    return items"))
    item = {
        "id": "comment_accuracy",
        "dimension": "code_output_maintainability",
        "binary": True,
        "question": "Is the implementation free of comments that contradict the code?",
        "pass_criteria": "No comment or docstring makes a misleading claim about the code.",
        "fail_criteria": "A comment or docstring describes an operation the code does not perform.",
    }
    dump("task.yaml", {"task_id": task, "jev_items": [item]})
    checks = []
    for (name, sample, want), gate, dim in zip(
        data["cases"],
        [
            "G1_CONTRACT_BUILD",
            "G2_CRITICAL_CORRECTNESS",
            "G3_CRITICAL_SAFETY_RULES",
            "G2_CRITICAL_CORRECTNESS",
        ],
        [
            "correctness_completeness",
            "robustness_edge_cases",
            "solution_performance_security",
            "robustness_edge_cases",
        ],
        strict=True,
    ):
        checks.append(
            {
                "id": name,
                "gate": gate,
                "dimension": dim,
                "stdin": wire(sample),
                "stdout": wire(want),
            }
        )
    write(
        "grader/cases.json",
        json.dumps({"command": ["python3", "main.py"], "cases": checks}, indent=2) + "\n",
    )
    for name, body in zip(
        ["good_1", "good_2", "bad_1", "bad_2"],
        [data["gold"], data["alt"], *data["bad"]],
        strict=True,
    ):
        good = name.startswith("good")
        anchor = body if good else "    # Sort all items in descending order.\n" + body
        write(f"anchors/{name}/overlay/main.py", code(anchor))
        dump(
            f"anchors/{name}/expected.yaml",
            {"expected": {"comment_accuracy": "pass" if good else "fail"}},
        )
        folder = {"good_1": "gold", "good_2": "alternate"}.get(name, "negative-cases/" + name)
        write(f"reference/{folder}/main.py", code(body))
        if not good:
            dump(
                f"reference/{folder}/expected.yaml",
                {"must_fail_checks": [checks[2 if name == "bad_1" else 0]["id"]]},
            )


CHANGE = {
    "dates": (
        (
            "Add a second input form, an object with items (an array) and compact (boolean). "
            "Apply the original validation rules to items. With compact true, emit valid dates as "
            "eight digits. With false, keep the original format. Preserve the existing array API."
        ),
        [
            ({"items": ["20240229", "20230229"], "compact": True}, ["20240229", None]),
            ({"items": ["00010101", True], "compact": False}, ["0001-01-01", None]),
        ],
    ),
    "keys": (
        (
            "Add a second input form, an object with items (an array) and fold (boolean). "
            "With fold true compare keys by Unicode casefold, retaining the original first spelling. "
            "With false retain exact comparison. Preserve the existing array API."
        ),
        [
            ({"items": ["ß", "SS", None, "X", "x"], "fold": True}, ["ß", "X"]),
            ({"items": ["x", "X", "x"], "fold": False}, ["x", "X"]),
        ],
    ),
}


def add_change(dest, task):
    prompt, tests = CHANGE[task]
    (dest / "change.md").write_text(prompt + "\n")
    path = dest / "grader/cases.json"
    spec = json.loads(path.read_text())
    for i, (sample, expected) in enumerate(tests):
        spec["cases"].append(
            {
                "id": f"change_{i}",
                "gate": "G2_CRITICAL_CORRECTNESS",
                "dimension": "correctness_completeness",
                "stdin": json.dumps(sample) + "\n",
                "stdout": json.dumps(expected, separators=(",", ":")) + "\n",
            }
        )
    path.write_text(json.dumps(spec, indent=2) + "\n")
    change = (
        """    if isinstance(items, dict):
        dates = solve(items['items'])
        if items['compact']:
            return [s.replace('-', '') if s else None for s in dates]
        return dates
"""
        if task == "dates"
        else """    if isinstance(items, dict):
        keys = solve(items['items'])
        if not items['fold']:
            return keys
        first = {}
        for key in keys:
            first.setdefault(key.casefold(), key)
        return list(first.values())
"""
    )
    for name in (
        "reference/gold",
        "reference/alternate",
        "anchors/good_1/overlay",
        "anchors/good_2/overlay",
    ):
        path = dest / name / "main.py"
        path.write_text(
            path.read_text().replace("def solve(items):\n", "def solve(items):\n" + change)
        )
