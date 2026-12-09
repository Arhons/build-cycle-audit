"""Текст страниц PDF с распознаванием сканов (Tesseract, rus+eng).

Документы ЕИСЖС бывают двух видов: текстовые PDF (декларации, московские ГПЗУ) и сканы
(большинство извещений, региональные ГПЗУ). `page_texts` берёт текстовый слой страницы,
а страницы, где кириллицы почти нет, распознаёт через Tesseract.

Где искать Tesseract (по порядку):
  переменная ISC_TESSERACT → `tesseract` в PATH → C:\\Program Files\\Tesseract-OCR\\tesseract.exe.
Языковые модели: TESSDATA_PREFIX → %LOCALAPPDATA%\\tesseract\\tessdata → каталог по умолчанию.
Нужна модель rus (tessdata_best/rus.traineddata). Установка — в README.

Результат распознавания кэшируется по sha256 файла, номеру страницы, dpi и языку:
одна страница при 300 dpi распознаётся ~15 с, повтор — мгновенно.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache

import pdfplumber

OCR_VERSION = 1             # меняется при изменении предобработки: сбрасывает кэш
DEFAULT_LANG = "rus+eng"
DEFAULT_DPI = 300
MIN_CYRILLIC = 50           # меньше кириллических букв на странице — считаем её сканом
WINDOWS_DEFAULT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
CYR = re.compile("[А-Яа-яЁё]")


class OcrUnavailable(RuntimeError):
    """Tesseract или модель нужного языка не найдены."""


def find_tesseract() -> str | None:
    for cand in (os.environ.get("ISC_TESSERACT"), shutil.which("tesseract"), WINDOWS_DEFAULT):
        if cand and os.path.isfile(cand):
            return cand
    return None


def tessdata_dir() -> str | None:
    env = os.environ.get("TESSDATA_PREFIX")
    if env and os.path.isdir(env):
        return env
    local = os.path.join(os.environ.get("LOCALAPPDATA", ""), "tesseract", "tessdata")
    if os.environ.get("LOCALAPPDATA") and os.path.isdir(local):
        return local
    return None


def _base_cmd(exe: str) -> list[str]:
    cmd = [exe]
    td = tessdata_dir()
    if td:
        cmd += ["--tessdata-dir", td]
    return cmd


@lru_cache(maxsize=None)
def languages() -> frozenset[str]:
    exe = find_tesseract()
    if not exe:
        return frozenset()
    out = subprocess.run(_base_cmd(exe) + ["--list-langs"], capture_output=True)
    lines = out.stdout.decode("utf-8", "replace").splitlines()[1:]  # первая строка — заголовок
    return frozenset(x.strip() for x in lines if x.strip())


def available(lang: str = DEFAULT_LANG) -> bool:
    return bool(find_tesseract()) and set(lang.split("+")) <= languages()


def cyrillic_count(text: str) -> int:
    return len(CYR.findall(text or ""))


def ocr_image(image_path: str, lang: str = DEFAULT_LANG, psm: int = 6) -> str:
    """Распознать одно изображение. psm 6 — «один блок текста»: на бланках с рамками
    и таблицами он держит строки лучше режима по умолчанию."""
    exe = find_tesseract()
    if not exe or not available(lang):
        raise OcrUnavailable(f"нет Tesseract или языка {lang}: см. README, раздел про OCR")
    out = subprocess.run(_base_cmd(exe) + [image_path, "stdout", "-l", lang, "--psm", str(psm)],
                         capture_output=True)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.decode("utf-8", "replace")[:500])
    return out.stdout.decode("utf-8", "replace")


def _sha256(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def ocr_page(page, lang: str = DEFAULT_LANG, dpi: int = DEFAULT_DPI) -> str:
    """Распознать страницу pdfplumber: рендер в оттенках серого и Tesseract."""
    with tempfile.TemporaryDirectory() as tmp:
        png = os.path.join(tmp, "page.png")
        page.to_image(resolution=dpi).original.convert("L").save(png)
        return ocr_image(png, lang)


def page_texts(pdf_path: str, *, pages: list[int] | None = None, ocr: str = "auto",
               lang: str = DEFAULT_LANG, dpi: int = DEFAULT_DPI,
               cache_dir: str | None = ".cache") -> list[dict]:
    """Текст страниц: [{'page': N, 'text': str, 'method': 'text'|'ocr'|'none'}].

    ocr: 'auto' — распознавать страницы без текстового слоя (если Tesseract есть;
         если нет — method='none' и пустой текст, без исключения);
         'always' — распознавать все страницы; 'never' — только текстовый слой.
    pages — номера страниц с 1 (по умолчанию все).
    """
    if ocr not in ("auto", "always", "never"):
        raise ValueError(ocr)
    sha = _sha256(pdf_path) if cache_dir else None
    can_ocr = available(lang)
    out = []
    with pdfplumber.open(pdf_path) as pdf:
        nums = pages or list(range(1, len(pdf.pages) + 1))
        for n in nums:
            if n < 1 or n > len(pdf.pages):
                continue
            page = pdf.pages[n - 1]
            text = page.extract_text() or ""
            need = ocr == "always" or (ocr == "auto" and cyrillic_count(text) < MIN_CYRILLIC)
            if not need:
                out.append({"page": n, "text": text, "method": "text"})
                continue
            if not can_ocr:
                if ocr == "always":
                    raise OcrUnavailable(f"нет Tesseract или языка {lang}: см. README, раздел про OCR")
                out.append({"page": n, "text": text, "method": "none"})
                continue
            cached = _cache_path(cache_dir, sha, n, dpi, lang)
            if cached and os.path.exists(cached):
                with open(cached, encoding="utf-8") as f:
                    out.append({"page": n, "text": json.load(f)["text"], "method": "ocr"})
                continue
            rec = ocr_page(page, lang, dpi)
            if cached:
                os.makedirs(os.path.dirname(cached), exist_ok=True)
                with open(cached, "w", encoding="utf-8") as f:
                    json.dump({"text": rec}, f, ensure_ascii=False)
            out.append({"page": n, "text": rec, "method": "ocr"})
    return out


def _cache_path(cache_dir: str | None, sha: str | None, page: int, dpi: int, lang: str) -> str | None:
    if not cache_dir or not sha:
        return None
    return os.path.join(cache_dir, "ocr", f"{sha}_p{page}_{dpi}_{lang}_v{OCR_VERSION}.json")
