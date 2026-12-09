"""Сводка по дому (isc_parser.cycle): узлы, отрезки, сигналы порядка, кадастр, сравнение со схемой.

Синтетические входы — в форме разобранных документов; эталон на реальных данных — ЖК VERY (39483)
по фикстурам деклараций из tests/fixtures/39483. Схема в тестах условная: настоящая целевая схема
ИСЦ в репозиторий не входит.
"""
import json
import os

import pytest

from isc_parser import cycle
from isc_parser.__main__ import main

MAN = {"id": 1, "region": "Свердловская область", "group": "Ромашка", "sq": 1000,
       "rnv": ["66-41-1-2024 от 10.12.2024"], "downloads": ["first 2022-03-01"]}


def decl(*, land="2021-01-10", rns="2022-02-01", exps=(("e1", "2021-12-01"),), tu="2021-05-01",
         dev_reg="2015-01-01", ext=None, quarter="2024-Q3", rights=None):
    obj = {
        "premises_totals": {"residential_area_m2": 1000},
        "permits": [{"issue_date": rns, "last_extension_date": ext}],
        "expertise": [{"number": n, "date": d} for n, d in exps],
        "land_rights": rights if rights is not None else [{"signed_date": land}],
        "utilities": [{"tu_date": tu}] if tu else [],
        "schedule": [{"planned_quarter": quarter}],
    }
    return {"developer": {"registration_date": dev_reg}, "objects": [obj], "unmatched_labels": []}


def seg(rec, key):
    return rec["segments"][key]["fact"]


def test_segments_and_order_ok():
    d = decl()
    r = cycle.house_record("1", MAN, d, d, notice_manual={"start": "II квартал 2022"})
    assert r["milestones"]["РНС"] == "2022-02-01"
    assert r["start"] == {"date": "2022-04-01", "precision": "quarter", "date_to": "2022-06-30", "source": "manual"}
    assert seg(r, "land_to_rns") == 387
    assert seg(r, "exp_to_rns") == 62
    assert seg(r, "rns_to_rnv") == 1043
    assert seg(r, "start_to_rnv") == 984
    assert r["region"] == "Свердловская обл."
    assert not [f for f in r["flags"] if "раньше, чем" in f]
    assert "дата начала СМР с точностью до quarter" in r["flags"]
    assert "ввод позже первого плана на 71 дн" in r["flags"]


def test_notice_overrides_manual_and_earlier_rns():
    d = decl(rns="2022-05-01")
    notice = {"needs_ocr": False, "start": {"date": "2022-05-20", "precision": "day", "date_to": "2022-05-20"},
              "permit": {"issue_date": "2022-03-01"}}
    r = cycle.house_record("1", MAN, d, d, notice=notice, notice_manual={"start": "2023-01-01"})
    assert r["start"]["source"] == "notice" and r["start"]["date"] == "2022-05-20"
    assert r["rns"]["used"] == "2022-03-01"
    assert any("РНС переоформлялось" in f for f in r["flags"])


def test_unread_notice_start_falls_back_to_manual():
    """Извещение разобрано, но дата начала не прочитана (рукопись) — берём ручную разметку (52805)."""
    d = decl(rns="2022-05-01")
    notice = {"needs_ocr": False, "start": {"raw": "24 Os, ZOZ3", "date": None, "precision": None, "date_to": None}}
    r = cycle.house_record("1", MAN, d, d, notice=notice, notice_manual={"start": "24.05.2022"})
    assert r["start"]["source"] == "manual" and r["start"]["date"] == "2022-05-24"


def test_notice_rns_date_before_number_year_is_typo():
    """В извещении РНС «…-734-2022» выдано «10.01.2021» — опечатка: берём дату из декларации (51538)."""
    d = decl(rns="2022-01-10")
    notice = {"needs_ocr": False, "permit": {"number": "52-RU523030002005001-06/07/734-2022", "issue_date": "2021-01-10"}}
    r = cycle.house_record("1", MAN, d, d, notice=notice)
    assert r["rns"]["used"] == "2022-01-10" and r["rns"]["notice"] is None
    assert not any("РНС переоформлялось" in f for f in r["flags"])
    assert any("опечатка" in e for e in r["explained"])


def test_land_after_rns_is_dropped_and_flagged():
    d = decl(land="2023-01-01")
    r = cycle.house_record("1", MAN, d, d)
    assert r["milestones"]["земля"] is None and seg(r, "land_to_rns") is None
    assert any(f.startswith("договор на землю (2023-01-01) позже РНС") for f in r["flags"])


def test_land_older_than_developer_takes_later_date():
    d = decl(dev_reg="2019-02-12", rights=[{"signed_date": "2001-10-23", "registered_date": "2019-04-26"}])
    r = cycle.house_record("1", MAN, d, d)
    assert r["milestones"]["земля"] == "2019-04-26"
    assert "земля: договор 2001-10-23 старше застройщика (2019-02-12), взята дата 2019-04-26" in r["flags"]


EGRZ_PRIOR = {
    "n": 3, "first": "2021-06-21", "other_applicants": ["ООО Прежний"], "other_applicant_last": "2021-12-27",
    "conclusions": [
        {"date": "2021-06-21", "doc": "Проектная документация", "by_developer": False},
        {"date": "2023-02-08", "doc": "Проектная документация", "by_developer": True},
        {"date": "2024-08-27", "doc": "Проектная документация", "by_developer": True},
    ],
    "networks": [{"date": "2023-10-19"}],
}


def test_prior_holder_explains_land_after_rns():
    d = decl(land="2022-10-03", rns="2022-05-23", exps=(("e1", "2021-06-21"),))
    r = cycle.house_record("1", MAN, d, d, egrz=EGRZ_PRIOR)
    assert r["prior_holder"] is True
    assert not any("позже РНС" in f for f in r["flags"])
    assert any("перешли от прежнего правообладателя" in e for e in r["explained"])
    assert any("проект начат другим лицом: ООО Прежний" in e for e in r["explained"])
    assert "заключений ЕГРЗ после РНС: 2 (корректировки проекта во время стройки)" in r["flags"]
    assert "экспертиза сетей подключения: 2023-10-19" in r["flags"]


def test_egrz_first_conclusion_moves_expertise_earlier():
    d = decl(exps=(("e1", "2021-12-01"),))
    r = cycle.house_record("1", MAN, d, d, egrz={"first": "2021-07-01", "conclusions": [], "networks": []})
    assert r["milestones"]["экспертиза"] == "2021-07-01"
    assert seg(r, "exp_to_rns") == 62            # последняя экспертиза перед РНС не меняется


def test_gpzu_workdays_and_reissue():
    d = decl()
    r = cycle.house_record("1", MAN, d, d, gpzu={"applied": "2020-07-02", "issued": "2020-08-11",
                                                  "applicant": "ООО Ромашка"})
    assert r["gpzu"]["workdays"] == 28
    assert "ГПЗУ выдано за 28 рабочих дней при нормативе 14" in r["flags"]
    assert r["milestones"]["ГПЗУ"] == "2020-08-11"
    r = cycle.house_record("1", MAN, d, d, gpzu={"applied": "2023-02-02", "issued": "2023-02-20"})
    assert r["milestones"]["ГПЗУ"] is None and r["gpzu"]["reissued_after_rns"]
    assert any("ГПЗУ в карточке выдано после РНС" in f for f in r["flags"])


def test_gpzu_by_previous_owner_is_explained():
    d = decl(land="2020-11-30", rns="2021-09-28")
    r = cycle.house_record("1", MAN, d, d, gpzu={"applied": "2020-07-02", "issued": "2020-08-11",
                                                  "applicant": "физическое лицо"})
    assert any("ГПЗУ (2020-08-11) раньше, чем земля" in e for e in r["explained"])
    assert not any("раньше, чем земля" in f for f in r["flags"])


def test_gpzu_by_land_owner_or_group_is_explained():
    d = decl(land="2020-12-21", rns="2021-11-11")
    r = cycle.house_record("1", MAN, d, d, gpzu={"applied": "2020-03-06", "issued": "2020-03-25",
                                                  "applicant": "Департамент земельных отношений",
                                                  "prior_holder": "собственник участка до торгов"})
    assert not any("раньше, чем земля" in f for f in r["flags"])
    assert "ГПЗУ (2020-03-25) получено не застройщиком (собственник участка до торгов), "            "до договора застройщика на землю" in r["explained"]


def test_gpzu_prior_owner_without_issue_date():
    d = decl(land="2020-11-30", rns="2021-09-28")
    r = cycle.house_record("1", MAN, d, d, gpzu={"applied": "2018-02-16", "issued": None,
                                                  "applicant": "физическое лицо (прежний владелец участка)"})
    assert any(e.startswith("ГПЗУ (заявление 2018-02-16) получено прежним владельцем") for e in r["explained"])


def test_cadastre_measured():
    d = decl()
    cad = {"status": "measured", "registered": "2025-02-21",
           "address": {"decision": "2024-06-28", "number": "2361/46/21"},
           "networks": [{"registered": "2025-08-04"}, {"registered": "2024-01-01"}]}
    r = cycle.house_record("1", MAN, d, d, cadastre=cad)
    assert seg(r, "rnv_to_cadastre") == 73
    assert seg(r, "address_to_rnv") == 165
    assert seg(r, "rnv_to_net_last") == 237
    assert r["milestones"]["кадастровый учёт"] == "2025-02-21"
    assert "кадастровый учёт через 73 дн после РНВ" in r["flags"]
    assert "сети застройщика поставлены на учёт через 237 дн после РНВ" in r["flags"]


def test_cadastre_earlier_stage_not_measured():
    d = decl()
    cad = {"status": "earlier_stage", "registered": "2023-06-08",
           "address": {"gar_added": "2023-02-10", "under_construction": True}}
    r = cycle.house_record("1", MAN, d, d, cadastre=cad)
    assert seg(r, "rnv_to_cadastre") is None and seg(r, "address_to_rnv") is None
    assert r["milestones"]["кадастровый учёт"] is None
    assert any(f.startswith("кадастровый номер присвоен 2023-06-08, раньше РНВ") for f in r["flags"])
    assert "адрес присвоен строящемуся объекту (2023-02-10)" in r["explained"]


def test_outlier_excluded_before_rnv_only():
    d_old = decl(land="2006-01-01", rns="2007-09-24", exps=(("e1", "2007-06-01"),), tu=None)
    d = decl()
    cad = {"status": "measured", "registered": "2024-12-15"}
    recs = [cycle.house_record("1", MAN, d_old, d_old, cadastre=cad),
            cycle.house_record("2", MAN, d, d, cadastre={"status": "measured", "registered": "2024-12-20"})]
    assert recs[0]["outlier"]
    s = cycle.summarize(recs)
    assert s["segments"]["rns_to_rnv"]["n"] == 1
    assert s["segments"]["rnv_to_cadastre"] == {"label": "РНВ → кадастровый учёт", "n": 2, "median": 7.5, "min": 5, "max": 10}
    assert s["rnv_to_cadastre_by_region"]["Свердловская обл."]["values"] == [5, 10]


SCHEME = {"stages": {"a": {"days": 100}, "b": {"days": 50}}, "nodes": {"n1": {"norm_days": 7}},
          "segment_map": {"rns_to_rnv": {"stages": ["a", "b"]}, "rnv_to_cadastre": {"node": "n1"}}}


def test_compare_with_scheme_file():
    d = decl()
    r = cycle.compare(cycle.house_record("1", MAN, d, d, cadastre={"status": "measured", "registered": "2024-12-20"}),
                      SCHEME)
    assert r["segments"]["rns_to_rnv"]["target"] == 150 and r["segments"]["rns_to_rnv"]["delta"] == 893
    assert r["segments"]["rnv_to_cadastre"]["delta"] == 3
    assert r["segments"]["land_to_rns"]["target"] is None


def test_workdays_and_helpers():
    assert cycle.workdays("2020-11-19", "2020-11-25") == 4
    assert cycle.workdays("2022-12-30", "2023-01-20") == 10     # новогодние каникулы 1–8 января
    assert cycle.workdays("2023-11-01", "2023-11-08") == 5      # 4 ноября — суббота, перенос на 6-е не учитывается
    assert cycle.quarter_end("2024-Q4") == "2024-12-31"
    assert cycle.dmy_to_iso("RU 66-41 от 07.02.2023") == "2023-02-07"


def test_find_declarations(tmp_path):
    for n in ("декларация_77-002214_2021-03-26_первая.pdf", "декларация_77-002214_2024-06-27.pdf", "извещение.pdf"):
        (tmp_path / n).write_bytes(b"")
    first, last = cycle.find_declarations(str(tmp_path))
    assert os.path.basename(first).endswith("_первая.pdf") and os.path.basename(last) == "декларация_77-002214_2024-06-27.pdf"


# --- эталон на реальных документах: ЖК VERY (39483) ----------------------------------------------

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "39483")
MAN_39483 = {"id": 39483, "region": "Москва город", "group": "ОСНОВА", "sq": 21261.5,
             "rnv": ["77-02-012068-2024 от 04.07.2024"], "downloads": ["first 2021-03-26"]}


@pytest.fixture(scope="module")
def very_decls(tmp_path_factory):
    from isc_parser.declaration import parse_declaration
    from isc_parser.pdftext import load_lines_gz
    out = {}
    for kind, name in (("first", "декларация_77-002214_2021-03-26_первая"), ("last", "декларация_77-002214_2024-06-27")):
        lines, meta = load_lines_gz(os.path.join(FIX, name + ".lines.json.gz"))
        out[kind] = parse_declaration(name + ".pdf", lines, sha256=meta["sha256"])
    return out


def test_very_reference(very_decls):
    r = cycle.house_record("39483", MAN_39483, very_decls["first"], very_decls["last"],
                           notice_manual={"start": "2021-04-19"},
                           gpzu={"applied": "2020-06-19", "issued": "2020-06-30", "applicant": "ООО СЗ ОСТАНКИНО"})
    ms = r["milestones"]
    assert (ms["земля"], ms["ГПЗУ"], ms["ТУ"], ms["экспертиза"], ms["РНС"], ms["РНВ"]) == \
        ("2019-04-26", "2020-06-30", "2020-11-13", "2021-01-14", "2021-03-05", "2024-07-04")
    assert seg(r, "land_to_rns") == 679 and seg(r, "rns_to_rnv") == 1217 and seg(r, "start_to_rnv") == 1172
    assert "РНС продлевалось (2)" in r["flags"]
    assert "ввод позже первого плана на 95 дн" in r["flags"]
    assert not [f for f in r["flags"] if "раньше, чем" in f]


def test_cli_cycle(tmp_path, very_decls, capsys):
    data = tmp_path / "data"
    (data / "39483").mkdir(parents=True)
    (data / "manifest.jsonl").write_text(json.dumps(MAN_39483, ensure_ascii=False) + "\n", encoding="utf-8")
    (data / "notices_manual.json").write_text(json.dumps({"39483": {"start": "2021-04-19"}}), encoding="utf-8")
    decls = tmp_path / "decls"
    decls.mkdir()
    for k, v in very_decls.items():
        (decls / f"39483_{k}.json").write_text(json.dumps(v, ensure_ascii=False), encoding="utf-8")
    scheme = tmp_path / "scheme.json"
    scheme.write_text(json.dumps(SCHEME), encoding="utf-8")
    out = tmp_path / "out.json"
    assert main(["cycle", "--all", "--data", str(data), "--decl-dir", str(decls), "--scheme", str(scheme),
                 "-o", str(out)]) == 0
    res = json.loads(out.read_text(encoding="utf-8"))
    h = res["houses"][0]
    assert h["id"] == "39483" and h["segments"]["rns_to_rnv"]["target"] == 150
    assert res["summary"]["segments"]["rns_to_rnv"]["median"] == 1217
    assert "39483 Москва" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["cycle", "99999", "--data", str(data)])
