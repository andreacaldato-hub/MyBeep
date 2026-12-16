"""Server FastAPI di MyBeep: UI, API metadati, file locali e gestione."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from config import (
    CATEGORIES,
    DATA_DIR,
    DEFAULT_DEGREE,
    DEGREES_FILE,
    LOG_FILE,
    ROOT,
    STATUS_FILE,
    get_default_academic_year,
)
from scraper.book_finder import book_key, scan_course
from web import gdrive, notewise_zip, polimi_recordings, webeepsync

WEB_DIR = Path(__file__).resolve().parent

app = FastAPI(title="MyBeep", version="1.2.0")
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
templates = Jinja2Templates(directory=WEB_DIR / "templates")

_sync_process = None


@app.middleware("http")
async def cache_and_invalidate_middleware(request: Request, call_next):
    """Cache intelligente: versioned static assets istantanei, ETag su /api/courses, invalidazione automatica su scritture."""
    response = await call_next(request)
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        invalidate_courses_cache()
    path = request.url.path
    if path.startswith("/static/") and request.url.query:
        response.headers["Cache-Control"] = "public, max-age=86400"
    elif path == "/api/courses":
        response.headers.setdefault("Cache-Control", "no-cache")
    elif path == "/" or path.startswith(("/static/", "/api/")):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


def _natural_key(name: str) -> list:
    """Ordinamento naturale: 'Lezione2' prima di 'Lezione10'."""
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", name)
    ]


_REVISION_CACHE: dict[str, float | str] = {"at": 0.0, "value": ""}
_REVISION_TTL = 1.5
_COURSES_CACHE: dict[str, object] = {"rev": "", "courses": None, "json_bytes": None}
_REVISION_SKIP_NAMES = {
    "sync_status.json",
    "sync_log.txt",
    "webeepsync_state.json",
    "gdrive_sync_status.json",
    "gdrive_sync_log.txt",
}


def invalidate_courses_cache() -> None:
    _REVISION_CACHE["at"] = 0.0
    _COURSES_CACHE["rev"] = ""
    _COURSES_CACHE["courses"] = None
    _COURSES_CACHE["json_bytes"] = None


def _scan_dir_digest(dir_path: Path, rel_prefix: str, digest: "hashlib._Hash") -> None:
    try:
        entries = sorted(os.scandir(dir_path), key=lambda e: e.name)
    except OSError:
        return
    subdirs: list[tuple[Path, str]] = []
    for entry in entries:
        name = entry.name
        if name.startswith(".") or name in _REVISION_SKIP_NAMES:
            continue
        rel = f"{rel_prefix}/{name}" if rel_prefix else name
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if entry.is_dir(follow_symlinks=False):
            digest.update(f"D|{rel}|{st.st_mtime_ns}\n".encode("utf-8", "surrogateescape"))
            subdirs.append((Path(entry.path), rel))
        else:
            digest.update(f"F|{rel}|{st.st_size}|{st.st_mtime_ns}\n".encode("utf-8", "surrogateescape"))
    for sub_path, sub_rel in subdirs:
        _scan_dir_digest(sub_path, sub_rel, digest)


def data_revision() -> str:
    """Impronta leggera di data/ (scandir veloce + cache TTL) per aggiornare le UI."""
    now = time.monotonic()
    cached_value = str(_REVISION_CACHE.get("value") or "")
    cached_at = float(_REVISION_CACHE.get("at") or 0)
    if cached_value and now - cached_at < _REVISION_TTL:
        return cached_value

    digest = hashlib.blake2b(digest_size=16)
    if DATA_DIR.exists():
        try:
            root_st = DATA_DIR.stat()
            digest.update(f"D|.|{root_st.st_mtime_ns}\n".encode("utf-8"))
        except OSError:
            pass
        _scan_dir_digest(DATA_DIR, "", digest)

    value = digest.hexdigest()
    _REVISION_CACHE["at"] = now
    _REVISION_CACHE["value"] = value
    return value


def _slugify(name: str) -> str:
    decomposed = unicodedata.normalize("NFKD", name)
    ascii_name = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    slug = re.sub(r"[^A-Za-z0-9]+", "_", ascii_name).strip("_")
    return slug or "corso"


def _sanitize_filename(name: str) -> str:
    name = Path(name or "").name.strip()
    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    name = re.sub(r"\s+", " ", name).strip()
    if not name or name.startswith("."):
        raise HTTPException(status_code=400, detail="Nome file non valido")
    return name[:200]


def _sanitize_section(name: str) -> str:
    name = (name or "").strip()
    name = re.sub(r'[\\/:*?"<>|]', "_", name).strip()
    if not name or name.startswith(".") or name.startswith(".tmp"):
        raise HTTPException(status_code=400, detail="Nome sezione non valido")
    return name[:80]


def read_status() -> dict:
    if STATUS_FILE.exists():
        data = None
        try:
            data = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = None
        if data is not None:
            return data
    return {"status": "idle", "message": "Nessuna sincronizzazione eseguita"}


def write_status(data: dict) -> None:
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATUS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_degrees() -> list[dict]:
    if DEGREES_FILE.exists():
        try:
            items = json.loads(DEGREES_FILE.read_text(encoding="utf-8"))
            if items:
                return items
        except json.JSONDecodeError:
            pass
    default = [{"id": "ingegneria-fisica", "name": DEFAULT_DEGREE}]
    save_degrees(default)
    return default


def save_degrees(items: list[dict]) -> None:
    DEGREES_FILE.parent.mkdir(parents=True, exist_ok=True)
    DEGREES_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def resolve_course_folder(year_folder: str, folder_name: str) -> Path:
    folder = (DATA_DIR / year_folder / folder_name).resolve()
    if not folder.is_relative_to(DATA_DIR.resolve()):
        raise HTTPException(status_code=404, detail="Percorso non consentito")
    if not folder.is_dir():
        raise HTTPException(status_code=404, detail="Corso non trovato")
    return folder


def read_course_info(folder: Path) -> dict:
    info_file = folder / "course_info.json"
    if not info_file.exists():
        raise HTTPException(status_code=404, detail="course_info.json non trovato")
    try:
        return json.loads(info_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="course_info.json non valido") from None


def write_course_info(folder: Path, info: dict) -> None:
    (folder / "course_info.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
    )


BOOK_FIELDS = ("title", "author", "note", "source", "raw", "origin", "file", "url")
BOOK_FILES_DIR = "Libri"
BOOK_SUBDIRS = {"theory": "Teoria", "practice": "Esercizi"}


def _validate_book_category(raw: object) -> str:
    cat = str(raw or "").strip().lower()
    if cat not in BOOK_SUBDIRS:
        raise HTTPException(status_code=400, detail="Categoria libri non valida (theory/practice)")
    return cat


VALID_EXAM_STATUSES = ("in_corso", "superato")
VALID_EXAM_GRADES = frozenset({str(n) for n in range(18, 31)} | {"30L", "Idoneo"})


def _normalize_exam_status(value: object, *, strict: bool = False) -> str:
    raw = str(value or "").strip().lower().replace(" ", "_")
    if not raw:
        return "in_corso"
    if raw in ("superato", "passato", "passed"):
        return "superato"
    if raw in ("in_corso", "incorso", "in_progress", "attivo"):
        return "in_corso"
    if strict:
        raise HTTPException(status_code=400, detail="Stato esame non valido (in_corso/superato)")
    return "in_corso"


def _normalize_exam_grade(value: object, *, strict: bool = False) -> str | None:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    low = raw.lower()
    if low in ("30l", "30 l", "30 e lode", "30 lode", "30+lode", "30/30l", "30 cum laude"):
        return "30L"
    if low in ("idoneo", "idonea", "idoneita", "idoneità", "pass"):
        return "Idoneo"
    if raw.isdigit() and 18 <= int(raw) <= 30:
        return str(int(raw))
    if strict:
        raise HTTPException(
            status_code=400,
            detail="Voto non valido (usa un valore tra 18 e 30, 30L oppure Idoneo)",
        )
    return None


def _book_title_from_filename(filename: str) -> str:
    stem = Path(filename).stem
    title = re.sub(r"[_]+", " ", stem)
    title = re.sub(r"\s+", " ", title).strip()
    return title or filename


def _unique_file_target(target_dir: Path, filename: str) -> Path:
    target = target_dir / filename
    index = 2
    stem, ext = Path(filename).stem, Path(filename).suffix
    while target.exists():
        target = target_dir / f"{stem} ({index}){ext}"
        index += 1
    return target


def _normalize_book(value: object) -> dict | None:
    """Normalizza un libro; accetta anche la vecchia forma a stringa."""
    if isinstance(value, str):
        value = {"title": value}
    if not isinstance(value, dict):
        return None
    book: dict[str, str | None] = {}
    for field in BOOK_FIELDS:
        raw = value.get(field)
        if raw is None:
            book[field] = None
        else:
            text = str(raw).strip()
            book[field] = text or None
    if not any(book.get(field) for field in ("title", "author", "note", "raw", "file", "url")):
        return None
    return book


def normalize_books(value: object) -> dict[str, list[dict]]:
    """Converte la vecchia struttura {theory: {...}} in liste di libri."""
    result: dict[str, list[dict]] = {"theory": [], "practice": []}
    if not isinstance(value, dict):
        return result
    for category in ("theory", "practice"):
        raw = value.get(category)
        candidates = raw if isinstance(raw, list) else [raw]
        for candidate in candidates:
            book = _normalize_book(candidate)
            if book is not None:
                result[category].append(book)
    return result


def _enrich_books_with_files(
    folder: Path, year_folder: str, books: dict[str, list[dict]]
) -> tuple[dict[str, list[dict]], int]:
    """Arricchisce i libri con metadati dei file locali e rileva file in Libri/."""
    folder_resolved = folder.resolve()
    seen_rel: set[str] = set()
    enriched: dict[str, list[dict]] = {"theory": [], "practice": []}

    for category in ("theory", "practice"):
        for raw_book in books.get(category, []):
            item = dict(raw_book)
            rel_file = item.get("file")
            if rel_file:
                candidate = (folder / rel_file).resolve()
                if candidate.is_relative_to(folder_resolved) and candidate.is_file():
                    rel_posix = candidate.relative_to(folder_resolved).as_posix()
                    item["file"] = rel_posix
                    item["file_name"] = candidate.name
                    item["file_size"] = candidate.stat().st_size
                    item["file_path"] = f"{year_folder}/{folder.name}/{rel_posix}"
                    seen_rel.add(rel_posix)
                else:
                    item["file"] = None
            enriched[category].append(item)

    book_disk_count = 0
    for category, subdir_name in BOOK_SUBDIRS.items():
        book_dir = folder / BOOK_FILES_DIR / subdir_name
        if not book_dir.is_dir():
            continue
        disk_files = sorted(
            (p for p in book_dir.rglob("*") if p.is_file() and not p.name.startswith(".")),
            key=lambda p: _natural_key(p.name),
        )
        book_disk_count += len(disk_files)
        for path in disk_files:
            rel_posix = path.resolve().relative_to(folder_resolved).as_posix()
            if rel_posix in seen_rel:
                continue
            seen_rel.add(rel_posix)
            enriched[category].append({
                "title": _book_title_from_filename(path.name),
                "author": None,
                "note": None,
                "source": None,
                "raw": None,
                "origin": "file",
                "file": rel_posix,
                "url": None,
                "file_name": path.name,
                "file_size": path.stat().st_size,
                "file_path": f"{year_folder}/{folder.name}/{rel_posix}",
                "disk_only": True,
            })

    return enriched, book_disk_count


def count_local_courses() -> int:
    """Conteggio istantaneo dei corsi locali senza scansionare tutti i PDF."""
    if not DATA_DIR.exists():
        return 0
    return sum(1 for _ in DATA_DIR.glob("Anno_*/*/course_info.json"))


def load_courses() -> list[dict]:
    """Scansiona data/ e ritorna i metadati completi di tutti i corsi (con cache su data_revision)."""
    rev = data_revision()
    if _COURSES_CACHE["rev"] == rev and _COURSES_CACHE["courses"] is not None:
        return _COURSES_CACHE["courses"]  # type: ignore[return-value]

    courses: list[dict] = []
    if not DATA_DIR.exists():
        _COURSES_CACHE["rev"] = rev
        _COURSES_CACHE["courses"] = courses
        _COURSES_CACHE["json_bytes"] = b"[]"
        return courses
    for year_dir in sorted(DATA_DIR.glob("Anno_*")):
        if not year_dir.is_dir():
            continue
        year_folder = year_dir.name
        try:
            year_index = int(year_folder.split("_", 1)[1])
        except ValueError:
            continue
        for info_file in sorted(year_dir.glob("*/course_info.json")):
            try:
                info = json.loads(info_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            folder = info_file.parent
            sections = [
                s for s in (info.get("categories") or list(CATEGORIES)) if s != BOOK_FILES_DIR
            ]
            files: dict[str, list[dict]] = {}
            subfolders: dict[str, list[str]] = {}
            for child in sorted(folder.iterdir()):
                if not child.is_dir() or child.name.startswith(".") or child.name == BOOK_FILES_DIR:
                    continue
                section = child.name
                if section not in sections:
                    sections.append(section)
                entries: list[dict] = []
                subs: list[str] = []
                for path in child.rglob("*"):
                    if path.name.startswith("."):
                        continue
                    if path.is_dir():
                        if path != child:
                            subs.append(str(path.relative_to(child)))
                    elif path.is_file():
                        rel = path.relative_to(child)
                        subdir = "" if str(rel.parent) == "." else str(rel.parent)
                        entries.append({
                            "name": path.name,
                            "size": path.stat().st_size,
                            "path": f"{year_folder}/{folder.name}/{section}/{rel}",
                            "subdir": subdir,
                        })
                entries.sort(
                    key=lambda e: (_natural_key(e["subdir"]), _natural_key(e["name"]))
                )
                files[section] = entries
                subfolders[section] = sorted(subs, key=_natural_key)
            name = info.get("display_name") or info.get("name") or folder.name
            raw_scan = info.get("book_scan") if isinstance(info.get("book_scan"), dict) else {}
            book_sources = info.get("book_sources") if isinstance(info.get("book_sources"), list) else []
            enriched_books, book_disk_count = _enrich_books_with_files(
                folder, year_folder, normalize_books(info.get("books"))
            )
            exam_status = _normalize_exam_status(info.get("exam_status"))
            exam_grade = (
                _normalize_exam_grade(info.get("exam_grade"))
                if exam_status == "superato"
                else None
            )
            courses.append({
                **info,
                "name": info.get("name") or name,
                "title": name,
                "exam_status": exam_status,
                "exam_grade": exam_grade,
                "books": enriched_books,
                "book_sources": book_sources[:12],
                "book_scan": {
                    "last_scan": raw_scan.get("last_scan"),
                    "ignored_count": len(raw_scan.get("ignored") or []),
                    "scanned_files": len(raw_scan.get("files") or {}),
                },
                "year_index": year_index,
                "year_folder": year_folder,
                "folder_name": folder.name,
                "degree": info.get("degree") or DEFAULT_DEGREE,
                "custom": bool(info.get("custom")),
                "sections": sections,
                "files": files,
                "subfolders": subfolders,
                "file_count": sum(len(v) for v in files.values()) + book_disk_count,
            })
    courses.sort(key=lambda c: (c.get("year_index", 99), c.get("title", "").lower()))
    _COURSES_CACHE["rev"] = rev
    _COURSES_CACHE["courses"] = courses
    _COURSES_CACHE["json_bytes"] = json.dumps(courses, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return courses


def find_course(year_folder: str, folder_name: str) -> dict | None:
    for course in load_courses():
        if course["year_folder"] == year_folder and course["folder_name"] == folder_name:
            return course
    return None


def resolve_data_path(rel: str) -> Path:
    """Risolve un path relativo a data/ impedendo il path traversal."""
    path = (DATA_DIR / rel).resolve()
    if not path.is_relative_to(DATA_DIR.resolve()):
        raise HTTPException(status_code=404, detail="Percorso non consentito")
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail="File non trovato")
    return path


_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_NOCTALIA_PALETTE_FILE = Path.home() / ".config" / "noctalia" / "palettes" / "wallpaper-theme-sync.json"
_NOCTALIA_DEFAULTS: dict[str, str] = {
    "surface": "#0d0c0c",
    "surface_container": "#1c1e22",
    "tertiary": "#343842",
    "outline_variant": "#43474e",
    "on_surface": "#d8dae0",
    "on_surface_variant": "#9fa0a5",
    "primary": "#a8aeb8",
    "on_primary": "#111318",
    "secondary": "#e4e6eb",
    "on_secondary": "#111318",
    "error": "#c86d6d",
    "on_error": "#f5f5f7",
    "hover": "#343842",
    "on_hover": "#f5f5f7",
}


def _load_noctalia_palette() -> dict[str, str]:
    palette = dict(_NOCTALIA_DEFAULTS)
    try:
        raw = json.loads(_NOCTALIA_PALETTE_FILE.read_text(encoding="utf-8"))
        dark = raw.get("dark") if isinstance(raw, dict) else None
        if isinstance(dark, dict):
            for key in palette:
                val = dark.get(key)
                if isinstance(val, str) and _HEX_COLOR_RE.match(val):
                    palette[key] = val
    except Exception:
        pass
    return palette


@app.get("/api/noctalia-theme.css")
def api_noctalia_theme_css() -> Response:
    p = _load_noctalia_palette()
    css = (
        ":root {\n"
        f"  --noc-surface: {p['surface']};\n"
        f"  --noc-surface-container: {p['surface_container']};\n"
        f"  --noc-tertiary: {p['tertiary']};\n"
        f"  --noc-outline: {p['outline_variant']};\n"
        f"  --noc-fg: {p['on_surface']};\n"
        f"  --noc-fg-muted: {p['on_surface_variant']};\n"
        f"  --noc-primary: {p['primary']};\n"
        f"  --noc-on-primary: {p['on_primary']};\n"
        f"  --noc-secondary: {p['secondary']};\n"
        f"  --noc-on-secondary: {p['on_secondary']};\n"
        f"  --noc-error: {p['error']};\n"
        f"  --noc-on-error: {p['on_error']};\n"
        f"  --noc-hover: {p['hover']};\n"
        f"  --noc-on-hover: {p['on_hover']};\n"
        "}\n"
    )
    return Response(content=css, media_type="text/css", headers={"Cache-Control": "no-store"})


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request=request, name="index.html", context={})


# ---------------- API lettura ----------------

@app.get("/api/revision")
def api_revision() -> dict:
    return {"revision": data_revision()}


@app.get("/api/courses")
def api_courses(request: Request) -> Response:
    load_courses()
    rev = str(_COURSES_CACHE.get("rev") or "")
    etag = f'"{rev}"'
    if rev and request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "no-cache"})
    payload = _COURSES_CACHE.get("json_bytes")
    if not isinstance(payload, bytes):
        payload = json.dumps(load_courses(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return Response(
        content=payload,
        media_type="application/json",
        headers={"ETag": etag, "Cache-Control": "no-cache"},
    )


@app.get("/api/courses/{year_folder}/{folder_name}")
def api_course(year_folder: str, folder_name: str) -> dict:
    course = find_course(year_folder, folder_name)
    if course is None:
        raise HTTPException(status_code=404, detail="Corso non trovato")
    return course


@app.get("/api/degrees")
def api_degrees() -> list[dict]:
    return load_degrees()


@app.post("/api/degrees")
def api_add_degree(body: dict) -> list[dict]:
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Nome percorso mancante")
    items = load_degrees()
    if any(item["name"].lower() == name.lower() for item in items):
        return items
    slug = _slugify(name)
    base = slug
    index = 2
    while any(item["id"] == slug for item in items):
        slug = f"{base}_{index}"
        index += 1
    items.append({"id": slug, "name": name})
    save_degrees(items)
    return items


@app.post("/api/degrees/{degree_id}/rename")
def api_rename_degree(degree_id: str, body: dict) -> dict:
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Nome percorso mancante")
    items = load_degrees()
    target = next((item for item in items if item["id"] == degree_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Percorso non trovato")
    if any(item["id"] != degree_id and item["name"].lower() == name.lower() for item in items):
        raise HTTPException(status_code=409, detail="Esiste già un percorso con questo nome")
    old_name = target["name"]
    target["name"] = name
    save_degrees(items)
    # Aggiorna tutti i corsi che appartenevano al percorso rinominato.
    updated = 0
    for info_file in DATA_DIR.glob("Anno_*/**/course_info.json"):
        try:
            info = json.loads(info_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if (info.get("degree") or DEFAULT_DEGREE) == old_name:
            info["degree"] = name
            info_file.write_text(
                json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            updated += 1
    return {"renamed": True, "id": degree_id, "name": name, "courses_updated": updated}


@app.post("/api/degrees/{degree_id}/delete")
def api_delete_degree(degree_id: str) -> dict:
    items = load_degrees()
    target = next((item for item in items if item["id"] == degree_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Percorso non trovato")
    name = target["name"]
    in_use = 0
    for info_file in DATA_DIR.glob("Anno_*/**/course_info.json"):
        try:
            info = json.loads(info_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if (info.get("degree") or DEFAULT_DEGREE) == name:
            in_use += 1
    if in_use:
        raise HTTPException(
            status_code=409,
            detail=f"Il percorso contiene {in_use} corsi: spostali o eliminali prima.",
        )
    if len(items) <= 1:
        raise HTTPException(status_code=400, detail="Deve restare almeno un percorso di studi")
    items = [item for item in items if item["id"] != degree_id]
    save_degrees(items)
    return {"deleted": True}


# ---------------- Gestione corsi ----------------

@app.post("/api/courses/add")
def api_add_course(body: dict) -> dict:
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Nome corso mancante")
    try:
        year_index = int(body.get("year_index") or 1)
    except ValueError:
        raise HTTPException(status_code=400, detail="Anno non valido") from None
    if year_index < 1 or year_index > 6:
        raise HTTPException(status_code=400, detail="Anno non valido (1-6)")
    year_dir = DATA_DIR / f"Anno_{year_index}"
    year_dir.mkdir(parents=True, exist_ok=True)
    slug = _slugify(name)
    folder = year_dir / slug
    index = 2
    while folder.exists():
        folder = year_dir / f"{slug}_{index}"
        index += 1
    for category in CATEGORIES:
        (folder / category).mkdir(parents=True, exist_ok=True)
    exam_status = _normalize_exam_status(body.get("exam_status"), strict=True)
    exam_grade = (
        _normalize_exam_grade(body.get("exam_grade"), strict=True)
        if exam_status == "superato"
        else None
    )
    webeep_rec_url = ""
    raw_webeep_rec = str(body.get("webeep_recordings_url") or "").strip()
    if raw_webeep_rec:
        try:
            webeep_rec_url = polimi_recordings.normalize_webeep_url(raw_webeep_rec)
        except polimi_recordings.PolimiRecordingsError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    info = {
        "name": name,
        "display_name": name,
        "year_index": year_index,
        "year_label": f"{year_index}° Anno",
        "type": (body.get("type") or "obbligatorio").strip() or "obbligatorio",
        "academic_year": (body.get("academic_year") or get_default_academic_year()).strip(),
        "teacher": (body.get("teacher") or "").strip(),
        "degree": (body.get("degree") or DEFAULT_DEGREE).strip(),
        "exam_status": exam_status,
        "exam_grade": exam_grade,
        "books": {"theory": [], "practice": []},
        "textbook_pdf": None,
        "links": [],
        "categories": list(CATEGORIES),
        "notes": "",
        "webeep_recordings_url": webeep_rec_url,
        "last_sync": None,
        "custom": True,
        "files": {},
    }
    write_course_info(folder, info)
    return {
        "year_folder": year_dir.name,
        "folder_name": folder.name,
        "created": True,
    }


@app.post("/api/courses/{year_folder}/{folder_name}/update")
def api_update_course(year_folder: str, folder_name: str, body: dict) -> dict:
    folder = resolve_course_folder(year_folder, folder_name)
    info = read_course_info(folder)
    if "name" in body and body["name"]:
        new_name = str(body["name"]).strip()
        if new_name:
            info["display_name"] = new_name
            if info.get("custom"):
                info["name"] = new_name
    for field in ("teacher", "academic_year", "degree", "type", "notes"):
        if field in body:
            info[field] = str(body[field]).strip()
    if "webeep_recordings_url" in body:
        raw_webeep_rec = str(body.get("webeep_recordings_url") or "").strip()
        if raw_webeep_rec:
            try:
                info["webeep_recordings_url"] = polimi_recordings.normalize_webeep_url(raw_webeep_rec)
            except polimi_recordings.PolimiRecordingsError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from None
        else:
            info.pop("webeep_recordings_url", None)
    if "exam_status" in body or "exam_grade" in body:
        current_status = _normalize_exam_status(info.get("exam_status"))
        new_status = (
            _normalize_exam_status(body.get("exam_status"), strict=True)
            if "exam_status" in body
            else current_status
        )
        info["exam_status"] = new_status
        if new_status != "superato":
            info["exam_grade"] = None
        elif "exam_grade" in body:
            info["exam_grade"] = _normalize_exam_grade(body.get("exam_grade"), strict=True)
        else:
            info["exam_grade"] = _normalize_exam_grade(info.get("exam_grade"))
    if "books" in body:
        old_books = normalize_books(info.get("books"))
        new_books = normalize_books(body.get("books"))
        old_auto_keys = {
            book_key(book)
            for category in ("theory", "practice")
            for book in old_books.get(category, [])
            if book.get("origin") == "auto"
        }
        new_keys = {
            book_key(book)
            for category in ("theory", "practice")
            for book in new_books.get(category, [])
        }
        scan = info.get("book_scan") if isinstance(info.get("book_scan"), dict) else {}
        ignored = set(scan.get("ignored") or [])
        ignored.update(old_auto_keys - new_keys)
        # Se l'utente modifica un libro automatico, il nuovo testo diventa
        # manuale; la chiave vecchia resta ignorata per non farlo riapparire.
        for category in ("theory", "practice"):
            for book in new_books.get(category, []):
                if book.get("origin") == "auto" and book_key(book) not in old_auto_keys:
                    book.pop("origin", None)
        info["books"] = new_books
        scan["ignored"] = sorted(ignored)
        info["book_scan"] = scan
    target_year_folder = year_folder
    if "year_index" in body and body["year_index"] is not None and str(body["year_index"]).strip() != "":
        try:
            new_year = int(body["year_index"])
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Anno non valido") from None
        if new_year < 1 or new_year > 6:
            raise HTTPException(status_code=400, detail="Anno non valido (1-6)")
        info["year_index"] = new_year
        info["year_label"] = f"{new_year}° Anno"
        target_year_folder = f"Anno_{new_year}"
    write_course_info(folder, info)

    new_year_folder = year_folder
    new_folder_name = folder.name
    if target_year_folder != year_folder:
        target_year_dir = DATA_DIR / target_year_folder
        target_year_dir.mkdir(parents=True, exist_ok=True)
        dest = target_year_dir / folder.name
        index = 2
        while dest.exists():
            dest = target_year_dir / f"{folder.name}_{index}"
            index += 1
        shutil.move(str(folder), str(dest))
        new_year_folder = target_year_folder
        new_folder_name = dest.name

    return {
        "updated": True,
        "year_folder": new_year_folder,
        "folder_name": new_folder_name,
        "moved_year": new_year_folder != year_folder,
    }


@app.post("/api/courses/{year_folder}/{folder_name}/scan-books")
def api_scan_books(year_folder: str, folder_name: str, body: dict | None = None) -> dict:
    """Cerca i libri consigliati nei PDF del corso (con cache per file)."""
    folder = resolve_course_folder(year_folder, folder_name)
    info = read_course_info(folder)
    body = body or {}
    updated = scan_course(
        folder,
        info,
        force=bool(body.get("force")),
        reset_ignored=bool(body.get("reset_ignored")),
    )
    write_course_info(folder, updated)
    scan = updated.get("book_scan") if isinstance(updated.get("book_scan"), dict) else {}
    books = updated.get("books") if isinstance(updated.get("books"), dict) else {}
    found = sum(len(books.get(category) or []) for category in ("theory", "practice"))
    return {
        "books": books,
        "sources": updated.get("book_sources") or [],
        "scanned": scan.get("scanned", 0),
        "found": found,
        "ignored": len(scan.get("ignored") or []),
    }


@app.post("/api/courses/{year_folder}/{folder_name}/rename")
def api_rename_course(year_folder: str, folder_name: str, body: dict) -> dict:
    return api_update_course(year_folder, folder_name, {"name": body.get("name", "")})


@app.delete("/api/courses/{year_folder}/{folder_name}")
def api_delete_course(year_folder: str, folder_name: str) -> dict:
    folder = resolve_course_folder(year_folder, folder_name)
    shutil.rmtree(folder, ignore_errors=True)
    return {"deleted": True}


# ---------------- Gestione sezioni ----------------

@app.post("/api/courses/{year_folder}/{folder_name}/sections")
def api_add_section(year_folder: str, folder_name: str, body: dict) -> dict:
    name = _sanitize_section(body.get("name") or "")
    if name.casefold() == BOOK_FILES_DIR.casefold():
        raise HTTPException(status_code=400, detail="Il nome 'Libri' è riservato alle sezioni libri.")
    folder = resolve_course_folder(year_folder, folder_name)
    section_dir = folder / name
    if section_dir.exists():
        raise HTTPException(status_code=409, detail="La sezione esiste già")
    section_dir.mkdir(parents=True, exist_ok=True)
    info = read_course_info(folder)
    categories = list(info.get("categories") or list(CATEGORIES))
    if name not in categories:
        categories.append(name)
        info["categories"] = categories
        write_course_info(folder, info)
    return {"added": True, "section": name}


@app.post("/api/courses/{year_folder}/{folder_name}/sections/{section_name}/delete")
def api_delete_section(year_folder: str, folder_name: str, section_name: str, body: dict) -> dict:
    folder = resolve_course_folder(year_folder, folder_name)
    section_dir = (folder / section_name).resolve()
    if not section_dir.is_relative_to(folder.resolve()) or not section_dir.is_dir():
        raise HTTPException(status_code=404, detail="Sezione non trovata")
    file_count = sum(1 for p in section_dir.iterdir() if p.is_file())
    if file_count and not body.get("force"):
        raise HTTPException(
            status_code=409,
            detail=f"La sezione contiene {file_count} file. Conferma la cancellazione.",
        )
    shutil.rmtree(section_dir, ignore_errors=True)
    info = read_course_info(folder)
    categories = [c for c in (info.get("categories") or []) if c != section_name]
    info["categories"] = categories
    write_course_info(folder, info)
    return {"deleted": True}


# ---------------- Gestione file e sottocartelle ----------------

def _resolve_dir(folder: Path, section: str, subdir: str = "", create: bool = False) -> Path:
    """Risolve una directory di sezione (+ eventuale sottocartella) con guardie."""
    section_name = _sanitize_section(section)
    base = (folder / section_name).resolve()
    if not base.is_relative_to(folder.resolve()) or not base.is_dir():
        raise HTTPException(status_code=404, detail="Sezione non trovata")
    if subdir:
        for segment in str(subdir).split("/"):
            segment = _sanitize_section(segment)
            if not segment:
                continue
            base = (base / segment).resolve()
            if not base.is_relative_to(folder.resolve()):
                raise HTTPException(status_code=400, detail="Sottocartella non valida")
    if create:
        base.mkdir(parents=True, exist_ok=True)
    return base


@app.post("/api/courses/{year_folder}/{folder_name}/files/upload")
async def api_upload_files(
    year_folder: str,
    folder_name: str,
    section: str,
    subdir: str = "",
    files: list[UploadFile] = File(...),
) -> dict:
    folder = resolve_course_folder(year_folder, folder_name)
    target_dir = _resolve_dir(folder, section, subdir, create=True)
    uploaded: list[str] = []
    for upload in files:
        try:
            filename = _sanitize_filename(upload.filename or "")
        except HTTPException:
            continue
        target = target_dir / filename
        index = 2
        stem, ext = Path(filename).stem, Path(filename).suffix
        while target.exists():
            target = target_dir / f"{stem} ({index}){ext}"
            index += 1
        content = await upload.read()
        target.write_bytes(content)
        rel = str(target.relative_to(folder))
        uploaded.append({"name": target.name, "subdir": subdir, "path": rel})
    return {"uploaded": uploaded}


@app.post("/api/courses/{year_folder}/{folder_name}/files/move")
def api_move_file(year_folder: str, folder_name: str, body: dict) -> dict:
    section = _sanitize_section(body.get("section") or "")
    subdir = str(body.get("subdir") or "")
    filename = _sanitize_filename(body.get("filename") or "")
    folder = resolve_course_folder(year_folder, folder_name)
    source_dir = _resolve_dir(folder, section, subdir)
    source = (source_dir / filename).resolve()
    if not source.is_relative_to(folder.resolve()) or not source.is_file():
        raise HTTPException(status_code=404, detail="File non trovato")

    raw_book_cat = body.get("target_book_category")
    if raw_book_cat:
        book_cat = _validate_book_category(raw_book_cat)
        target_dir = folder / BOOK_FILES_DIR / BOOK_SUBDIRS[book_cat]
        target_dir.mkdir(parents=True, exist_ok=True)
        target = _unique_file_target(target_dir, filename)
        source.rename(target)
        rel = target.resolve().relative_to(folder.resolve()).as_posix()
        info = read_course_info(folder)
        books = normalize_books(info.get("books"))
        books[book_cat].append({
            "title": _book_title_from_filename(target.name),
            "author": None,
            "note": None,
            "source": None,
            "raw": None,
            "origin": "file",
            "file": rel,
            "url": None,
        })
        info["books"] = books
        write_course_info(folder, info)
        return {
            "moved": True,
            "to_book_category": book_cat,
            "file": rel,
            "name": target.name,
        }

    target_section = _sanitize_section(body.get("target_section") or "")
    target_subdir = str(body.get("target_subdir") or "")
    target_dir = _resolve_dir(folder, target_section, target_subdir, create=True)
    if source.parent == target_dir:
        return {"moved": False, "reason": "stessa cartella"}
    target = _unique_file_target(target_dir, filename)
    source.rename(target)
    return {
        "moved": True,
        "to": target_section,
        "subdir": target_subdir,
        "name": target.name,
    }


@app.post("/api/courses/{year_folder}/{folder_name}/books/upload")
async def api_upload_book_files(
    year_folder: str,
    folder_name: str,
    category: str,
    files: list[UploadFile] = File(...),
) -> dict:
    book_cat = _validate_book_category(category)
    folder = resolve_course_folder(year_folder, folder_name)
    target_dir = folder / BOOK_FILES_DIR / BOOK_SUBDIRS[book_cat]
    target_dir.mkdir(parents=True, exist_ok=True)
    info = read_course_info(folder)
    books = normalize_books(info.get("books"))
    uploaded: list[dict] = []
    for upload in files:
        try:
            filename = _sanitize_filename(upload.filename or "")
        except HTTPException:
            continue
        target = _unique_file_target(target_dir, filename)
        content = await upload.read()
        target.write_bytes(content)
        rel = target.resolve().relative_to(folder.resolve()).as_posix()
        books[book_cat].append({
            "title": _book_title_from_filename(target.name),
            "author": None,
            "note": None,
            "source": None,
            "raw": None,
            "origin": "file",
            "file": rel,
            "url": None,
        })
        uploaded.append({"name": target.name, "file": rel})
    info["books"] = books
    write_course_info(folder, info)
    return {"uploaded": uploaded}


@app.post("/api/courses/{year_folder}/{folder_name}/books/move")
def api_move_book_file(year_folder: str, folder_name: str, body: dict) -> dict:
    category = _validate_book_category(body.get("category"))
    rel_file = str(body.get("file") or "").strip().lstrip("/")
    if not rel_file:
        raise HTTPException(status_code=400, detail="File libro mancante")
    folder = resolve_course_folder(year_folder, folder_name)
    folder_resolved = folder.resolve()
    books_root = (folder / BOOK_FILES_DIR).resolve()
    source = (folder / rel_file).resolve()
    if not source.is_relative_to(books_root) or not source.is_file():
        raise HTTPException(status_code=404, detail="File libro non trovato")

    old_rel = source.relative_to(folder_resolved).as_posix()
    info = read_course_info(folder)
    books = normalize_books(info.get("books"))
    matched_idx = next(
        (i for i, b in enumerate(books[category]) if b.get("file") == old_rel),
        None,
    )

    raw_target_book_cat = body.get("target_book_category")
    if raw_target_book_cat:
        target_cat = _validate_book_category(raw_target_book_cat)
        if target_cat == category:
            return {"moved": False, "reason": "stessa sezione"}
        target_dir = folder / BOOK_FILES_DIR / BOOK_SUBDIRS[target_cat]
        target_dir.mkdir(parents=True, exist_ok=True)
        target = _unique_file_target(target_dir, source.name)
        source.rename(target)
        new_rel = target.resolve().relative_to(folder_resolved).as_posix()
        if matched_idx is not None:
            entry = books[category].pop(matched_idx)
            entry["file"] = new_rel
        else:
            entry = {
                "title": _book_title_from_filename(target.name),
                "author": None,
                "note": None,
                "source": None,
                "raw": None,
                "origin": "file",
                "file": new_rel,
                "url": None,
            }
        books[target_cat].append(entry)
        info["books"] = books
        write_course_info(folder, info)
        return {
            "moved": True,
            "to_book_category": target_cat,
            "file": new_rel,
            "name": target.name,
        }

    target_section = _sanitize_section(body.get("target_section") or "")
    target_subdir = str(body.get("target_subdir") or "")
    target_dir = _resolve_dir(folder, target_section, target_subdir, create=True)
    target = _unique_file_target(target_dir, source.name)
    source.rename(target)

    if matched_idx is not None:
        entry = books[category][matched_idx]
        has_extra_meta = bool(entry.get("author") or entry.get("note") or entry.get("url"))
        if entry.get("origin") == "file" and not has_extra_meta:
            books[category].pop(matched_idx)
        else:
            entry["file"] = None
    info["books"] = books
    write_course_info(folder, info)
    return {
        "moved": True,
        "to": target_section,
        "subdir": target_subdir,
        "name": target.name,
    }


@app.post("/api/courses/{year_folder}/{folder_name}/books/delete")
def api_delete_book(year_folder: str, folder_name: str, body: dict) -> dict:
    category = _validate_book_category(body.get("category"))
    folder = resolve_course_folder(year_folder, folder_name)
    folder_resolved = folder.resolve()
    books_root = (folder / BOOK_FILES_DIR).resolve()
    info = read_course_info(folder)
    books = normalize_books(info.get("books"))

    rel_file = str(body.get("file") or "").strip().lstrip("/")
    raw_index = body.get("index")
    removed_entry = None

    if rel_file:
        idx = next((i for i, b in enumerate(books[category]) if b.get("file") == rel_file), None)
        if idx is not None:
            removed_entry = books[category].pop(idx)
        target_path = (folder / rel_file).resolve()
        if target_path.is_relative_to(books_root) and target_path.is_file():
            target_path.unlink()
    elif isinstance(raw_index, int) and 0 <= raw_index < len(books[category]):
        removed_entry = books[category].pop(raw_index)
        entry_file = removed_entry.get("file")
        if entry_file:
            target_path = (folder / entry_file).resolve()
            if target_path.is_relative_to(books_root) and target_path.is_file():
                target_path.unlink()
    else:
        raise HTTPException(status_code=404, detail="Libro non trovato")

    if removed_entry and removed_entry.get("origin") == "auto":
        scan = info.get("book_scan") if isinstance(info.get("book_scan"), dict) else {}
        ignored = set(scan.get("ignored") or [])
        key = book_key(removed_entry)
        if key:
            ignored.add(key)
        scan["ignored"] = sorted(ignored)
        info["book_scan"] = scan

    info["books"] = books
    write_course_info(folder, info)
    return {"deleted": True}


@app.post("/api/courses/{year_folder}/{folder_name}/files/rename")
def api_rename_file(year_folder: str, folder_name: str, body: dict) -> dict:
    section = _sanitize_section(body.get("section") or "")
    subdir = str(body.get("subdir") or "")
    filename = _sanitize_filename(body.get("filename") or "")
    new_name = _sanitize_filename(body.get("new_name") or "")
    folder = resolve_course_folder(year_folder, folder_name)
    source_dir = _resolve_dir(folder, section, subdir)
    source = (source_dir / filename).resolve()
    if not source.is_relative_to(folder.resolve()) or not source.is_file():
        raise HTTPException(status_code=404, detail="File non trovato")
    if (source_dir / new_name).exists():
        raise HTTPException(status_code=409, detail="Esiste già un file con questo nome")
    source.rename(source_dir / new_name)
    return {"renamed": True, "name": new_name}


@app.post("/api/courses/{year_folder}/{folder_name}/files/delete")
def api_delete_file(year_folder: str, folder_name: str, body: dict) -> dict:
    section = _sanitize_section(body.get("section") or "")
    subdir = str(body.get("subdir") or "")
    filename = _sanitize_filename(body.get("filename") or "")
    folder = resolve_course_folder(year_folder, folder_name)
    source_dir = _resolve_dir(folder, section, subdir)
    path = (source_dir / filename).resolve()
    if not path.is_relative_to(folder.resolve()) or not path.is_file():
        raise HTTPException(status_code=404, detail="File non trovato")
    path.unlink()
    return {"deleted": True}


@app.post("/api/courses/{year_folder}/{folder_name}/subfolders")
def api_add_subfolder(year_folder: str, folder_name: str, body: dict) -> dict:
    section = _sanitize_section(body.get("section") or "")
    name = str(body.get("name") or "")
    folder = resolve_course_folder(year_folder, folder_name)
    base = _resolve_dir(folder, section)
    for segment in name.split("/"):
        segment = _sanitize_section(segment)
        if not segment:
            continue
        base = (base / segment).resolve()
        if not base.is_relative_to(folder.resolve()):
            raise HTTPException(status_code=400, detail="Nome sottocartella non valido")
    if base.exists():
        raise HTTPException(status_code=409, detail="La sottocartella esiste già")
    base.mkdir(parents=True, exist_ok=True)
    return {"added": True, "subdir": str(base.relative_to(folder / section))}


@app.post("/api/courses/{year_folder}/{folder_name}/subfolders/delete")
def api_delete_subfolder(year_folder: str, folder_name: str, body: dict) -> dict:
    section = _sanitize_section(body.get("section") or "")
    name = str(body.get("name") or "")
    folder = resolve_course_folder(year_folder, folder_name)
    base = _resolve_dir(folder, section, name)
    if base == (folder / section).resolve():
        raise HTTPException(status_code=400, detail="Non si può eliminare la sezione radice")
    file_count = sum(1 for p in base.rglob("*") if p.is_file())
    if file_count and not body.get("force"):
        raise HTTPException(
            status_code=409,
            detail=f"La sottocartella contiene {file_count} file. Conferma la cancellazione.",
        )
    shutil.rmtree(base, ignore_errors=True)
    return {"deleted": True}


def _remap_course_rel_path(path_str: str, old_prefix: str, new_prefix: str) -> str:
    """Aggiorna un path relativo al corso se appartiene alla sottocartella spostata."""
    norm = str(path_str or "").replace("\\", "/").strip("/")
    if norm == old_prefix:
        return new_prefix
    if norm.startswith(old_prefix + "/"):
        return f"{new_prefix}/{norm[len(old_prefix) + 1:]}"
    return path_str


def _update_course_metadata_after_move(
    info: dict,
    source_section: str,
    old_sub: str,
    target_section: str,
    new_sub: str,
) -> None:
    """Aggiorna webeep_map, book_scan, book_sources e books dopo uno spostamento."""
    old_rel_prefix = f"{source_section}/{old_sub}"
    new_rel_prefix = f"{target_section}/{new_sub}"

    webeep_map = info.get("webeep_map")
    if isinstance(webeep_map, dict):
        for key, value in list(webeep_map.items()):
            if isinstance(value, (list, tuple)) and len(value) >= 1:
                sec = str(value[0])
                pref = str(value[1] if len(value) > 1 else "").strip("/")
                if sec == source_section and (pref == old_sub or pref.startswith(old_sub + "/")):
                    tail = pref[len(old_sub) + 1:] if pref.startswith(old_sub + "/") else ""
                    new_pref = f"{new_sub}/{tail}" if tail else new_sub
                    webeep_map[key] = [target_section, new_pref]
            elif isinstance(value, dict):
                sec = str(value.get("section") or "")
                pref = str(value.get("prefix") or "").strip("/")
                if sec == source_section and (pref == old_sub or pref.startswith(old_sub + "/")):
                    tail = pref[len(old_sub) + 1:] if pref.startswith(old_sub + "/") else ""
                    new_pref = f"{new_sub}/{tail}" if tail else new_sub
                    value["section"] = target_section
                    value["prefix"] = new_pref

    if isinstance(info.get("textbook_pdf"), str):
        info["textbook_pdf"] = _remap_course_rel_path(
            info["textbook_pdf"], old_rel_prefix, new_rel_prefix
        )

    books = info.get("books")
    if isinstance(books, dict):
        for cat in ("theory", "practice"):
            items = books.get(cat)
            if isinstance(items, list):
                for book in items:
                    if isinstance(book, dict) and isinstance(book.get("source"), str):
                        book["source"] = _remap_course_rel_path(
                            book["source"], old_rel_prefix, new_rel_prefix
                        )
                    if isinstance(book, dict) and isinstance(book.get("file"), str):
                        book["file"] = _remap_course_rel_path(
                            book["file"], old_rel_prefix, new_rel_prefix
                        )

    book_sources = info.get("book_sources")
    if isinstance(book_sources, list):
        for src in book_sources:
            if isinstance(src, dict) and isinstance(src.get("path"), str):
                src["path"] = _remap_course_rel_path(
                    src["path"], old_rel_prefix, new_rel_prefix
                )

    book_scan = info.get("book_scan")
    if isinstance(book_scan, dict):
        scan_files = book_scan.get("files")
        if isinstance(scan_files, dict):
            remapped_files: dict[str, dict] = {}
            for rel_key, entry in scan_files.items():
                new_key = _remap_course_rel_path(rel_key, old_rel_prefix, new_rel_prefix)
                if isinstance(entry, dict):
                    for b in entry.get("books") or []:
                        if isinstance(b, dict) and isinstance(b.get("source"), str):
                            b["source"] = _remap_course_rel_path(
                                b["source"], old_rel_prefix, new_rel_prefix
                            )
                    for s in entry.get("sources") or []:
                        if isinstance(s, dict) and isinstance(s.get("path"), str):
                            s["path"] = _remap_course_rel_path(
                                s["path"], old_rel_prefix, new_rel_prefix
                            )
                remapped_files[new_key] = entry
            book_scan["files"] = remapped_files
        candidates = book_scan.get("candidates")
        if isinstance(candidates, list):
            book_scan["candidates"] = [
                _remap_course_rel_path(c, old_rel_prefix, new_rel_prefix)
                if isinstance(c, str)
                else c
                for c in candidates
            ]


def move_course_subfolder(
    folder: Path,
    source_section_raw: str,
    source_subdir_raw: str,
    target_section_raw: str,
    target_subdir_raw: str = "",
) -> dict:
    """Sposta una sottocartella tra sezioni preservando l'intera gerarchia interna."""
    info = read_course_info(folder)

    source_section = _sanitize_section(source_section_raw)
    target_section = _sanitize_section(target_section_raw)
    source_subdir = str(source_subdir_raw or "").strip("/")
    target_subdir = str(target_subdir_raw or "").strip("/")

    if not source_section or not target_section:
        raise HTTPException(status_code=400, detail="Sezione sorgente e destinazione obbligatorie")

    source_base = _resolve_dir(folder, source_section, source_subdir)
    if not source_base.is_dir():
        raise HTTPException(status_code=404, detail="Sottocartella sorgente non trovata")
    if source_base == (folder / source_section).resolve():
        raise HTTPException(status_code=400, detail="Non si può spostare la sezione radice")

    # Risolve la destinazione senza crearla finché le guardie non passano
    target_base = _resolve_dir(folder, target_section, target_subdir, create=False)
    if target_base == source_base or target_base.is_relative_to(source_base):
        raise HTTPException(
            status_code=400,
            detail="Non puoi spostare una cartella dentro se stessa o una sua sottocartella",
        )
    if target_base == source_base.parent:
        return {"moved": False, "reason": "La cartella è già in questa posizione"}

    target_base.mkdir(parents=True, exist_ok=True)
    folder_name_to_move = source_base.name
    dest = target_base / folder_name_to_move
    if dest.exists():
        index = 2
        while True:
            candidate = target_base / f"{folder_name_to_move} ({index})"
            if not candidate.exists():
                dest = candidate
                break
            index += 1

    old_sub = source_base.relative_to(folder / source_section).as_posix()
    shutil.move(str(source_base), str(dest))
    new_sub = dest.relative_to(folder / target_section).as_posix()

    _update_course_metadata_after_move(info, source_section, old_sub, target_section, new_sub)
    _rebuild_files_manifest(folder, info)
    write_course_info(folder, info)

    return {
        "moved": True,
        "from": {"section": source_section, "subdir": old_sub, "name": folder_name_to_move},
        "to": {"section": target_section, "subdir": target_subdir, "name": dest.name, "path": new_sub},
    }


@app.post("/api/courses/{year_folder}/{folder_name}/subfolders/move")
def api_move_subfolder(year_folder: str, folder_name: str, body: dict) -> dict:
    """Sposta una sottocartella (con tutto il contenuto) da una sezione a un'altra.
    Aggiorna automaticamente il manifest files in course_info.json.
    """
    folder = resolve_course_folder(year_folder, folder_name)
    return move_course_subfolder(
        folder,
        body.get("source_section") or "",
        body.get("source_subdir") or "",
        body.get("target_section") or "",
        body.get("target_subdir") or "",
    )


def _rebuild_files_manifest(course_dir: Path, info: dict) -> None:
    """Ricostruisce il manifest files e subfolders leggendo il filesystem."""
    sections = [
        s for s in (info.get("categories") or list(CATEGORIES)) if s != BOOK_FILES_DIR
    ]
    files: dict[str, list[dict]] = {}
    subfolders: dict[str, list[str]] = {}

    for child in sorted(course_dir.iterdir()):
        if not child.is_dir() or child.name.startswith(".") or child.name == BOOK_FILES_DIR:
            continue
        section = child.name
        if section not in sections:
            sections.append(section)
        entries: list[dict] = []
        subs: list[str] = []
        for path in child.rglob("*"):
            if path.name.startswith("."):
                continue
            if path.is_dir():
                if path != child:
                    subs.append(path.relative_to(child).as_posix())
            elif path.is_file():
                rel = path.relative_to(child)
                subdir = "" if rel.parent == Path(".") else rel.parent.as_posix()
                entries.append({
                    "name": path.name,
                    "size": path.stat().st_size,
                    "path": path.relative_to(course_dir).as_posix(),
                    "subdir": subdir,
                })
        entries.sort(key=lambda e: (_natural_key(e["subdir"]), _natural_key(e["name"])))
        files[section] = entries
        subfolders[section] = sorted(subs, key=_natural_key)

    info["categories"] = sections
    info["files"] = files
    info["subfolders"] = subfolders


# ---------------- Servizio file / sync / cartelle ----------------

class FastFileResponse(FileResponse):
    """FileResponse con chunk da 1 MB per trasferimenti veloci di ZIP/PDF grandi in LAN."""

    chunk_size = 1024 * 1024


@app.get("/files/{file_path:path}")
def serve_file(file_path: str, download: int = 0) -> FileResponse:
    path = resolve_data_path(file_path)
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if path.suffix.lower() == ".pdf":
        media_type = "application/pdf"
    disposition = "attachment" if download else "inline"
    return FastFileResponse(
        path,
        media_type=media_type,
        filename=path.name,
        content_disposition_type=disposition,
    )


def _graphical_env() -> dict[str, str]:
    """Recupera le variabili di sessione grafica da systemd --user se mancanti."""
    env = os.environ.copy()
    if env.get("WAYLAND_DISPLAY") or env.get("DISPLAY"):
        return env
    try:
        out = subprocess.check_output(
            ["systemctl", "--user", "show-environment"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
        for line in out.splitlines():
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            if key in {
                "WAYLAND_DISPLAY",
                "DISPLAY",
                "XDG_CURRENT_DESKTOP",
                "XDG_SESSION_TYPE",
                "NIRI_SOCKET",
            }:
                env[key] = val
    except Exception:
        pass
    return env


@app.post("/api/open-folder/{year_folder}/{folder_name}")
def open_folder(year_folder: str, folder_name: str) -> dict:
    folder = (DATA_DIR / year_folder / folder_name).resolve()
    if not folder.is_relative_to(DATA_DIR.resolve()) or not folder.is_dir():
        raise HTTPException(status_code=404, detail="Cartella non trovata")
    ski_bin = shutil.which("ski")
    cmd = [ski_bin, str(folder)] if ski_bin else ["xdg-open", str(folder)]
    try:
        subprocess.Popen(
            cmd,
            env=_graphical_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return {"opened": False, "path": str(folder), "error": f"{cmd[0]} non disponibile"}
    return {"opened": True, "path": str(folder)}


# ---------------- Esportazione ZIP per Notewise ----------------

@app.get("/api/export/zip/preview")
def api_export_zip_preview(
    scope: str,
    year_folder: str | None = None,
    folder_name: str | None = None,
    year_index: int | None = None,
    degree: str | None = None,
) -> dict:
    try:
        return notewise_zip.preview_export(
            scope=scope,
            year_folder=year_folder,
            folder_name=folder_name,
            year_index=year_index,
            degree=degree,
        )
    except notewise_zip.ExportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None


@app.post("/api/export/zip/build")
def api_export_zip_build(body: dict) -> dict:
    raw_year = body.get("year_index")
    year_index = None
    if raw_year is not None and str(raw_year).strip() != "":
        try:
            year_index = int(raw_year)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Anno non valido") from None
    try:
        return notewise_zip.start_build(
            scope=str(body.get("scope") or ""),
            year_folder=body.get("year_folder"),
            folder_name=body.get("folder_name"),
            year_index=year_index,
            degree=body.get("degree"),
            notewise_only=bool(body.get("notewise_only", True)),
            include_books=bool(body.get("include_books", True)),
        )
    except notewise_zip.ExportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None


@app.get("/api/export/zip/status/{job_id}")
def api_export_zip_status(job_id: str) -> dict:
    try:
        return notewise_zip.get_job(job_id)
    except notewise_zip.ExportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None


@app.get("/api/export/zip/download/{filename}")
def api_export_zip_download(filename: str) -> FileResponse:
    try:
        target = notewise_zip.resolve_download(filename)
    except notewise_zip.ExportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None
    return FastFileResponse(
        target,
        media_type="application/zip",
        filename=target.name,
        content_disposition_type="attachment",
    )


# ---------------- Integrazione WeBeep Sync ----------------

def _webeepsync_http_error(exc: webeepsync.BridgeError) -> HTTPException:
    status = 502
    if exc.code == "offline":
        status = 503
    elif exc.code in {"already_syncing", "sync_changed", "assignments_required"}:
        status = 409
    elif exc.code in {
        "invalid_path",
        "invalid_degree",
        "invalid_year",
        "invalid_download_path",
        "invalid_courses",
        "no_courses",
    }:
        status = 400
    return HTTPException(status_code=status, detail=exc.message)


@app.get("/api/webeepsync/status")
def api_webeepsync_status() -> dict:
    return webeepsync.get_status()


@app.post("/api/webeepsync/sync")
def api_webeepsync_sync(body: dict | None = None) -> dict:
    course_ids = None
    if body is not None and body.get("course_ids") is not None:
        raw = body.get("course_ids")
        if not isinstance(raw, list) or not raw:
            raise HTTPException(
                status_code=400,
                detail="Seleziona almeno un corso da sincronizzare.",
            )
        course_ids = raw
    try:
        return webeepsync.start_sync(course_ids)
    except webeepsync.BridgeError as exc:
        raise _webeepsync_http_error(exc) from None


@app.post("/api/webeepsync/stop")
def api_webeepsync_stop() -> dict:
    try:
        return webeepsync.bridge_call("POST", "/stop", timeout=10)
    except webeepsync.BridgeError as exc:
        raise _webeepsync_http_error(exc) from None


@app.post("/api/webeepsync/download-path")
def api_webeepsync_download_path(body: dict) -> dict:
    try:
        return webeepsync.set_download_path(body.get("path") or "")
    except webeepsync.BridgeError as exc:
        raise _webeepsync_http_error(exc) from None


@app.post("/api/webeepsync/import")
def api_webeepsync_import(body: dict):
    assignments = body.get("assignments") or {}
    if not isinstance(assignments, dict):
        raise HTTPException(status_code=400, detail="Assegnazioni non valide")
    expected = body.get("sync_id")
    if expected is not None:
        try:
            expected = int(expected)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="sync_id non valido") from None
    try:
        return webeepsync.import_pending(assignments, expected)
    except webeepsync.PendingAssignments as exc:
        return JSONResponse(
            status_code=409,
            content={
                "detail": exc.message,
                "groups": webeepsync.public_groups(exc.groups),
            },
        )
    except webeepsync.BridgeError as exc:
        raise _webeepsync_http_error(exc) from None


# ---------------- Integrazione Google Drive (rclone) ----------------

@app.get("/api/gdrive/status")
def api_gdrive_status() -> dict:
    return gdrive.get_status()


@app.post("/api/gdrive/sync")
def api_gdrive_sync(body: dict | None = None) -> dict:
    year_folder = (body or {}).get("year_folder") or None
    folder_name = (body or {}).get("folder_name") or None
    try:
        return gdrive.start_sync(year_folder, folder_name)
    except gdrive.GdriveError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None


@app.post("/api/gdrive/stop")
def api_gdrive_stop() -> dict:
    return gdrive.stop_sync()


# ---------------- Sync legacy (scraper MyBeep) ----------------

@app.post("/api/sync")
def start_sync() -> dict:
    global _sync_process
    if _sync_process is not None and _sync_process.poll() is None:
        return {"started": False, "reason": "Sincronizzazione già in esecuzione"}
    if read_status().get("status") == "running":
        return {"started": False, "reason": "Sincronizzazione già in esecuzione"}

    write_status({
        "status": "running",
        "message": "Avvio sincronizzazione…",
        "current": None,
        "done": 0,
        "total": None,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "finished_at": None,
    })
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    log_handle = open(LOG_FILE, "a", encoding="utf-8")
    _sync_process = subprocess.Popen(
        [sys.executable, str(ROOT / "run.py"), "--sync"],
        cwd=str(ROOT),
        stdout=log_handle,
        stderr=subprocess.STDOUT,
    )
    return {"started": True}


@app.get("/api/sync/status")
def sync_status() -> dict:
    return read_status()


@app.get("/api/sync/log")
def sync_log(tail: int = 200) -> dict:
    if not LOG_FILE.exists():
        return {"log": ""}
    lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    return {"log": "\n".join(lines[-tail:])}


# ---------------- Archivio registrazioni PoliMi ----------------

@app.get("/api/polimi/session")
def api_polimi_session() -> dict:
    return polimi_recordings.get_session_status()


@app.post("/api/polimi/login")
def api_polimi_login(body: dict) -> dict:
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    remember = bool(body.get("remember", True))
    try:
        return polimi_recordings.login_start(username, password, remember=remember)
    except polimi_recordings.PolimiAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from None
    except polimi_recordings.PolimiRecordingsError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.post("/api/polimi/login/otp")
def api_polimi_login_otp(body: dict) -> dict:
    token = str(body.get("login_token") or "").strip()
    otp = str(body.get("otp") or "").strip()
    try:
        return polimi_recordings.login_otp(token, otp)
    except polimi_recordings.PolimiAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from None
    except polimi_recordings.PolimiRecordingsError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.post("/api/polimi/login/firefox")
def api_polimi_login_firefox() -> dict:
    try:
        return polimi_recordings.import_session_from_firefox()
    except polimi_recordings.PolimiAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from None
    except polimi_recordings.PolimiRecordingsError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.post("/api/polimi/logout")
def api_polimi_logout() -> dict:
    return polimi_recordings.logout_session()


# ---------------- Impostazioni Account, Drive Restore & Reset ----------------

@app.get("/api/settings/accounts")
def api_settings_accounts() -> dict:
    drive_info = gdrive.get_account_status()
    polimi_info = polimi_recordings.get_session_status()
    ws_status = webeepsync.get_status()
    return {
        "gdrive": drive_info,
        "polimi": polimi_info,
        "webeepsync": {
            "available": bool(ws_status.get("available")),
            "logged_in": bool(ws_status.get("logged_in")),
            "state": ws_status.get("state") or "offline",
            "error": ws_status.get("error"),
            "launcher_exists": (Path.home() / ".local" / "bin" / "avvio_weSync.sh").is_file(),
        },
        "local": {
            "course_count": count_local_courses(),
            "has_noctalia_palette": _NOCTALIA_PALETTE_FILE.is_file(),
        },
    }


@app.post("/api/gdrive/account/login")
def api_gdrive_account_login(body: dict | None = None) -> dict:
    payload = body or {}
    try:
        return gdrive.start_google_login(
            client_id=str(payload.get("client_id") or ""),
            client_secret=str(payload.get("client_secret") or ""),
        )
    except gdrive.GdriveError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None


@app.get("/api/gdrive/account/login")
def api_gdrive_account_login_status() -> dict:
    return gdrive.get_google_login_status()


@app.post("/api/gdrive/account/login/cancel")
def api_gdrive_account_login_cancel() -> dict:
    return gdrive.cancel_google_login()


@app.post("/api/gdrive/account/disconnect")
def api_gdrive_account_disconnect() -> dict:
    try:
        return gdrive.disconnect_google_account()
    except gdrive.GdriveError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None


@app.get("/api/gdrive/backup/inspect")
def api_gdrive_backup_inspect() -> dict:
    return gdrive.inspect_remote_backup()


@app.post("/api/gdrive/restore")
def api_gdrive_restore_start() -> dict:
    try:
        return gdrive.start_restore_from_drive()
    except gdrive.GdriveError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None


@app.get("/api/gdrive/restore/status")
def api_gdrive_restore_status() -> dict:
    return gdrive.get_restore_status()


@app.post("/api/gdrive/restore/stop")
def api_gdrive_restore_stop() -> dict:
    return gdrive.stop_restore_from_drive()


@app.post("/api/webeepsync/launch")
def api_webeepsync_launch() -> dict:
    launcher = Path.home() / ".local" / "bin" / "avvio_weSync.sh"
    if not launcher.is_file():
        raise HTTPException(
            status_code=404,
            detail="Script ~/.local/bin/avvio_weSync.sh non trovato. Installa WeBeep Sync prima di avviarlo.",
        )
    try:
        subprocess.Popen(
            [str(launcher)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return {"launched": True, "message": "WeBeep Sync avviato! Attendi qualche secondo e ricarica lo stato."}
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Impossibile avviare WeBeep Sync: {exc}") from None


@app.post("/api/local/reset")
def api_local_reset(body: dict) -> dict:
    if (body or {}).get("confirm") != "RESET":
        raise HTTPException(status_code=400, detail="Conferma mancante (confirm='RESET').")
    removed = 0
    for year_dir in DATA_DIR.glob("Anno_*"):
        if year_dir.is_dir():
            shutil.rmtree(year_dir)
            removed += 1
    for state_name in ("webeepsync_state.json", "sync_status.json", "gdrive_sync_status.json"):
        p = DATA_DIR / state_name
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass
    return {"reset": True, "removed_year_dirs": removed}


@app.get("/api/polimi/recordings/search")
def api_polimi_recordings_search(
    contesto: str = "",
    aa: str = "",
    tipologia: str = "",
    argomento: str = "",
) -> dict:
    try:
        return polimi_recordings.search_recordings(
            contesto=contesto,
            aa=aa,
            tipologia=tipologia,
            argomento=argomento,
        )
    except polimi_recordings.PolimiAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from None
    except polimi_recordings.PolimiRecordingsError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.get("/api/polimi/recordings/play")
def api_polimi_recordings_play(
    transfer_id: str,
    contesto: str = "",
    aa: str = "",
    format: str = "",
):
    try:
        url = polimi_recordings.resolve_playback_url(
            transfer_id,
            contesto=contesto,
            aa=aa,
        )
    except polimi_recordings.PolimiAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from None
    except polimi_recordings.PolimiRecordingsError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    if format == "json":
        low = url.lower()
        provider = "webex" if "webex.com" in low else ("sharepoint" if "sharepoint.com" in low else "other")
        return {"url": url, "provider": provider}
    return RedirectResponse(url=url, status_code=302)


@app.get("/api/webeep/recordings")
def api_webeep_recordings(url: str, academic_year: str = "") -> dict:
    try:
        return polimi_recordings.fetch_webeep_recordings(url, academic_year=academic_year)
    except polimi_recordings.PolimiAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from None
    except polimi_recordings.PolimiRecordingsError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.get("/api/webeep/recordings/play")
def api_webeep_recordings_play(mod_id: str, format: str = ""):
    try:
        url, provider = polimi_recordings.resolve_webeep_recording_url(mod_id)
    except polimi_recordings.PolimiAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from None
    except polimi_recordings.PolimiRecordingsError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    if format == "json":
        return {"url": url, "provider": provider}
    return RedirectResponse(url=url, status_code=302)
