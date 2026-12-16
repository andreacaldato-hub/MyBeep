#!/usr/bin/env python3
"""Cerca i libri consigliati nei PDF dei corsi e aggiorna course_info.json.

Senza --apply fa solo una prova e stampa cosa troverebbe.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scraper.book_finder import scan_course  # noqa: E402

DATA_DIR = ROOT / "data"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="scrive course_info.json")
    parser.add_argument("--force", action="store_true", help="ignora la cache e rilegge i PDF")
    parser.add_argument("--reset-ignored", action="store_true", help="ripristina i libri auto eliminati")
    parser.add_argument("--course", help="limita a un corso (parte del percorso)")
    parser.add_argument("--verbose", action="store_true", help="stampa tutti i libri trovati")
    args = parser.parse_args()

    total_courses = 0
    total_books = 0
    total_sources = 0
    for info_file in sorted(DATA_DIR.glob("Anno_*/*/course_info.json")):
        if args.course and args.course.casefold() not in str(info_file).casefold():
            continue
        try:
            info = json.loads(info_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"!! {info_file}: {exc}")
            continue
        total_courses += 1
        updated = scan_course(
            info_file.parent,
            info,
            force=args.force,
            reset_ignored=args.reset_ignored,
        )
        books = updated.get("books") if isinstance(updated.get("books"), dict) else {}
        count = sum(len(books.get(category) or []) for category in ("theory", "practice"))
        sources = updated.get("book_sources") or []
        total_books += count
        total_sources += len(sources)
        scan = updated.get("book_scan") if isinstance(updated.get("book_scan"), dict) else {}
        print(
            f"{info_file.parent.relative_to(DATA_DIR)}: "
            f"{count} libri, {len(sources)} fonti, {scan.get('scanned', 0)} PDF letti"
        )
        if args.verbose:
            for category in ("theory", "practice"):
                for book in books.get(category) or []:
                    print(
                        f"   [{category}] {book.get('title') or '?'}"
                        f" — {book.get('author') or 'autore n/d'}"
                    )
        if args.apply:
            info_file.write_text(
                json.dumps(updated, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    print(
        f"\nTotale: {total_courses} corsi, {total_books} libri, {total_sources} fonti"
        + ("" if args.apply else " (prova: nessun file scritto)")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
