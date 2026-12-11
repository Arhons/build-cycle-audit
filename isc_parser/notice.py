"""Разбор извещения о начале строительства (форма по ч. 5 ст. 52 ГрК РФ).

Форма единая, разделы пронумерованы: 4 — разрешение на строительство, 5 — экспертиза,
7 — начало строительства, 8 — окончание. Сроки в разделах 7–8 застройщики пишут
по-разному: датой («11.03.2022», «"27" декабря 2022 года»), месяцем («июль 2020»)
или кварталом («III квартал 2022 г.»), поэтому дата хранится вместе с точностью.

Большая часть извещений в ЕИСЖС — сканы (на выборке из 15 — 10). Они распознаются OCR
(ocr.py), а перед разбором текст чистится от типичных ошибок распознавания (normalize_ocr).
Если Tesseract не установлен, скан помечается needs_ocr и поля остаются пустыми.
"""
from __future__ import annotations

import calendar
import hashlib
import re
from typing import Any

from .ocr import available as ocr_available, page_texts

PARSER_VERSION = "0.2.0"
OCR_PAGES = 4          # реквизиты извещения — на первых 2–3 страницах, дальше приложения

MONTHS = {
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6,
    "июл": 7, "август": 8, "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12,
}
ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4}

DATE_NUM = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")
DATE_WORD = re.compile(r"[«\"']?(\d{1,2})[»\"']?\s+([а-яё]+)\s+(\d{4})", re.I)
QUARTER = re.compile(r"\b(IV|III|II|I|[1-4])\s*(?:-?й\s*)?кв(?:артал[а]?)?\.?\s*(\d{4})", re.I)
MONTH_YEAR = re.compile(r"\b([а-яё]+)\s+(\d{4})", re.I)


def _month(word: str) -> int | None:
    w = word.lower()
    if w.startswith("мая") or w == "май":
        return 5
    for stem, n in MONTHS.items():
        if stem != "ма" and w.startswith(stem):
            return n
    return None


def normalize_ocr(text: str) -> str:
    """Исправить типичные ошибки Tesseract на бланке извещения, не трогая значения.

    Найдено на сканах выборки: тире после номера раздела («4. — Разрешение»), запятая
    вместо точки («9, Перечень»), «|.» вместо «1.», «Ne»/«No» вместо «№», «ию» → «ш»
    в названии месяца («"09" шоля»), закрывающая кавычка, прочитанная как 7 («“08 7 сентября»), точка после кавычки (««08». февраля»),
    курсивные римские цифры квартала («IH», «Ш» вместо III; «LV», «[¥» вместо IV).
    """
    t = re.sub(r"^(\s*\d{1,2})\s*[.,]\s*[—–-]*\s*(?=[А-ЯЁ])", r"\1. ", text, flags=re.M)
    t = re.sub(r"^\s*\|\s*\.\s*(?=Застройщик)", "1. ", t, flags=re.M)
    t = re.sub(r"(?<![A-Za-zА-Яа-яЁё])(?:Ne|No|N°|N2)(?=\s*[\dA-ZА-Я])", "№", t)
    t = re.sub(r"(\d{1,2}[\"»”']?\s+)шо([лн])я", r"\1ию\2я", t)
    t = re.sub(r"[«\"“„]\s*(\d{1,2})\s*[7»\"”’|]?[.,]?\s+(?=[а-яё]{3,}\s+(?:19|20)\s?\d{2})", r'"\1" ', t)
    t = re.sub(r"(?<=\d)\s+or\s+(?=\d)", " от ", t)           # латинское «or» вместо «от»
    t = re.sub(r"\bN[0OО](?=\d{2}-)", "№", t)                   # «N066-41-…» — это «№66-41-…»
    t = re.sub(r"(?<![A-Za-zА-Яа-я])(?:IH|Ш|Ill|lll|II1|1II)(?=\s*кв)", "III", t)
    t = re.sub(r"(?<![A-Za-zА-Яа-я])(?:И|Il|lI|ll)(?=\s*кв)", "II", t)
    t = re.sub(r"(?:\bLV|\bIY|\b1V|\blV|\bLF|\[¥)(?=\s*кв)", "IV", t)
    return t


def parse_term(raw: str | None, ocr: bool = False) -> dict | None:
    """Срок из извещения → {raw, date, precision, date_from, date_to}.

    precision: day | month | quarter. date — начало периода (для дня — сама дата).
    ocr=True: квартал, записанный одним символом («1», «I»), помечается uncertain —
    курсивную IV Tesseract читает как «1» или «I».
    """
    if not raw:
        return None
    s = raw.strip()
    m = DATE_NUM.search(s)
    if m:
        d = f"{m[3]}-{m[2]}-{m[1]}"
        return {"raw": s, "date": d, "precision": "day", "date_from": d, "date_to": d}
    m = DATE_WORD.search(s)
    if m and _month(m[2]):
        d = f"{m[3]}-{_month(m[2]):02d}-{int(m[1]):02d}"
        return {"raw": s, "date": d, "precision": "day", "date_from": d, "date_to": d}
    m = QUARTER.search(s)
    if m:
        q = ROMAN.get(m[1].upper()) or int(m[1])
        y = int(m[2])
        m1, m3 = 3 * q - 2, 3 * q
        last = calendar.monthrange(y, m3)[1]
        res = {"raw": s, "date": f"{y}-{m1:02d}-01", "precision": "quarter",
               "date_from": f"{y}-{m1:02d}-01", "date_to": f"{y}-{m3:02d}-{last}"}
        if ocr and m[1].upper() in ("1", "I"):
            res["uncertain"] = True
        return res
    for m in MONTH_YEAR.finditer(s):
        mo = _month(m[1])
        if mo:
            y = int(m[2])
            last = calendar.monthrange(y, mo)[1]
            return {"raw": s, "date": f"{y}-{mo:02d}-01", "precision": "month",
                    "date_from": f"{y}-{mo:02d}-01", "date_to": f"{y}-{mo:02d}-{last}"}
    return {"raw": s, "date": None, "precision": None, "date_from": None, "date_to": None}


HEADING_RE = re.compile(r"^\s*(\d{1,2})\.\s*([А-ЯЁ][^\n]*)", re.M)

# заголовки разделов формы; номера разделов в разных редакциях формы сдвигаются,
# поэтому раздел ищется по тексту заголовка, а не по номеру
HEADINGS = {
    "permit": r"Разрешение на строительство",
    # «Н» вместо «П» и мусорные символы между словами — частые ошибки OCR в этом заголовке
    "expertise": r"[ПН]оложительное заключение\s+(?:государственной\s+)?\W*экспертизы проектной",
    "start": r"Начало строительства",
    "end": r"Окончание строительства",
}


def _sections(text: str) -> dict[str, str]:
    """Текст разделов формы: от заголовка «N. Название» до следующего заголовка с бо́льшим номером.

    Заголовок с номером не больше текущего — это нумерованный список внутри раздела
    («1. Положительное заключение экспертизы результатов изысканий…» в разделе 5), а не новый раздел.
    """
    heads = [(m.start(), int(m[1]), m[2]) for m in HEADING_RE.finditer(text)]
    out: dict[str, str] = {}
    for i, (st, num, title) in enumerate(heads):
        for key, pat in HEADINGS.items():
            if key not in out and re.match(pat, title, re.I):
                stop = next((h[0] for h in heads[i + 1:] if h[1] > num), len(text))
                out[key] = text[st:stop]
    return out


def _body(section: str, heading: str) -> str:
    """Тело раздела без заголовка формы, подчёркиваний и подстрочных пояснений в скобках."""
    s = re.sub(r"^\s*\d{1,2}\.\s*", "", section)
    # убираем только сам заголовок: значение часто стоит на той же строке
    # («7. Начало строительства, реконструкции: 11.03.2022»)
    s = re.sub(heading + r"(?:,?\s*реконструкции)?(?:\s+объекта капитального строительства)?\s*:?",
               "", s, count=1, flags=re.I)
    s = re.sub(r"\((?:номер|дата|наименование|фамилия|адрес|документы|почтовый)[^)]*\)", " ", s, flags=re.I | re.S)
    s = s.replace("_", " ")
    s = re.sub(r"(?<=\d-)\s+(?=\d)", "", s)      # номер, перенесённый по дефису на следующую строку («№ 67-» / «2-1-1-…»)
    return re.sub(r"\s+", " ", s).strip(" :")


PERMIT_NO = re.compile(r"(?:№\s*)+((?:RU\s*)?[\dA-ZА-Я][\w\-/ ]*?\d)\s+(?:от|выдан[оа]?)\s+", re.I)
# номер заключения: 77-2-1-3-000961-2021 (OCR вставляет пробел внутрь), М-5/2-0042, 0011-2023
EXP_NUM = r"\d{2}-\d-\d-\d-\d[\d\- ]*?\d|[A-ZА-Я]-\d+/\d-\d+|\d{4}-\d{4}"
EXPERTISE_NO = re.compile(r"(?:№\s*)?(" + EXP_NUM + r")\s*,?\s*(?:от|выдан[оа]?)\s*")
# обратный порядок: «от 13.04.2022 № 77-2-1-3-022284-2022»
EXPERTISE_REV = re.compile(DATE_NUM.pattern.join([r"от\s*", r"\s*(?:г\.?)?\s*,?\s*№\s*(" + EXP_NUM + r")(?=\s*(?:[,;.)]|выдан|утвержд|$))"]))
# форматы номеров заключений: с 2019 г. — 77-2-1-3-000961-2021, раньше — 66-2-1-3-0046-18
EXP_VALID = re.compile(r"\d{2}-\d-\d-\d-(?:\d{6}-\d{4}|\d{4}-\d{2})")
# номер без «№»: «…строительства: 16-519-89-2023 от 25.12.2023» — только в разделе о разрешении
PERMIT_BARE = re.compile(r"(?<![\w\-])((?:RU\s*)?\d{2}-[\dA-ZА-Я\-]*\d)\s+от\s+", re.I)
PERMIT_REV = re.compile(DATE_NUM.pattern.join([r"от\s*", r"\s*(?:г\.?)?\s*,?\s*№\s*((?:RU\s*)?[\dA-ZА-Я][\w\-/]*\d)"]))


def _date_after(s: str, start: int) -> str | None:
    rest = s[start:start + 60]
    m = DATE_NUM.search(rest)
    if m:
        return f"{m[3]}-{m[2]}-{m[1]}"
    t = parse_term(rest)
    return t["date"] if t and t["precision"] == "day" else None


def _term_section(section: str) -> str:
    """Срок пишется до подстрочника «(дата начала работ)»; всё, что ниже, — чужое
    (на сканах скобка часто не закрыта, и раздел тянется на следующую страницу)."""
    return re.split(r"\(\s*дата\s+(?:начала|окончани)", section, maxsplit=1, flags=re.I)[0]


def parse_notice_text(text: str, ocr: bool = False) -> dict[str, Any]:
    """Разбор текста извещения. ocr=True — текст из OCR: сначала normalize_ocr."""
    if ocr:
        text = normalize_ocr(text)
    secs = _sections(text)
    # шапка: от слова «ИЗВЕЩЕНИЕ» до раздела 1 — номер, место и дата составления
    # (выше бывает шапка бланка с датой приказа, её не берём)
    # под видом извещения в карточке бывает другой документ (в Москве — программа проверок
    # Мосгосстройнадзора): разделы 7–8 в нём те же, но номера и даты извещения нет
    out_is_notice = "ИЗВЕЩЕНИЕ" in text
    i0 = max(text.find("ИЗВЕЩЕНИЕ"), 0)
    m1 = re.search(r"^\s*1\.\s*Застройщик", text[i0:], re.M)
    head = text[i0: i0 + (m1.start() if m1 else 600)]
    out: dict[str, Any] = {"is_notice": out_is_notice}

    m = re.search(r"ИЗВЕЩЕНИЕ\s*(?:N|№)\s*([^\n]*?)\s*(?:\n|О НАЧАЛЕ|$)", text, re.I)
    num = m[1].strip() if m else ""
    out["number"] = num if re.search(r"\d", num) else None   # без цифр — пустой бланк или мусор OCR
    # дата составления: сначала словами («14 марта 2022 г.»), затем цифрами — так меньше шансов
    # взять дату из штампа электронной подписи
    out["notice_date"] = None
    for m in DATE_WORD.finditer(head if out_is_notice else ""):
        if _month(m[2]):
            out["notice_date"] = f"{m[3]}-{_month(m[2]):02d}-{int(m[1]):02d}"
            break
    if not out["notice_date"] and out_is_notice:
        nd = DATE_NUM.search(head)
        out["notice_date"] = f"{nd[3]}-{nd[2]}-{nd[1]}" if nd else None

    permit: dict[str, Any] = {}
    if "permit" in secs:
        body = _body(secs["permit"], HEADINGS["permit"])
        m = PERMIT_NO.search(body)
        r = PERMIT_REV.search(body)
        if m and not (r and r.start() < m.start()):
            permit["number"] = re.sub(r"\s+", " ", m[1]).strip()
            permit["issue_date"] = _date_after(body, m.end())
        elif r:
            permit["number"], permit["issue_date"] = r[4], f"{r[3]}-{r[2]}-{r[1]}"
        elif b := PERMIT_BARE.search(body):
            permit["number"], permit["issue_date"] = b[1], _date_after(body, b.end())
        m = re.search(r"[Сс]рок действия\s*[—–-]?\s*(?:до\s*)?" + DATE_NUM.pattern, body)
        if m:
            permit["valid_until"] = f"{m[3]}-{m[2]}-{m[1]}"
        permit["raw"] = body[:300]
    out["permit"] = permit or None

    exp = []
    if "expertise" in secs:
        body = _body(secs["expertise"], HEADINGS["expertise"])
        for m in EXPERTISE_NO.finditer(body):
            d = _date_after(body, m.end())
            if d:
                exp.append({"number": re.sub(r"\s+", "", m[1]), "date": d})
        if not exp:
            exp = [{"number": re.sub(r"\s+", "", m[4]), "date": f"{m[3]}-{m[2]}-{m[1]}"}
                   for m in EXPERTISE_REV.finditer(body)]
        if ocr:   # OCR теряет и склеивает цифры: номер не по формату ЕГРЗ не берём
            exp = [e for e in exp if EXP_VALID.fullmatch(e["number"]) or re.fullmatch(r"\d{4}-\d{4}", e["number"])]
        seen: set[str] = set()
        exp = [e for e in exp if not (e["number"] in seen or seen.add(e["number"]))]
    out["expertise"] = exp

    for key in ("start", "end"):
        out[key] = parse_term(_body(_term_section(secs[key]), HEADINGS[key]), ocr) if key in secs else None
    out["sections_found"] = sorted(secs)
    return out


def parse_notice(pdf_path: str, *, ocr: str = "auto", cache_dir: str | None = ".cache") -> dict[str, Any]:
    """Извещение из PDF. ocr: 'auto' — скан распознаётся, если есть Tesseract; 'never' — без OCR.

    source.text_method: 'text' — текстовый PDF, 'ocr' — распознанный скан,
    'none' — скан без OCR (тогда needs_ocr=True и полей нет).
    """
    import pdfplumber

    with open(pdf_path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    with pdfplumber.open(pdf_path) as pdf:
        pages = len(pdf.pages)
        text = "\n".join((p.extract_text() or "") for p in pdf.pages[:6])
    method = "text"
    if len(re.findall("[А-Яа-яЁё]", text)) < 200:
        if ocr != "never" and ocr_available():
            recs = page_texts(pdf_path, pages=list(range(1, OCR_PAGES + 1)), ocr="always", cache_dir=cache_dir)
            text, method = "\n".join(p["text"] for p in recs), "ocr"
        else:
            method = "none"
    res: dict[str, Any] = {
        "source": {"file": pdf_path.replace("\\", "/").split("/")[-1], "sha256": sha, "pages": pages,
                   "parser": f"isc_parser.notice {PARSER_VERSION}", "text_method": method},
        "needs_ocr": method == "none",
    }
    if method != "none":
        res.update(parse_notice_text(text, ocr=method == "ocr"))
    return res
