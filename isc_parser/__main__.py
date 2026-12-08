"""Командная строка.

    python -m isc_parser declaration ПУТЬ.pdf [-o out.json] [--cache .cache]
"""
import argparse
import json
import sys

from .declaration import parse_declaration
from .pdftext import extract_lines_cached


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="isc_parser")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("declaration", help="разобрать проектную декларацию")
    d.add_argument("pdf")
    d.add_argument("-o", "--out", help="куда записать JSON (по умолчанию — stdout)")
    d.add_argument("--cache", default=".cache", help="папка кэша извлечённого текста ('' — без кэша)")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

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
