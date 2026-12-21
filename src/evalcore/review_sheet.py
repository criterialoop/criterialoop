"""Bounded, passive preview of visible workbook values. Never evaluate formulas."""

import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from evalcore.approval import require


def sheets(path):
    try:
        with ZipFile(path) as z:
            require(
                len(z.infolist()) <= 1500
                and sum(x.file_size for x in z.infolist()) <= 25_000_000,
                "Büyük çalışma kitabı için ekran görüntüsü kullanın.",
            )

            def xml(name):
                raw = z.read(name)
                require(b"<!" not in raw and b"\0" not in raw, "Desteklenmeyen XML.")
                return ET.fromstring(raw)

            strings = []
            if "xl/sharedStrings.xml" in z.namelist():
                strings = [
                    "".join(t.text or "" for t in s.findall(".//{*}t"))
                    for s in xml("xl/sharedStrings.xml")
                ]
            rel = {
                x.get("Id"): x.get("Target", "")
                for x in xml("xl/_rels/workbook.xml.rels")
            }
            views = []
            for tab in xml("xl/workbook.xml").findall(".//{*}sheet"):
                if tab.get("state", "visible") != "visible":
                    continue
                rid = next(
                    (v for k, v in tab.attrib.items() if k.endswith("}id")), None
                )
                target = rel.get(rid, "").removeprefix("/xl/")
                require(
                    re.fullmatch(r"worksheets/[\w.-]+\.xml", target),
                    "Sayfa önizlemesi için PNG kullanın.",
                )
                root = xml("xl/" + target)
                hidden = [
                    (int(x.get("min")), int(x.get("max")))
                    for x in root.findall(".//{*}col")
                    if x.get("hidden") in {"true", "1"}
                ]
                cells = []
                clipped = False
                for row in root.findall(".//{*}sheetData/{*}row"):
                    if row.get("hidden") in {"true", "1"}:
                        continue
                    for cell in row.findall("{*}c"):
                        addr = cell.get("r", "")
                        require(
                            re.fullmatch("[A-Z]{1,3}[0-9]{1,7}", addr),
                            "Geçersiz hücre.",
                        )
                        if len(addr.rstrip("0123456789")) > 1 or int(addr[1:]) > 100:
                            clipped = True
                            continue
                        if any(lo <= ord(addr[0]) - 64 <= hi for lo, hi in hidden):
                            continue
                        value = cell.findtext("{*}v", "")
                        if cell.get("t") == "s":
                            value = strings[int(value)]
                        if cell.get("t") == "inlineStr":
                            value = "".join(
                                t.text or "" for t in cell.findall(".//{*}t")
                            )
                        if not value and cell.find("{*}f") is not None:
                            value = "(hesaplanmamış)"
                        if value:
                            cells.append([addr, value])
                views.append(
                    {"name": tab.get("name"), "cells": cells, "clipped": clipped}
                )
            require(views, "Görünür sayfa yok.")
            return views
    except (KeyError, TypeError, IndexError, ET.ParseError, BadZipFile) as e:
        raise ValueError("Çalışma kitabı okunamadı. PNG önizleme kullanın.") from e
