"""Нормализация подписей полей декларации."""
import re

import pytest

from isc_parser.declaration import FIELDS, norm_label

HYPHEN = "‐"  # перенос, который часть генераторов PDF оставляет внутри слова вместе с пробелом


@pytest.mark.parametrize("raw, group, key", [
    ("Идентификационный номер налогоплательщика организации, вы" + HYPHEN + " давшей технические условия "
     "на подключение к сети инженерно-технического обеспечения", "utilities", "rso_inn"),
    ("Полное наименование организации, выдавшей заключение эксперти" + HYPHEN + " зы проектной документации",
     "expertise", "org_name"),
])
def test_hyphenated_label_matches_dictionary(raw, group, key):
    lab = norm_label(raw)
    hits = [(g, k) for _, g, k, pat in FIELDS if re.search(pat, lab)]
    assert (group, key) in hits, lab


def test_norm_label_keeps_compound_words():
    assert norm_label("Организационно-правовая форма") == "организационноправовая форма"
    assert norm_label("Организационно" + HYPHEN + " правовая форма") == "организационноправовая форма"


@pytest.mark.parametrize("section, raw, group, key", [
    # форма декларации 2020 г. (карточка 37217): «индивидуальный» вместо «идентификационный»
    ("02", "Индивидуальный номер налогоплательщика", "developer", "inn"),
    ("10", "Индивидуальный номер налогоплательщика, выполнившего архитектурно-строительное проектирование",
     "designers", "inn"),
    ("10", "Индивидуальный номер налогоплательщика организации, выдавшей заключение государственной экспертизы "
     "проектной документации и (или) результатов инженерных изысканий", "expertise", "org_inn"),
    ("14", "Индивидуальный номер налогоплательщика организации, выдавшей технические условия на подключение "
     "к сети инженерно-технического обеспечения", "utilities", "rso_inn"),
    ("14", "Индивидуальный номер налогоплательщика организации, выдавшей технические условия, заключившей договор "
     "на подключение к сети связи", "telecom", "operator_inn"),
    ("09", "Блок-секция", "objects", "block_section"),
    ("12", "Вид договора", "land_rights", "doc_kind"),
    ("12", "Номер договора, определяющего права застройщика на земельный участок", "land_rights", "doc_number"),
    # собственник участка — не застройщик (карточка 43664)
    ("12", "Полное наименование собственника земельного участка, без указания организационно-правовой формы",
     "land_owner", "owner_name"),
    ("12", "Организационно-правовая форма собственника земельного участка", "land_owner", "owner_legal_form"),
    # прежние подписи не потерялись
    ("02", "Идентификационный номер налогоплательщика", "developer", "inn"),
    ("12", "Вид договора или иного документа, подтверждающего право застройщика", "land_rights", "doc_kind"),
    ("12", "Собственник земельного участка", "land_owner", "owner"),
])
def test_label_variants_match_one_field(section, raw, group, key):
    lab = norm_label(raw)
    hits = [(g, k) for sec, g, k, pat in FIELDS if sec == section and re.search(pat, lab)]
    assert hits == [(group, key)], (lab, hits)


def test_eco_expertise_not_taken_by_expertise():
    lab = norm_label("Идентификационный номер налогоплательщика организации, выдавшей заключение государственной "
                     "экологической экспертизы")
    hits = [(g, k) for sec, g, k, pat in FIELDS if sec == "10" and re.search(pat, lab)]
    assert hits == [("eco_expertise", "org_inn")]
