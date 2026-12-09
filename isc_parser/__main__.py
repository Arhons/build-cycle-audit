"""Командная строка.

    python -m isc_parser declaration ПУТЬ.pdf [-o out.json] [--cache .cache]
    python -m isc_parser notice ПУТЬ.pdf [-o out.json]
    python -m isc_parser fixture ПУТЬ.pdf -o tests/fixtures/<карточка>/<имя>.lines.json.gz
"""
import argparse
import hashlib
import json
import os
import sys

from .declaration import parse_declaration
from .notice import parse_notice
from .pdftext import extract_lines_cached, save_lines_gz


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="isc_parser")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("declaration", help="разобрать проектную декларацию")
    d.add_argument("pdf")
    d.add_argument("-o", "--out", help="куда записать JSON (по умолчанию — stdout)")
    d.add_argument("--cache", default=".cache", help="папка кэша извлечённого текста ('' — без кэша)")
    nt = sub.add_parser("notice", help="разобрать извещение о начале строительства")
    nt.add_argument("pdf")
    nt.add_argument("-o", "--out", help="куда записать JSON (по умолчанию — stdout)")
    fx = sub.add_parser("fixture", help="сохранить извлечённый текст PDF как фикстуру для тестов")
    fx.add_argument("pdf")
    fx.add_argument("-o", "--out", required=True, help="путь .lines.json.gz")
    fx.add_argument("--cache", default=".cache")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    if args.cmd == "notice":
        text = json.dumps(parse_notice(args.pdf), ensure_ascii=False, indent=2)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(text)
        else:
            print(text)
        return 0

    if args.cmd == "fixture":
        with open(args.pdf, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()
        lines = extract_lines_cached(args.pdf, args.cache or None)
        save_lines_gz(lines, args.out, source_file=os.path.basename(args.pdf), sha256=sha)
        print(f"{args.pdf}: строк {len(lines)} → {args.out} ({os.path.getsize(args.out) // 1024} КБ)")
        return 0

    lines = extract_lines_cached(args.pdf, args.cache or None)
    result = parse_declaration(args.pdf, lines)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        objs = result["objects"]
        print(f"{args.pdf}: объектов {len(objs)}, нераспознанных подписей {len(result['unmatched_labels'])} → {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
