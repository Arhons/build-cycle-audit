"""Сводка по дому — ядро «секундомера»: даты узлов цикла, отрезки между ними и сигналы.

Вход — уже разобранные документы дома (декларации, извещение, ГПЗУ, ЕГРЗ) и ручная разметка
там, где автоматического разбора нет (сканы, НСПД, ГАР). Сеть и PDF функции этого модуля
не трогают: загрузку делает `load_house` / команда `python -m isc_parser cycle`.

Узлы: земля → ГПЗУ → (ТУ) → экспертиза → РНС → начало стройки → РНВ → кадастровый учёт.
Присвоение адреса и учёт сетей застройщика идут параллельно и в порядок не входят.

Целевые сроки здесь не хранятся. Сравнение с целевой схемой (`compare`) делается, только если
передан файл схемы: в нём этапы и узлы с длительностями и `segment_map` — какой отрезок с какими
этапами или узлом сравнивать. Нормы закона, открытые и так (ГПЗУ — 14 рабочих дней,
ч. 5 ст. 57.3 ГрК РФ), заданы константами.
"""
from __future__ import annotations

import re
import statistics
from datetime import date, timedelta
from typing import Any

GPZU_NORM_WORKDAYS = 14          # ч. 5 ст. 57.3 ГрК РФ
OUTLIER_RNS_TO_RNV = 3000        # реанимированный проект: из медиан до РНВ исключается
LATE_CADASTRE_DAYS = 30          # сигнал «долгий кадастровый учёт»
LATE_NETWORKS_DAYS = 180         # сигнал «сети учтены долго после РНВ»

SEGMENTS = [
    ("land_to_rns", "земля → РНС"),
    ("exp_to_rns", "посл. экспертиза → РНС"),
    ("rns_to_start", "РНС → начало СМР"),
    ("start_to_rnv", "начало СМР → РНВ"),
    ("rns_to_rnv", "РНС → РНВ"),
    ("land_to_rnv", "земля → РНВ"),
    ("rnv_to_cadastre", "РНВ → кадастровый учёт"),
    ("address_to_rnv", "присвоение адреса → РНВ"),
    ("rnv_to_net_last", "РНВ → учёт последней сети застройщика"),
]
POST_RNV = {"rnv_to_cadastre", "address_to_rnv", "rnv_to_net_last"}  # к ним исключение выбросов не применяется
ORDER = ["земля", "ГПЗУ", "экспертиза", "РНС", "начало СМР", "РНВ"]

_REGION = {" город": "", " область": " обл.", "Краснодарский край": "Краснодар. кр."}
_DMY = re.compile(r"(\d\d)\.(\d\d)\.(\d{4})")


def _d(s: str | None) -> date | None:
    return date.fromisoformat(s) if s else None


def days(a: str | None, b: str | None) -> int | None:
    """Календарные дни от a до b (ISO-даты)."""
    return (_d(b) - _d(a)).days if a and b else None


# нерабочие праздничные дни по ст. 112 ТК РФ (месяц, день); переносы выходных не учитываются
HOLIDAYS = {(1, d) for d in range(1, 9)} | {(2, 23), (3, 8), (5, 1), (5, 9), (6, 12), (11, 4)}


def workdays(a: str | None, b: str | None) -> int | None:
    """Рабочие дни от a до b: без выходных и праздников ст. 112 ТК РФ, без переносов."""
    if not (a and b):
        return None
    ds = (_d(a) + timedelta(i) for i in range(days(a, b)))
    return sum(x.weekday() < 5 and (x.month, x.day) not in HOLIDAYS for x in ds)


def dmy_to_iso(s: str | None) -> str | None:
    m = _DMY.search(s or "")
    return f"{m[3]}-{m[2]}-{m[1]}" if m else None


def quarter_end(q: str | None) -> str | None:
    """'2024-Q2' → '2024-06-30'."""
    if not q:
        return None
    y, n = int(q[:4]), int(q[-1])
    return {1: f"{y}-03-31", 2: f"{y}-06-30", 3: f"{y}-09-30", 4: f"{y}-12-31"}[n]


def region_short(region: str) -> str:
    for a, b in _REGION.items():
        region = region.replace(a, b)
    return region


def pick_object(decl: dict | None, residential_area: float | None) -> dict:
    """Объект декларации, относящийся к дому: единственный или ближайший по жилой площади."""
    objs = (decl or {}).get("objects") or []
    if len(objs) <= 1:
        return objs[0] if objs else {}
    sq = residential_area or 0
    return min(objs, key=lambda o: abs(((o.get("premises_totals") or {}).get("residential_area_m2") or 0) - sq))


def _fees(o: dict) -> float | None:
    seen = {}
    for u in o.get("utilities") or []:
        if u.get("fee_rub"):
            seen[(u.get("network"), u.get("tu_number"))] = u["fee_rub"]
    return sum(seen.values()) or None


def _start(notice: dict | None, manual: dict) -> tuple[str | None, str | None, str | None, str]:
    """Начало стройки: разобранное извещение, иначе ручная разметка (дата, месяц или квартал)."""
    from .notice import parse_term
    # дата начала не прочитана (рукопись, мусор OCR) — берём ручную разметку
    if notice and not notice.get("needs_ocr") and (notice.get("start") or {}).get("date"):
        s = notice["start"]
        return s["date"], s["precision"], s["date_to"], "notice"
    raw = manual.get("start")
    if raw:
        if re.fullmatch(r"\d{4}-\d\d-\d\d", raw):
            raw = ".".join(reversed(raw.split("-")))
        t = parse_term(raw)
        return t["date"], t["precision"], t["date_to"], "manual"
    return None, None, None, ""


def milestones(card: str, manifest: dict, decl_first: dict | None, decl_last: dict | None,
               notice: dict | None = None, notice_manual: dict | None = None) -> dict:
    """Даты узлов и отрезки по декларациям, карточке ЕИСЖС и извещению."""
    nm = notice_manual or {}
    of, ol = pick_object(decl_first, manifest.get("sq")), pick_object(decl_last, manifest.get("sq"))
    permits = (ol.get("permits") or []) + (of.get("permits") or [])
    rns = min((p["issue_date"] for p in permits if p.get("issue_date")), default=None)
    ext = len({p["last_extension_date"] for p in ol.get("permits") or [] if p.get("last_extension_date")})
    exps = sorted({(e.get("number"), e.get("date")) for e in (ol.get("expertise") or []) + (of.get("expertise") or [])
                   if e.get("date")}, key=lambda x: x[1])
    lr = (ol.get("land_rights") or []) + (of.get("land_rights") or [])
    land = min((x["signed_date"] for x in lr if x.get("signed_date")), default=None)
    dev_reg = ((decl_last or decl_first or {}).get("developer") or {}).get("registration_date")
    land_note = None
    if land and dev_reg and land < dev_reg:
        # договор на землю старше застройщика: право перешло к нему позже (переуступка, изменения договора)
        later = sorted(x for r in lr for x in [r.get("signed_date"), r.get("registered_date"),
                                                *(r.get("amendments_registered") or [])] if x and x >= dev_reg)
        land_note = f"договор {land} старше застройщика ({dev_reg})"
        land = later[0] if later else dev_reg
    tu = sorted(u["tu_date"] for u in of.get("utilities") or [] if u.get("tu_date"))
    start, start_prec, start_to, start_src = _start(notice, nm)
    rnv = dmy_to_iso(" ".join(manifest.get("rnv") or []))
    rns_decl = rns
    rns_typo = None
    if notice and not notice.get("needs_ocr") and (notice.get("permit") or {}).get("issue_date"):
        rns_notice = notice["permit"]["issue_date"]
        # год в конце номера РНС («…-734-2022») позже даты выдачи — опечатка в извещении (51538: «выдано 10.01.2021»)
        num_year = re.search(r"-(\d{4})\s*$", notice["permit"].get("number") or "")
        if num_year and rns_notice[:4] < num_year.group(1):
            rns_typo = (f"в извещении РНС № {notice['permit']['number']} датировано {rns_notice} — "
                        f"раньше года в номере, опечатка; дата из извещения не используется")
            rns_notice = None
    else:
        rns_notice = dmy_to_iso(nm.get("rns"))
    if rns_notice and (not rns or rns_notice < rns):
        rns = rns_notice
    exp_last = max((e[1] for e in exps if rns and e[1] <= rns), default=None)
    q_first = ((of.get("schedule") or [{}])[-1]).get("planned_quarter")
    cost_f, cost_l = (of.get("cost") or {}).get("planned_cost_rub"), (ol.get("cost") or {}).get("planned_cost_rub")
    fee_l = _fees(ol)
    first_decl = next((x.split()[1] for x in manifest.get("downloads", []) if x.startswith("first")), None)
    return dict(
        id=card, region=region_short(manifest.get("region", "")),
        dev=(manifest.get("group") or manifest.get("dev") or "")[:16],
        objs=len((decl_last or {}).get("objects") or []),
        land=land, land_note=land_note, dev_reg=dev_reg, exp_first=exps[0][1] if exps else None, exp_last=exp_last,
        n_exp=len(exps), rns=rns, rns_decl=rns_decl, rns_notice=rns_notice, rns_typo=rns_typo, ext=ext,
        start=start, start_prec=start_prec, start_to=start_to, start_src=start_src,
        first_decl=first_decl, rnv=rnv, q_first=q_first, tu_first=tu[0] if tu else None,
        land_to_rns=days(land, rns), exp_to_rns=days(exp_last, rns), rns_to_start=days(rns, start),
        start_to_rnv=days(start, rnv), rns_to_rnv=days(rns, rnv), land_to_rnv=days(land, rnv),
        rns_to_decl=days(rns, first_decl), late_vs_first_plan=days(quarter_end(q_first), rnv),
        cost_growth=round(cost_l / cost_f - 1, 3) if cost_f and cost_l else None,
        fee_share=round(fee_l / cost_l, 3) if fee_l and cost_l else None,
        unmatched_labels=len((decl_last or {}).get("unmatched_labels") or []),
    )


def _prior_holder(eg: dict) -> tuple[bool, list[str]]:
    """Проект начат другим лицом: все его заключения раньше первого заключения застройщика."""
    own = [c["date"] for c in eg.get("conclusions", []) if c.get("by_developer") and (c.get("doc") or "").startswith("Проектная")]
    prior = bool(eg.get("other_applicants") and own and eg["other_applicant_last"] < min(own))
    return prior, own


def house_record(card: str, manifest: dict, decl_first: dict | None, decl_last: dict | None, *,
                 notice: dict | None = None, notice_manual: dict | None = None, gpzu: dict | None = None,
                 egrz: dict | None = None, cadastre: dict | None = None) -> dict:
    """Сводка по дому: узлы, отрезки, сигналы расхождения с порядком и объяснения.

    gpzu — запись ручной разметки ГПЗУ (applied, issued, applicant, wrong_document);
    egrz — ответ `egrz.conclusions_for_house`; cadastre — ручная разметка НСПД/ГАР
    (status: measured / earlier_stage / not_found, registered, address, networks).
    """
    r = milestones(card, manifest, decl_first, decl_last, notice, notice_manual)
    nm, gz, eg, c = notice_manual or {}, gpzu or {}, egrz or {}, cadastre or {}
    flags: list[str] = []
    explained: list[str] = []
    if r["rns_typo"]:
        explained.append(r["rns_typo"])

    land_bad = r["land_to_rns"] is not None and r["land_to_rns"] < 0
    if land_bad:
        land_bad_msg = (f"договор на землю ({r['land']}) позже РНС ({r['rns']}) — в декларации переоформленный "
                        "договор, дата земли не используется")
        r.update(land=None, land_to_rns=None, land_to_rnv=None)
    # ЕГРЗ: первое заключение по объекту могло быть выдано раньше, чем указано в декларации
    if eg.get("first") and (not r["exp_first"] or eg["first"] < r["exp_first"]):
        r["exp_first"] = eg["first"]
    prior, own = _prior_holder(eg)

    g_cands = [x for x in (dmy_to_iso(nm.get("gpzu")), gz.get("issued")) if x]
    g_before = [x for x in g_cands if r["rns"] and x <= r["rns"]]
    g = min(g_before) if g_before else None          # для порядка — ГПЗУ, выданное до РНС
    g_reissue = [x for x in g_cands if r["rns"] and x > r["rns"]]

    ms = {"земля": r["land"], "ГПЗУ": g, "ТУ": r["tu_first"], "экспертиза": r["exp_first"], "РНС": r["rns"],
          "начало СМР": r["start"], "1-я декларация": r["first_decl"], "РНВ": r["rnv"]}
    seq = [(n, ms[n]) for n in ORDER if ms[n]]
    # ГПЗУ получено не застройщиком: прежним владельцем-физлицом или тем, кто указан в prior_holder
    # (собственник участка до торгов, материнская компания группы)
    gz_prior = (gz.get("applicant") or "").startswith("физическое лицо") or bool(gz.get("prior_holder"))
    for (n1, d1), (n2, d2) in zip(seq, seq[1:]):
        hi2 = r["start_to"] if n2 == "начало СМР" else d2   # неточная дата начала — сравниваем по концу периода
        if hi2 < d1:
            if (prior or gz_prior) and "земля" in (n1, n2):
                explained.append(f"{n2} ({d2}) раньше, чем {n1} ({d1}): участок и документы получены от прежнего владельца")
            elif prior and n2 == "экспертиза":
                explained.append(f"{n2} ({d2}) раньше, чем {n1} ({d1}): экспертиза прежнего правообладателя по более раннему ГПЗУ")
            else:
                flags.append(f"{n2} ({d2}) раньше, чем {n1} ({d1})")
    if g_reissue:
        flags.append(f"ГПЗУ в карточке выдано после РНС ({max(g_reissue)}) — переоформленное, в порядке не учитывается")
    if gz.get("wrong_document"):
        flags.append("в карточке " + gz["wrong_document"])
    gz_wd = workdays(gz.get("applied"), gz.get("issued"))
    if gz_wd is not None and gz_wd > GPZU_NORM_WORKDAYS:
        flags.append(f"ГПЗУ выдано за {gz_wd} рабочих дней при нормативе {GPZU_NORM_WORKDAYS}")
    if gz_prior:
        when = gz.get("issued") or (f"заявление {gz['applied']}" if gz.get("applied") else "дата не прочитана")
        who = f"не застройщиком ({gz['prior_holder']})" if gz.get("prior_holder") else "прежним владельцем участка"
        explained.append(f"ГПЗУ ({when}) получено {who}, до договора застройщика на землю")
    if r["tu_first"] and r["rns"] and r["tu_first"] > r["rns"]:
        flags.append(f"ТУ ({r['tu_first']}) получены после РНС — по схеме ТУ до проектирования")
    if r["tu_first"] and r["exp_first"] and r["tu_first"] > r["exp_first"]:
        flags.append(f"ТУ ({r['tu_first']}) после экспертизы")
    if r["rns_to_decl"] and r["rns_to_decl"] > 365:
        flags.append(f"первая декларация через {r['rns_to_decl']} дн после РНС — продажи по 214-ФЗ начаты позже стройки")
    if land_bad:
        if prior:
            explained.append(land_bad_msg + "; по ЕГРЗ участок и проект перешли от прежнего правообладателя")
        else:
            flags.append(land_bad_msg)
    if prior:
        explained.append("по ЕГРЗ проект начат другим лицом: "
                         + "; ".join(" ".join(a.split())[:60] for a in eg["other_applicants"])
                         + f", его заключения до {eg['other_applicant_last']}, у застройщика дома — с {min(own)}")
    after = [x for x in eg.get("conclusions", []) if r["rns"] and x["date"] > r["rns"]
             and (x.get("doc") or "").startswith("Проектная")]
    if after:
        flags.append(f"заключений ЕГРЗ после РНС: {len(after)} (корректировки проекта во время стройки)")
    nets = [n["date"] for n in eg.get("networks", [])]
    if nets:
        flags.append("экспертиза сетей подключения: " + ", ".join(nets))
    if r["land_note"]:
        flags.append("земля: " + r["land_note"] + f", взята дата {r['land']}")
    if r["rns_decl"] and r["rns_notice"] and r["rns_notice"] < r["rns_decl"]:
        flags.append(f"в декларации РНС {r['rns_decl']}, в извещении более раннее {r['rns_notice']} — РНС переоформлялось")
    outlier = bool(r["rns_to_rnv"] and r["rns_to_rnv"] > OUTLIER_RNS_TO_RNV)
    if outlier:
        flags.append(f"РНС→РНВ больше {OUTLIER_RNS_TO_RNV} дн: реанимированный проект, из медиан исключён")
    if r["ext"]:
        flags.append(f"РНС продлевалось ({r['ext']})")
    if r["n_exp"] and r["n_exp"] > 2:
        flags.append(f"заключений экспертизы: {r['n_exp']}")
    if r["late_vs_first_plan"] and r["late_vs_first_plan"] > 0:
        flags.append(f"ввод позже первого плана на {r['late_vs_first_plan']} дн")
    if r["start_prec"] and r["start_prec"] != "day":
        flags.append(f"дата начала СМР с точностью до {r['start_prec']}")

    # кадастр и ГАР
    a = c.get("address") or {}
    addr = a.get("decision") or a.get("gar_added")
    status = c.get("status")
    cad_reg = c.get("registered")
    nets_after = sorted(days(r["rnv"], n["registered"]) for n in c.get("networks", [])
                        if r["rnv"] and n.get("registered") and n["registered"] > r["rnv"])
    r["rnv_to_cadastre"] = days(r["rnv"], cad_reg) if status == "measured" else None
    # у дома в несколько очередей РНВ выборки — поздней очереди: срок от адреса до него не показателен
    r["address_to_rnv"] = days(addr, r["rnv"]) if status != "earlier_stage" else None
    r["rnv_to_net_last"] = nets_after[-1] if nets_after else None
    if status == "earlier_stage":
        flags.append(f"кадастровый номер присвоен {cad_reg}, раньше РНВ: дом в несколько очередей, РНВ выборки — "
                     "поздней очереди, учёт после него в НСПД не виден")
    elif status == "not_found":
        flags.append("здание в НСПД не найдено: " + c.get("note", ""))
    if r["rnv_to_cadastre"] is not None and r["rnv_to_cadastre"] > LATE_CADASTRE_DAYS:
        flags.append(f"кадастровый учёт через {r['rnv_to_cadastre']} дн после РНВ")
    if a.get("under_construction"):
        explained.append(f"адрес присвоен строящемуся объекту ({addr})"
                         + (f", за {r['address_to_rnv']} дн до РНВ" if r["address_to_rnv"] is not None else ""))
    if r["rnv_to_net_last"] is not None and r["rnv_to_net_last"] > LATE_NETWORKS_DAYS:
        flags.append(f"сети застройщика поставлены на учёт через {r['rnv_to_net_last']} дн после РНВ")

    return {
        "id": card, "region": r["region"], "dev": r["dev"],
        "milestones": dict(ms, **{"адрес": addr, "кадастровый учёт": cad_reg if status == "measured" else None}),
        "segments": {k: {"label": lbl, "fact": r.get(k)} for k, lbl in SEGMENTS},
        "flags": flags, "explained": explained, "outlier": outlier, "prior_holder": prior,
        "start": {"date": r["start"], "precision": r["start_prec"], "date_to": r["start_to"], "source": r["start_src"]},
        "rns": {"decl": r["rns_decl"], "notice": r["rns_notice"], "used": r["rns"], "extensions": r["ext"]},
        "egrz": {"n": eg.get("n"), "after_rns": len(after), "networks": nets,
                 "rns_to_networks": [days(r["rns"], x) for x in nets]},
        "gpzu": {"applied": gz.get("applied"), "issued": gz.get("issued"), "days": days(gz.get("applied"), gz.get("issued")),
                 "workdays": gz_wd, "to_rns": days(g, r["rns"]), "reissued_after_rns": bool(g_reissue)},
        "cadastre": {"status": status, "building": c.get("building"), "registered": cad_reg,
                     "address_decision": a.get("decision"), "address_number": a.get("number"),
                     "networks_after_rnv": nets_after},
        "extra": {k: r[k] for k in ("objs", "n_exp", "q_first", "late_vs_first_plan", "rns_to_decl", "land_note",
                                    "cost_growth", "fee_share", "unmatched_labels")},
    }


def compare(record: dict, scheme: dict) -> dict:
    """Добавить к отрезкам целевые сроки и отклонения по файлу схемы.

    Схема: {"stages": {ключ: {"days": N}}, "nodes": {ключ: {"norm_days": N}},
            "segment_map": {отрезок: {"stages": [ключи]} | {"node": ключ}}}.
    Отрезки, которых нет в segment_map, остаются без цели.
    """
    stages, nodes, smap = scheme.get("stages", {}), scheme.get("nodes", {}), scheme.get("segment_map", {})
    for key, seg in record["segments"].items():
        m = smap.get(key)
        target = None
        if m and m.get("stages"):
            target = sum(stages[s]["days"] for s in m["stages"])
        elif m and m.get("node"):
            target = nodes.get(m["node"], {}).get("norm_days")
        seg["target"] = target
        seg["delta"] = seg["fact"] - target if seg["fact"] is not None and target else None
    return record


def summarize(records: list[dict]) -> dict[str, Any]:
    """Медианы отрезков по выборке и учёт после РНВ по регионам.

    Выбросы (реанимированные проекты) исключаются из отрезков до РНВ, но не из отрезков после него.
    """
    out: dict[str, Any] = {"segments": {}, "rnv_to_cadastre_by_region": {}}
    for key, label in SEGMENTS:
        v = [r["segments"][key]["fact"] for r in records
             if r["segments"][key]["fact"] is not None and (key in POST_RNV or not r["outlier"])]
        if v:
            out["segments"][key] = {"label": label, "n": len(v), "median": statistics.median(v), "min": min(v), "max": max(v)}
    for reg in sorted({r["region"] for r in records}):
        v = [r["segments"]["rnv_to_cadastre"]["fact"] for r in records
             if r["region"] == reg and r["segments"]["rnv_to_cadastre"]["fact"] is not None]
        if v:
            out["rnv_to_cadastre_by_region"][reg] = {"values": v, "median": statistics.median(v)}
    return out


# --- загрузка документов дома из папки данных -------------------------------------------------

def _load_json(path: str) -> Any:
    import json
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_manifest(path: str) -> dict[str, dict]:
    import json
    with open(path, encoding="utf-8") as f:
        return {str(j["id"]): j for j in map(json.loads, filter(str.strip, f))}


def _manual(path: str) -> dict:
    import os
    if not os.path.exists(path):
        return {}
    return {k: v for k, v in _load_json(path).items() if not k.startswith("_")}


def find_declarations(card_dir: str) -> tuple[str | None, str | None]:
    """PDF первой и последней декларации в папке карточки: «…первая…» и любая другая «декларация…»."""
    import glob
    import os
    files = sorted(glob.glob(os.path.join(card_dir, "декларация*.pdf")))
    first = next((f for f in files if "первая" in os.path.basename(f)), None)
    last = next((f for f in files if f != first and "последняя" in os.path.basename(f)), None) \
        or next((f for f in reversed(files) if f != first), None)
    return first, last


def load_house(card: str, data_dir: str = "data", decl_dir: str | None = None, *, cache_dir: str | None = ".cache",
               ocr: str = "auto", online: bool = False, manifest: dict | None = None) -> dict:
    """Собрать документы карточки и посчитать сводку.

    Декларации: готовый JSON `{decl_dir}/{карточка}_first.json` / `_last.json`, иначе разбор PDF из
    `{data_dir}/{карточка}/`. Извещение — разбор PDF (сканы через OCR). ГПЗУ, извещения-сканы, кадастр —
    ручная разметка `{data_dir}/*_manual.json`. ЕГРЗ — сохранённый ответ `{data_dir}/egrz.json`;
    если его нет и online=True, запрос к API (ответ дописывается в файл).
    """
    import glob
    import json
    import os

    from .declaration import parse_declaration
    from .notice import parse_notice
    from .pdftext import extract_lines_cached

    man = (manifest or load_manifest(os.path.join(data_dir, "manifest.jsonl")))[card]
    card_dir = os.path.join(data_dir, card)

    def decl(kind: str, pdf: str | None) -> dict | None:
        if decl_dir:
            p = os.path.join(decl_dir, f"{card}_{kind}.json")
            if os.path.exists(p):
                return _load_json(p)
        if pdf:
            return parse_declaration(pdf, extract_lines_cached(pdf, cache_dir))
        return None

    f_pdf, l_pdf = find_declarations(card_dir)
    first, last = decl("first", f_pdf), decl("last", l_pdf)
    nf = sorted(glob.glob(os.path.join(card_dir, "извещение*.pdf")))
    notice = parse_notice(nf[0], ocr=ocr, cache_dir=cache_dir) if nf else None

    egrz_path = os.path.join(data_dir, "egrz.json")
    egrz_all = _manual(egrz_path)
    eg = egrz_all.get(card)
    if eg is None and online:
        from .egrz import conclusions_for_house, house_keys_from_declarations
        eg = conclusions_for_house(**house_keys_from_declarations(first, last))
        egrz_all[card] = eg
        with open(egrz_path, "w", encoding="utf-8") as fh:
            json.dump(egrz_all, fh, ensure_ascii=False, indent=1)

    return house_record(card, man, first, last, notice=notice,
                        notice_manual=_manual(os.path.join(data_dir, "notices_manual.json")).get(card),
                        gpzu=_manual(os.path.join(data_dir, "gpzu_manual.json")).get(card),
                        egrz=eg, cadastre=_manual(os.path.join(data_dir, "cadastre_manual.json")).get(card))
