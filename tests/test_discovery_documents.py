"""Use generated, offline fixtures. Originals never leave the test process except local decoders."""

import io
import json
import shutil
import subprocess
import wave
import zipfile

import pytest
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from assets.discovery import extract, keyframes
from assets.discovery.documents import PPTX, XLSX
from assets.discovery.media import _tesseract


def office(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        for file, text in files.items():
            archive.writestr(file, text)
    return out.getvalue()


def test_powerpoint_extracts_each_slide_in_numeric_order():
    def slide(value):
        return f'<s xmlns:a="urn:test"><a:p><a:t>{value}</a:t><a:t>毫升</a:t></a:p></s>'

    result = extract(
        office({"ppt/slides/slide10.xml": slide(600), "ppt/slides/slide2.xml": slide(350)}), PPTX
    )
    first, second = result["evidence"]
    assert first["locator"] == "slide:2/p:1" and first["values"][0]["value"] == 350
    assert second["locator"] == "slide:10/p:1" and second["text"] == "600毫升"
    assert first["excerptHash"] != second["excerptHash"]


def test_excel_shared_inline_and_formula_cache():
    book = office(
        {
            "xl/sharedStrings.xml": "<sst><si><t>壶</t></si></sst>",
            "xl/worksheets/sheet2.xml": '<s><c r="B5" t="s"><v>0</v></c><c r="C5" t="inlineStr">'
            '<is><t>0.35升</t></is></c><c r="D5"><f>1+1</f><v>2</v></c></s>',
        }
    )
    first, second, third = extract(book, XLSX)["evidence"]
    assert first["text"] == "壶" and first["locator"] == "sheet:2/B5"
    assert second["values"] == [{"raw": "0.35升", "value": 350, "unit": "mL"}]
    assert third["cached"] and third["text"] == "2"


def test_pdf_each_page_maintains_its_own_source():
    writer = PdfWriter()
    writer.add_blank_page(width=640, height=480)
    for value in ["350 mL", "600 mL"]:
        page = writer.add_blank_page(width=640, height=480)
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {
                        NameObject("/F1"): DictionaryObject(
                            {
                                NameObject("/Type"): NameObject("/Font"),
                                NameObject("/BaseFont"): NameObject("/Helvetica"),
                                NameObject("/Subtype"): NameObject("/Type1"),
                            }
                        )
                    }
                )
            }
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 30 100 Td ({value}) Tj ET".encode())
        page[NameObject("/Contents")] = stream
    data = io.BytesIO()
    writer.write(data)
    result = extract(data.getvalue(), "application/pdf")
    assert result["warnings"] == ["page:1:no-text-layer"]
    assert [(e["locator"], e["text"]) for e in result["evidence"]] == [
        ("page:2", "350 mL"),
        ("page:3", "600 mL"),
    ]


def test_html_snapshot_does_not_run_scripts_and_csv_preserves_locator():
    r = extract(
        b"<head><style>secret</style></head><script>script</script><div>2.1kg &amp; 20cm</div>",
        "text/html",
    )
    assert r["text"] == "2.1kg & 20cm"
    assert [v["value"] for v in r["evidence"][0]["values"]] == [2100, 200]
    csv = extract('名称,额定功率\n"咖啡,研磨机",0.8kW'.encode(), "text/csv")
    assert csv["evidence"][2]["text"] == "咖啡,研磨机"
    assert csv["evidence"][3]["locator"] == "row:2/column:2"
    assert csv["evidence"][3]["values"][0]["value"] == 800
    assert all(e["verdict"] == "unverified" for e in csv["evidence"])


def test_composite_units_do_not_become_lengths_or_capacities():
    result = extract("10 m² 23 cm³ 150 mm / s 100 mL/min 360 m^2 ０．３５Ｌ".encode(), "text/plain")
    assert result["evidence"][0]["values"] == [{"raw": "0.35L", "value": 350, "unit": "mL"}]


@pytest.mark.parametrize(
    ("data", "mime"),
    [
        (b"", "text/plain"),
        (b"\x00", "text/plain"),
        (b"1" * 200001, "text/plain"),
        (b"1\n" * 2501, "text/plain"),
        (b"x," * 257, "text/csv"),
        (b"%PDF-1.7\n%%EOF", "application/pdf"),
        (b"abc", "application/pdf"),
        (b"notzip", XLSX),
        (office({"xl/worksheets/sheet1.xml": "<!DOCTYPE doc><s/>"}), XLSX),
        (office({"ppt/slides/slide1.xml": "<s/>", "ppt/vbaProject.bin": "abc"}), PPTX),
        (office({"xl/worksheets/sheet1.xml": '<s><c t="s"><v>0</v></c></s>'}), XLSX),
        (office({"ppt/slides/slide1.xml": "<s/>"}), XLSX),
        (b"broken", "image/png"),
        (b"broken", "audio/wav"),
        (b"bad", "image/svg+xml"),
        (b"abc", "video/mp4"),
    ],
)
def test_invalid_payloads(data, mime):
    with pytest.raises(ValueError):
        extract(data, mime)


def test_jpeg_orientation_and_wrong_extension(monkeypatch):
    monkeypatch.setenv("ASSETS_OCR", "off")
    src = Image.new("RGB", (100, 50), "red")
    exif = src.getexif()
    exif[274] = 6
    output = io.BytesIO()
    src.save(output, format="JPEG", exif=exif)
    r = extract(output.getvalue(), "image/jpeg")
    assert (r["width"], r["height"]) == (50, 100)
    assert r["warnings"] == ["ocr-disabled"] and r["features"]["dimensions"] == 284
    json.dumps(r, allow_nan=False)
    with pytest.raises(ValueError):
        extract(output.getvalue(), "image/png")


def test_ocr_failure_is_visible_and_word_box_normalized(monkeypatch):
    monkeypatch.setenv("ASSETS_OCR", "tesseract")
    monkeypatch.setattr(shutil, "which", lambda exe: None)
    stream = io.BytesIO()
    Image.new("RGB", (50, 20), "black").save(stream, format="PNG")
    assert extract(stream.getvalue(), "image/png")["warnings"] == ["ocr-unavailable"]
    rows = list(
        _tesseract(
            "level\tleft\ttop\twidth\theight\tconf\ttext\n5\t10\t2\t20\t10\t77\t350mL\n", 50, 20
        )
    )
    assert rows[0] == {
        "confidence": 0.77,
        "text": "350mL",
        "regionNormalized": [0.2, 0.1, 0.4, 0.5],
    }

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(shutil, "which", lambda exe: exe)
    monkeypatch.setattr(subprocess, "run", timeout)
    assert extract(stream.getvalue(), "image/png")["warnings"] == ["ocr-timeout"]


def test_pcm_extract():
    data = io.BytesIO()
    with wave.open(data, "wb") as audio:
        audio.setparams((1, 2, 16000, 16000, "NONE", ""))
        audio.writeframes(bytes(32000))
    assert extract(data.getvalue(), "audio/wav")["durationMs"] == 1000
    with pytest.raises(ValueError):
        extract(data.getvalue()[:-10], "audio/wav")


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="requires FFmpeg"
)
def test_video_keyframes(tmp_path):
    file = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=2:size=160x120:rate=10",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "mpeg4",
            str(file),
        ],
        timeout=10,
        check=True,
    )
    data = file.read_bytes()
    frames = keyframes(data, 2)
    assert [f["timeMs"] for f in frames] == [0, 1000]
    assert frames[0]["data"] != frames[1]["data"]
    assert extract(data, "video/mp4")["durationMs"] == 2000
    with pytest.raises(ValueError):
        keyframes(data, 9)
