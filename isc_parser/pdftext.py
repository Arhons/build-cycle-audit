"""Извлечение текста проектной декларации ЕИСЖС с учётом колонок формы.

Форма декларации — таблица из трёх колонок:
  левая  (x < ~170)  — название подраздела («10.4 О результатах экспертизы…»),
  средняя (~171–208) — номер поля («10.4.2»),
  правая (x > ~210)  — подпись поля и значение («Дата выдачи …: 14.01.2021»).
Обычный pdftotext перемешивает колонки, поэтому строки собираются из символов
по координатам, а левая и средняя колонки отбрасываются. Строки, которые
начинаются слева и идут через всю ширину (заголовки разделов «11 О разрешении…»,
«Объект №2»), сохраняются целиком.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import pdfplumber

EXTRACT_VERSION = 3       # меняется при изменении правил извлечения: сбрасывает кэш
SOFT_HYPHEN = "\xad"
RIGHT_COL_X = 200.0   # правая колонка начинается с x≈210 (разделы 1–9) или ≈222 (разделы 10+)
LEFT_COL_END = 170.0  # левее начинаются названия подразделов; номера полей стоят на x≈171
GAP = 6.0             # разрыв между символами, после которого начинается новый сегмент строки
LINE_TOL = 2.0        # допуск по вертикали для символов одной строки


@dataclass
class Line:
    page: int        # номер страницы, с 1
    top: float
    x0: float
    text: str
    kind: str        # 'full' — на всю ширину, 'right' — правая колонка


def _is_fake_space(c, chars) -> bool:
    """«Пробел» мягкого переноса накрыт соседней буквой: середина пробела
    лежит внутри другой (непробельной) буквы той же строки."""
    mid = (c["x0"] + c["x1"]) / 2
    return any(o is not c and o["text"].strip() and o["x0"] <= mid <= o["x1"] for o in chars)


def _segments(chars):
    """Разбить символы одной строки на сегменты по горизонтальным разрывам."""
    chars = [c for c in chars if c["text"] != SOFT_HYPHEN]
    chars = [c for c in chars if c["text"].strip() or not _is_fake_space(c, chars)]
    chars = sorted(chars, key=lambda c: c["x0"])
    segs, cur, right = [], [chars[0]], chars[0]["x1"]
    for c in chars[1:]:
        if c["x0"] - right > GAP:
            segs.append(cur)
            cur, right = [c], c["x1"]
        else:
            cur.append(c)
            right = max(right, c["x1"])
    segs.append(cur)
    return segs


def _seg_text(seg):
    out = []
    for i, c in enumerate(seg):
        t = c["text"]
        if not t.strip():
            if out and out[-1] != " ":
                out.append(" ")
            continue
        if i and out and out[-1] != " " and c["x0"] - seg[i - 1]["x1"] > 0.3 * c["size"]:
            out.append(" ")
        out.append(t)
    return "".join(out).strip()


FIELD_NO_RE = re.compile(r"(\d{1,2}(\.\d{1,2}){1,4}(\s*\(\d+\))?\s*)+")
FIELD_NO_PREFIX_RE = re.compile(r"^\d{1,2}(\.\d{1,2}){1,4}(\s*\(\d+\))?\s+")
HEADER_RE = re.compile(r"^(\d{2} [А-ЯЁ]|Объект №\s*\d+)")


def page_lines(page, page_no: int) -> list[Line]:
    rows: list[list[dict]] = []
    for ch in sorted(page.chars, key=lambda c: (round(c["top"], 1), c["x0"])):
        if rows and abs(rows[-1][0]["top"] - ch["top"]) <= LINE_TOL:
            rows[-1].append(ch)
        else:
            rows.append([ch])
    lines: list[Line] = []
    for row in rows:
        right_parts, full_parts = [], []
        for seg in _segments(row):
            x0, x1 = seg[0]["x0"], max(c["x1"] for c in seg)
            text = _seg_text(seg)
            if FIELD_NO_RE.fullmatch(text):
                continue                         # номер поля «10.4.2», «14.1 (2)»
            if x0 < RIGHT_COL_X + 10 and x0 >= LEFT_COL_END:
                text = FIELD_NO_PREFIX_RE.sub("", text)  # номер поля, слипшийся с подписью
            if not text:
                continue
            if x0 >= RIGHT_COL_X:
                right_parts.append((x0, text))
            elif x0 >= LEFT_COL_END and x1 > RIGHT_COL_X + 20:
                right_parts.append((x0, text))  # номер поля слипся с подписью: правая колонка
            elif (x1 > RIGHT_COL_X + 20 and x0 < LEFT_COL_END) or (x0 < 40 and HEADER_RE.match(text)):
                full_parts.append((x0, text))   # строка во всю ширину или заголовок раздела
            # иначе — фрагмент левой колонки или номер поля: отбрасываем
        if full_parts:
            txt = " ".join(t for _, t in full_parts + right_parts)
            lines.append(Line(page_no, row[0]["top"], full_parts[0][0], txt, "full"))
        elif right_parts:
            txt = " ".join(t for _, t in right_parts)
            lines.append(Line(page_no, row[0]["top"], right_parts[0][0], txt, "right"))
    return lines


def extract_lines(pdf_path: str) -> list[Line]:
    out: list[Line] = []
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages, 1):
            # «жирный» текст в части PDF нарисован дважды со сдвигом — убираем дубли букв
            out.extend(page_lines(page.dedupe_chars(tolerance=1), i))
    return out


# невидимые символы переноса: мягкий перенос (одни генераторы PDF) и пробелы
# нулевой ширины (другие, например в версиях деклараций 2021 года)
INVISIBLE_RE = re.compile("[­​‌⁠﻿]")


def clean(text: str) -> str:
    text = INVISIBLE_RE.sub("", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def extract_lines_cached(pdf_path: str, cache_dir: str | None) -> list[Line]:
    """То же, что extract_lines, но с кэшем по sha256 файла (разбор PDF — самый долгий шаг)."""
    if not cache_dir:
        return extract_lines(pdf_path)
    import hashlib
    import json
    import os

    with open(pdf_path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"{sha}.v{EXTRACT_VERSION}.lines.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return [Line(**d) for d in json.load(f)]
    lines = extract_lines(pdf_path)
    with open(path, "w", encoding="utf-8") as f:
        json.dump([l.__dict__ for l in lines], f, ensure_ascii=False)
    return lines


# --- Фикстуры: извлечённый текст в сжатом виде, чтобы тесты шли без PDF (в CI) ---

def save_lines_gz(lines: list[Line], path: str, *, source_file: str, sha256: str) -> None:
    import gzip
    import json
    import os

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    data = {
        "source_file": source_file,
        "sha256": sha256,
        "extract_version": EXTRACT_VERSION,
        "lines": [l.__dict__ for l in lines],
    }
    # mtime=0 — одинаковые байты при пересборке, без лишних диффов в git
    with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as f:
        f.write(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def load_lines_gz(path: str) -> tuple[list[Line], dict]:
    """Строки и метаданные (source_file, sha256, extract_version)."""
    import gzip
    import json

    with gzip.open(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    lines = [Line(**d) for d in data.pop("lines")]
    return lines, data
