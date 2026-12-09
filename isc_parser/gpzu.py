"""Разбор градостроительного плана земельного участка (ГПЗУ, форма по приказу Минстроя № 741/пр).

Из ГПЗУ для замера цикла нужны две даты: заявления и выдачи (норматив выдачи —
14 рабочих дней, ч. 5 ст. 57.3 ГрК РФ), а также номер, заявитель и кадастровый номер участка.

Форма одна, но оформление разное: московские ГПЗУ — текстовые PDF одного шаблона,
региональные — часто сканы (тогда текст даёт OCR, см. ocr.py). Поэтому поля ищутся
по устойчивым фразам формы («подготовлен на основании», «Дата выдачи»), а не по позиции.

В карточке ЕИСЖС под видом ГПЗУ иногда лежит другой документ (выписка ЕГРН, раздел проекта):
тогда is_gpzu=False и поля пустые.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date

from .ocr import DEFAULT_DPI, page_texts

PARSER_VERSION = "0.1.0"
FIRST_PAGES = 6     # реквизиты и дата выдачи стоят в первом разделе, дальше — чертежи и регламент

# дата, в том числе из OCR: «11. 08. 2020», «20,02.2023»
DATE = r"(\d{1,2})\s?[.,]\s?(\d{1,2})\s?[.,]\s?((?:19|20)\d{2})"
DATE_RE = re.compile(DATE)
TITLE_RE = re.compile(r"градостроительн\w*\s+план\w*\s+земельн\w*\s+участк", re.I)
BASIS_RE = re.compile(r"подготовлен\w*\s+на\s+основании", re.I)
ISSUED_RE = re.compile(r"Дата\s+выдачи\W{0,10}?" + DATE, re.I)
ISSUED_LABEL_RE = re.compile(r"Дата\s+выдачи", re.I)
ISSUED_WINDOW = 500     # OCR обрезает дату в клеточках («18.07.202»): тогда берём ближайшую дату ниже
# номер: РФ-77-4-53-3-63-2021-5171, РФ-66-3-02-0-00-2022-2342, РФ-77-4-52-3-63-2025-11879-0
NUMBER_RE = re.compile(r"Р\s?Ф(?:\s?[-–]\s?\d[\d\s]{0,6}){6,8}")
CADASTRAL_RE = re.compile(r"\b\d{2}:\d{2}:\d{6,7}:\d{1,6}\b")
REPLACES_RE = re.compile(r"Взамен\s+градостроительного\s+плана[^\n]{0,40}?от\s+" + DATE + r"[^\n]{0,10}?(Р\s?Ф[-–\d\s]{10,40})", re.I)
# шаблонный текст формы, который стоит между «на основании» и реквизитами заявления
BOILERPLATE = re.compile(
    r"обращения\s+правообладателя\s+земельного\s+участка,?\s+иного\s+лица\s+в\s+случа\w*,?\s+"
    r"предусмотренн\w+\s+част\w+\s+1\.1(?:\s+и\s+1\.2)?\s+статьи\s+57\.3\s+Градостроительного\s+"
    r"кодекса\s+Российской\s+Федерации", re.I)


def to_iso(d: str, m: str, y: str) -> str | None:
    try:
        return date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


def _norm_number(raw: str) -> str:
    s = re.sub(r"\s+", "", raw).replace("–", "-")
    return re.sub(r"^РФ-?", "РФ-", s).rstrip("-")


def _find(pages: list[dict], rx: re.Pattern) -> tuple[re.Match, int] | tuple[None, None]:
    for p in pages:
        m = rx.search(p["text"])
        if m:
            return m, p["page"]
    return None, None


def _applicant_and_date(text: str) -> tuple[str | None, str | None]:
    """Реквизиты заявления: первые «… от ДД.ММ.ГГГГ» после «подготовлен на основании»."""
    m = BASIS_RE.search(text)
    if not m:
        return None, None
    tail = text[m.end():m.end() + 900]
    tail = BOILERPLATE.sub(" ", tail)
    # дальше в основаниях идут выписки ЕГРН со своими датами — их не путать с датой заявления
    tail = re.split(r"выписк", tail, maxsplit=1, flags=re.I)[0]
    dm = re.search(r"\bот\s+" + DATE, tail)
    if not dm:
        return None, None
    applied = to_iso(*dm.groups())
    head = tail[:dm.start()]
    # заявитель — текст перед «от», без служебных слов и номера заявления
    head = re.sub(r"^[\s:;\-–]*(?:заявлени[ея]|обращени[ея])?[\s:]*", "", head.strip(), flags=re.I)
    head = re.sub(r"\s*(?:№|N|Л№)\s*[\w/\-.]+\s*$", "", head.strip())
    head = re.sub(r"\s+", " ", head).strip(" ,;:*")
    return (head or None), applied


def parse_gpzu_pages(pages: list[dict]) -> dict:
    """Разбор по тексту страниц: [{'page': N, 'text': str, 'method': ...}] (см. ocr.page_texts)."""
    first = " ".join(p["text"] for p in pages[:3])   # у сканов бывает титульный лист
    res: dict = {"is_gpzu": bool(TITLE_RE.search(first)), "number": None, "applicant": None,
                 "applied": None, "issued": None, "cadastral_numbers": [], "replaces": None, "src": {}}
    if not res["is_gpzu"]:
        res["title"] = next((ln.strip() for p in pages for ln in p["text"].splitlines() if ln.strip()), None)
        return res

    m, pg = _find(pages, NUMBER_RE)
    if m:
        num = _norm_number(m.group(0))
        if len(re.findall(r"\d+", num)) >= 7:      # из клеточек OCR собирает обрывки — такие не берём
            res["number"], res["src"]["number"] = num, pg

    for p in pages:
        applicant, applied = _applicant_and_date(p["text"])
        if applied:
            res["applicant"], res["applied"] = applicant, applied
            res["src"]["applied"] = p["page"]
            break

    m, pg = _find(pages, ISSUED_RE)
    if m:
        res["issued"], res["src"]["issued"] = to_iso(*m.groups()), pg
    else:
        for i, p in enumerate(pages):
            lm = ISSUED_LABEL_RE.search(p["text"])
            if not lm:
                continue
            # подпись может стоять в конце страницы, а дата — в штампе следующей
            # (между ними бывает пустая страница-разделитель)
            nxt = "\n".join(q["text"].strip() for q in pages[i + 1:i + 3])
            window = p["text"][lm.end():lm.end() + ISSUED_WINDOW] + "\n" + nxt[:ISSUED_WINDOW]
            dm = DATE_RE.search(window)
            if dm:
                res["issued"], res["src"]["issued"] = to_iso(*dm.groups()), p["page"]
                break

    for p in pages:
        for c in CADASTRAL_RE.findall(p["text"]):
            if c not in res["cadastral_numbers"]:
                res["cadastral_numbers"].append(c)
        if res["cadastral_numbers"]:
            res["src"]["cadastral_numbers"] = p["page"]
            break

    m, pg = _find(pages, REPLACES_RE)
    if m:
        res["replaces"] = {"date": to_iso(*m.groups()[:3]), "number": _norm_number(m.group(4))}
        res["src"]["replaces"] = pg
    return res


def parse_gpzu(pdf_path: str, *, ocr: str = "auto", dpi: int = DEFAULT_DPI,
               cache_dir: str | None = ".cache") -> dict:
    """ГПЗУ из PDF. Сканы распознаются OCR (если установлен Tesseract с моделью rus)."""
    pages = page_texts(pdf_path, pages=list(range(1, FIRST_PAGES + 1)), ocr=ocr, dpi=dpi, cache_dir=cache_dir)
    res = parse_gpzu_pages(pages)
    with open(pdf_path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    methods = sorted({p["method"] for p in pages})
    res["source"] = {"file": pdf_path, "sha256": sha, "parser_version": PARSER_VERSION,
                     "text_method": methods, "needs_ocr": "none" in methods}
    return res
