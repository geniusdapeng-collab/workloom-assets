"""Bounded evidence extraction. Nothing here grants authenticity or permission."""

import csv
import hashlib
import io
import json
import re
import subprocess
import sys
import unicodedata
import zipfile
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCUMENTS = {"text/plain", "text/csv", "text/html", PPTX, XLSX, "application/pdf"}
MAX_TEXT = 200_000
MAX_ITEMS = 2500
UNITS = {
    "千克": ("g", 1000),
    "公斤": ("g", 1000),
    "kg": ("g", 1000),
    "克": ("g", 1),
    "g": ("g", 1),
    "毫克": ("g", "0.001"),
    "mg": ("g", "0.001"),
    "l": ("mL", 1000),
    "升": ("mL", 1000),
    "ml": ("mL", 1),
    "毫升": ("mL", 1),
    "m": ("mm", 1000),
    "米": ("mm", 1000),
    "cm": ("mm", 10),
    "厘米": ("mm", 10),
    "mm": ("mm", 1),
    "毫米": ("mm", 1),
    "w": ("W", 1),
    "瓦": ("W", 1),
    "kw": ("W", 1000),
    "千瓦": ("W", 1000),
    "v": ("V", 1),
    "伏": ("V", 1),
}
_QUANTITY = re.compile(
    r"(?<![\d.,])([+-]?\d{1,12}(?:\.\d{1,6})?)\s*("
    + "|".join(sorted(UNITS, key=len, reverse=True))
    + r")(?![a-zA-Z0-9²³]|\s*[/^])",
    re.I | re.ASCII,
)


def quantities(text: str) -> list[dict]:
    """Retain the excerpt alongside SI-scaled candidates, never infer absent units."""
    results = []
    for match in _QUANTITY.finditer(unicodedata.normalize("NFKC", text)):
        unit, scale = UNITS[match[2].lower()]
        value = Decimal(match[1]) * Decimal(scale)
        results.append({"raw": match[0], "value": float(value), "unit": unit})
        if len(results) == 100:
            break
    return results


class Evidence:
    def __init__(self):
        self.items = []
        self.size = 0

    def add(self, locator: str, text: str, **fields):
        text = text.strip()
        if not text:
            return
        self.size += len(text)
        if "\x00" in text or self.size > MAX_TEXT or len(self.items) >= MAX_ITEMS:
            raise ValueError("unsupported text or evidence limit exceeded")
        self.items.append(
            {
                "locator": locator,
                "text": text,
                "excerptHash": hashlib.sha256(text.encode()).hexdigest(),
                "values": quantities(text),
                "verdict": "unverified",
                **fields,
            }
        )

    def summary(self, warnings: list[str]) -> dict:
        return {
            "text": "\n".join(item["text"] for item in self.items),
            "evidence": self.items,
            "warnings": warnings,
            "features": {},
            "width": 0,
            "height": 0,
        }


class VisibleHTML(HTMLParser):
    """Read text from an offline HTML snapshot. Never dereference links."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ignored = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template", "noscript", "head", "iframe"):
            self.ignored.append(tag)
        if not self.ignored and tag in ("p", "li", "div", "br", "tr", "section"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.ignored and tag == self.ignored[-1]:
            self.ignored.pop()

    def handle_data(self, data):
        if not self.ignored:
            self.parts.append(data + " ")


def _text(data, mime, evidence):
    if len(data) > 2_000_000:
        raise ValueError("text file too large")
    text = data.decode("utf-8-sig")
    if "\x00" in text:
        raise ValueError("binary data in text")
    if mime == "text/html":
        parser = VisibleHTML()
        parser.feed(text)
        parser.close()
        text = "".join(parser.parts)
    if mime == "text/csv":
        rows = csv.reader(io.StringIO(text, newline=""), strict=True)
        for i, row in enumerate(rows, 1):
            if len(row) > 256:
                raise ValueError("too many columns")
            for j, field in enumerate(row, 1):
                evidence.add(f"row:{i}/column:{j}", field)
    else:
        for line, fragment in enumerate(text.splitlines(), 1):
            evidence.add(f"line:{line}", fragment)


def _xml(archive, name):
    return ElementTree.fromstring(archive.read(name), forbid_dtd=True)


def _office(data, mime, evidence):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = archive.infolist()
        if (
            len(members) > 1500
            or sum(i.file_size for i in members) > 32_000_000
            or len({i.filename for i in members}) != len(members)
            or any(
                i.flag_bits & 1
                or i.compress_type not in {0, 8}
                or i.filename.lower().endswith("vbaproject.bin")
                for i in members
            )
        ):
            raise ValueError("unsupported or oversized Office archive")
        pattern = (
            r"ppt/slides/slide(\d{1,6})\.xml"
            if mime == PPTX
            else r"xl/worksheets/sheet(\d{1,6})\.xml"
        )
        parts = sorted(
            (int(m[1]), m[0]) for name in archive.namelist() if (m := re.fullmatch(pattern, name))
        )
        if not parts or len(parts) > 200 or "[Content_Types].xml" not in archive.namelist():
            raise ValueError("unexpected Office structure")
        shared = []
        if mime == XLSX and "xl/sharedStrings.xml" in archive.namelist():
            for entry in _xml(archive, "xl/sharedStrings.xml").findall("{*}si"):
                shared.append("".join(t.text or "" for t in entry.iterfind(".//{*}t")))
        for number, name in parts:
            xml = _xml(archive, name)
            if mime == PPTX:
                for j, block in enumerate(xml.iterfind(".//{*}p"), 1):
                    evidence.add(
                        f"slide:{number}/p:{j}",
                        "".join(t.text or "" for t in block.iterfind(".//{*}t")),
                    )
                continue
            for j, cell in enumerate(xml.iterfind(".//{*}c"), 1):
                addr = cell.get("r", str(j))
                value = cell.findtext("{*}v", "")
                if cell.get("t") == "s":
                    if not value.isdecimal() or int(value) >= len(shared):
                        raise ValueError("invalid spreadsheet string index")
                    value = shared[int(value)]
                elif cell.get("t") == "inlineStr":
                    value = "".join(t.text or "" for t in cell.iterfind(".//{*}t"))
                evidence.add(f"sheet:{number}/{addr}", value, cached=cell.find("{*}f") is not None)


def document(data: bytes, mime: str) -> dict:
    evidence, warnings = Evidence(), []
    try:
        if mime == "application/pdf":
            # Expensive parsing runs outside the web worker with process limits.
            if not data.startswith(b"%PDF-"):
                raise ValueError("invalid PDF header")
            run = subprocess.run(
                [sys.executable, "-I", str(Path(__file__).with_name("pdf_reader.py"))],
                input=data,
                capture_output=True,
                timeout=12,
                check=True,
                env={},
            )
            for page, text in enumerate(json.loads(run.stdout), 1):
                if not text.strip():
                    warnings.append(f"page:{page}:no-text-layer")
                evidence.add(f"page:{page}", text)
        elif mime in (PPTX, XLSX):
            _office(data, mime, evidence)
        else:
            _text(data, mime, evidence)
    except (
        OSError,
        subprocess.SubprocessError,
        zipfile.BadZipFile,
        DefusedXmlException,
        ParseError,
        UnicodeError,
        csv.Error,
        AssertionError,
        RecursionError,
        OverflowError,
        RuntimeError,
        LookupError,
    ) as exc:
        raise ValueError("document unreadable or outside safety limits") from exc
    if not evidence.items:
        warnings.append("no-text")
    return evidence.summary(warnings)
