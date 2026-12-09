"""Клиент ЕГРЗ: построение запросов, постраничная выборка и сопоставление заключений с домом.

Сеть не нужна: ответы API подменяются. Записи синтетические, повторяют форму ответа
open-api.egrz.ru (поля и формат строки с ИНН). Проверка на живом API — test_live_*,
запускается только с ISC_NETWORK=1.
"""
import os
import urllib.parse

import pytest

from isc_parser import egrz

DEV = "2300000001"
PREV = "2300000002"


def rec(key, number, date, name, org_inn, *, doc="Проектная документация", addr="г. Краснодар"):
    return {"Key": key, "ExpertiseNumber": number, "ExpertiseConclusionDate": f"{date}T00:00:00Z",
            "ExpertiseResultType": "Положительное заключение", "ExpertiseDocumentType": doc,
            "ExpertiseObjectName": name, "ExpertiseObjectAddress": addr,
            "DeveloperAndTechnicalCustomerOrganizationInfo": f'ООО "Ромашка" (ОГРН: 1, ИНН: {org_inn}, КПП: 1)'}


HOUSE = "Жилой комплекс на земельном участке с кадастровым номером 23:43:0000001:1"
RECORDS = [
    rec("a", "23-2-1-3-000001-2021", "2021-06-21", HOUSE, PREV),                    # прежний владелец
    rec("b", "23-2-1-2-000002-2023", "2023-02-08", HOUSE + ". Корректировка 2", DEV),
    rec("c", "23-2-1-2-000003-2024", "2024-08-27", HOUSE + ". Корректировка 2", DEV),  # нет в декларации
    rec("d", "23-2-1-2-000004-2023", "2023-03-21", "Другой дом застройщика", DEV),
    rec("e", "23-2-1-3-000005-2023", "2023-10-19",
        'Строительство тепловой сети для подключения объекта на участке 23:43:0000001:1', "7720518494"),
]


def fake_fetch(flt):
    """Мини-эмулятор фильтров, которые строит collect()."""
    if flt.startswith("ExpertiseNumber eq "):
        n = flt.split("'")[1]
        return [r for r in RECORDS if r["ExpertiseNumber"] == n]
    if flt.startswith("ExpertiseObjectName eq "):
        nm = flt[len("ExpertiseObjectName eq '"):-1].replace("''", "'")
        return [r for r in RECORDS if r["ExpertiseObjectName"] == nm]
    value = flt.split("tolower('")[1].split("')")[0].lower()
    if "DeveloperAndTechnicalCustomerOrganizationInfo" in flt:
        return [r for r in RECORDS if value in r["DeveloperAndTechnicalCustomerOrganizationInfo"].lower()]
    if "ExpertiseObjectNameAndAddress" in flt:
        return [r for r in RECORDS if value in (r["ExpertiseObjectName"] + r["ExpertiseObjectAddress"]).lower()]
    raise AssertionError(flt)


def test_odata_quotes_are_doubled():
    assert egrz.odata_str("ЖК «О'Нил»") == "'ЖК «О''Нил»'"
    assert egrz.f_contains("X", "a'b") == "contains(tolower(X),tolower('a''b'))"


def test_build_url_encodes_filter_but_keeps_dollar_keys():
    url = egrz.build_url(egrz.f_number("77-2-1-3-000961-2021"), top=5, skip=200)
    assert url.startswith(egrz.API + "?$filter=")
    assert "&$top=5&$skip=200" in url
    flt = urllib.parse.unquote(url.split("$filter=")[1].split("&")[0])
    assert flt == "ExpertiseNumber eq '77-2-1-3-000961-2021'"


def test_query_pages_until_short_page():
    calls = []

    def get_json(url):
        calls.append(url)
        skip = int(url.split("$skip=")[1]) if "$skip=" in url else 0
        n = egrz.PAGE if skip < 2 * egrz.PAGE else 7
        return {"value": [{"Key": f"{skip}-{i}"} for i in range(n)]}

    out = egrz.query("x", get_json=get_json)
    assert len(out) == 2 * egrz.PAGE + 7
    assert len(calls) == 3


def test_match_finds_corrections_prior_holder_and_networks():
    col = egrz.collect([DEV], ["23:43:0000001:1"], ["23-2-1-3-000001-2021", "23-2-1-2-000002-2023", "0025-2021"],
                       fetch=fake_fetch)
    assert col["decl_found"] == ["23-2-1-2-000002-2023", "23-2-1-3-000001-2021"]
    r = egrz.match(col)
    assert [c["number"] for c in r["conclusions"]] == [
        "23-2-1-3-000001-2021", "23-2-1-2-000002-2023", "23-2-1-2-000003-2024"]
    assert r["n_not_in_decl"] == 1                       # корректировка 2024 года нашлась по наименованию
    assert [n["number"] for n in r["networks"]] == ["23-2-1-3-000005-2023"]
    assert r["first"] == "2021-06-21"
    assert r["prior_holder"] is True                     # первое заключение у другого лица, до застройщика
    assert r["other_applicant_last"] == "2021-06-21"
    assert r["decl_not_in_egrz"] == ["0025-2021"]
    assert "Другой дом застройщика" not in {c["name"] for c in r["conclusions"]}


def test_no_prior_holder_when_other_applicant_is_later():
    # техзаказчик без застройщика в строке заявителя, но позже застройщика — это не смена владельца
    late = rec("f", "23-2-1-2-000006-2025", "2025-01-01", HOUSE + ". Корректировка 2", PREV)
    col = {"inns": [DEV], "decl_numbers": [], "decl_found": [],
           "cand": [{"why": ["decl"], "rec": RECORDS[1]}, {"why": ["name"], "rec": late}]}
    assert egrz.match(col)["prior_holder"] is False


def test_house_keys_from_declarations():
    d1 = {"developer": {"inn": DEV}, "objects": [
        {"land_plots": [{"cadastral_number": "23:43:0000001:1"}], "expertise": [{"number": "A"}]}]}
    d2 = {"developer": {"inn": DEV}, "objects": [{"land_plots": [], "expertise": [{"number": "B"}, {"number": None}]}]}
    assert egrz.house_keys_from_declarations(d1, d2, None) == {
        "inns": [DEV], "cadastral_numbers": ["23:43:0000001:1"], "decl_numbers": ["A", "B"]}


@pytest.mark.skipif(os.environ.get("ISC_NETWORK") != "1", reason="живой API: ISC_NETWORK=1")
def test_live_conclusion_by_number():
    recs = egrz.query(egrz.f_number("77-2-1-3-000961-2021"))
    assert len(recs) == 1
    assert recs[0]["ExpertiseConclusionDate"].startswith("2021-01-14")
    assert "9715337922" in recs[0]["DeveloperAndTechnicalCustomerOrganizationInfo"]
