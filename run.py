#!/usr/bin/env python3
"""MyBeep — entrypoint unico: login SSO, sincronizzazione, server locale.

Comandi:
    python run.py --login    # login interattivo SSO PoliMi/WeBeep (Playwright)
    python run.py --sync     # scarica i materiali dei corsi in data/
    python run.py --serve    # avvia il sito su http://localhost:8000
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import (
    COURSES_CONFIG_PATH as CONFIG_PATH,
    DATA_DIR,
    ROOT as _CFG_ROOT,
    SESSION_DIR,
    STATE_PATH,
    STATUS_FILE,
    load_settings,
)


def _natural_key(name: str) -> list:
    """Ordinamento naturale: 'Lezione2' prima di 'Lezione10'."""
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", name)
    ]


def cmd_login(browser: str | None = None, isolated: bool = False) -> None:
    from scraper.auth import interactive_login

    interactive_login(STATE_PATH, browser_name=browser, isolated=isolated)


def cmd_sync() -> int:
    from scraper.webeep_scraper import run_sync

    ok = run_sync(CONFIG_PATH, STATE_PATH, DATA_DIR, STATUS_FILE)
    return 0 if ok else 1


def cmd_serve(host: str, port: int) -> None:
    import uvicorn

    from web.app import app

    uvicorn.run(app, host=host, port=port, reload=False)


def cmd_normalize() -> int:
    """Pulizia solo locale di tutti i corsi in data/ (senza rete)."""
    import datetime

    from scraper.webeep_scraper import CATEGORIES, _natural_key, normalize_course_files

    total_removed = 0
    total_moved = 0
    for year_dir in sorted(DATA_DIR.glob("Anno_*")):
        if not year_dir.is_dir():
            continue
        for course_dir in sorted(year_dir.iterdir()):
            info_file = course_dir / "course_info.json"
            if not info_file.exists():
                continue
            removed, moved = normalize_course_files(course_dir)
            if removed or moved:
                print(
                    f"{course_dir.relative_to(DATA_DIR)}: "
                    f"-{removed} duplicati, {moved} riclassificati"
                )
            total_removed += removed
            total_moved += moved
            # Riscrive il manifest ordinato naturalmente
            try:
                info = json.loads(info_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            files_manifest: dict[str, list[dict]] = {}
            for category in CATEGORIES:
                entries = []
                for path in sorted(
                    (course_dir / category).iterdir(), key=lambda p: _natural_key(p.name)
                ):
                    if path.is_file():
                        entries.append({
                            "name": path.name,
                            "size": path.stat().st_size,
                            "path": str(path.relative_to(course_dir)),
                        })
                files_manifest[category] = entries
            info["files"] = files_manifest
            info["last_normalized"] = datetime.datetime.now().astimezone().isoformat(
                timespec="seconds"
            )
            info_file.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Normalizzazione completata: {total_removed} duplicati rimossi, {total_moved} file spostati")
    return 0


def cmd_move_folder(args: argparse.Namespace) -> int:
    """Sposta una sottocartella (con contenuto) tra macro-categorie di un corso."""
    from fastapi import HTTPException

    from web.app import move_course_subfolder

    # Trova il corso
    year_folder = f"Anno_{args.year}"
    course_dir = DATA_DIR / year_folder / args.course
    if not course_dir.is_dir():
        # Prova match parziale sul nome
        matches = list((DATA_DIR / year_folder).glob(f"*{args.course}*"))
        if len(matches) == 1:
            course_dir = matches[0]
        elif len(matches) > 1:
            print(f"ERRORE: Trovati più corsi corrispondenti a '{args.course}':")
            for m in matches:
                print(f"  - {m.name}")
            return 1
        else:
            print(f"ERRORE: Corso non trovato: {year_folder}/{args.course}")
            return 1

    if not (course_dir / "course_info.json").exists():
        print(f"ERRORE: course_info.json non trovato in {course_dir}")
        return 1

    try:
        result = move_course_subfolder(
            course_dir,
            args.from_section,
            args.from_subdir,
            args.to_section,
            args.to_subdir,
        )
    except HTTPException as exc:
        print(f"ERRORE: {exc.detail}")
        return 1

    if not result.get("moved"):
        print(f"Nessuno spostamento eseguito: {result.get('reason', '')}")
        return 0

    src = result["from"]
    dst = result["to"]
    dst_rel = f"{dst['section']}/{dst['path']}" if dst.get("path") else f"{dst['section']}/{dst['name']}"
    print(f"Spostamento: {src['section']}/{src['subdir']} → {dst_rel}")
    print("Spostamento completato e course_info.json aggiornato.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="MyBeep",
        description="Mirror locale dei materiali WeBeep per Ingegneria Fisica (PoliMi)",
    )
    parser.add_argument(
        "command",
        nargs="?",
        default=None,
        help="login | sync | serve | move-folder (in alternativa alle flag --login/--sync/--serve/--move-folder)",
    )
    parser.add_argument("--login", action="store_true", help="login SSO interattivo su WeBeep")
    parser.add_argument("--sync", action="store_true", help="scarica i materiali dei corsi")
    parser.add_argument("--normalize", action="store_true", help="pulizia locale di data/ (deduplica e riclassifica)")
    parser.add_argument("--serve", action="store_true", help="avvia il sito su http://localhost:8000")
    parser.add_argument("--move-folder", action="store_true", help="sposta una sottocartella tra macro-categorie")
    parser.add_argument("--year", type=int, help="Anno del corso (1-6) per --move-folder")
    parser.add_argument("--course", help="Nome cartella corso (es. 'Analisi_Matematica_I') per --move-folder")
    parser.add_argument("--from-section", help="Sezione sorgente (es. 'Slide_e_Appunti_Lezioni')")
    parser.add_argument("--from-subdir", default="", help="Sottocartella sorgente (es. 'Modulo_1/Appunti')")
    parser.add_argument("--to-section", help="Sezione destinazione (es. 'Esercitazioni')")
    parser.add_argument("--to-subdir", default="", help="Sottocartella destinazione (es. 'Appunti_extra')")
    parser.add_argument("--browser", choices=["firefox", "chromium", "webkit"], default=None, help="Browser Playwright (default da settings.json: firefox)")
    parser.add_argument("--isolated", action="store_true", help="Usa un profilo browser vuoto isolato invece del tuo Firefox")
    server_cfg = load_settings().get("server", {})
    parser.add_argument("--port", type=int, default=int(server_cfg.get("port", 8000)))
    parser.add_argument("--host", default=str(server_cfg.get("host", "127.0.0.1")))
    args = parser.parse_args()

    if args.login:
        cmd = "login"
    elif args.sync:
        cmd = "sync"
    elif args.normalize:
        cmd = "normalize"
    elif args.move_folder:
        cmd = "move-folder"
    elif args.serve:
        cmd = "serve"
    else:
        cmd = (args.command or "serve").strip().lstrip("-").lower()

    if args.browser:
        os.environ["MYBEEP_BROWSER"] = args.browser

    if cmd in ("h", "help"):
        parser.print_help()
        return
    if cmd == "login":
        cmd_login(args.browser, isolated=args.isolated)
    elif cmd == "sync":
        sys.exit(cmd_sync())
    elif cmd == "normalize":
        sys.exit(cmd_normalize())
    elif cmd == "move-folder":
        if not all([args.year, args.course, args.from_section, args.to_section]):
            parser.error("--move-folder richiede --year, --course, --from-section, --to-section")
        sys.exit(cmd_move_folder(args))
    elif cmd == "serve":
        cmd_serve(args.host, args.port)
    else:
        parser.error(f"comando sconosciuto: {args.command}")


if __name__ == "__main__":
    main()
