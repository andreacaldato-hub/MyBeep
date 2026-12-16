"""Generazione asincrona di archivi ZIP ottimizzati per l'importazione su Notewise."""
from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
import uuid
import zipfile
from pathlib import Path

from config import CATEGORIES, DATA_DIR, DEFAULT_DEGREE, ROOT

EXPORTS_DIR = ROOT / "exports" / "notewise"
MAX_CACHED_ZIPS = 6

BOOK_FILES_DIR = "Libri"
SECTION_LABELS = {
    "Slide_e_Appunti_Lezioni": "Slide e Appunti Lezioni",
    "Esercitazioni": "Esercitazioni",
    "Materiali_Extra_e_Dispense": "Materiali Extra e Dispense",
}

NOTEWISE_EXTENSIONS = frozenset({
    ".pdf",
    ".doc",
    ".docx",
    ".ppt",
    ".pptx",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".heic",
    ".notewise",
})

PRECOMPRESSED_EXTENSIONS = frozenset({
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".heic",
    ".docx",
    ".pptx",
    ".xlsx",
    ".zip",
    ".7z",
    ".rar",
    ".gz",
    ".mp4",
    ".notewise",
})


class ExportError(Exception):
    """Errore nella preparazione o creazione dello ZIP."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


_JOBS_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}


def _natural_key(name: str) -> list:
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", name)
    ]


def _slugify(name: str) -> str:
    decomposed = unicodedata.normalize("NFKD", name)
    ascii_name = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    slug = re.sub(r"[^A-Za-z0-9]+", "_", ascii_name).strip("_")
    return slug or "export"


def _safe_zip_part(name: str, fallback: str = "cartella") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', " ", str(name or "")).strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip(". ")
    return cleaned[:140] or fallback


def _section_label(section: str) -> str:
    if section in SECTION_LABELS:
        return SECTION_LABELS[section]
    return _safe_zip_part(section.replace("_", " "), section)


def _is_notewise_file(path: Path) -> bool:
    return path.suffix.lower() in NOTEWISE_EXTENSIONS


def _read_course_entry(folder: Path, year_folder: str, year_index: int) -> dict | None:
    info_file = folder / "course_info.json"
    if not info_file.is_file():
        return None
    try:
        info = json.loads(info_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    title = (info.get("display_name") or info.get("name") or folder.name).strip()
    degree = (info.get("degree") or DEFAULT_DEGREE).strip()
    sections = [
        s for s in (info.get("categories") or list(CATEGORIES)) if s != BOOK_FILES_DIR
    ]
    return {
        "folder": folder,
        "year_folder": year_folder,
        "year_index": year_index,
        "folder_name": folder.name,
        "title": title,
        "degree": degree,
        "sections": sections,
    }


def _resolve_targets(
    *,
    scope: str,
    year_folder: str | None = None,
    folder_name: str | None = None,
    year_index: int | None = None,
    degree: str | None = None,
) -> tuple[str, str, list[dict], bool]:
    """Restituisce (label, zip_filename, courses, group_by_degree)."""
    scope = (scope or "").strip().lower()
    if scope == "course":
        if not year_folder or not folder_name:
            raise ExportError(400, "Specifica anno e corso da esportare.")
        folder = (DATA_DIR / year_folder / folder_name).resolve()
        if not folder.is_relative_to(DATA_DIR.resolve()) or not folder.is_dir():
            raise ExportError(404, "Corso non trovato.")
        try:
            y_idx = int(year_folder.split("_", 1)[1])
        except (IndexError, ValueError):
            y_idx = 0
        entry = _read_course_entry(folder, year_folder, y_idx)
        if entry is None:
            raise ExportError(404, "Metadati del corso non trovati.")
        label = entry["title"]
        filename = f"{_slugify(entry['title'])}.zip"
        return label, filename, [entry], False

    if scope == "year":
        if year_index is None or year_index < 1 or year_index > 6:
            raise ExportError(400, "Anno non valido (1-6).")
        y_folder = f"Anno_{year_index}"
        year_dir = (DATA_DIR / y_folder).resolve()
        if not year_dir.is_relative_to(DATA_DIR.resolve()) or not year_dir.is_dir():
            raise ExportError(404, f"{year_index}° Anno non trovato.")
        degree_filter = (degree or "").strip() or None
        courses: list[dict] = []
        for child in sorted(year_dir.iterdir(), key=lambda p: _natural_key(p.name)):
            if not child.is_dir() or child.name.startswith("."):
                continue
            entry = _read_course_entry(child, y_folder, year_index)
            if entry is None:
                continue
            if degree_filter and entry["degree"] != degree_filter:
                continue
            courses.append(entry)
        courses.sort(key=lambda c: c["title"].lower())
        if not courses:
            raise ExportError(404, f"Nessun corso trovato per il {year_index}° Anno.")
        distinct_degrees = {c["degree"] for c in courses}
        group_by_degree = degree_filter is None and len(distinct_degrees) > 1
        if degree_filter:
            label = f"{year_index}° Anno — {degree_filter}"
            filename = f"Anno_{year_index}_{_slugify(degree_filter)}.zip"
        elif len(distinct_degrees) == 1:
            only_degree = next(iter(distinct_degrees))
            label = f"{year_index}° Anno — {only_degree}"
            filename = f"Anno_{year_index}_{_slugify(only_degree)}.zip"
        else:
            label = f"{year_index}° Anno (tutti i percorsi)"
            filename = f"Anno_{year_index}.zip"
        return label, filename, courses, group_by_degree

    raise ExportError(400, "Scope non valido (usa 'course' oppure 'year').")


def _iter_course_files(course: dict) -> list[tuple[Path, str, bool]]:
    """Restituisce [(abs_path, rel_zip_path_inside_course, is_book)] ordinati."""
    folder: Path = course["folder"]
    result: list[tuple[Path, str, bool]] = []

    section_dirs: list[Path] = []
    seen_names: set[str] = set()
    for sec in course["sections"]:
        p = folder / sec
        if p.is_dir() and not p.name.startswith(".") and p.name != BOOK_FILES_DIR:
            section_dirs.append(p)
            seen_names.add(p.name)
    for child in sorted(folder.iterdir(), key=lambda p: _natural_key(p.name)):
        if (
            child.is_dir()
            and not child.name.startswith(".")
            and child.name != BOOK_FILES_DIR
            and child.name not in seen_names
        ):
            section_dirs.append(child)
            seen_names.add(child.name)

    for sec_dir in section_dirs:
        sec_label = _section_label(sec_dir.name)
        sec_files = sorted(
            (p for p in sec_dir.rglob("*") if p.is_file() and not p.name.startswith(".")),
            key=lambda p: [_natural_key(part) for part in p.relative_to(sec_dir).parts],
        )
        for path in sec_files:
            rel_parts = path.relative_to(sec_dir).parts
            safe_parts = [_safe_zip_part(part, part) for part in rel_parts]
            rel_zip = "/".join([sec_label, *safe_parts])
            result.append((path, rel_zip, False))

    books_dir = folder / BOOK_FILES_DIR
    if books_dir.is_dir():
        book_files = sorted(
            (p for p in books_dir.rglob("*") if p.is_file() and not p.name.startswith(".")),
            key=lambda p: [_natural_key(part) for part in p.relative_to(books_dir).parts],
        )
        for path in book_files:
            rel_parts = path.relative_to(books_dir).parts
            safe_parts = [_safe_zip_part(part, part) for part in rel_parts]
            rel_zip = "/".join([BOOK_FILES_DIR, *safe_parts])
            result.append((path, rel_zip, True))

    return result


def _collect_entries(
    *,
    scope: str,
    year_folder: str | None = None,
    folder_name: str | None = None,
    year_index: int | None = None,
    degree: str | None = None,
    notewise_only: bool = True,
    include_books: bool = True,
) -> tuple[str, str, list[tuple[Path, str, int]]]:
    """Costruisce la lista finale [(src_path, arcname, size_bytes)] pronta per lo ZIP."""
    label, filename, courses, group_by_degree = _resolve_targets(
        scope=scope,
        year_folder=year_folder,
        folder_name=folder_name,
        year_index=year_index,
        degree=degree,
    )

    entries: list[tuple[Path, str, int]] = []
    used_course_prefixes: dict[str, int] = {}

    year_root = f"Anno {year_index}" if scope == "year" else ""

    for course in courses:
        course_title = _safe_zip_part(course["title"], course["folder_name"])
        if scope == "course":
            prefix = course_title
        elif group_by_degree:
            deg_label = _safe_zip_part(course["degree"], "Percorso")
            prefix = f"{year_root}/{deg_label}/{course_title}"
        else:
            prefix = f"{year_root}/{course_title}"

        key = prefix.casefold()
        count = used_course_prefixes.get(key, 0) + 1
        used_course_prefixes[key] = count
        if count > 1:
            prefix = f"{prefix} ({count})"

        seen_arcs: set[str] = set()
        for src_path, rel_zip, is_book in _iter_course_files(course):
            if is_book and not include_books:
                continue
            if notewise_only and not _is_notewise_file(src_path):
                continue
            try:
                size = src_path.stat().st_size
            except OSError:
                continue
            arc = f"{prefix}/{rel_zip}"
            # Evita collisioni di nomi identici dopo la sanitizzazione.
            if arc.casefold() in seen_arcs:
                stem = Path(arc).stem
                suffix = Path(arc).suffix
                parent = str(Path(arc).parent)
                idx = 2
                while f"{parent}/{stem} ({idx}){suffix}".casefold() in seen_arcs:
                    idx += 1
                arc = f"{parent}/{stem} ({idx}){suffix}"
            seen_arcs.add(arc.casefold())
            entries.append((src_path, arc, size))

    return label, filename, entries


def preview_export(
    *,
    scope: str,
    year_folder: str | None = None,
    folder_name: str | None = None,
    year_index: int | None = None,
    degree: str | None = None,
) -> dict:
    """Calcola conteggi e dimensioni per tutte le combinazioni di opzioni."""
    label, filename, courses, _ = _resolve_targets(
        scope=scope,
        year_folder=year_folder,
        folder_name=folder_name,
        year_index=year_index,
        degree=degree,
    )

    stats = {
        "regular_notewise": [0, 0],
        "regular_all": [0, 0],
        "book_notewise": [0, 0],
        "book_all": [0, 0],
    }
    for course in courses:
        for src_path, _, is_book in _iter_course_files(course):
            try:
                size = src_path.stat().st_size
            except OSError:
                continue
            nw = _is_notewise_file(src_path)
            if is_book:
                stats["book_all"][0] += 1
                stats["book_all"][1] += size
                if nw:
                    stats["book_notewise"][0] += 1
                    stats["book_notewise"][1] += size
            else:
                stats["regular_all"][0] += 1
                stats["regular_all"][1] += size
                if nw:
                    stats["regular_notewise"][0] += 1
                    stats["regular_notewise"][1] += size

    return {
        "scope": scope,
        "label": label,
        "filename": filename,
        "course_count": len(courses),
        "regular_notewise_files": stats["regular_notewise"][0],
        "regular_notewise_bytes": stats["regular_notewise"][1],
        "regular_all_files": stats["regular_all"][0],
        "regular_all_bytes": stats["regular_all"][1],
        "book_notewise_files": stats["book_notewise"][0],
        "book_notewise_bytes": stats["book_notewise"][1],
        "book_all_files": stats["book_all"][0],
        "book_all_bytes": stats["book_all"][1],
    }


def _prune_old_zips(keep_name: str | None = None) -> None:
    if not EXPORTS_DIR.is_dir():
        return
    zips = sorted(
        (p for p in EXPORTS_DIR.glob("*.zip") if p.is_file() and p.name != keep_name),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in zips[MAX_CACHED_ZIPS:]:
        try:
            old.unlink()
        except OSError:
            pass
    # Pulisce eventuali .tmp abbandonati più vecchi di 30 minuti.
    cutoff = time.time() - 1800
    for tmp in EXPORTS_DIR.glob("*.tmp.*"):
        try:
            if tmp.stat().st_mtime < cutoff:
                tmp.unlink()
        except OSError:
            pass


def _update_job(job_id: str, **updates) -> None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if job is not None:
            job.update(updates)


def _run_build_job(
    job_id: str,
    target_path: Path,
    filename: str,
    entries: list[tuple[Path, str, int]],
) -> None:
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = EXPORTS_DIR / f"{filename}.tmp.{job_id}"
    total_files = len(entries)
    total_bytes = sum(size for _, _, size in entries)
    done_files = 0
    done_bytes = 0
    created_dirs: set[str] = set()

    try:
        with zipfile.ZipFile(
            tmp_path,
            mode="w",
            compression=zipfile.ZIP_STORED,
            allowZip64=True,
        ) as zf:
            for src_path, arcname, size in entries:
                # Aggiunge esplicitamente tutte le cartelle intermedie (utile per Notewise).
                parts = arcname.split("/")[:-1]
                cur = ""
                for part in parts:
                    cur = f"{cur}{part}/"
                    if cur not in created_dirs:
                        created_dirs.add(cur)
                        dir_info = zipfile.ZipInfo(cur)
                        dir_info.external_attr = 0o40755 << 16
                        zf.writestr(dir_info, b"")

                _update_job(
                    job_id,
                    current=src_path.name,
                    done_files=done_files,
                    done_bytes=done_bytes,
                    percent=min(
                        99,
                        int((done_bytes / total_bytes) * 100)
                        if total_bytes > 0
                        else int((done_files / total_files) * 100),
                    ),
                )

                compress_type = (
                    zipfile.ZIP_STORED
                    if src_path.suffix.lower() in PRECOMPRESSED_EXTENSIONS
                    else zipfile.ZIP_DEFLATED
                )
                zf.write(src_path, arcname=arcname, compress_type=compress_type)
                done_files += 1
                done_bytes += size

        os.replace(tmp_path, target_path)
        zip_size = target_path.stat().st_size
        _prune_old_zips(keep_name=filename)
        _update_job(
            job_id,
            status="done",
            done_files=total_files,
            done_bytes=total_bytes,
            percent=100,
            current=None,
            zip_size=zip_size,
            download_url=f"/api/export/zip/download/{filename}",
            finished_at=time.time(),
        )
    except Exception as exc:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        _update_job(
            job_id,
            status="error",
            error=str(exc) or "Errore durante la creazione dello ZIP",
            finished_at=time.time(),
        )


def start_build(
    *,
    scope: str,
    year_folder: str | None = None,
    folder_name: str | None = None,
    year_index: int | None = None,
    degree: str | None = None,
    notewise_only: bool = True,
    include_books: bool = True,
) -> dict:
    """Avvia la creazione dello ZIP in background e restituisce lo stato iniziale."""
    label, filename, entries = _collect_entries(
        scope=scope,
        year_folder=year_folder,
        folder_name=folder_name,
        year_index=year_index,
        degree=degree,
        notewise_only=notewise_only,
        include_books=include_books,
    )
    if not entries:
        raise ExportError(
            400,
            "Nessun file compatibile trovato da inserire nello ZIP con i filtri selezionati.",
        )

    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    target_path = EXPORTS_DIR / filename
    job_id = uuid.uuid4().hex[:12]
    total_bytes = sum(size for _, _, size in entries)
    job = {
        "job_id": job_id,
        "status": "running",
        "scope": scope,
        "label": label,
        "filename": filename,
        "done_files": 0,
        "total_files": len(entries),
        "done_bytes": 0,
        "total_bytes": total_bytes,
        "percent": 0,
        "current": None,
        "zip_size": None,
        "download_url": None,
        "error": None,
        "started_at": time.time(),
        "finished_at": None,
    }
    with _JOBS_LOCK:
        # Pulisce vecchi job terminati per non accumulare memoria.
        if len(_JOBS) > 40:
            old_ids = [
                jid
                for jid, j in _JOBS.items()
                if j["status"] != "running" and (j.get("finished_at") or 0) < time.time() - 600
            ]
            for jid in old_ids:
                _JOBS.pop(jid, None)
        _JOBS[job_id] = job

    worker = threading.Thread(
        target=_run_build_job,
        args=(job_id, target_path, filename, entries),
        daemon=True,
    )
    worker.start()
    return dict(job)


def get_job(job_id: str) -> dict:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            raise ExportError(404, "Esportazione ZIP non trovata o scaduta.")
        return dict(job)


def resolve_download(filename: str) -> Path:
    safe_name = Path(filename or "").name
    if not safe_name or safe_name != filename or not safe_name.endswith(".zip"):
        raise ExportError(400, "Nome file ZIP non valido.")
    base = EXPORTS_DIR.resolve()
    target = (base / safe_name).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise ExportError(404, "File ZIP non trovato.")
    return target
