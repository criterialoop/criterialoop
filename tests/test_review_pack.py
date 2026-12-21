"""Offline supplemental panel. No runners or provider calls."""

import base64
import io
import json
from zipfile import ZipFile

import pytest

from evalcore import review_pack as pack
from evalcore import studio
from evalcore.research import example
from evalcore.review_sheet import sheets


def samples(count=2):
    return [
        {
            "info": {
                "run": f"RUN-{i:03}",
                "arm": "AB"[i % 2],
                "task": "private_task",
                "model": "private_profile",
                "repeat": i // 2,
            },
            "brief": "Request",
            "questions": [["Readable?", "Yes", "No"]],
            "view": {"final": f"print({i})\n# </script><script>bad()</script>"},
        }
        for i in range(count)
    ]


def test_pairs_are_matched_and_blind():
    rows = samples(32)
    singles, pairs, mapping = pack.design(rows, pack.MODES)
    assert len(singles) == 32 and len(pairs) == 16
    for key, c in pairs.items():
        a, b = mapping[key]
        assert a["arm"] != b["arm"] and a["repeat"] == b["repeat"]
        assert c["evidence"] == [rows[int(x["run"][4:])]["view"] for x in (a, b)]
    parts = pack.files(rows, pack.MODES)
    for name, body in parts.items():
        if name == "ozel-sonuclar.html":
            assert "private_task" in body
            continue
        assert "RUN-" not in body and "private_profile" not in body
        if name.endswith(".html"):
            assert "</script><script>bad()" not in body
    for name, n in [("yapay-zeka", 32), ("yapay-zeka-ikili", 16)]:
        a = json.loads(parts[name + ".json"])
        assert a["source"] == "ai" and len(a["cards"]) == n
        chunked = {}
        for f, s in parts.items():
            if f.startswith(f"parcalar/{name}/"):
                chunk = json.loads(s)
                assert chunk["batch"] == a["batch"]
                chunked.update(chunk["cards"])
        assert chunked == a["cards"]


def test_refuse_invalid_groups_and_obvious_identifiers():
    with pytest.raises(ValueError):
        pack.design(samples(3), ["pair"])
    with pytest.raises(ValueError):
        pack.design(samples(), [])
    r = samples()
    r[1]["info"]["model"] = "other"
    with pytest.raises(ValueError):
        pack.design(r, ["pair"])
    r[0]["view"]["final"] = "# Codex"
    with pytest.raises(ValueError):
        pack.design(r, ["detail"])


def test_xlsx_visible_only(tmp_path):
    p = tmp_path / "view.xlsx"
    with ZipFile(p, "w") as z:
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            '<rels><rel Id="a" Target="/xl/worksheets/sheet1.xml"/></rels>',
        )
        z.writestr(
            "xl/workbook.xml",
            '<workbook xmlns:r="r"><sheets><sheet name="Example" r:id="a"/><sheet name="H" state="hidden"/></sheets></workbook>',
        )
        z.writestr("xl/sharedStrings.xml", "<sst><si><t>visible</t></si></sst>")
        z.writestr(
            "xl/worksheets/sheet1.xml",
            """<worksheet><sheetData>
        <row><c r="A1" t="s"><v>0</v></c><c r="B1"><f>secret</f></c></row>
        <row hidden="1"><c r="B2"><v>hidden</v></c></row>
        </sheetData></worksheet>""",
        )
    out = sheets(p)
    assert len(out) == 1 and out[0]["cells"] == [
        ["A1", "visible"],
        ["B1", "(hesaplanmamış)"],
    ]


def test_catalog_path_and_visual(tmp_path):
    p = tmp_path / "public"
    p.mkdir()
    r = samples()
    for x in r:
        x["files"] = ["one.png"]
    (p / "one.png").write_bytes(b"\x89PNG\r\n\x1a\nabc")
    data = p / "sample.json"
    data.write_text(json.dumps(r))
    assert pack.catalog(data)[0]["view"]["pages"][0].startswith(
        "data:image/png;base64,"
    )
    (tmp_path / "secret.txt").write_text("PRIVATE")
    r[0]["files"] = ["../secret.txt"]
    data.write_text(json.dumps(r))
    with pytest.raises(ValueError):
        pack.catalog(data)


def test_studio_uses_only_registered_phase(tmp_path, monkeypatch):
    app = studio.Studio(tmp_path)
    p = example("sdd")
    key = app.request({"op": "create", "plan": p.model_dump()})["id"]
    request = {
        "op": "review-pack",
        "id": key,
        "phase": "main",
        "modes": ["quick", "pair"],
    }
    with pytest.raises(ValueError):
        app.request(dict(request, phase="../"))

    def read(root, sid):
        assert root == app.roots[key] and sid == p.main
        return samples()

    monkeypatch.setattr(pack, "read_rows", read)
    res = app.request(request)
    with ZipFile(io.BytesIO(base64.b64decode(res["zip"]))) as z:
        assert set(z.namelist()) == {
            "hizli.html",
            "karsilastirma.html",
            "ozel-sonuclar.html",
        }
    assert not (app.roots[key] / "artifacts").exists()
