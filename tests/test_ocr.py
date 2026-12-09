"""OCR: поиск Tesseract и распознавание «скана», собранного в тесте.

Скан делается из текста шрифтом системы (DejaVu в Linux, Arial в Windows) и сохраняется
как PDF без текстового слоя — так выглядят сканы из карточек ЕИСЖС. Если нет Tesseract
с моделью rus или шрифта с кириллицей, распознавание пропускается; в CI Tesseract ставится
(см. .github/workflows/tests.yml).
"""
import os

import pytest
from PIL import Image, ImageDraw, ImageFont

from isc_parser import ocr
from isc_parser.gpzu import parse_gpzu

FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", r"C:\Windows\Fonts\arial.ttf"]
FONT = next((f for f in FONTS if os.path.exists(f)), None)
need_ocr = pytest.mark.skipif(not ocr.available("rus") or not FONT, reason="нет Tesseract с моделью rus или шрифта")

LINES = [
    "Градостроительный план земельного участка",
    "№ РФ-67-2-02-0-00-2023-7801",
    "Градостроительный план земельного участка подготовлен на основании:",
    "заявления ООО Ромашка №1/166-у от 02.02.2023",
    "Кадастровый номер земельного участка: 67:27:0013342:3668",
    "Дата выдачи 20.02.2023",
]


def make_scan(path, lines=LINES):
    img = Image.new("L", (2480, 1400), 255)
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, 46)
    for i, ln in enumerate(lines):
        draw.text((120, 120 + i * 120), ln, fill=0, font=font)
    img.save(path, "PDF", resolution=300)


def test_find_tesseract_prefers_env(tmp_path, monkeypatch):
    exe = tmp_path / "tesseract.exe"
    exe.write_bytes(b"")
    monkeypatch.setenv("ISC_TESSERACT", str(exe))
    assert ocr.find_tesseract() == str(exe)


def test_tessdata_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("TESSDATA_PREFIX", str(tmp_path))
    assert ocr.tessdata_dir() == str(tmp_path)


def test_cyrillic_count():
    assert ocr.cyrillic_count("Дата выдачи 20.02.2023 abc") == 10
    assert ocr.cyrillic_count("") == 0


@pytest.mark.skipif(not FONT, reason="нет шрифта с кириллицей")
def test_scan_without_ocr_is_marked(tmp_path):
    pdf = tmp_path / "scan.pdf"
    make_scan(pdf)
    pages = ocr.page_texts(str(pdf), ocr="never", cache_dir=None)
    assert pages == [{"page": 1, "text": "", "method": "text"}]
    r = parse_gpzu(str(pdf), ocr="never", cache_dir=None)
    assert r["is_gpzu"] is False and r["issued"] is None


@need_ocr
def test_ocr_scan_and_cache(tmp_path):
    pdf = tmp_path / "scan.pdf"
    make_scan(pdf)
    cache = tmp_path / "cache"
    pages = ocr.page_texts(str(pdf), cache_dir=str(cache))
    assert pages[0]["method"] == "ocr"
    assert "Дата выдачи" in pages[0]["text"]
    assert len(list((cache / "ocr").iterdir())) == 1
    again = ocr.page_texts(str(pdf), cache_dir=str(cache))       # из кэша
    assert again == pages


@need_ocr
def test_gpzu_from_scan(tmp_path):
    pdf = tmp_path / "gpzu.pdf"
    make_scan(pdf)
    r = parse_gpzu(str(pdf), cache_dir=None)
    assert r["is_gpzu"] is True
    assert r["applied"] == "2023-02-02"
    assert r["issued"] == "2023-02-20"
    assert r["cadastral_numbers"] == ["67:27:0013342:3668"]
    assert r["number"] == "РФ-67-2-02-0-00-2023-7801"
    assert r["source"]["text_method"] == ["ocr"]
