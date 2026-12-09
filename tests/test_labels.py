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
