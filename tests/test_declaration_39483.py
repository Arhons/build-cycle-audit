"""Эталонный тест на декларации № 77-002214 (ЖК VERY, карточка ЕИСЖС 39483 = корпус 2).

Значения сверены вручную с текстом PDF (pdftotext) 08.12.2026.
Опечатки застройщика (номер экспертизы 77-2-2-… у корпуса 2, плата 153 898,50 у корпуса 6,
«экспертиза проектов» без «строительных» у корпуса 3) — это данные документа, парсер их
воспроизводит как есть.

Тесты идут по фикстурам — тексту, заранее извлечённому из PDF (tests/fixtures/39483/),
поэтому сами PDF для них не нужны (так работает CI). Если PDF лежат в data/39483,
дополнительно проверяется, что фикстуры совпадают со свежим извлечением.
После изменений в pdftext.py фикстуры пересобираются:
    .venv/Scripts/python -m isc_parser fixture data/39483/<файл>.pdf -o tests/fixtures/39483/<файл>.lines.json.gz

Запуск: .venv/Scripts/python -m pytest -q
"""
import os

import pytest

from isc_parser.declaration import parse_declaration
from pdfs import real_pdf
from isc_parser.pdftext import EXTRACT_VERSION, extract_lines_cached, load_lines_gz

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data", "39483")
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "39483")
CACHE = os.path.join(ROOT, ".cache")
NAMES = {
    "2024": "декларация_77-002214_2024-06-27",
    "2021": "декларация_77-002214_2021-03-26_первая",
}


def _fixture(key):
    return load_lines_gz(os.path.join(FIXTURES, NAMES[key] + ".lines.json.gz"))


def _parse(key):
    lines, meta = _fixture(key)
    return parse_declaration(os.path.join(DATA, NAMES[key] + ".pdf"), lines, sha256=meta["sha256"])


@pytest.fixture(scope="module")
def d24():
    return _parse("2024")


@pytest.fixture(scope="module")
def d21():
    return _parse("2021")


@pytest.mark.parametrize("key", NAMES)
def test_fixture_extract_version(key):
    """Фикстура собрана текущей версией извлечения текста — иначе её надо пересобрать."""
    assert _fixture(key)[1]["extract_version"] == EXTRACT_VERSION


@pytest.mark.parametrize("key", NAMES)
def test_fixture_matches_pdf(key):
    pdf = os.path.join(DATA, NAMES[key] + ".pdf")
    if not real_pdf(pdf):
        pytest.skip("нет PDF в data/39483 — сверка фикстуры с PDF пропущена")
    lines, meta = _fixture(key)
    assert parse_declaration(pdf, extract_lines_cached(pdf, CACHE))["source"]["sha256"] == meta["sha256"]
    assert extract_lines_cached(pdf, CACHE) == lines


def korpus(d, k):
    return next(o for o in d["objects"] if o["address"]["korpus"] == str(k))


def test_header(d24):
    assert d24["declaration"]["number"] == "77-002214"
    assert d24["declaration"]["version_date"] == "2024-06-27"
    assert d24["declaration"]["first_published"] == "2021-03-26"


def test_developer(d24):
    dev = d24["developer"]
    assert dev["inn"] == "9715337922"
    assert dev["ogrn"] == "1197746097262"
    assert dev["name_full"] == "Специализированный застройщик Останкино"


def test_objects(d24):
    assert [o["address"]["korpus"] for o in d24["objects"]] == ["1", "2", "3", "6"]
    o = korpus(d24, 2)
    assert o["address"]["floors_max"] == 32
    assert o["premises_totals"]["residential_area_m2"] == pytest.approx(21261.5)


def test_expertise(d24):
    ex = korpus(d24, 2)["expertise"]
    assert [(e["date"], e["number"]) for e in ex] == [
        ("2021-01-14", "77-2-2-3-000961-2021"),   # так в документе (у других корпусов 77-2-1-3-…)
        ("2024-01-24", "77-2-1-2-002398-2024"),   # в PDF напечатано вразрядку
    ]
    assert {e["org_inn"] for e in ex} == {"7710879653"}


def test_permits_history(d24):
    p = korpus(d24, 2)["permits"]
    assert {x["number"] for x in p} == {"77-153000-019430-2021"}
    assert {x["issue_date"] for x in p} == {"2021-03-05"}
    assert [x["valid_until"] for x in p] == ["2024-03-05", "2024-03-05", "2024-06-05", "2024-09-05"]
    assert [x["last_extension_date"] for x in p if x["last_extension_date"]] == ["2024-02-06", "2024-06-18"]


def test_utilities_2024(d24):
    u = {x["network"]: x for x in korpus(d24, 2)["utilities"]}
    assert u["электроснабжение"]["tu_date"] == "2022-03-21"
    assert u["электроснабжение"]["fee_rub"] == pytest.approx(102266872.66)
    assert u["холодное водоснабжение"]["fee_rub"] == pytest.approx(104788614.46)
    assert u["бытовое или общесплавное водоотведение"]["fee_rub"] == pytest.approx(112089459.97)
    assert u["ливневое водоотведение"]["fee_rub"] == pytest.approx(153878.50)
    assert u["теплоснабжение"]["tu_date"] == "2024-05-20"      # у корпуса 1 — 2023-01-10
    assert korpus(d24, 1)["utilities"][-1]["tu_date"] == "2023-01-10"
    assert sum(x["fee_rub"] for x in u.values()) == pytest.approx(426047529.22)


def test_utilities_2021_before_permit(d21):
    """В первой версии ТУ уже были, и выданы они до РНС (05.03.2021)."""
    u = korpus(d21, 2)["utilities"]
    assert len(u) == 5
    assert max(x["tu_date"] for x in u) < "2021-03-05"
    assert sum(x["fee_rub"] for x in u) == pytest.approx(358416690.0, rel=1e-3)


def test_schedule_and_cost(d21, d24):
    q21 = korpus(d21, 2)["schedule"][-1]["planned_quarter"]
    q24 = korpus(d24, 2)["schedule"][-1]["planned_quarter"]
    assert (q21, q24) == ("2024-Q1", "2024-Q2")   # плановый ввод перенесли на квартал
    assert korpus(d24, 2)["transfer"] == {
        "initial_date": "2024-09-05", "planned_date": "2024-09-05",
        "src": korpus(d24, 2)["transfer"]["src"],
    }
    assert korpus(d21, 2)["cost"]["planned_cost_rub"] == pytest.approx(4460466106.53)
    assert korpus(d24, 2)["cost"]["planned_cost_rub"] == pytest.approx(5506447273.72)


def test_land(d24):
    lr = korpus(d24, 2)["land_rights"][0]
    assert lr["doc_number"] == "М-02-017650"
    assert lr["signed_date"] == "2001-10-23"
    assert lr["amendments_registered"] == ["2019-04-26", "2020-11-17", "2021-01-19"]
    assert korpus(d24, 2)["land_plots"][0]["cadastral_number"] == "77:02:0017003:22"


def test_every_value_has_page(d24):
    """Принцип «нет источника — нет утверждения»: у каждого значения есть страница."""
    for o in d24["objects"]:
        for grp in ("expertise", "permits", "utilities", "schedule"):
            for rec in o[grp]:
                for k, v in rec.items():
                    if k != "src" and v not in (None, [], ""):
                        assert isinstance(rec["src"].get(k), int), (grp, k)


def test_parsed_sections_have_few_unknown_labels(d21, d24):
    for d in (d21, d24):
        assert len(d["unmatched_labels"]) <= 40
