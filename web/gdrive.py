"""Sincronizzazione locale -> Google Drive via rclone (--track-renames).

Replica esattamente la mappatura usata da ~/.local/bin/rclone-mybeep-sync.sh:
  ~/MyBeep/data/Anno_X/<corso>  ->  <remote>/<corso di laurea>/Anno <n>/<corso>

Usa `rclone sync --track-renames` invece di `copy`, così gli spostamenti di
sottocartelle/file fatti in MyBeep vengono riflessi su Drive senza duplicati.
Condivide il file di lock con gli unit systemd esterni per evitare sovrapposizioni.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import threading
from datetime import datetime
from pathlib import Path

from config import (
    DATA_DIR,
    DEFAULT_DEGREE,
    DEFAULT_REMOTE,
    GDRIVE_LOG_FILE,
    GDRIVE_STATUS_FILE,
    ROOT,
    get_gdrive_lock_path,
    get_gdrive_remote,
    get_rclone_options,
    get_state_dir,
)


def _status_file() -> Path:
    return GDRIVE_STATUS_FILE


def _log_file() -> Path:
    return GDRIVE_LOG_FILE


class GdriveError(Exception):
    """Errore operativo nella sincronizzazione Google Drive."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _state_dir() -> Path:
    return get_state_dir()


def _lock_path() -> Path:
    return get_gdrive_lock_path()


def _remote_base() -> str:
    return get_gdrive_remote()


def find_rclone() -> Path | None:
    """Individua il binario rclone anche quando PATH non include ~/.local/bin."""
    candidates: list[str] = []
    env_bin = os.environ.get("RCLONE_BIN")
    if env_bin:
        candidates.append(env_bin)
    candidates.append(str(Path.home() / ".local" / "bin" / "rclone"))
    which = shutil.which("rclone")
    if which:
        candidates.append(which)
    for item in candidates:
        path = Path(item)
        if path.is_file() and os.access(path, os.X_OK):
            return path
    return None


def _read_status_file() -> dict:
    status_file = _status_file()
    if status_file.exists():
        try:
            data = json.loads(status_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "status": "idle",
        "message": "Nessuna sincronizzazione Drive avviata da MyBeep",
        "started_at": None,
        "finished_at": None,
        "done": 0,
        "total": 0,
        "current": None,
        "scope": None,
    }


def _write_status_file(data: dict) -> None:
    status_file = _status_file()
    status_file.parent.mkdir(parents=True, exist_ok=True)
    status_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _append_log(line: str) -> None:
    log_file = _log_file()
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with open(log_file, "a", encoding="utf-8") as fh:
        fh.write(f"[{_now_iso()}] {line}\n")


def _tail_lines(path: Path, limit: int = 80, max_bytes: int = 65536) -> list[str]:
    if not path.is_file():
        return []
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            if size > max_bytes:
                fh.seek(-max_bytes, os.SEEK_END)
                fh.readline()  # scarta la prima riga potenzialmente troncata
            text = fh.read().decode("utf-8", errors="replace")
        return text.splitlines()[-limit:]
    except OSError:
        return []


_RE_COURSE_EXT = re.compile(r"^\[([^\]]+)\]\s+\((\d+)\)\s+(.+)$")
_RE_COURSE_INT = re.compile(r"^\[([^\]]+)\]\s+\((\d+)/(\d+)\)\s+sync\s+(.+)$")
_RE_BRACKET_TS = re.compile(r"^\[(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[^\]]*)\]")
_RE_RCLONE_TS = re.compile(r"^(\d{4}/\d{2}/\d{2}\s+\d{2}:\d{2}:\d{2})\s+")
_RE_STATS = re.compile(
    r"([\d.]+\s*[KMGTPE]?i?B)\s*/\s*([\d.]+\s*[KMGTPE]?i?B)\s*,\s*(\d+)%\s*,\s*([\d.]+\s*[KMGTPE]?i?B/s)\s*,\s*ETA\s*([^\s(]+)(?:\s*\(xfr#(\d+)/(\d+)\))?"
)
_RE_FILE_ACTION = re.compile(
    r"INFO\s*:\s*(.+?):\s*(Copied \(new\)|Copied \(replaced existing\)|Moved \(server-side\)|Deleted|Made directory(?:\s+with metadata.*)?)\s*$"
)
_ACTION_LABELS = {
    "Copied (new)": "caricato",
    "Copied (replaced existing)": "aggiornato",
    "Moved (server-side)": "spostato su Drive",
    "Deleted": "rimosso da Drive",
    "Made directory": "cartella creata",
}


def _extract_timestamp(line: str) -> str | None:
    stripped = line.strip()
    m_br = _RE_BRACKET_TS.match(stripped)
    if m_br:
        return m_br.group(1)
    m_rc = _RE_RCLONE_TS.match(stripped)
    if m_rc:
        try:
            dt = datetime.strptime(m_rc.group(1), "%Y/%m/%d %H:%M:%S")
            local_tz = datetime.now().astimezone().tzinfo
            return dt.replace(tzinfo=local_tz).isoformat(timespec="seconds")
        except ValueError:
            return None
    return None


def _human_course_title(rel_path: str, title_map: dict[str, str]) -> str:
    rel = rel_path.strip()
    if rel in title_map:
        return title_map[rel]
    leaf = rel.rsplit("/", 1)[-1]
    return leaf.replace("_", " ").strip() or rel


def _clean_eta(raw_eta: str) -> str | None:
    eta = raw_eta.strip()
    if not eta or eta == "-" or any(unit in eta for unit in ("y", "w", "d")):
        return None
    if eta == "0s":
        return None
    return eta


def parse_rclone_progress(
    lines: list[str],
    *,
    course_total: int = 0,
    title_map: dict[str, str] | None = None,
) -> dict:
    """Estrae avanzamento leggibile dai log rclone (interni o esterni)."""
    titles = title_map or {}
    start_idx = 0
    for idx, line in enumerate(lines):
        low = line.lower()
        if "avvio sync" in low:
            start_idx = idx

    course_done = 0
    total = max(int(course_total or 0), 0)
    current_course: str | None = None
    course_pct = 0
    transferred: str | None = None
    speed: str | None = None
    eta: str | None = None
    files_done: int | None = None
    files_total: int | None = None
    last_file: str | None = None
    last_action: str | None = None
    recent_actions: list[dict[str, str]] = []
    started_at: str | None = None
    last_activity_at: str | None = None
    completed_at: str | None = None

    for line in lines[start_idx:]:
        stripped = line.strip()
        if not stripped:
            continue
        ts = _extract_timestamp(stripped)
        if ts:
            if started_at is None:
                started_at = ts
            last_activity_at = ts
        if "sync completata" in stripped.lower():
            completed_at = ts or last_activity_at

        m_int = _RE_COURSE_INT.match(stripped)
        if m_int:
            course_done = int(m_int.group(2))
            total = max(total, int(m_int.group(3)))
            current_course = _human_course_title(m_int.group(4), titles)
            course_pct = 0
            transferred = None
            speed = None
            eta = None
            files_done = None
            files_total = None
            continue

        m_ext = _RE_COURSE_EXT.match(stripped)
        if m_ext:
            course_done = int(m_ext.group(2))
            total = max(total, course_done)
            current_course = _human_course_title(m_ext.group(3), titles)
            course_pct = 0
            transferred = None
            speed = None
            eta = None
            files_done = None
            files_total = None
            continue

        m_stats = _RE_STATS.search(stripped)
        if m_stats:
            transferred = f"{m_stats.group(1)} / {m_stats.group(2)}"
            course_pct = max(0, min(100, int(m_stats.group(3))))
            raw_speed = m_stats.group(4).strip()
            speed = None if raw_speed.startswith("0 ") else raw_speed
            eta = _clean_eta(m_stats.group(5))
            if m_stats.group(6) is not None and m_stats.group(7) is not None:
                files_done = int(m_stats.group(6))
                files_total = int(m_stats.group(7))
            continue

        m_act = _RE_FILE_ACTION.search(stripped)
        if m_act:
            raw_path = m_act.group(1).strip()
            raw_kind = m_act.group(2).strip()
            kind_key = "Made directory" if raw_kind.startswith("Made directory") else raw_kind
            name = Path(raw_path).name or raw_path
            label = _ACTION_LABELS.get(kind_key, kind_key)
            last_file = name
            last_action = label
            entry = {"name": name, "action": label}
            if not recent_actions or recent_actions[-1] != entry:
                recent_actions.append(entry)
                if len(recent_actions) > 5:
                    recent_actions = recent_actions[-5:]
            if (
                kind_key != "Made directory"
                and files_done is not None
                and files_total is not None
                and files_done < files_total
            ):
                files_done += 1

    if total > 1 and course_done > 0:
        overall = round(((course_done - 1 + (course_pct / 100.0)) / total) * 100)
    elif files_total and files_total > 0 and files_done is not None:
        overall = round((files_done / files_total) * 100)
    else:
        overall = course_pct

    overall = max(0, min(99 if current_course else 100, overall))

    if course_done == 0 and not transferred and not last_file:
        phase = "Preparazione e scansione cartelle…"
    elif course_pct >= 100:
        phase = "Finalizzazione corso su Google Drive…"
    elif transferred or files_total:
        if speed is None and eta is None and course_pct > 0:
            phase = "In attesa risposta da Google Drive…"
        else:
            phase = "Trasferimento file su Google Drive…"
    elif last_action == "cartella creata":
        phase = "Creazione cartelle su Google Drive…"
    else:
        phase = "Confronto file locali con Google Drive…"

    return {
        "percent": overall,
        "course_index": course_done,
        "course_total": total,
        "current_course": current_course,
        "course_percent": course_pct,
        "transferred": transferred,
        "speed": speed,
        "eta": eta,
        "files_done": files_done,
        "files_total": files_total,
        "last_file": last_file,
        "last_action": last_action,
        "recent_actions": list(reversed(recent_actions[-4:])),
        "phase": phase,
        "started_at": started_at,
        "last_activity_at": last_activity_at,
        "completed_at": completed_at,
    }


def _is_skip_only_tail(path: Path) -> bool:
    """True se l'ultima riga non vuota del log è solo uno skip del timer."""
    tail = [line.strip().lower() for line in _tail_lines(path, limit=5, max_bytes=4096) if line.strip()]
    if not tail:
        return True
    return "sync già in corso, salto" in tail[-1]


def _external_log_path() -> Path | None:
    state_dir = _state_dir()
    candidates = [
        state_dir / "rclone-mybeep-upload.log",
        state_dir / "rclone-mybeep-sync.log",
    ]
    existing = [p for p in candidates if p.is_file()]
    if not existing:
        return None
    active = [p for p in existing if not _is_skip_only_tail(p)]
    pool = active or existing
    return max(pool, key=lambda p: p.stat().st_mtime)


def _probe_external_lock() -> bool:
    """True se un processo esterno (timer/upload systemd) detiene il lock."""
    lock_file = _lock_path()
    if not lock_file.exists():
        return False
    try:
        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o644)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def course_sync_targets(
    year_folder: str | None = None,
    folder_name: str | None = None,
) -> list[tuple[Path, str, str]]:
    """Restituisce [(course_dir, remote_rel_path, display_title), ...] per rclone."""
    if year_folder or folder_name:
        if not year_folder or not folder_name:
            raise GdriveError(400, "Specifica sia anno che cartella del corso")
        course_dir = (DATA_DIR / year_folder / folder_name).resolve()
        if not course_dir.is_relative_to(DATA_DIR.resolve()) or not course_dir.is_dir():
            raise GdriveError(404, "Corso non trovato")
        dirs = [course_dir]
    else:
        dirs = sorted(p for p in DATA_DIR.glob("Anno_*/*") if p.is_dir())

    targets: list[tuple[Path, str, str]] = []
    for course_dir in dirs:
        info_file = course_dir / "course_info.json"
        degree = DEFAULT_DEGREE
        year: int | None = None
        title = course_dir.name
        if info_file.is_file():
            try:
                info = json.loads(info_file.read_text(encoding="utf-8"))
                degree = str(info.get("degree") or DEFAULT_DEGREE).strip() or DEFAULT_DEGREE
                raw_year = info.get("year_index")
                if raw_year is not None:
                    year = int(raw_year)
                title = str(info.get("display_name") or info.get("name") or course_dir.name)
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        if year is None:
            try:
                year = int(course_dir.parent.name.split("_", 1)[1])
            except (ValueError, IndexError):
                continue
        rel = f"{degree}/Anno {year}/{course_dir.name}"
        targets.append((course_dir, rel, title))
    return targets


class _SyncManager:
    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._running = False
        self._stop_requested = False
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None

    def status(self) -> dict:
        rclone = find_rclone()
        with self._guard:
            internal_running = self._running
        external_running = False if internal_running else _probe_external_lock()
        saved = _read_status_file()
        targets = course_sync_targets()
        title_map = {rel: title for _src, rel, title in targets}

        if external_running:
            ext_log = _external_log_path()
            all_lines = _tail_lines(ext_log, limit=6000, max_bytes=1_048_576) if ext_log else []
            progress = parse_rclone_progress(
                all_lines,
                course_total=len(targets),
                title_map=title_map,
            )
            course_lbl = (
                f"Corso {progress['course_index']}/{progress['course_total']}: {progress['current_course']}"
                if progress["current_course"] and progress["course_total"]
                else "Sincronizzazione automatica verso Google Drive in corso…"
            )
            return {
                **saved,
                "available": rclone is not None,
                "remote": _remote_base(),
                "running": True,
                "external": True,
                "can_stop": False,
                "status": "running",
                "message": course_lbl,
                "started_at": progress.get("started_at") or saved.get("started_at"),
                "done": max(0, int(progress.get("course_index") or 0) - 1),
                "total": int(progress.get("course_total") or len(targets)),
                "current": progress.get("current_course"),
                "progress": progress,
                "log": "\n".join(all_lines[-80:]),
            }

        running = internal_running
        if not running and saved.get("status") == "running":
            saved["status"] = "idle"
            saved["message"] = "Sincronizzazione precedente interrotta"
            _write_status_file(saved)

        int_lines = _tail_lines(_log_file(), limit=6000, max_bytes=1_048_576)
        scope_total = int(saved.get("total") or len(targets) or 0)
        progress = parse_rclone_progress(
            int_lines,
            course_total=scope_total,
            title_map=title_map,
        )
        display_lines = int_lines
        if not running and not saved.get("finished_at"):
            ext_log = _external_log_path()
            if ext_log:
                ext_lines = _tail_lines(ext_log, limit=600, max_bytes=131072)
                ext_prog = parse_rclone_progress(
                    ext_lines,
                    course_total=len(targets),
                    title_map=title_map,
                )
                if ext_prog.get("completed_at"):
                    saved = {
                        **saved,
                        "status": "done",
                        "finished_at": ext_prog["completed_at"],
                        "message": "Sincronizzazione automatica Google Drive completata.",
                    }
                    progress = {**ext_prog, "percent": 100}
                if not display_lines:
                    display_lines = ext_lines
        if not running and saved.get("status") == "done":
            progress["percent"] = 100

        return {
            **saved,
            "available": rclone is not None,
            "remote": _remote_base(),
            "running": running,
            "external": False,
            "can_stop": running,
            "progress": progress,
            "log": "\n".join(display_lines[-80:]),
        }

    def start(
        self,
        year_folder: str | None = None,
        folder_name: str | None = None,
    ) -> dict:
        rclone = find_rclone()
        if rclone is None:
            raise GdriveError(400, "Binario rclone non trovato sul sistema")

        targets = course_sync_targets(year_folder, folder_name)
        if not targets:
            raise GdriveError(400, "Nessun corso da sincronizzare in data/")

        scope = f"{year_folder}/{folder_name}" if year_folder and folder_name else "all"

        with self._guard:
            if self._running:
                raise GdriveError(409, "Sincronizzazione Google Drive già in corso.")

            lock_file = _lock_path()
            lock_file.parent.mkdir(parents=True, exist_ok=True)
            lock_fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o644)
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(lock_fd)
                raise GdriveError(
                    409,
                    "Una sincronizzazione Google Drive di sistema è già in corso.",
                ) from None

            self._running = True
            self._stop_requested = False
            self._proc = None

        status_data = {
            "status": "running",
            "message": "Avvio sincronizzazione Google Drive…",
            "started_at": _now_iso(),
            "finished_at": None,
            "done": 0,
            "total": len(targets),
            "current": targets[0][2],
            "scope": scope,
        }
        _write_status_file(status_data)
        _append_log(f"Avvio sync Google Drive ({scope}, {len(targets)} corsi) -> {_remote_base()}")

        thread = threading.Thread(
            target=self._run_worker,
            args=(rclone, targets, scope, lock_fd),
            daemon=True,
        )
        self._thread = thread
        thread.start()
        return {"started": True, "total": len(targets), "scope": scope}

    def stop(self) -> dict:
        with self._guard:
            if not self._running:
                return {"stopped": False, "reason": "Nessuna sincronizzazione avviata da MyBeep"}
            self._stop_requested = True
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        return {"stopped": True}

    def _run_worker(
        self,
        rclone: Path,
        targets: list[tuple[Path, str, str]],
        scope: str,
        lock_fd: int,
    ) -> None:
        remote = _remote_base()
        started_at = _read_status_file().get("started_at") or _now_iso()
        errors: list[str] = []
        done = 0

        try:
            for idx, (src, rel, title) in enumerate(targets, start=1):
                with self._guard:
                    if self._stop_requested:
                        break
                _write_status_file({
                    "status": "running",
                    "message": f"[{idx}/{len(targets)}] {title}",
                    "started_at": started_at,
                    "finished_at": None,
                    "done": idx - 1,
                    "total": len(targets),
                    "current": title,
                    "scope": scope,
                })
                _append_log(f"({idx}/{len(targets)}) sync {rel}")
                opts = get_rclone_options()
                cmd = [
                    str(rclone),
                    "sync",
                    str(src),
                    f"{remote}/{rel}",
                    "--track-renames",
                    "--create-empty-src-dirs",
                    "--fast-list",
                    "--transfers", str(opts.get("transfers", 4)),
                    "--checkers", str(opts.get("checkers", 8)),
                    "--tpslimit", str(opts.get("tpslimit", 8)),
                    "--tpslimit-burst", str(opts.get("tpslimit_burst", 10)),
                    "--drive-chunk-size", str(opts.get("drive_chunk_size", "64M")),
                    "--retries", str(opts.get("retries", 5)),
                    "--low-level-retries", str(opts.get("low_level_retries", 20)),
                    "--log-level", "INFO",
                    "--stats", str(opts.get("stats_interval", "10s")),
                    "--stats-one-line",
                ]
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    errors="replace",
                )
                with self._guard:
                    self._proc = proc
                    should_stop = self._stop_requested
                if should_stop and proc.poll() is None:
                    proc.terminate()

                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    line = raw_line.rstrip()
                    if line:
                        _append_log(f"  {line}")
                rc = proc.wait()
                with self._guard:
                    self._proc = None
                    stopped = self._stop_requested
                if stopped:
                    break
                if rc != 0:
                    errors.append(f"{title} (exit {rc})")
                done = idx

            with self._guard:
                stopped = self._stop_requested

            if stopped:
                final_status = "idle"
                message = "Sincronizzazione Google Drive interrotta."
            elif errors:
                final_status = "error"
                message = f"Completato con {len(errors)} errori: {', '.join(errors[:3])}"
            else:
                final_status = "done"
                message = (
                    f"Sincronizzati {done} corsi su Google Drive."
                    if done != 1
                    else f"Corso \"{targets[0][2]}\" sincronizzato su Google Drive."
                )

            _append_log(message)
            _write_status_file({
                "status": final_status,
                "message": message,
                "started_at": started_at,
                "finished_at": _now_iso(),
                "done": done,
                "total": len(targets),
                "current": None,
                "scope": scope,
            })
        except Exception as exc:
            _append_log(f"Errore imprevisto: {exc}")
            _write_status_file({
                "status": "error",
                "message": f"Errore sync Google Drive: {exc}",
                "started_at": started_at,
                "finished_at": _now_iso(),
                "done": done,
                "total": len(targets),
                "current": None,
                "scope": scope,
            })
        finally:
            with self._guard:
                self._proc = None
                self._running = False
                self._stop_requested = False
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(lock_fd)
            except OSError:
                pass


_MANAGER = _SyncManager()


def get_status() -> dict:
    return _MANAGER.status()


def start_sync(year_folder: str | None = None, folder_name: str | None = None) -> dict:
    return _MANAGER.start(year_folder, folder_name)


def stop_sync() -> dict:
    return _MANAGER.stop()
