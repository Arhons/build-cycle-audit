"""Разбор извещения о начале строительства (форма по ч. 5 ст. 52 ГрК РФ).

Форма единая, разделы пронумерованы: 4 — разрешение на строительство, 5 — экспертиза,
7 — начало строительства, 8 — окончание. Сроки в разделах 7–8 застройщики пишут
по-разному: датой («11.03.2022», «"27" декабря 2022 года»), месяцем («июль 2020»)
или кварталом («III квартал 2022 г.»), поэтому дата хранится вместе с точностью.

Большая часть извещений в ЕИСЖС — сканы (на выборке из 15 — 10). Для них текста нет:
результат помечается needs_ocr, поля остаются пустыми.
"""
from __future__ import annotations

import calendar
import hashlib
import re
from typing import Any

PARSER_VERSION = "0.1.0"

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


def parse_term(raw: str | None) -> dict | None:
    """Срок из извещения → {raw, date, precision, date_from, date_to}.

    precision: day | month | quarter. date — начало периода (для дня — сама дата).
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
        return {"raw": s, "date": f"{y}-{m1:02d}-01", "precision": "quarter",
                "date_from": f"{y}-{m1:02d}-01", "date_to": f"{y}-{m3:02d}-{last}"}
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
    "expertise": r"Положительное заключение\s+(?:государственной\s+)?экспертизы проектной",
    "start": r"Начало строительства",
    "end": r"Окончание строительства",
}


def _sections(text: str) -> dict[str, str]:
    """Текст разделов формы: от заголовка «N. Название» до следующего пронумерованного заголовка."""
    heads = [(m.start(), m.end(), m[2]) for m in HEADING_RE.finditer(text)]
    out: dict[str, str] = {}
    for i, (st, en, title) in enumerate(heads):
        for key, pat in HEADINGS.items():
            if key not in out and re.match(pat, title, re.I):
                stop = heads[i + 1][0] if i + 1 < len(heads) else len(text)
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
    return re.sub(r"\s+", " ", s).strip(" :")


PERMIT_NO = re.compile(r"(?:№\s*)+((?:RU\s*)?[\dA-ZА-Я][\w\-/ ]*?\d)\s+(?:от|выдан[оа]?)\s+", re.I)
EXPERTISE_NO = re.compile(r"(?:№\s*)?(\d{2}-\d-\d-\d-[\d\-]+|[A-ZА-Я]-\d+/\d-\d+|\d{4}-\d{4})\s*(?:от|выдан[оа]?)\s*" + DATE_NUM.pattern)


def _date_after(s: str, start: int) -> str | None:
    rest = s[start:start + 60]
    m = DATE_NUM.search(rest)
    if m:
        return f"{m[3]}-{m[2]}-{m[1]}"
    t = parse_term(rest)
    return t["date"] if t and t["precision"] == "day" else None


def parse_notice_text(text: str) -> dict[str, Any]:
    secs = _sections(text)
    # шапка: от слова «ИЗВЕЩЕНИЕ» до раздела 1 — номер, место и дата составления
    # (выше бывает шапка бланка с датой приказа, её не берём)
    i0 = max(text.find("ИЗВЕЩЕНИЕ"), 0)
    m1 = re.search(r"^\s*1\.\s*Застройщик", text[i0:], re.M)
    head = text[i0: i0 + (m1.start() if m1 else 600)]
    out: dict[str, Any] = {}

    m = re.search(r"ИЗВЕЩЕНИЕ\s*(?:N|№)\s*([^\n]*?)\s*(?:\n|О НАЧАЛЕ|$)", text, re.I)
    out["number"] = (m[1].strip() or None) if m else None
    # дата составления: сначала словами («14 марта 2022 г.»), затем цифрами — так меньше шансов
    # взять дату из штампа электронной подписи
    out["notice_date"] = None
    for m in DATE_WORD.finditer(head):
        if _month(m[2]):
            out["notice_date"] = f"{m[3]}-{_month(m[2]):02d}-{int(m[1]):02d}"
            break
    if not out["notice_date"]:
        nd = DATE_NUM.search(head)
        out["notice_date"] = f"{nd[3]}-{nd[2]}-{nd[1]}" if nd else None

    permit: dict[str, Any] = {}
    if "permit" in secs:
        body = _body(secs["permit"], HEADINGS["permit"])
        m = PERMIT_NO.search(body)
        if m:
            permit["number"] = re.sub(r"\s+", " ", m[1]).strip()
            permit["issue_date"] = _date_after(body, m.end())
        m = re.search(r"[Сс]рок действия\s*(?:до\s*)?" + DATE_NUM.pattern, body)
        if m:
            permit["valid_until"] = f"{m[3]}-{m[2]}-{m[1]}"
        permit["raw"] = body[:300]
    out["permit"] = permit or None

    exp = []
    if "expertise" in secs:
        body = _body(secs["expertise"], HEADINGS["expertise"])
        for m in EXPERTISE_NO.finditer(body):
            exp.append({"number": m[1], "date": f"{m[4]}-{m[3]}-{m[2]}"})
    out["expertise"] = exp

    out["start"] = parse_term(_body(secs["start"], HEADINGS["start"])) if "start" in secs else None
    out["end"] = parse_term(_body(secs["end"], HEADINGS["end"])) if "end" in secs else None
    out["sections_found"] = sorted(secs)
    return out


def parse_notice(pdf_path: str) -> dict[str, Any]:
    import pdfplumber

    with open(pdf_path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    with pdfplumber.open(pdf_path) as pdf:
        pages = len(pdf.pages)
        text = "\n".join((p.extract_text() or "") for p in pdf.pages[:6])
    cyr = len(re.findall("[А-Яа-яЁё]", text))
    res: dict[str, Any] = {
        "source": {"file": pdf_path.replace("\\", "/").split("/")[-1], "sha256": sha, "pages": pages,
                   "parser": f"isc_parser.notice {PARSER_VERSION}"},
        "needs_ocr": cyr < 200,
    }
    if not res["needs_ocr"]:
        res.update(parse_notice_text(text))
    return res
