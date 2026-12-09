"""Проверка перед пушем: в публичный репозиторий не уходят значения целевой схемы ИСЦ.

Схема (сроки этапов, нормативы и номера узлов) хранится только в приватной части — локально
`private/схема_ИСЦ_сравнение.json`. Скрипт читает её у себя и ищет в добавленных строках
отправляемых коммитов:
  - файлы приватной части (`private/…`, `схема_ИСЦ…`);
  - служебные ключи исходной схемы (имена читаются из локального `private/схема_ИСЦ_узлы.json`);
  - ссылки на номера узлов вида «узел N.N», «узла N.N»;
  - три и больше сроков этапов схемы в одной строке;
  - целевые сроки отрезков и всего цикла рядом со словами «схема», «цель», «против», «норматив».
Самих значений и имён в этом файле нет. Если схемы локально нет, проверяются только пути и номера узлов.
Сам скрипт и его тест из проверки исключены.

Запуск:
  git config core.hooksPath .githooks          # один раз после клонирования: хук pre-push
  python tools/check_scheme_leak.py --range origin/main..HEAD   # вручную
Обойти проверку можно `git push --no-verify` — только осознанно.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

ZERO = "0" * 40
PRIVATE_PATH = re.compile(r"(^|/)private/|схема_ИСЦ", re.I)
EXEMPT = {"tools/check_scheme_leak.py", "tests/test_check_scheme_leak.py"}
GENERIC_KEYS = {"stages", "nodes", "name", "days", "norm", "norm_days", "segment_map", "profile"}
NODE_REF = re.compile(r"\bузл\w*\s+№?\s*\d\.\d{1,2}\b|\bузел\s+№?\s*\d\.\d{1,2}\b", re.I)
CONTEXT = re.compile(r"схем|цел[еи]в|против|норматив", re.I)
NUM = re.compile(r"(?<![\d.,])\d{1,3}(?:[   ]\d{3})+(?![\d.,])|(?<![\d.,])\d+(?![\d.,])")


def git(*args: str) -> str:
    return subprocess.run(["git", "-c", "core.quotepath=false", *args], capture_output=True, text=True, encoding="utf-8", check=True).stdout


def load_scheme(path: str) -> dict | None:
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def scheme_keys(path: str) -> set[str]:
    """Служебные ключи исходной схемы (snake_case): верхний уровень и ключи профилей, кроме общих слов."""
    src = load_scheme(path)
    if not isinstance(src, dict):
        return set()
    keys = {k for k in src if not k.startswith("_")}
    for v in src.values():
        if isinstance(v, dict):
            keys |= {k for k in v if not k.startswith("_") and not k[:1].isdigit()}
    # только служебные имена вида snake_case: русские подписи внутри схемы встречаются в обычном тексте
    return {k for k in keys - GENERIC_KEYS if re.fullmatch(r"[a-z][a-z0-9]*_[a-z0-9_]+", k)}


def scheme_numbers(scheme: dict) -> tuple[set[int], set[int]]:
    """Сроки этапов и целевые сроки отрезков (суммы этапов по segment_map и весь цикл)."""
    stages = {k: int(v["days"]) for k, v in scheme.get("stages", {}).items() if v.get("days")}
    targets = {sum(stages.values())} if stages else set()
    for m in scheme.get("segment_map", {}).values():
        if m.get("stages"):
            targets.add(sum(stages[s] for s in m["stages"] if s in stages))
    return set(stages.values()), targets


def numbers(line: str) -> set[int]:
    return {int(re.sub(r"\D", "", n)) for n in NUM.findall(line)}


def find_leaks(added: list[tuple[str, str]], scheme: dict | None, keys: set[str] = frozenset()) -> list[str]:
    """added — пары (путь, добавленная строка); keys — служебные ключи схемы. Возвращает найденное."""
    stage_days, targets = scheme_numbers(scheme) if scheme else (set(), set())
    key_re = re.compile("|".join(map(re.escape, sorted(keys)))) if keys else None
    out, seen_paths = [], set()
    for path, line in added:
        if path in EXEMPT:
            continue
        if PRIVATE_PATH.search(path):
            if path not in seen_paths:
                seen_paths.add(path)
                out.append(f"{path}: файл приватной части")
            continue
        why = []
        if key_re and key_re.search(line):
            why.append("ключ схемы")
        if NODE_REF.search(line):
            why.append("номер узла схемы")
        if scheme:
            nums = numbers(line)
            if len(nums & stage_days) >= 3:
                why.append("сроки этапов схемы")
            if nums & targets and CONTEXT.search(line):
                why.append("целевой срок схемы")
        if why:
            out.append(f"{path}: {', '.join(why)}: {line.strip()[:120]}")
    return out


def added_lines(rev_args: list[str]) -> list[tuple[str, str]]:
    """Добавленные строки из коммитов (git log -p), без бинарных файлов."""
    if not rev_args:
        return []
    text = git("log", "-p", "-U0", "--no-color", "--no-renames", "--format=", *rev_args)
    res, path = [], None
    for ln in text.splitlines():
        if ln.startswith("+++ "):
            path = None if ln == "+++ /dev/null" else ln[6:] if ln.startswith("+++ b/") else ln[4:]
        elif ln.startswith("+") and path:
            res.append((path, ln[1:]))
    return res


def pre_push_revs(stdin: str) -> list[list[str]]:
    """Строки «<local ref> <local sha> <remote ref> <remote sha>» → диапазоны для git log."""
    revs = []
    for ln in stdin.splitlines():
        parts = ln.split()
        if len(parts) != 4 or parts[1] == ZERO:      # удаление ветки
            continue
        local, remote = parts[1], parts[3]
        revs.append([f"{remote}..{local}"] if remote != ZERO else [local, "--not", "--remotes"])
    return revs


def main(argv: list[str] | None = None) -> int:
    import argparse
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pre-push", action="store_true", help="режим хука: диапазоны из stdin")
    ap.add_argument("--range", help="диапазон коммитов, например origin/main..HEAD")
    ap.add_argument("--scheme", help="файл схемы (по умолчанию private/схема_ИСЦ_сравнение.json)")
    ap.add_argument("hook_args", nargs="*", help=argparse.SUPPRESS)  # имя и URL удалённого репозитория от git
    args = ap.parse_args(argv)

    root = git("rev-parse", "--show-toplevel").strip()
    scheme = load_scheme(args.scheme or os.path.join(root, "private", "схема_ИСЦ_сравнение.json"))
    keys = scheme_keys(os.path.join(root, "private", "схема_ИСЦ_узлы.json"))
    if scheme is None:
        print("check_scheme_leak: схемы в private/ нет — числа схемы не проверяются", file=sys.stderr)
    revs = pre_push_revs(sys.stdin.read()) if args.pre_push else [[args.range or "origin/main..HEAD"]]
    leaks = [x for r in revs for x in find_leaks(added_lines(r), scheme, keys)]
    if leaks:
        print("Пуш остановлен: похоже на значения целевой схемы ИСЦ в публичном репозитории.", file=sys.stderr)
        for x in leaks:
            print("  " + x, file=sys.stderr)
        print("Уберите их (схема — только в private/). Если это ложное срабатывание — git push --no-verify.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
