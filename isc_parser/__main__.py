"""Командная строка.

    python -m isc_parser declaration ПУТЬ.pdf [-o out.json] [--cache .cache]
    python -m isc_parser notice ПУТЬ.pdf [-o out.json] [--ocr auto|never]
    python -m isc_parser gpzu ПУТЬ.pdf [-o out.json] [--ocr auto|always|never]
    python -m isc_parser egrz --decl first.json --decl last.json [-o out.json]
    python -m isc_parser egrz --inn 2311318262 --cad 23:43:0106012:593 --number 23-2-1-2-056392-2023
    python -m isc_parser ocr ПУТЬ.pdf [--pages 1,2] [-o out.txt]
    python -m isc_parser fixture ПУТЬ.pdf -o tests/fixtures/<карточка>/<имя>.lines.json.gz
    python -m isc_parser cycle 49833 [49640 …] | --all [--data data] [--decl-dir out/sample]
                               [--scheme ПУТЬ.json] [--online] [-o out.json]
"""
import argparse
import hashlib
import json
import os
import sys

from .declaration import parse_declaration
from .notice import parse_notice
from .pdftext import extract_lines_cached, save_lines_gz


def _write(obj, out: str | None, summary: str) -> None:
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, indent=2)
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"{summary} → {out}")
    else:
        print(text)


def _cycle(args, ap) -> int:
    from .cycle import compare, load_house, load_manifest, summarize
    man = load_manifest(os.path.join(args.data, "manifest.jsonl"))
    cards = sorted(man, key=lambda c: (man[c].get("region", ""), c)) if args.all else args.cards
    if not cards:
        ap.error("cycle: нужны номера карточек или --all")
    unknown = [c for c in cards if c not in man]
    if unknown:
        ap.error("cycle: нет в manifest.jsonl: " + ", ".join(unknown))
    scheme = None
    if args.scheme:
        with open(args.scheme, encoding="utf-8") as f:
            scheme = json.load(f)
    houses = []
    for c in cards:
        h = load_house(c, args.data, args.decl_dir, cache_dir=args.cache or None, ocr=args.ocr,
                       online=args.online, manifest=man)
        houses.append(compare(h, scheme) if scheme else h)
    res = {"houses": houses, "summary": summarize(houses)}
    lines = []
    for h in houses:
        segs = ", ".join(f"{s['label']} {s['fact']}" + (f" ({s['delta']:+d})" if s.get("delta") is not None else "")
                         for s in h["segments"].values() if s["fact"] is not None)
        lines.append(f"{h['id']} {h['region']}: {segs or 'отрезков нет'}; сигналов {len(h['flags'])}")
    for s in res["summary"]["segments"].values():
        lines.append(f"  {s['label']}: n={s['n']} медиана={s['median']:g} ({s['min']}…{s['max']})")
    text = "\n".join(lines)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
        print(text + f"\n→ {args.out}")
    else:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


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
    nt.add_argument("--ocr", default="auto", choices=["auto", "never"], help="распознавать сканы (по умолчанию — да)")
    nt.add_argument("--cache", default=".cache")
    g = sub.add_parser("gpzu", help="разобрать ГПЗУ (сканы — через OCR)")
    g.add_argument("pdf")
    g.add_argument("-o", "--out")
    g.add_argument("--ocr", default="auto", choices=["auto", "always", "never"])
    g.add_argument("--cache", default=".cache")
    e = sub.add_parser("egrz", help="заключения экспертизы по дому из ЕГРЗ (сетевые запросы)")
    e.add_argument("--decl", action="append", default=[], help="JSON разобранной декларации (можно несколько)")
    e.add_argument("--inn", action="append", default=[], help="ИНН застройщика")
    e.add_argument("--cad", action="append", default=[], help="кадастровый номер участка")
    e.add_argument("--number", action="append", default=[], help="номер заключения из декларации")
    e.add_argument("-o", "--out")
    o = sub.add_parser("ocr", help="текст PDF с распознаванием страниц-сканов")
    o.add_argument("pdf")
    o.add_argument("--pages", help="номера страниц через запятую, с 1")
    o.add_argument("--ocr", default="auto", choices=["auto", "always", "never"])
    o.add_argument("-o", "--out")
    o.add_argument("--cache", default=".cache")
    fx = sub.add_parser("fixture", help="сохранить извлечённый текст PDF как фикстуру для тестов")
    fx.add_argument("pdf")
    fx.add_argument("-o", "--out", required=True, help="путь .lines.json.gz")
    fx.add_argument("--cache", default=".cache")
    cy = sub.add_parser("cycle", help="сводка по дому: даты узлов цикла, отрезки, сигналы")
    cy.add_argument("cards", nargs="*", help="номера карточек ЕИСЖС")
    cy.add_argument("--all", action="store_true", help="все карточки из manifest.jsonl")
    cy.add_argument("--data", default="data", help="папка данных: manifest.jsonl, *_manual.json, egrz.json, PDF по карточкам")
    cy.add_argument("--decl-dir", help="готовые JSON деклараций <карточка>_first.json / _last.json (иначе разбор PDF)")
    cy.add_argument("--scheme", help="файл целевой схемы ИСЦ: цели и отклонения по отрезкам")
    cy.add_argument("--online", action="store_true", help="запросить ЕГРЗ, если ответа нет в egrz.json")
    cy.add_argument("--ocr", default="auto", choices=["auto", "never"])
    cy.add_argument("--cache", default=".cache")
    cy.add_argument("-o", "--out")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    if args.cmd == "cycle":
        return _cycle(args, ap)

    if args.cmd == "notice":
        r = parse_notice(args.pdf, ocr=args.ocr, cache_dir=args.cache or None)
        if r["needs_ocr"]:
            print("внимание: скан не распознан — нет Tesseract с моделью rus (см. README)", file=sys.stderr)
        text = json.dumps(r, ensure_ascii=False, indent=2)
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

    if args.cmd == "gpzu":
        from .gpzu import parse_gpzu
        r = parse_gpzu(args.pdf, ocr=args.ocr, cache_dir=args.cache or None)
        if r["source"]["needs_ocr"]:
            print("внимание: страницы-сканы не распознаны — нет Tesseract с моделью rus (см. README)", file=sys.stderr)
        _write(r, args.out, f"{args.pdf}: ГПЗУ={r['is_gpzu']}, № {r['number']}, заявление {r['applied']}, выдача {r['issued']}")
        return 0

    if args.cmd == "egrz":
        from .egrz import conclusions_for_house, house_keys_from_declarations
        decls = []
        for p in args.decl:
            with open(p, encoding="utf-8") as f:
                decls.append(json.load(f))
        keys = house_keys_from_declarations(*decls)
        keys["inns"] = sorted(set(keys["inns"]) | set(args.inn))
        keys["cadastral_numbers"] = sorted(set(keys["cadastral_numbers"]) | set(args.cad))
        keys["decl_numbers"] = sorted(set(keys["decl_numbers"]) | set(args.number))
        if not any(keys.values()):
            ap.error("egrz: нужен --decl или хотя бы один из --inn/--cad/--number")
        r = conclusions_for_house(**keys)
        r["keys"] = keys
        _write(r, args.out, f"ЕГРЗ: заключений {r['n']} (не в декларации {r['n_not_in_decl']}), сетей {len(r['networks'])}")
        return 0

    if args.cmd == "ocr":
        from .ocr import page_texts
        pages = [int(x) for x in args.pages.split(",")] if args.pages else None
        res = page_texts(args.pdf, pages=pages, ocr=args.ocr, cache_dir=args.cache or None)
        text = "".join(f"===== стр. {p['page']} ({p['method']})\n{p['text']}\n" for p in res)
        _write(text, args.out, f"{args.pdf}: страниц {len(res)}, OCR {sum(p['method'] == 'ocr' for p in res)}")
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
