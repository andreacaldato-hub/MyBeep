# MyBeep

A local, clean mirror for **Politecnico di Milano** course materials (supports
multiple degree programs, e.g. *Ingegneria Informatica*). It pulls files from
**WeBeep** (Moodle) or imports them via **WeBeep Sync**, serves a fast local web
UI, and can mirror everything to **Google Drive** with `rclone`.

## Structure

```
MyBeep/
├── config/
│   ├── settings.json            # global settings (server, categories, WeBeep Sync, Google Drive)
│   ├── courses_config.json      # course catalog, professor rankings & download rules
│   └── loader.py                # config loader with env var overrides
├── scraper/
│   ├── auth.py                  # PoliMi/WeBeep SSO login via Playwright & saved session
│   ├── webeep_scraper.py        # course search, academic year filter, professor picker & download
│   ├── syllabus_parser.py       # legacy textbook extraction from syllabi
│   └── book_finder.py           # detects recommended textbooks inside course PDFs + cache
├── web/
│   ├── app.py                   # FastAPI server (UI, API, Noctalia theme, account & Drive restore)
│   ├── webeepsync.py            # local WeBeep Sync bridge integration
│   ├── gdrive.py                # Google Drive OAuth, backup inspection, restore & rclone sync
│   ├── templates/index.html     # Tailwind + Vanilla JS frontend
│   └── static/                  # static assets (app.js, settings.js, custom.css)
├── scripts/
│   ├── generate_demo.py         # generates a demo dataset under data/
│   └── scan_books.py            # CLI textbook scanner (dry-run / --apply)
├── data/                        # degrees.json + Anno_X/Course/Category/* (generated)
├── webeep_downloads/            # WeBeep Sync staging folder (gitignored)
├── exports/                     # local zip archives (gitignored)
├── session/                     # Playwright cookies/storage_state (gitignored)
├── requirements.txt
└── run.py                       # single CLI entry point
```

## Setup

```bash
cd ~/MyBeep
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
```

## Usage

```bash
python run.py --login       # interactive SSO login (saves session to session/state.json)
python run.py --sync        # download enabled courses (picks 1 edition per course)
python run.py --normalize   # offline cleanup of data/ (deduplicate & re-classify files)
python run.py --serve       # start the local web UI at http://127.0.0.1:8000
python run.py --move-folder --year 1 --course Analisi_Matematica_I \
  --from-section Slide_e_Appunti_Lezioni --from-subdir Modulo_1 --to-section Esercitazioni
```

## Configuration

- **`config/settings.json`** — server host/port, folder categories, WeBeep Sync bridge path, and `rclone` tuning options (`remote`, `transfers`, `checkers`, `tpslimit`, `drive_chunk_size`, etc.).
- **`config/courses_config.json`** — courses synced by `run.py --sync` (code, CFU, semester, include/exclude search terms, `preferred_professors`, file size/extension limits). Set `"enabled": false` on any course to skip it.
- **`data/degrees.json`** — degree programs shown in the UI (e.g. *Ingegneria Informatica*).

### Environment Variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `MYBEEP_HOST` | `127.0.0.1` | Web server bind address |
| `MYBEEP_PORT` | `8000` | Web server port |
| `MYBEEP_BRIDGE_CONFIG` | `~/.config/WeBeep Sync/bridge.json` | WeBeep Sync bridge config file |
| `MYBEEP_REMOTE` | `gdrive:MyBeep` | `rclone` remote destination on Google Drive |
| `RCLONE_BIN` | *(auto-detected)* | Explicit path to the `rclone` binary |
| `XDG_STATE_HOME` | `~/.local/state` | Directory for external `rclone` lock & log files |

## How Sync & Textbook Detection Work

- **One edition per course**: skips the current academic year (`current_academic_year`), picks the previous academic year, and selects the highest-ranked professor from `preferred_professors` (handles compound surnames like *De Falco* / *Di Fonzo*; ties go to the edition with more files).
- **Auto self-enrol**: if the chosen Moodle course requires enrolment, MyBeep enrols before downloading and unenrols once done (`download.auto_enrol` / `download.auto_unenrol`). Courses locked behind an enrolment key are skipped cleanly without leaving empty folders.
- **Automatic zip extraction**: downloaded `.zip` archives are unpacked, classified by filename (e.g. `Lez01` → Slides, `Appello...` → Exercises), and deleted afterwards.
- **Textbook detection**: `scraper/book_finder.py` conservatively scans course PDFs for *Bibliografia / Testi consigliati / Libri di testo* sections, separating theory books from exercise books. It runs automatically after WeBeep Sync imports, or manually via:

```bash
.venv/bin/python scripts/scan_books.py            # dry-run
.venv/bin/python scripts/scan_books.py --apply    # update course_info.json
.venv/bin/python scripts/scan_books.py --course Course_Name --force --verbose
```

## Settings, Themes & Multi-User Onboarding

Open the **Settings** modal (gear icon in the sidebar) to configure everything from the browser:

- **Appearance**: switch between Dark / Light mode, pick a UI style (**Noctalia**, **Glass**, **Soft iOS**, or **Classic**), and choose a color palette (**Auto Noctalia** live-synced with `~/.config/noctalia/palettes/wallpaper-theme-sync.json`, **Obsidian Silver**, **Midnight Blue**, or **Warm Graphite**).
- **Google Drive login & smart restore**: connect or switch Google accounts via `rclone` OAuth directly from the UI. MyBeep automatically checks `gdrive:MyBeep` — if an existing backup is found, you can restore all courses (including exam grades, notes, books, and subfolders) in one click; otherwise you start fresh.
- **PoliMi & WeBeep Sync**: sign in with PoliMi credentials (with OTP support) or import your Firefox session, launch WeBeep Sync for CieID login, or disconnect accounts.
- **Fresh start**: reset local `data/Anno_*` folders without touching Google Drive when handing off to a new user.

## Notes

- Professor rankings in `courses_config.json` are just a starting point — update them with your own OPIS picks.
- `session/` stores live login cookies — never commit or share it.
- You can generate a fake dataset in `data/` with `scripts/generate_demo.py` to test the UI before logging in.
