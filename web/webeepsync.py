"""Integrazione tra MyBeep e WeBeep Sync.

WeBeep Sync scarica i materiali e li organizza in cartelle. Questo modulo legge
lo stato del suo piccolo bridge locale, importa i nuovi file nella struttura di
MyBeep e crea i corsi nuovi dopo che l'utente ha scelto percorso e anno.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

from config import (
    CATEGORIES,
    DATA_DIR,
    DEFAULT_DEGREE,
    DEGREES_FILE,
    ROOT,
    WEBEEPSYNC_STATE_FILE as STATE_FILE,
    get_bridge_config_path,
    load_settings,
)
from scraper.book_finder import scan_course

BRIDGE_CONFIG = get_bridge_config_path()

ARCHIVE_SUFFIXES = {".zip", ".rar", ".tar", ".tgz", ".tbz2", ".7z"}
TAR_SUFFIXES = (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".tbz2")
IGNORED_NAMES = {"__MACOSX", ".DS_Store", "Thumbs.db", "desktop.ini"}


class BridgeError(Exception):
    """Errore di comunicazione o di stato del bridge WeBeep Sync."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class PendingAssignments(BridgeError):
    """Alcuni corsi nuovi devono ancora essere assegnati a percorso e anno."""

    def __init__(self, groups: list[dict]):
        super().__init__(
            "assignments_required",
            "Indica percorso di studi e anno per i nuovi corsi.",
        )
        self.groups = groups


class SyncChanged(BridgeError):
    def __init__(self):
        super().__init__(
            "sync_changed",
            "È stata completata una nuova sincronizzazione. Ricarica i risultati.",
        )


# ---------------------------------------------------------------------------
# Utility nomi / percorsi
# ---------------------------------------------------------------------------


def clean_name(name: str) -> str:
    """Normalizza un nome proveniente da WeBeep/HTML/URL."""
    name = html.unescape(urllib.parse.unquote(str(name))).replace("\xa0", " ")
    name = re.sub(r"(?<=\w)\+(?=\w)", " ", name)
    name = "".join(ch for ch in name if ch >= " " and ch != "\x7f")
    name = re.sub(r"[\\/]", "_", name).strip()
    name = name.rstrip(".")
    return name or "_"


def norm_key(name: str) -> str:
    text = clean_name(name).casefold()
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def slugify(name: str) -> str:
    decomposed = unicodedata.normalize("NFKD", name)
    ascii_name = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    slug = re.sub(r"[^A-Za-z0-9]+", "_", ascii_name).strip("_")
    return slug or "corso"


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    if path.is_dir():
        index = 2
        while True:
            candidate = path.parent / f"{path.name} ({index})"
            if not candidate.exists():
                return candidate
            index += 1
    stem, suffix = path.stem, path.suffix
    index = 2
    while True:
        candidate = path.parent / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def path_parts(relative: str) -> list[str]:
    parts: list[str] = []
    for raw in str(relative or "").replace("\\", "/").split("/"):
        if raw in ("", "."):
            continue
        if raw == ".." or raw.startswith(".") or raw in IGNORED_NAMES:
            return []
        cleaned = clean_name(raw)
        if cleaned in ("", ".", ".."):
            continue
        parts.append(cleaned)
    return parts


def is_within(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Bridge WeBeep Sync
# ---------------------------------------------------------------------------


def _bridge_config() -> dict:
    ws_cfg = load_settings().get("webeepsync", {})
    default_port = int(ws_cfg.get("default_port") or 47821)
    config_path = get_bridge_config_path()
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        port = int(data.get("port") or default_port)
        token = str(data.get("token") or "")
        if not token:
            raise ValueError("token mancante")
        return {"port": port, "token": token}
    except (OSError, ValueError, json.JSONDecodeError):
        raise BridgeError(
            "offline",
            "WeBeep Sync non è in esecuzione o il bridge locale non è attivo. "
            "Avvia WeBeep Sync e riprova.",
        ) from None


def bridge_call(
    method: str, path: str, payload: dict | None = None, timeout: float | None = None
) -> dict:
    cfg = _bridge_config()
    if timeout is None:
        timeout = float(load_settings().get("webeepsync", {}).get("timeout_seconds") or 8)
    url = f"http://127.0.0.1:{cfg['port']}{path}"
    data = None
    headers = {
        "Accept": "application/json",
        "X-MyBeep-Token": cfg["token"],
    }
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        code = "bridge_error"
        message = f"WeBeep Sync ha risposto con errore {exc.code}."
        try:
            body = json.loads(exc.read().decode("utf-8"))
            code = str(body.get("error") or code)
            if code == "already_syncing":
                message = "È già in corso una sincronizzazione."
            elif code == "not_logged_in":
                message = "Accedi a WeBeep Sync prima di sincronizzare."
            elif body.get("message"):
                message = str(body["message"])
        except (json.JSONDecodeError, UnicodeDecodeError, OSError):
            pass
        raise BridgeError(code, message) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BridgeError(
            "offline",
            f"Impossibile contattare WeBeep Sync: {exc}",
        ) from None


# ---------------------------------------------------------------------------
# Corsi e metadati
# ---------------------------------------------------------------------------


def load_degrees() -> list[dict]:
    try:
        items = json.loads(DEGREES_FILE.read_text(encoding="utf-8"))
        if isinstance(items, list):
            return items
    except (OSError, json.JSONDecodeError):
        pass
    return [{"id": "ingegneria-fisica", "name": DEFAULT_DEGREE}]


def load_course_records() -> list[dict]:
    records: list[dict] = []
    for info_file in sorted(DATA_DIR.glob("Anno_*/*/course_info.json")):
        try:
            info = json.loads(info_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        year_folder = info_file.parent.parent.name
        try:
            year_index = int(year_folder.split("_", 1)[1])
        except (ValueError, IndexError):
            continue
        folder = info_file.parent
        records.append(
            {
                "info": info,
                "folder": folder,
                "year_folder": year_folder,
                "year_index": year_index,
                "folder_name": folder.name,
                "title": info.get("display_name")
                or info.get("name")
                or folder.name,
                "source_folder": info.get("source_folder") or "",
            }
        )
    return records


def _match_variants(value: str) -> set[str]:
    raw = clean_name(value)
    variants = {norm_key(raw)}
    no_brackets = re.sub(r"\s*\[[^\]]*\]\s*", " ", raw).strip()
    variants.add(norm_key(no_brackets))
    coded = re.match(
        r"^\d+\s*-\s*(.+?)\s*\([^)]*\)\s*\[[^\]]*\]\s*$", raw, re.IGNORECASE
    )
    if coded:
        variants.add(norm_key(coded.group(1)))
    variants.add(norm_key(re.sub(r"^\d+\s*-\s*", "", raw)))
    return {item for item in variants if item}


def match_course(records: list[dict], course_name: str) -> dict | None:
    wanted = _match_variants(course_name)
    if not wanted:
        return None

    # 1) corrispondenza esatta con la cartella di origine WeBeepSync
    for record in records:
        if record["source_folder"] and norm_key(record["source_folder"]) in wanted:
            return record

    # 2) corrispondenza esatta con titolo / nome visualizzato / cartella MyBeep
    for record in records:
        candidates = {
            norm_key(record["title"]),
            norm_key(record["info"].get("name") or ""),
            norm_key(record["folder_name"].replace("_", " ")),
        }
        if candidates & wanted:
            return record

    # 3) varianti dopo la rimozione di codice corso / anno / sezione
    for record in records:
        record_variants = _match_variants(record["source_folder"] or record["title"])
        if record_variants & wanted:
            return record
    return None


# ---------------------------------------------------------------------------
# Classificazione nelle sezioni MyBeep
# ---------------------------------------------------------------------------


def classify_top(name: str) -> str:
    key = norm_key(name)
    if any(
        token in key
        for token in (
            "slide",
            "lezione",
            "lezioni",
            "videolezione",
            "videolezioni",
            "appunti",
            "registrazione",
            "registrazioni",
            "materiale didattico",
            "materiali didattici",
            "teoria",
        )
    ):
        return "Slide_e_Appunti_Lezioni"
    if any(
        token in key
        for token in (
            "esercitazione",
            "esercitazioni",
            "esercizio",
            "esercizi",
            "esame",
            "esami",
            "appello",
            "appelli",
            "tema",
            "temi",
            "quiz",
            "laboratorio",
            "lab",
            "prova",
            "prove",
            "test",
            "bacheca",
            "avvisi",
        )
    ):
        return "Esercitazioni"
    if any(
        token in key
        for token in (
            "codice",
            "progetto",
            "progetti",
            "dispensa",
            "dispense",
            "materiale",
            "materiali",
            "extra",
            "altro",
            "informazioni",
            "risorse",
            "vhdl",
        )
    ):
        return "Materiali_Extra_e_Dispense"
    return "Materiali_Extra_e_Dispense"


def classify_filename(name: str) -> str:
    key = norm_key(Path(name).stem)
    if any(
        token in key
        for token in ("slide", "lezione", "lezioni", "appunti", "teoria")
    ):
        return "Slide_e_Appunti_Lezioni"
    if any(
        token in key
        for token in (
            "esercitazione",
            "esercitazioni",
            "esercizio",
            "esercizi",
            "esame",
            "esami",
            "appello",
            "appelli",
            "quiz",
            "lab",
            "prova",
            "tema",
            "temi",
        )
    ):
        return "Esercitazioni"
    if any(
        token in key
        for token in (
            "dispensa",
            "dispense",
            "formulario",
            "calendar",
            "programma",
            "progetto",
            "progetti",
            "codice",
            "vhdl",
            "regolamento",
        )
    ):
        return "Materiali_Extra_e_Dispense"
    return "Materiali_Extra_e_Dispense"


def _redundant_top(name: str) -> bool:
    return norm_key(name) in {
        "slide",
        "slides",
        "esercitazione",
        "esercitazioni",
        "esercizio",
        "esercizi",
    }


def _map_for(info: dict, key: str) -> dict[str, tuple[str, str]]:
    mapping: dict[str, tuple[str, str]] = {}
    raw = info.get(key)
    if not isinstance(raw, dict):
        return mapping
    for name, value in raw.items():
        if isinstance(value, (list, tuple)) and len(value) >= 1:
            section = str(value[0])
            prefix = str(value[1]) if len(value) > 1 else ""
            mapping[norm_key(name)] = (section, prefix)
        elif isinstance(value, dict):
            section = str(value.get("section") or "")
            prefix = str(value.get("prefix") or "")
            if section:
                mapping[norm_key(name)] = (section, prefix)
    return mapping


def resolve_destination(
    course_dir: Path, info: dict, relative_path: str
) -> tuple[str, Path, str] | None:
    parts = path_parts(relative_path)
    if not parts:
        return None

    top_map = _map_for(info, "webeep_map")
    root_map = _map_for(info, "webeep_root_map")

    if len(parts) == 1:
        filename = parts[0]
        mapped = root_map.get(norm_key(filename))
        if mapped:
            section, prefix = mapped
        else:
            section = classify_filename(filename)
            prefix = ""
        dest_dir = course_dir / section
        if prefix:
            dest_dir = dest_dir / clean_name(prefix)
        return section, dest_dir, filename

    top = parts[0]
    rest = parts[1:]
    mapped = top_map.get(norm_key(top))
    if mapped:
        section, prefix = mapped
    else:
        section = classify_top(top)
        prefix = "" if _redundant_top(top) else clean_name(top)

    dest_dir = course_dir / section
    if prefix:
        dest_dir = dest_dir / clean_name(prefix)
    if rest:
        dest_dir = dest_dir.joinpath(*rest[:-1])
    filename = rest[-1]
    if not is_within(dest_dir, course_dir):
        return None
    return section, dest_dir, filename


# ---------------------------------------------------------------------------
# Estrazione archivi e import file
# ---------------------------------------------------------------------------


def is_archive(path: Path) -> bool:
    suffix = path.suffix.lower()
    if suffix in ARCHIVE_SUFFIXES or path.name.lower().endswith(TAR_SUFFIXES):
        return True
    if suffix == "":
        try:
            if zipfile.is_zipfile(path):
                return True
            if tarfile.is_tarfile(path):
                return True
        except OSError:
            pass
        try:
            with path.open("rb") as handle:
                if handle.read(8).startswith(b"Rar!\x1a\x07"):
                    return True
        except OSError:
            pass
    return False


def _safe_parts(name: str) -> list[str] | None:
    name = name.replace("\\", "/")
    parts: list[str] = []
    for raw in name.split("/"):
        if raw in ("", "."):
            continue
        if raw == ".." or raw == "__MACOSX" or raw.startswith("."):
            return None
        cleaned = clean_name(raw)
        if cleaned in ("", ".", ".."):
            continue
        parts.append(cleaned)
    return parts or None


def _extract_zip(src: Path, dest: Path) -> bool:
    with zipfile.ZipFile(src) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            parts = _safe_parts(info.filename)
            if not parts:
                continue
            out = dest.joinpath(*parts)
            if not is_within(out, dest):
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            if out.exists():
                out = unique_path(out)
            with archive.open(info) as source, out.open("wb") as target:
                shutil.copyfileobj(source, target)
    return True


def _extract_tar(src: Path, dest: Path) -> bool:
    with tarfile.open(src) as archive:
        for member in archive.getmembers():
            if not member.isfile():
                continue
            parts = _safe_parts(member.name)
            if not parts:
                continue
            out = dest.joinpath(*parts)
            if not is_within(out, dest):
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            if out.exists():
                out = unique_path(out)
            source = archive.extractfile(member)
            if source is None:
                continue
            with source, out.open("wb") as target:
                shutil.copyfileobj(source, target)
    return True


def _extract_rar(src: Path, dest: Path) -> bool:
    temp = Path(tempfile.mkdtemp(prefix=".tmp_rar_", dir=str(dest.parent)))
    try:
        result = subprocess.run(
            ["unrar", "x", "-o+", "-idq", "-p-", str(src), str(temp) + "/"],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            return False
        for entry in sorted(temp.iterdir()):
            target = unique_path(dest / entry.name)
            shutil.move(str(entry), str(target))
        return True
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def extract_raw(src: Path, dest: Path) -> bool:
    dest.mkdir(parents=True, exist_ok=True)
    suffix = src.suffix.lower()
    try:
        is_rar = suffix == ".rar"
        if suffix == "":
            with src.open("rb") as handle:
                is_rar = handle.read(4) == b"Rar!"
        if is_rar:
            ok = _extract_rar(src, dest)
        elif suffix == ".zip" or (suffix == "" and zipfile.is_zipfile(src)):
            ok = _extract_zip(src, dest)
        elif suffix in {".tar", ".tgz", ".tbz2"} or src.name.lower().endswith(
            TAR_SUFFIXES
        ):
            ok = _extract_tar(src, dest)
        else:
            ok = False
    except (zipfile.BadZipFile, tarfile.TarError, OSError, subprocess.SubprocessError):
        return False
    if not ok:
        return False
    for junk in IGNORED_NAMES:
        path = dest / junk
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink(missing_ok=True)
    return any(dest.iterdir())


def flatten_single_root(dest: Path) -> None:
    entries = [entry for entry in dest.iterdir() if entry.name not in IGNORED_NAMES]
    if len(entries) != 1 or not entries[0].is_dir() or entries[0].is_symlink():
        return
    root = entries[0]
    for child in sorted(root.iterdir()):
        target = unique_path(dest / child.name)
        shutil.move(str(child), str(target))
    try:
        root.rmdir()
    except OSError:
        pass


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class CourseFileIndex:
    """Indice size -> file per evitare duplicati senza rileggere tutto."""

    def __init__(self, course_dir: Path):
        self.course_dir = course_dir
        self.by_size: dict[int, list[Path]] = {}
        self.hashes: dict[Path, str] = {}
        for path in course_dir.rglob("*"):
            if not path.is_file() or path.name == "course_info.json":
                continue
            try:
                relative = path.relative_to(course_dir)
            except ValueError:
                continue
            if any(part.startswith(".") for part in relative.parts):
                continue
            self._register(path)

    def _register(self, path: Path) -> None:
        try:
            size = path.stat().st_size
        except OSError:
            return
        self.by_size.setdefault(size, []).append(path)
        self.hashes.pop(path, None)

    def _forget(self, path: Path) -> None:
        self.hashes.pop(path, None)
        try:
            size = path.stat().st_size
        except OSError:
            size = None
        if size is None:
            return
        items = self.by_size.get(size)
        if not items:
            return
        self.by_size[size] = [item for item in items if item != path]

    def find_duplicate(self, size: int, digest: str) -> Path | None:
        for candidate in self.by_size.get(size, []):
            try:
                if candidate.stat().st_size != size:
                    continue
            except OSError:
                continue
            known = self.hashes.get(candidate)
            if known is None:
                try:
                    known = file_hash(candidate)
                except OSError:
                    continue
                self.hashes[candidate] = known
            if known == digest:
                return candidate
        return None


def _new_stats() -> dict:
    return {
        "new": 0,
        "updated": 0,
        "duplicates": 0,
        "archives": 0,
        "errors": [],
    }


def _merge_stats(target: dict, source: dict) -> None:
    for key in ("new", "updated", "duplicates", "archives"):
        target[key] += source[key]
    target["errors"].extend(source["errors"])


def import_file(
    src: Path,
    dest_dir: Path,
    filename: str,
    index: CourseFileIndex,
    stats: dict,
    updated: bool = False,
) -> Path | None:
    filename = clean_name(filename)
    if not filename:
        return None
    try:
        size = src.stat().st_size
        digest = file_hash(src)
    except OSError as exc:
        stats["errors"].append(f"{src.name}: {exc}")
        return None

    duplicate = index.find_duplicate(size, digest)
    target = dest_dir / filename

    if duplicate is not None:
        stats["duplicates"] += 1
        return duplicate

    action = "new"
    if target.exists():
        if target.is_file() and updated:
            index._forget(target)
            target.unlink()
            action = "updated"
        else:
            target = unique_path(target)

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
    except OSError as exc:
        stats["errors"].append(f"{src.name}: {exc}")
        return None

    index._register(target)
    stats[action] += 1
    return target


def import_tree(
    src_dir: Path,
    dest_dir: Path,
    index: CourseFileIndex,
    stats: dict,
    updated: bool = False,
) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    for entry in sorted(src_dir.iterdir(), key=lambda item: item.name.lower()):
        if entry.name in IGNORED_NAMES or entry.name.startswith("."):
            continue
        if entry.is_dir():
            import_tree(
                entry,
                dest_dir / clean_name(entry.name),
                index,
                stats,
                updated=updated,
            )
        elif entry.is_file():
            if is_archive(entry):
                stem = clean_name(entry.stem or entry.name)
                target_dir = dest_dir / stem
                if target_dir.exists() and not target_dir.is_dir():
                    target_dir = unique_path(target_dir)
                temp = Path(
                    tempfile.mkdtemp(prefix=".tmp_webeep_", dir=str(dest_dir))
                )
                try:
                    if extract_raw(entry, temp):
                        flatten_single_root(temp)
                        import_tree(temp, target_dir, index, stats, updated=updated)
                        stats["archives"] += 1
                    else:
                        stats["errors"].append(
                            f"Archivio non estratto: {entry.name}"
                        )
                        import_file(
                            entry,
                            dest_dir,
                            entry.name,
                            index,
                            stats,
                            updated=updated,
                        )
                finally:
                    shutil.rmtree(temp, ignore_errors=True)
                if target_dir.exists() and target_dir.is_dir():
                    try:
                        if not any(target_dir.iterdir()):
                            target_dir.rmdir()
                    except OSError:
                        pass
            else:
                import_file(
                    entry,
                    dest_dir,
                    entry.name,
                    index,
                    stats,
                    updated=updated,
                )


def _mirror_empty_dirs(
    course_dir: Path,
    info: dict,
    source_name: str,
    download_path: Path,
) -> None:
    """Crea in MyBeep anche eventuali sottocartelle vuote presenti in WeBeep Sync."""
    if not source_name:
        return
    source_root = (download_path / source_name).resolve()
    if not is_within(source_root, download_path) or not source_root.is_dir():
        return
    top_map = _map_for(info, "webeep_map")
    categories = info.setdefault("categories", list(CATEGORIES))
    for path in sorted(source_root.rglob("*")):
        if not path.is_dir():
            continue
        try:
            rel = path.relative_to(source_root).as_posix()
        except ValueError:
            continue
        parts = path_parts(rel)
        if not parts:
            continue
        top = parts[0]
        rest = parts[1:]
        mapped = top_map.get(norm_key(top))
        if mapped:
            section, prefix = mapped
        else:
            section = classify_top(top)
            prefix = "" if _redundant_top(top) else clean_name(top)
        dest_dir = course_dir / section
        if prefix:
            dest_dir = dest_dir / clean_name(prefix)
        if rest:
            dest_dir = dest_dir.joinpath(*rest)
        if not is_within(dest_dir, course_dir):
            continue
        dest_dir.mkdir(parents=True, exist_ok=True)
        if section not in categories:
            categories.append(section)


def import_course_files(
    record: dict,
    files: list[dict],
    download_path: Path,
    sync_id: int,
    source_name: str = "",
) -> dict:
    course_dir = record["folder"]
    info = record["info"]
    categories = info.setdefault("categories", list(CATEGORIES))
    for category in categories:
        (course_dir / category).mkdir(parents=True, exist_ok=True)
    _mirror_empty_dirs(
        course_dir,
        info,
        source_name or record.get("source_folder") or "",
        download_path,
    )
    index = CourseFileIndex(course_dir)
    stats = _new_stats()

    for item in files:
        try:
            src = Path(item["absolute_path"]).resolve()
        except (KeyError, TypeError, OSError):
            stats["errors"].append(f"Percorso non valido: {item.get('filename', '?')}")
            continue
        if not is_within(src, download_path) or not src.is_file():
            stats["errors"].append(f"File non trovato: {src}")
            continue

        rel = str(item.get("relative_path") or "")
        if not rel:
            course_root = download_path / item.get("coursename", "")
            try:
                rel = str(src.relative_to(course_root))
            except ValueError:
                stats["errors"].append(f"Percorso fuori dal corso: {src}")
                continue

        destination = resolve_destination(course_dir, info, rel)
        if destination is None:
            continue
        section, dest_dir, filename = destination

        if is_archive(src):
            stem = clean_name(Path(filename).stem or filename)
            target_dir = dest_dir / stem
            if target_dir.exists() and not target_dir.is_dir():
                target_dir = unique_path(target_dir)
            temp = Path(tempfile.mkdtemp(prefix=".tmp_webeep_", dir=str(course_dir)))
            try:
                if extract_raw(src, temp):
                    flatten_single_root(temp)
                    import_tree(
                        temp,
                        target_dir,
                        index,
                        stats,
                        updated=bool(item.get("updated")),
                    )
                    stats["archives"] += 1
                else:
                    stats["errors"].append(f"Archivio non estratto: {src.name}")
                    import_file(
                        src,
                        dest_dir,
                        filename,
                        index,
                        stats,
                        updated=bool(item.get("updated")),
                    )
            finally:
                shutil.rmtree(temp, ignore_errors=True)
            if target_dir.exists() and target_dir.is_dir():
                try:
                    if not any(target_dir.iterdir()):
                        target_dir.rmdir()
                except OSError:
                    pass
        else:
            import_file(
                src,
                dest_dir,
                filename,
                index,
                stats,
                updated=bool(item.get("updated")),
            )

        # Assicura che la sezione sia dichiarata nei metadati.
        categories = info.setdefault("categories", list(CATEGORIES))
        if section not in categories:
            categories.append(section)

    info["last_sync"] = now_iso()
    info["last_webeep_sync_id"] = sync_id
    try:
        info = scan_course(course_dir, info)
    except Exception as exc:  # non bloccare l'import per un errore di scansione
        stats["errors"].append(f"Scansione libri non riuscita: {exc}")
    (course_dir / "course_info.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return stats


# ---------------------------------------------------------------------------
# Creazione corso nuovo
# ---------------------------------------------------------------------------


def smart_title(value: str) -> str:
    raw = clean_name(value)
    words = raw.split()
    small = {
        "a",
        "ad",
        "al",
        "alla",
        "alle",
        "agli",
        "ai",
        "con",
        "da",
        "dal",
        "dalla",
        "delle",
        "dei",
        "del",
        "della",
        "di",
        "e",
        "ed",
        "gli",
        "i",
        "il",
        "in",
        "la",
        "le",
        "lo",
        "nel",
        "nella",
        "per",
        "su",
        "tra",
        "un",
        "una",
    }
    acronyms = {
        "AI",
        "API",
        "ASIC",
        "BJT",
        "CAD",
        "CLI",
        "CMOS",
        "CPU",
        "CRUD",
        "CSS",
        "DB",
        "DC",
        "DNS",
        "FPGA",
        "FSM",
        "GPU",
        "GUI",
        "HTML",
        "HTTP",
        "HTTPS",
        "HW",
        "IDE",
        "IP",
        "JDBC",
        "JSON",
        "JPA",
        "LAN",
        "ML",
        "MOS",
        "MVC",
        "ORM",
        "OS",
        "PCB",
        "PDF",
        "PID",
        "PLC",
        "REST",
        "RMS",
        "RTL",
        "SDK",
        "SPICE",
        "SQL",
        "SW",
        "TCP",
        "UDP",
        "UML",
        "URI",
        "URL",
        "USB",
        "VHDL",
        "VPN",
        "WAN",
        "XML",
    }
    out: list[str] = []
    for position, word in enumerate(words):
        lower = word.casefold()
        bare = lower.strip("()[],")
        if word.isupper() and bare.upper() in acronyms:
            out.append(word)
        elif word.isupper() and word.isalpha() and all(ch in "IVXLCDM" for ch in word):
            out.append(word)
        elif (
            word.isupper()
            and word.isalpha()
            and 2 <= len(word) <= 6
            and not any(ch in "AEIOU" for ch in word)
        ):
            out.append(word)
        elif position > 0 and bare in small:
            out.append(word.lower())
        elif "'" in word:
            prefix, _, suffix = word.partition("'")
            leading = ""
            rest = suffix
            for index, char in enumerate(suffix):
                if char.isalpha():
                    leading = suffix[:index]
                    rest = suffix[index:]
                    break
            out.append(
                prefix.lower()
                + "'"
                + leading
                + rest[:1].upper()
                + rest[1:].lower()
            )
        else:
            leading = ""
            rest = word
            for index, char in enumerate(word):
                if char.isalpha():
                    leading = word[:index]
                    rest = word[index:]
                    break
            out.append(leading + rest[:1].upper() + rest[1:].lower())
    return " ".join(out)


def derive_title(source_name: str) -> str:
    raw = clean_name(source_name)
    coded = re.match(
        r"^\d+\s*-\s*(.+?)\s*\([^)]*\)\s*\[[^\]]*\]\s*$", raw, re.IGNORECASE
    )
    if coded:
        raw = coded.group(1)
    raw = re.sub(r"\s*\[[^\]]*\]\s*", " ", raw).strip()
    return smart_title(raw) or clean_name(source_name)


def current_academic_year() -> str:
    today = datetime.now()
    start = today.year if today.month >= 9 else today.year - 1
    return f"{start}/{start + 1}"


def derive_academic_year(source_name: str) -> str:
    match = re.search(r"\[(\d{4})-(\d{2,4})\]", source_name)
    if match:
        start = int(match.group(1))
        return f"{start}/{start + 1}"
    return current_academic_year()


def _course_folder(year_folder: str, title: str) -> Path:
    year_dir = DATA_DIR / year_folder
    year_dir.mkdir(parents=True, exist_ok=True)
    slug = slugify(title)
    folder = year_dir / slug
    index = 2
    while folder.exists():
        folder = year_dir / f"{slug}_{index}"
        index += 1
    return folder


def create_course_from_assignment(
    source_name: str,
    assignment: dict,
    records: list[dict],
) -> dict:
    degrees = load_degrees()
    degree_names = {item.get("name") for item in degrees if item.get("name")}
    degree = str(assignment.get("degree") or "").strip()
    if degree not in degree_names:
        raise BridgeError(
            "invalid_degree",
            "Scegli un percorso di studi esistente per il nuovo corso.",
        )

    title = str(assignment.get("title") or "").strip() or derive_title(source_name)
    try:
        year_index = int(assignment.get("year_index") or 1)
    except (TypeError, ValueError):
        raise BridgeError("invalid_year", "Anno di corso non valido.") from None
    if year_index < 1 or year_index > 6:
        raise BridgeError("invalid_year", "Anno di corso non valido (1-6).")

    course_type = str(assignment.get("type") or "obbligatorio").strip()
    if course_type.casefold() == "a scelta":
        course_type = "a scelta"
    else:
        course_type = "obbligatorio"

    academic_year = (
        str(assignment.get("academic_year") or "").strip()
        or derive_academic_year(source_name)
    )
    teacher = str(assignment.get("teacher") or "").strip()

    year_folder = f"Anno_{year_index}"
    folder = _course_folder(year_folder, title)
    for category in CATEGORIES:
        (folder / category).mkdir(parents=True, exist_ok=True)

    info = {
        "name": title,
        "display_name": title,
        "year_index": year_index,
        "year_label": f"{year_index}° Anno",
        "type": course_type,
        "academic_year": academic_year,
        "teacher": teacher,
        "teacher_note": "Importato automaticamente da WeBeep Sync",
        "degree": degree,
        "books": {"theory": [], "practice": []},
        "textbook_pdf": None,
        "links": [],
        "categories": list(CATEGORIES),
        "notes": f"Importato automaticamente da WeBeep Sync ({source_name}).",
        "last_sync": None,
        "custom": False,
        "demo": False,
        "files": {},
        "imported_at": now_iso(),
        "source_folder": source_name,
        "webeep_course_name": source_name,
        "webeep_map": {},
        "webeep_root_map": {},
    }
    (folder / "course_info.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    record = {
        "info": info,
        "folder": folder,
        "year_folder": year_folder,
        "year_index": year_index,
        "folder_name": folder.name,
        "title": title,
        "source_folder": source_name,
    }
    records.append(record)
    return record


# ---------------------------------------------------------------------------
# Raccolta nuovi file e stato
# ---------------------------------------------------------------------------


def _baseline_files(course_name: str, download_path: Path) -> list[dict]:
    folder = (download_path / course_name).resolve()
    if not is_within(folder, download_path) or not folder.is_dir():
        return []
    files: list[dict] = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.name.startswith("."):
            continue
        if path.name in IGNORED_NAMES:
            continue
        try:
            relative = path.relative_to(folder).as_posix()
            size = path.stat().st_size
        except OSError:
            continue
        files.append(
            {
                "coursename": course_name,
                "filename": path.name,
                "absolute_path": str(path),
                "relative_path": relative,
                "filesize": size,
                "updated": False,
                "sync_id": 0,
                "baseline": True,
            }
        )
    return files


def collect_groups(
    status: dict,
    download_path: Path,
    records: list[dict],
    include_baseline: bool = True,
) -> list[dict]:
    grouped: dict[str, dict] = {}

    for item in status.get("new_files") or []:
        source_name = str(item.get("coursename") or "")
        if not source_name:
            continue
        group = grouped.setdefault(
            source_name,
            {
                "source_name": source_name,
                "files": [],
                "record": None,
                "baseline": False,
            },
        )
        group["files"].append(item)

    if include_baseline and download_path.is_dir():
        for course in status.get("courses") or []:
            if not course.get("should_sync"):
                continue
            source_name = str(course.get("name") or "")
            if not source_name or source_name in grouped:
                continue
            if match_course(records, source_name) is not None:
                continue
            files = _baseline_files(source_name, download_path)
            grouped[source_name] = {
                "source_name": source_name,
                "files": files,
                "record": None,
                "baseline": True,
            }

    groups: list[dict] = []
    for source_name, group in grouped.items():
        record = match_course(records, source_name)
        group["record"] = record
        group["known"] = record is not None
        group["course"] = None
        if record:
            group["course"] = {
                "year_folder": record["year_folder"],
                "folder_name": record["folder_name"],
                "title": record["title"],
                "degree": record["info"].get("degree") or "",
                "year_index": record["year_index"],
            }
        group["suggested"] = {
            "title": derive_title(source_name),
            "year_index": 1,
            "type": "obbligatorio",
            "academic_year": derive_academic_year(source_name),
            "teacher": "",
            "degree": "",
        }
        groups.append(group)

    groups.sort(key=lambda item: (item["known"], norm_key(item["source_name"])))
    return groups


def public_groups(groups: list[dict]) -> list[dict]:
    payload: list[dict] = []
    for group in groups:
        files = group["files"]
        sample = sorted({str(item.get("filename") or "") for item in files})
        payload.append(
            {
                "source_name": group["source_name"],
                "known": group["known"],
                "course": group["course"],
                "file_count": len(files),
                "empty": len(files) == 0,
                "sample": [name for name in sample if name][:8],
                "baseline": group["baseline"],
                "suggested": group["suggested"],
            }
        )
    return payload


def _candidate_download_paths(
    selected_names: list[str], current_path: Path
) -> list[dict]:
    home = Path.home()
    candidates: list[dict] = []
    try:
        entries = sorted(home.iterdir(), key=lambda item: item.name.lower())
    except OSError:
        entries = []
    for entry in entries:
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        if entry.resolve() == current_path.resolve():
            continue
        matches = 0
        for name in selected_names:
            try:
                if (entry / name).is_dir():
                    matches += 1
            except OSError:
                continue
        if matches:
            candidates.append({"path": str(entry), "matches": matches})
    candidates.sort(key=lambda item: (-item["matches"], item["path"]))
    return candidates[:5]


def _selected_courses(status: dict) -> list[dict]:
    return [
        course
        for course in status.get("courses") or []
        if course.get("should_sync")
    ]


def get_status() -> dict:
    degrees = load_degrees()
    try:
        status = bridge_call("GET", "/status", timeout=8)
    except BridgeError as exc:
        return {
            "connected": False,
            "error": exc.code,
            "message": exc.message,
            "degrees": degrees,
        }

    raw_download_path = str(status.get("download_path") or "").strip()
    download_path = (
        Path(raw_download_path)
        if raw_download_path
        else Path.home() / "WeBeep Sync"
    )

    records = load_course_records()
    groups = collect_groups(status, download_path, records)
    public = public_groups(groups)
    selected = _selected_courses(status)
    selected_names = [str(course.get("name") or "") for course in selected]
    current_matches = 0
    for name in selected_names:
        try:
            if (download_path / name).is_dir():
                current_matches += 1
        except OSError:
            continue

    progress = status.get("progress")
    public_progress = None
    if isinstance(progress, dict):
        public_progress = {
            "total": progress.get("total") or 0,
            "downloaded": progress.get("downloaded") or 0,
            "files": [
                {
                    "filename": (item or {}).get("filename") or "",
                    "downloaded": (item or {}).get("downloaded") or 0,
                    "total": (item or {}).get("total") or 0,
                }
                for item in (progress.get("files") or [])
            ],
        }

    selected_courses = []
    for course in selected:
        name = str(course.get("name") or "")
        record = match_course(records, name)
        selected_courses.append(
            {
                "id": course.get("id"),
                "name": name,
                "known": record is not None,
                "title": record.get("title") if record else None,
            }
        )

    state = load_state()
    return {
        "connected": True,
        "bridge": {
            "logged_in": bool(status.get("logged_in")),
            "syncing": bool(status.get("syncing")),
            "state": status.get("state") or "idle",
            "last_result": status.get("last_result"),
            "last_finished_at": status.get("last_finished_at"),
            "sync_id": int(status.get("sync_id") or 0),
            "new_files_sync_id": int(status.get("new_files_sync_id") or 0),
            "pending_version": int(status.get("pending_version") or 0),
            "last_synced": status.get("last_synced"),
            "download_path": str(download_path),
            "download_path_valid": bool(status.get("download_path_valid")),
            "progress": public_progress,
            "selected_count": len(selected),
            "download_path_matches": current_matches,
            "courses": selected_courses,
            "supports_course_selection": bool(
                status.get("supports_course_selection")
            ),
        },
        "download_path": str(download_path),
        "download_path_valid": bool(status.get("download_path_valid")),
        "download_path_matches": current_matches,
        "selected_count": len(selected),
        "candidates": _candidate_download_paths(selected_names, download_path),
        "groups": public,
        "total_files": sum(group["file_count"] for group in public),
        "new_courses_count": sum(1 for group in public if not group["known"]),
        "degrees": degrees,
        "last_import": state,
    }


def start_sync(course_ids: list | None = None) -> dict:
    """Avvia un sync; se indicato, limita il download ai corsi scelti."""
    if course_ids is None:
        return bridge_call("POST", "/sync", timeout=20)

    status = bridge_call("GET", "/status", timeout=8)
    selectable = {
        int(course["id"])
        for course in _selected_courses(status)
        if course.get("id") is not None
    }
    cleaned: list[int] = []
    for raw in course_ids:
        try:
            course_id = int(raw)
        except (TypeError, ValueError):
            raise BridgeError(
                "invalid_courses", "Selezione dei corsi non valida."
            ) from None
        if course_id not in selectable:
            raise BridgeError(
                "invalid_courses",
                "Uno dei corsi scelti non è selezionato in WeBeep Sync.",
            )
        if course_id not in cleaned:
            cleaned.append(course_id)
    if not cleaned:
        raise BridgeError(
            "no_courses", "Seleziona almeno un corso da sincronizzare."
        )
    return bridge_call("POST", "/sync", {"course_ids": cleaned}, timeout=20)


def load_state() -> dict:
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _save_state(summary: dict) -> None:
    STATE_FILE.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------


def import_pending(
    assignments: dict | None,
    expected_sync_id: int | None = None,
) -> dict:
    assignments = assignments or {}
    status = bridge_call("GET", "/status", timeout=10)
    if status.get("syncing"):
        raise BridgeError(
            "already_syncing",
            "La sincronizzazione è ancora in corso. Attendi che finisca.",
        )

    new_files_sync_id = int(status.get("new_files_sync_id") or 0)
    pending_version = int(status.get("pending_version") or 0)
    if expected_sync_id is not None and int(expected_sync_id) != pending_version:
        raise SyncChanged()

    raw_download_path = str(status.get("download_path") or "").strip()
    if not raw_download_path:
        raise BridgeError(
            "invalid_download_path",
            "WeBeep Sync non ha indicato una cartella di download.",
        )
    download_path = Path(raw_download_path).resolve()
    if not download_path.is_dir():
        raise BridgeError(
            "invalid_download_path",
            f"La cartella di WeBeep Sync non esiste: {download_path}",
        )

    records = load_course_records()
    groups = collect_groups(status, download_path, records)
    if not groups:
        return {
            "imported": True,
            "sync_id": new_files_sync_id,
            "pending_version": pending_version,
            "pending_acknowledged": True,
            "courses": [],
            "totals": {
                "new": 0,
                "updated": 0,
                "duplicates": 0,
                "archives": 0,
                "errors": [],
            },
            "created_courses": [],
        }

    missing = [
        group
        for group in groups
        if not group["known"] and group["source_name"] not in assignments
    ]
    if missing:
        raise PendingAssignments(missing)

    summary_courses: list[dict] = []
    created_courses: list[dict] = []
    totals = _new_stats()

    for group in groups:
        record = group["record"]
        created = False
        if record is None:
            assignment = assignments.get(group["source_name"]) or {}
            record = create_course_from_assignment(
                group["source_name"], assignment, records
            )
            created = True
            created_courses.append(
                {
                    "source_name": group["source_name"],
                    "title": record["title"],
                    "year_folder": record["year_folder"],
                    "folder_name": record["folder_name"],
                }
            )

        stats = import_course_files(
            record,
            group["files"],
            download_path,
            new_files_sync_id,
            source_name=group["source_name"],
        )
        _merge_stats(totals, stats)
        summary_courses.append(
            {
                "source_name": group["source_name"],
                "title": record["title"],
                "year_folder": record["year_folder"],
                "folder_name": record["folder_name"],
                "created": created,
                "baseline": group["baseline"],
                "new": stats["new"],
                "updated": stats["updated"],
                "duplicates": stats["duplicates"],
                "archives": stats["archives"],
                "errors": stats["errors"],
            }
        )

    acknowledged = False
    try:
        ack = bridge_call(
            "POST", "/ack", {"version": pending_version}, timeout=10
        )
        acknowledged = bool(ack.get("acknowledged"))
    except BridgeError:
        acknowledged = False

    summary = {
        "imported": True,
        "sync_id": new_files_sync_id,
        "pending_version": pending_version,
        "pending_acknowledged": acknowledged,
        "imported_at": now_iso(),
        "courses": summary_courses,
        "totals": totals,
        "created_courses": created_courses,
    }
    _save_state(summary)
    return summary


def set_download_path(path_value: str) -> dict:
    path_value = str(path_value or "").strip()
    if not path_value:
        raise BridgeError("invalid_path", "Percorso non valido.")
    if not Path(path_value).is_absolute():
        raise BridgeError("invalid_path", "Il percorso deve essere assoluto.")
    return bridge_call("POST", "/download-path", {"path": path_value}, timeout=15)
