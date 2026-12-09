"""Парсер проектной декларации ЕИСЖС (форма по 214-ФЗ).

Шаги:
1. pdftext.extract_lines — строки правой колонки формы (подпись и значение) и заголовки.
2. to_pairs — поток строк превращается в пары «подпись → значение» с номером страницы.
3. Пары раскладываются по разделам (01, 02, 09 … 18) и по объектам («Объект №N»).
4. Подписи сопоставляются с полями по словарю FIELDS (по тексту подписи, а не по
   номеру поля: номера в PDF часто оторваны от своих значений).
5. Повторяющиеся группы (несколько РНС, экспертиз, сетей) собираются в списки:
   новая запись начинается, когда поле группы встречается повторно.

У каждой записи есть словарь src: поле → страница PDF, откуда взято значение.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .pdftext import Line, clean, extract_lines

PARSER_VERSION = "0.1.0"

# ---------------------------------------------------------------------------
# 1. Строки → пары «подпись: значение»
# ---------------------------------------------------------------------------


@dataclass
class Pair:
    label: str
    value: str
    page: int
    section: str = ""      # «11», «14» …
    obj: int = 0           # номер объекта (0 — общая часть декларации)


@dataclass
class _Pending:
    lines: list[Line] = field(default_factory=list)


def _join(lines: list[str]) -> str:
    """Склеить перенесённые строки: «строитель-» + «ство» → «строительство»."""
    out = ""
    for s in lines:
        s = clean(s)
        if not s:
            continue
        if not out:
            out = s
        elif out.endswith("-") and not out.endswith(" -"):
            out = out[:-1] + s
        else:
            out = out + " " + s
    return out.strip()


def _continues_label(s: str) -> bool:
    """Строка — продолжение подписи, а не её начало: подписи формы всегда
    начинаются с заглавной буквы («…выше» / «1000 кг):», «…строитель-» / «ства:»)."""
    s = s.lstrip("«\"")
    return bool(s) and not s[0].isupper()


OBJECT_RE = re.compile(r"Объект №\s*(\d+)")
SECTION_RE = re.compile(r"^(\d{2}) (?:О |Об |Декларация|Иная|Информация)")


def to_pairs(lines: list[Line]) -> list[Pair]:
    pairs: list[Pair] = []
    section, obj = "", 0
    cur_label: tuple[str, int] | None = None
    pending: list[Line] = []

    def flush_value(upto: int):
        nonlocal pending
        if cur_label is not None:
            val_lines = pending[:upto]
            pairs.append(Pair(cur_label[0], _join([l.text for l in val_lines]), cur_label[1], section, obj))
        pending = pending[upto:]

    for ln in lines:
        txt = clean(ln.text)
        if not txt:
            continue
        m_obj = OBJECT_RE.fullmatch(txt)
        m_sec = SECTION_RE.match(txt) if ln.kind == "full" else None
        if m_sec and not (section < m_sec.group(1) <= "23"):
            m_sec = None  # «18 Щиты автоматизации» из таблицы — не заголовок
        if m_obj or m_sec:
            flush_value(len(pending))
            cur_label, pending = None, []
            if m_obj:
                obj, section = int(m_obj.group(1)), "09"
            else:
                section = m_sec.group(1)
            continue
        pending.append(ln)
        if not txt.endswith(":"):
            continue
        # строка заканчивает подпись: ищем, где подпись начинается
        k = len(pending) - 1
        while k > 0 and (_continues_label(clean(pending[k].text)) or clean(pending[k - 1].text).endswith("-")):
            k -= 1
        label_lines = pending[k:]
        flush_value(k)
        cur_label = (_join([l.text for l in label_lines]).rstrip(":").strip(), label_lines[0].page)
        pending = []
    flush_value(len(pending))
    return pairs


# ---------------------------------------------------------------------------
# 2. Словарь полей
# ---------------------------------------------------------------------------


def norm_label(s: str) -> str:
    s = s.lower().replace("ё", "е")
    # перенос внутри слова, оставленный генератором PDF: «техничес‐ кие» → «технические»
    s = re.sub(r"(\w)[-‐]\s+(\w)", r"\1\2", s)
    s = re.sub(r"[-‐–]", "", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


# (раздел, группа, ключ, регулярное выражение по нормализованной подписи)
# Группа — имя списка в выходном JSON; одна запись группы = один повтор подраздела.
FIELDS: list[tuple[str, str, str, str]] = [
    # 01 застройщик
    ("01", "developer", "legal_form", r"^организационноправовая форма$"),
    ("01", "developer", "name_full", r"^полное наименование без указания"),
    ("01", "developer", "name_short", r"^краткое наименование без указания"),
    ("01", "developer", "commercial_name", r"^коммерческое обозначение застройщика"),
    ("01", "developer", "site", r"^адрес официального сайта"),
    # 02 регистрация
    ("02", "developer", "inn", r"^(?:идентификационный|индивидуальный) номер налогоплательщика$"),
    ("02", "developer", "ogrn", r"^основной государственный регистрационный номер$"),
    ("02", "developer", "registration_date", r"^дата регистрации$"),
    # 09 объекты проекта
    ("09", "objects", "kind", r"^вид строящегося"),
    ("09", "objects", "name", r"^наименование объекта$"),
    ("09", "objects", "region", r"^субъект российской федерации$"),
    ("09", "objects", "settlement", r"^наименование населенного пункта$"),
    ("09", "objects", "district", r"^район в населенном пункте$"),
    ("09", "objects", "street_type", r"^вид обозначения улицы$"),
    ("09", "objects", "street", r"^наименование улицы$"),
    ("09", "objects", "house", r"^дом$"),
    ("09", "objects", "korpus", r"^корпус$"),
    ("09", "objects", "building", r"^строение$"),
    ("09", "objects", "vladenie", r"^владение$"),
    ("09", "objects", "address_note", r"^уточнение адреса$"),
    ("09", "objects", "purpose", r"^назначение объекта$"),
    ("09", "objects", "floors_min", r"^минимальное колво этажей$"),
    ("09", "objects", "floors_max", r"^максимальное колво этажей$"),
    ("09", "objects", "total_area_m2", r"^общая площадь объекта$"),
    ("09", "objects", "wall_material", r"^материал наружных стен"),
    ("09", "objects", "energy_class", r"^класс энерг"),
    ("09", "objects", "settlement_type", r"^вид населенного пункта$"),
    ("09", "objects", "okrug", r"^округ в населенном пункте$"),
    ("09", "objects", "floor_material", r"^материал перекрытий$"),
    ("09", "objects", "block_section", r"^блоксекция$"),
    ("09", "premises_totals", "residential_area_m2", r"^сумма общей площади всех жилых помещений$"),
    ("09", "premises_totals", "nonresidential_area_m2", r"^сумма общей площади всех нежилых помещений$"),
    ("09", "premises_totals", "total_area_m2", r"^сумма общей площади всех жилых и нежилых помещений$"),
    # 10 договор, изыскатели, проектировщики, экспертиза, генподрядчик
    ("10", "contract", "kind", r"^вид договора$"),
    ("10", "contract", "number", r"^номер договора$"),
    ("10", "contract", "date", r"^дата заключения договора$"),
    ("10", "contract", "amendment_dates", r"^даты внесения изменений в договор$"),
    ("10", "surveyors", "legal_form", r"^организационноправовая форма организации, выполнившей инженерные"),
    ("10", "surveyors", "name", r"^полное наименование организации, выполнившей инженерные"),
    ("10", "surveyors", "inn", r"^(?:идентификационный|индивидуальный) номер налогоплательщика, выполнившего инженерные"),
    ("10", "designers", "legal_form", r"^организационноправовая форма организации, выполнившей архитектурно"),
    ("10", "designers", "name", r"^полное наименование организации, выполнившей архитектурно"),
    ("10", "designers", "inn", r"^(?:идентификационный|индивидуальный) номер налогоплательщика, выполнившего архитектурно"),
    ("10", "expertise", "kind", r"^вид заключения экспертизы$"),
    ("10", "expertise", "date", r"^дата выдачи заключения экспертизы"),
    ("10", "expertise", "number", r"^номер заключения экспертизы"),
    ("10", "expertise", "org_legal_form", r"^организационноправовая форма организации, выдавшей заключение (?:государственной )?экспертизы"),
    ("10", "expertise", "org_name", r"^полное наименование организации, выдавшей заключение (?:государственной )?экспертизы"),
    ("10", "expertise", "org_inn", r"^(?:идентификационный|индивидуальный) номер налогоплательщика организации, выдавшей заключение (?:государственной )?экспертизы"),
    ("10", "eco_expertise", "date", r"^дата выдачи заключения государственной экологической"),
    ("10", "eco_expertise", "number", r"^номер заключения государственной экологической"),
    ("10", "eco_expertise", "org_name", r"^полное наименование организации, выдавшей заключение государственной экологической"),
    ("10", "eco_expertise", "org_inn", r"^(?:идентификационный|индивидуальный) номер налогоплательщика организации, выдавшей заключение государственной экологической"),
    ("10", "object_info", "commercial_name", r"^коммерческое обозначение, индивидуализирующее объект"),
    ("10", "general_contractor", "legal_form", r"^организационноправовая форма организации, выполняющей работы в качестве генерального"),
    ("10", "general_contractor", "name", r"^полное наименование организации, выполняющей работы в качестве генерального"),
    ("10", "general_contractor", "inn", r"^(?:идентификационный|индивидуальный) номер налогоплательщика, выполняющего работы в качестве генерального"),
    # 11 разрешение на строительство
    ("11", "permits", "number", r"^номер разрешения на строительство$"),
    ("11", "permits", "issue_date", r"^дата выдачи разрешения на строительство$"),
    ("11", "permits", "valid_until", r"^срок действия разрешения на строительство$"),
    ("11", "permits", "last_extension_date", r"^последняя дата продления"),
    ("11", "permits", "authority", r"^наименование органа, выдавшего разрешение"),
    # 12 права на землю
    ("12", "land_rights", "right_kind", r"^вид права застройщика на земельный участок$"),
    ("12", "land_rights", "doc_kind", r"^вид договора(?: или иного документа|$)"),  # «вид договора» — форма 2020 г.
    ("12", "land_rights", "doc_number", r"^номер договора(?: или иного документа|, определяющего права застройщика на земельный участок)"),
    ("12", "land_rights", "signed_date", r"^дата подписания договора"),
    ("12", "land_rights", "registered_date", r"^дата государственной регистрации договора"),
    ("12", "land_rights", "valid_until", r"^дата окончания действия права"),
    ("12", "land_rights", "amendments_registered", r"^дата государственной регистрации изменений"),
    ("12", "land_rights", "grant_authority", r"^наименование уполномоченного органа, предоставившего"),
    ("12", "land_rights", "grant_act_number", r"^номер акта уполномоченного органа"),
    ("12", "land_rights", "grant_act_date", r"^дата акта уполномоченного органа"),
    ("12", "land_rights", "ownership_registered", r"^дата государственной регистрации права собственности"),
    ("12", "land_owner", "owner", r"^собственник земельного участка$"),
    ("12", "land_owner", "owner_name", r"^полное наименование собственника земельного участка"),
    ("12", "land_owner", "owner_legal_form", r"^организационноправовая форма собственника земельного участка$"),
    ("12", "land_owner", "ownership_form", r"^форма собственности на земельный участок$"),
    ("12", "land_owner", "authority", r"^наименование органа, уполномоченного на распоряжение"),
    ("12", "land_plots", "cadastral_number", r"^кадастровый номер земельного участка$"),
    ("12", "land_plots", "area_m2", r"^площадь земельного участка$"),
    # 14 подключение к сетям
    ("14", "utilities", "network", r"^вид сети инженернотехнического обеспечения$"),
    ("14", "utilities", "rso_legal_form", r"^организационноправовая форма организации, выдавшей технические условия на подключение к сети инженерно"),
    ("14", "utilities", "rso_name", r"^полное наименование организации, выдавшей технические условия на подключение к сети инженерно"),
    ("14", "utilities", "rso_inn", r"^(?:идентификационный|индивидуальный) номер налогоплательщика организации, выдавшей технические условия на подключение к сети инженерно"),
    ("14", "utilities", "tu_date", r"^дата выдачи технических условий"),
    ("14", "utilities", "tu_number", r"^номер выдачи технических условий"),
    ("14", "utilities", "tu_valid_until", r"^срок действия технических условий"),
    ("14", "utilities", "fee_rub", r"^размер платы за подключение"),
    ("14", "telecom", "network", r"^вид сети связи$"),
    ("14", "telecom", "operator_legal_form", r"^организационноправовая форма организации, выдавшей технические условия, заключившей договор на подключение к сети связи"),
    ("14", "telecom", "operator_name", r"^полное наименование организации, выдавшей технические условия, заключившей договор на подключение к сети связи"),
    ("14", "telecom", "operator_inn", r"^(?:идентификационный|индивидуальный) номер налогоплательщика организации, выдавшей технические условия, заключившей договор на подключение к сети связи"),
    # 17 график и передача
    ("17", "schedule", "stage", r"^этап реализации проекта строительства$"),
    ("17", "schedule", "planned_quarter", r"^планируемый квартал и год выполнения этапа"),
    ("17", "transfer", "initial_date", r"^первоначальная дата передачи"),
    ("17", "transfer", "planned_date", r"^планируемая дата передачи"),
    # 18 стоимость
    ("18", "cost", "planned_cost_rub", r"^планируемая стоимость строительства$"),
]

# разделы, которые парсер разбирает; нераспознанные подписи из них попадают в отчёт
PARSED_SECTIONS = {sec for sec, *_ in FIELDS}

_COMPILED = [(sec, grp, key, re.compile(rx)) for sec, grp, key, rx in FIELDS]

# группы, которые в выходе — одна запись, а не список
SINGLE = {"developer", "contract", "object_info", "general_contractor", "transfer", "cost"}
# группы общей части декларации (раздел 01–09), остальные — по объектам
COMMON = {"developer", "objects", "premises_totals"}

# ---------------------------------------------------------------------------
# 3. Нормализация значений
# ---------------------------------------------------------------------------

DATE_RE = re.compile(r"\b(\d{2})\.(\d{2})\.(\d{4})\b")


def to_date(s: str) -> str | None:
    m = DATE_RE.search(s or "")
    if not m:
        return None
    d, mth, y = map(int, m.groups())
    try:
        return date(y, mth, d).isoformat()
    except ValueError:
        return None


def to_dates(s: str) -> list[str]:
    out = []
    for m in DATE_RE.finditer(s or ""):
        iso = to_date(m.group(0))
        if iso:
            out.append(iso)
    return out


def to_number(s: str) -> float | None:
    """«102 266 872,66 руб.» → 102266872.66; «28 937,53 м2» → 28937.53."""
    if not s:
        return None
    m = re.search(r"\d[\d\s ]*(?:[.,]\d+)?", s)
    if not m:
        return None
    num = re.sub(r"[\s ]", "", m.group(0)).replace(",", ".")
    try:
        return float(num)
    except ValueError:
        return None


def to_quarter(s: str) -> str | None:
    """«2 квартал 2024 г.» → «2024-Q2»."""
    m = re.search(r"([1-4])\s*квартал\w*\s*(\d{4})", s or "", re.I)
    return f"{m.group(2)}-Q{m.group(1)}" if m else None


def to_int(s: str) -> int | None:
    m = re.search(r"\d+", s or "")
    return int(m.group(0)) if m else None


DATE_KEYS = {
    "registration_date", "date", "issue_date", "valid_until", "last_extension_date",
    "signed_date", "registered_date", "grant_act_date", "ownership_registered",
    "tu_date", "tu_valid_until", "initial_date", "planned_date",
}
MULTI_DATE_KEYS = {"amendment_dates", "amendments_registered"}
NUMBER_KEYS = {"fee_rub", "planned_cost_rub", "total_area_m2", "area_m2", "residential_area_m2", "nonresidential_area_m2"}
INT_KEYS = {"floors_min", "floors_max"}
QUARTER_KEYS = {"planned_quarter"}


def normalize(key: str, raw: str) -> Any:
    raw = raw.strip()
    if raw == "":
        return None
    if re.fullmatch(r"[\d\- ]+", raw) and re.search(r"\d \d|\d -|- \d", raw):
        raw = raw.replace(" ", "")  # «7 7-2-1-2-0 0 2 3 9 8-2 0 2 4» — разрядка в PDF
    if key in DATE_KEYS:
        return to_date(raw)
    if key in MULTI_DATE_KEYS:
        return to_dates(raw)
    if key in NUMBER_KEYS:
        return to_number(raw)
    if key in INT_KEYS:
        return to_int(raw)
    if key in QUARTER_KEYS:
        return to_quarter(raw)
    return re.sub(r"\s+", " ", raw)


# ---------------------------------------------------------------------------
# 4. Сборка
# ---------------------------------------------------------------------------


def _match(section: str, label: str):
    nl = norm_label(label)
    for sec, grp, key, rx in _COMPILED:
        if sec == section and rx.search(nl):
            return grp, key
    return None


def _group_records(pairs: list[Pair]) -> tuple[dict[str, list[dict]], list[dict]]:
    """Собрать записи групп. Новая запись — когда поле группы встретилось повторно."""
    groups: dict[str, list[dict]] = {}
    unknown: list[dict] = []
    for p in pairs:
        m = _match(p.section, p.label)
        if not m:
            if p.value and p.section in PARSED_SECTIONS:
                unknown.append({"section": p.section, "label": p.label, "value": p.value[:200], "page": p.page})
            continue
        grp, key = m
        recs = groups.setdefault(grp, [])
        if not recs or key in recs[-1]["raw"]:
            recs.append({"raw": {}, "src": {}})
        recs[-1]["raw"][key] = p.value
        recs[-1]["src"][key] = p.page
    return groups, unknown


def _finish(recs: list[dict]) -> list[dict]:
    out = []
    for r in recs:
        rec = {k: normalize(k, v) for k, v in r["raw"].items()}
        if not any(v not in (None, [], "") for v in rec.values()):
            continue  # пустой повтор подраздела
        rec["src"] = {k: pg for k, pg in r["src"].items() if rec.get(k) not in (None, [], "")}
        out.append(rec)
    return out


def _header(lines: list[Line]) -> dict:
    first = " ".join(clean(l.text) for l in lines if l.page == 1)
    out: dict[str, Any] = {}
    m = re.search(r"№\s*([\d-]+)\s+от\s+(\d{2}\.\d{2}\.\d{4})", first)
    if m:
        out["number"], out["version_date"] = m.group(1), to_date(m.group(2))
    m = re.search(r"Дата первичного размещения:\s*(\d{2}\.\d{2}\.\d{4})", first)
    if m:
        out["first_published"] = to_date(m.group(1))
    m = re.search(r"от\s+\d{2}\.\d{2}\.\d{4}\s+(.+?)\s+Дата первичного размещения", first)
    if m:
        out["project_title"] = re.sub(r"\s+", " ", m.group(1)).strip()
    out["src"] = {"number": 1}
    return out


def parse_declaration(pdf_path: str, lines: list[Line] | None = None, sha256: str | None = None) -> dict:
    """Разбор декларации. lines и sha256 можно передать готовыми (из кэша или фикстуры),
    тогда сам PDF не нужен."""
    if lines is None:
        lines = extract_lines(pdf_path)
    pairs = to_pairs(lines)

    common = [p for p in pairs if p.obj == 0]
    by_obj: dict[int, list[Pair]] = {}
    for p in pairs:
        if p.obj:
            by_obj.setdefault(p.obj, []).append(p)
    # Если в декларации один объект, маркера «Объект №1» может не быть:
    # тогда разделы 10+ из общей части считаются объектом 1.
    if not by_obj:
        tail = [p for p in common if p.section >= "10"]
        if tail:
            by_obj[1] = tail
            common = [p for p in common if p.section < "10"]

    groups, unknown = _group_records(common)
    developer = _finish(groups.get("developer", []))
    dev: dict[str, Any] = {}
    for r in developer:  # поля 01 и 02 могут оказаться в разных записях
        for k, v in r.items():
            if k == "src":
                dev.setdefault("src", {}).update(v)
            elif k not in dev:
                dev[k] = v
    objects_list = _finish(groups.get("objects", []))
    totals_list = _finish(groups.get("premises_totals", []))

    objects = []
    for n in sorted(by_obj):
        g, unk = _group_records(by_obj[n])
        unknown.extend({**u, "object": n} for u in unk)
        obj: dict[str, Any] = {"object_no": n}
        if n - 1 < len(objects_list):
            obj["address"] = objects_list[n - 1]
        if n - 1 < len(totals_list):
            obj["premises_totals"] = totals_list[n - 1]
        for grp, recs in g.items():
            fin = _finish(recs)
            if grp in SINGLE:
                merged: dict[str, Any] = {}
                for r in fin:
                    for k, v in r.items():
                        if k == "src":
                            merged.setdefault("src", {}).update(v)
                        else:
                            merged.setdefault(k, v)
                obj[grp] = merged or None
            else:
                obj[grp] = fin
        objects.append(obj)

    if sha256 is None:
        with open(pdf_path, "rb") as f:
            sha256 = hashlib.sha256(f.read()).hexdigest()

    return {
        "source": {
            "file": pdf_path.replace("\\", "/").split("/")[-1],
            "sha256": sha256,
            "pages": max((l.page for l in lines), default=0),
            "parser": f"isc_parser.declaration {PARSER_VERSION}",
        },
        "declaration": _header(lines),
        "developer": dev,
        "objects": objects,
        "unmatched_labels": unknown,
    }
