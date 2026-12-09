"""Заключения экспертизы из ЕГРЗ (egrz.ru) по дому.

Открытый OData API без ключа: https://open-api.egrz.ru/api/PublicRegistrationBook.
Особенности, найденные опытным путём (09.12.2026):
  - без заголовка Accept сервер отвечает 500 (NullReferenceException в CacheOutputAttribute);
  - $top не больше 150, $orderby с contains() даёт 500 — сортируем у себя;
  - contains() работает надёжно только в виде contains(tolower(Поле),tolower('…')).
Дат подачи на экспертизу в реестре нет, только дата заключения и дата внесения в реестр.

Как заключение относят к дому (`collect` → `match`):
  1) номер есть в декларации;
  2) в наименовании или адресе объекта есть кадастровый номер участка;
  3) то же наименование объекта, что у заключений из п. 1–2, и заявитель — застройщик
     или найден по наименованию. Так находятся корректировки, не попавшие в декларацию,
     и заключения прежнего правообладателя.
Заключения на сети (теплосеть МОЭК, электросети и т. п.), найденные по кадастровому номеру,
идут отдельным списком `networks`.
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from typing import Callable, Iterable

API = "https://open-api.egrz.ru/api/PublicRegistrationBook"
PAGE = 100                 # API принимает $top до 150
MAX_RECORDS = 1000
FIELDS = ("ExpertiseNumber", "ExpertiseConclusionDate", "ExpertiseResultType", "ExpertiseType",
          "ExpertiseDocumentType", "ExpertiseObjectName", "ExpertiseObjectAddress",
          "DeveloperAndTechnicalCustomerOrganizationInfo", "PreviousExpretiseResults", "WorkType")
NETWORK_RE = re.compile(r"тепловой сети|теплоснабжени|сет\w* электроснабжения|кабельн|водопровод|"
                        r"канализац|газопровод", re.I)
INN_RE = re.compile(r"ИНН:\s*(\d{10,12})")

Fetch = Callable[[str], list[dict]]


def odata_str(s: str) -> str:
    """Строковый литерал OData: одинарная кавычка удваивается."""
    return "'" + s.replace("'", "''") + "'"


def f_contains(field: str, value: str) -> str:
    return f"contains(tolower({field}),tolower({odata_str(value)}))"


def f_number(number: str) -> str:
    return f"ExpertiseNumber eq {odata_str(number)}"


def f_name(name: str) -> str:
    return f"ExpertiseObjectName eq {odata_str(name)}"


def build_url(flt: str, top: int = PAGE, skip: int = 0) -> str:
    q = "$filter=" + urllib.parse.quote(flt, safe="") + f"&$top={top}"
    if skip:
        q += f"&$skip={skip}"
    return f"{API}?{q}"


def _get_json(url: str, timeout: float = 150, retries: int = 3) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "isc-parser"})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(3 * (attempt + 1))
    raise AssertionError("unreachable")


def query(flt: str, *, get_json: Callable[[str], dict] = _get_json, max_records: int = MAX_RECORDS) -> list[dict]:
    """Все записи по фильтру OData, постранично."""
    out: list[dict] = []
    skip = 0
    while skip < max_records:
        page = get_json(build_url(flt, PAGE, skip)).get("value", [])
        out += page
        if len(page) < PAGE:
            break
        skip += PAGE
    return out


def collect(inns: Iterable[str], cadastral_numbers: Iterable[str], decl_numbers: Iterable[str],
            fetch: Fetch = query) -> dict:
    """Кандидаты по дому: {'cand': [{'why': [...], 'rec': {...}}], 'decl_found': [...], ...}."""
    inns, cads, nums = sorted(set(inns)), sorted(set(cadastral_numbers)), sorted(set(decl_numbers))
    cand: dict[str, dict] = {}

    def add(recs: list[dict], why: str) -> None:
        for r in recs:
            c = cand.setdefault(r.get("Key") or r["ExpertiseNumber"], {"rec": r, "why": set()})
            c["why"].add(why)

    for inn in inns:
        add(fetch(f_contains("DeveloperAndTechnicalCustomerOrganizationInfo", inn)), "inn")
    for k in cads:
        add(fetch(f_contains("ExpertiseObjectNameAndAddress", k)), "cad")
    found = []
    for n in nums:
        recs = fetch(f_number(n))
        add(recs, "decl")
        if recs:
            found.append(n)
    names = {c["rec"].get("ExpertiseObjectName") for c in cand.values() if c["why"] & {"decl", "cad"}}
    for nm in sorted(n for n in names if n and len(n) < 250):
        add(fetch(f_name(nm)), "name")
    return {"inns": inns, "cadastral_numbers": cads, "decl_numbers": nums, "decl_found": found,
            "cand": [{"why": sorted(c["why"]), "rec": c["rec"]} for c in cand.values()]}


def _inn(s: str | None) -> str | None:
    m = INN_RE.search(s or "")
    return m.group(1) if m else None


def _applicant(s: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\s*\(ОГРН.*", "", (s or "").strip(), flags=re.S))[:120]


def match(collected: dict) -> dict:
    """Отобрать заключения дома и сети подключения; посчитать сводку."""
    inns = collected["inns"]
    anchors = {c["rec"].get("ExpertiseObjectName") for c in collected["cand"]
               if set(c["why"]) & {"decl", "cad"} and c["rec"].get("ExpertiseObjectName")}
    obj, nets = [], []
    for c in collected["cand"]:
        r, why = c["rec"], set(c["why"])
        name = r.get("ExpertiseObjectName") or ""
        org = r.get("DeveloperAndTechnicalCustomerOrganizationInfo") or ""
        item = {"date": (r.get("ExpertiseConclusionDate") or "")[:10] or None, "number": r.get("ExpertiseNumber"),
                "result": r.get("ExpertiseResultType"), "doc": r.get("ExpertiseDocumentType") or "",
                "name": name[:200], "applicant": _applicant(org), "applicant_inn": _inn(org),
                "by_developer": any(i in org for i in inns), "in_decl": "decl" in why, "why": sorted(why)}
        if "cad" in why and "decl" not in why and NETWORK_RE.search(name):
            nets.append(item)
        elif why & {"decl", "cad"} or (name in anchors and why & {"inn", "name"}):
            obj.append(item)
    obj.sort(key=lambda x: x["date"] or "")
    nets.sort(key=lambda x: x["date"] or "")
    pd = [o for o in obj if o["doc"].startswith("Проектная")]
    own = [o["date"] for o in pd if o["by_developer"]]
    others = [o for o in pd if not o["by_developer"]]
    other_last = max((o["date"] for o in others), default=None)
    return {
        "conclusions": obj, "networks": nets,
        "n": len(obj), "n_not_in_decl": sum(not o["in_decl"] for o in obj),
        "n_negative": sum("трицат" in (o["result"] or "") for o in obj),
        "first": obj[0]["date"] if obj else None,
        "first_project_doc": pd[0]["date"] if pd else None,
        "other_applicants": sorted({o["applicant"] for o in others}),
        "other_applicant_last": other_last,
        # проект начат другим лицом: все его заключения раньше первого заключения застройщика
        "prior_holder": bool(others and own and other_last < min(own)),
        "decl_not_in_egrz": sorted(set(collected["decl_numbers"]) - set(collected["decl_found"])),
    }


def conclusions_for_house(inns: Iterable[str], cadastral_numbers: Iterable[str],
                          decl_numbers: Iterable[str], fetch: Fetch = query) -> dict:
    """Сбор и сопоставление за один вызов (сетевые запросы)."""
    return match(collect(inns, cadastral_numbers, decl_numbers, fetch))


def house_keys_from_declarations(*declarations: dict) -> dict:
    """ИНН застройщика, кадастровые номера и номера заключений из разобранных деклараций."""
    inns, cads, nums = set(), set(), set()
    for d in declarations:
        if not d:
            continue
        inn = (d.get("developer") or {}).get("inn")
        if inn:
            inns.add(inn)
        for o in d.get("objects") or []:
            cads.update(p["cadastral_number"] for p in o.get("land_plots") or [] if p.get("cadastral_number"))
            nums.update(e["number"] for e in o.get("expertise") or [] if e.get("number"))
    return {"inns": sorted(inns), "cadastral_numbers": sorted(cads), "decl_numbers": sorted(nums)}
