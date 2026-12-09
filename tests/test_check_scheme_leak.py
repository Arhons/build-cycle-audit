"""Проверка перед пушем (tools/check_scheme_leak.py) на условной схеме — настоящая в репозиторий не входит."""
import subprocess

import pytest

import check_scheme_leak as leak

SCHEME = {
    "stages": {"1": {"days": 61}, "2": {"days": 233}, "3": {"days": 145}, "4": {"days": 389}},
    "nodes": {"2.1": {"norm_days": 9}},
    "segment_map": {"a_to_b": {"stages": ["2", "3"]}, "c": {"node": "2.1"}},
}


def leaks(*lines, path="README.md", scheme=SCHEME, keys=frozenset({"profile_secret_x"})):
    return leak.find_leaks([(path, ln) for ln in lines], scheme, keys)


def test_clean_lines_pass():
    assert leaks("Медиана 924 дня, 13 домов", "ГПЗУ — 14 рабочих дней (ч. 5 ст. 57.3 ГрК РФ)",
                 "stages, nodes, segment_map — формат файла схемы") == []


def test_private_files_blocked_once():
    r = leak.find_leaks([("private/схема.json", "{"), ("private/схема.json", "}"),
                         ("docs/схема_ИСЦ_узлы.json", "{")], SCHEME)
    assert len(r) == 2 and all("приватной части" in x for x in r)


def test_scheme_keys_and_node_refs():
    assert "ключ схемы" in leaks('"profile_secret_x": {')[0]
    assert "номер узла" in leaks("Узел 9.7 «Пример» был пустым")[0]
    assert "номер узла" in leaks("как у узла 2.1")[0]
    assert leaks("версия 2.1 парсера") == []


def test_stage_days_in_one_line():
    assert "сроки этапов" in leaks("этапы = 61 / 233 / 145")[0]
    assert leaks("61 и 233") == []          # двух совпадений мало


def test_targets_need_context():
    assert leaks("от земли 378 дней") == []                    # 233 + 145 без контекста
    assert "целевой срок" in leaks("медиана 400 против 378")[0]
    assert "целевой срок" in leaks("цикл по схеме — 828 дней")[0]   # сумма всех этапов
    assert "целевой срок" in leaks("цикл по схеме — 1 828 дней", scheme={
        "stages": {"1": {"days": 1000}, "2": {"days": 828}}})[0]


def test_scheme_keys_from_source(tmp_path):
    src = tmp_path / "s.json"
    src.write_text('{"_source": "x", "profile_secret_x": {"total_days_x": 1, "stages": {}}, "nodes_secret": {"1.1": {}}, "профиль": {"извещение": 1}}',
                   encoding="utf-8")
    assert leak.scheme_keys(str(src)) == {"profile_secret_x", "total_days_x", "nodes_secret"}
    assert leak.scheme_keys(str(tmp_path / "нет.json")) == set()


def test_checker_and_its_test_are_exempt():
    assert leak.find_leaks([("tools/check_scheme_leak.py", "узел 9.1"),
                            ("tests/test_check_scheme_leak.py", "61 / 233 / 145")], SCHEME) == []


def test_without_scheme_only_structure():
    assert leaks("этапы = 61 / 233 / 145", scheme=None) == []
    assert leaks("узел 8.3", scheme=None)


def test_pre_push_ranges():
    z = leak.ZERO
    stdin = (f"refs/heads/a {'1' * 40} refs/heads/a {'2' * 40}\n"
             f"refs/heads/b {'3' * 40} refs/heads/b {z}\n"
             f"(delete) {z} refs/heads/c {'4' * 40}\n")
    assert leak.pre_push_revs(stdin) == [[f"{'2' * 40}..{'1' * 40}"], ["3" * 40, "--not", "--remotes"]]


def test_added_lines_from_git(tmp_path, monkeypatch):
    def run(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    run("init", "-q", "-b", "main")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "t")
    (tmp_path / "отчёт.md").write_text("старое\n", encoding="utf-8")
    run("add", ".")
    run("commit", "-qm", "1")
    (tmp_path / "отчёт.md").write_text("старое\nузел 9.9 тут\n", encoding="utf-8")
    run("commit", "-qam", "2")
    monkeypatch.chdir(tmp_path)
    added = leak.added_lines(["HEAD~1..HEAD"])
    assert added == [("отчёт.md", "узел 9.9 тут")]   # кириллица в пути без экранирования
    assert leak.find_leaks(added, None)


@pytest.mark.parametrize("line", ["2024-06-30", "РНВ 04.07.2024", "площадь 22 442,7 м²"])
def test_dates_and_decimals_are_not_stage_days(line):
    assert leaks(line + " 61 233") == []
