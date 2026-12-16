"""Configurazione centralizzata di MyBeep.

Carica `config/settings.json` e `config/courses_config.json`, applicando
eventuali override da variabili d'ambiente (`MYBEEP_*`, `RCLONE_BIN`,
`XDG_STATE_HOME`).
"""
from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
SESSION_DIR = ROOT / "session"

SETTINGS_PATH = CONFIG_DIR / "settings.json"
COURSES_CONFIG_PATH = CONFIG_DIR / "courses_config.json"
STATE_PATH = SESSION_DIR / "state.json"
STATUS_FILE = DATA_DIR / "sync_status.json"
LOG_FILE = DATA_DIR / "sync_log.txt"
DEGREES_FILE = DATA_DIR / "degrees.json"
WEBEEPSYNC_STATE_FILE = DATA_DIR / "webeepsync_state.json"
GDRIVE_STATUS_FILE = DATA_DIR / "gdrive_sync_status.json"
GDRIVE_LOG_FILE = DATA_DIR / "gdrive_sync_log.txt"

DEFAULT_SETTINGS: dict[str, Any] = {
    "default_degree": "Ingegneria Fisica",
    "browser": "firefox",
    "categories": [
        "Slide_e_Appunti_Lezioni",
        "Esercitazioni",
        "Materiali_Extra_e_Dispense",
    ],
    "server": {
        "host": "127.0.0.1",
        "port": 8000,
    },
    "webeepsync": {
        "bridge_config": "~/.config/WeBeep Sync/bridge.json",
        "default_port": 47821,
        "timeout_seconds": 8,
    },
    "gdrive": {
        "remote": "gdrive:MyBeep",
        "lock_filename": "rclone-mybeep-sync.lock",
        "rclone_options": {
            "transfers": 4,
            "checkers": 8,
            "tpslimit": 8,
            "tpslimit_burst": 10,
            "drive_chunk_size": "64M",
            "retries": 5,
            "low_level_retries": 20,
            "stats_interval": "10s",
        },
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_settings(path: Path | None = None) -> dict[str, Any]:
    """Legge settings.json con fallback sui default e override da env."""
    cfg_path = path or SETTINGS_PATH
    loaded: dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                loaded = raw
        except (OSError, json.JSONDecodeError):
            loaded = {}
    settings = _deep_merge(DEFAULT_SETTINGS, loaded)

    if os.environ.get("MYBEEP_DEFAULT_DEGREE"):
        settings["default_degree"] = os.environ["MYBEEP_DEFAULT_DEGREE"].strip()
    if os.environ.get("MYBEEP_HOST"):
        settings["server"]["host"] = os.environ["MYBEEP_HOST"].strip()
    if os.environ.get("MYBEEP_PORT"):
        try:
            settings["server"]["port"] = int(os.environ["MYBEEP_PORT"])
        except ValueError:
            pass
    if os.environ.get("MYBEEP_BRIDGE_CONFIG"):
        settings["webeepsync"]["bridge_config"] = os.environ["MYBEEP_BRIDGE_CONFIG"].strip()
    if os.environ.get("MYBEEP_REMOTE"):
        settings["gdrive"]["remote"] = os.environ["MYBEEP_REMOTE"].strip()
    if os.environ.get("MYBEEP_BROWSER"):
        settings["browser"] = os.environ["MYBEEP_BROWSER"].strip().lower()

    return settings


def load_courses_config(path: Path | None = None) -> dict[str, Any]:
    """Legge courses_config.json (ritorna {} se assente o invalido)."""
    cfg_path = path or COURSES_CONFIG_PATH
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except (OSError, json.JSONDecodeError):
            pass
    return {}


def get_categories() -> tuple[str, ...]:
    cats = load_settings().get("categories") or DEFAULT_SETTINGS["categories"]
    return tuple(str(c) for c in cats if str(c).strip())


def get_default_degree() -> str:
    val = str(load_settings().get("default_degree") or "").strip()
    return val or "Ingegneria Fisica"


def get_browser() -> str:
    val = str(load_settings().get("browser") or "").strip().lower()
    return val if val in ("firefox", "chromium", "webkit") else "firefox"


def get_default_academic_year() -> str:
    """Ritorna l'AA precedente a current_academic_year (es. '2025/2026')."""
    cfg = load_courses_config()
    raw = str(cfg.get("current_academic_year") or "2026/2027")
    try:
        start = int(raw.split("/")[0]) - 1
        return f"{start}/{start + 1}"
    except (ValueError, IndexError):
        return "2025/2026"


def get_bridge_config_path() -> Path:
    raw = str(
        load_settings().get("webeepsync", {}).get("bridge_config")
        or DEFAULT_SETTINGS["webeepsync"]["bridge_config"]
    )
    return Path(raw).expanduser()


def get_gdrive_remote() -> str:
    raw = str(
        load_settings().get("gdrive", {}).get("remote")
        or DEFAULT_SETTINGS["gdrive"]["remote"]
    )
    return raw.rstrip("/")


def get_rclone_options() -> dict[str, Any]:
    return dict(load_settings().get("gdrive", {}).get("rclone_options") or {})


def get_state_dir() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state"))


def get_gdrive_lock_path() -> Path:
    filename = str(
        load_settings().get("gdrive", {}).get("lock_filename")
        or DEFAULT_SETTINGS["gdrive"]["lock_filename"]
    )
    return get_state_dir() / filename


# Costanti caricate all'avvio per compatibilità con import diretti
_INITIAL_SETTINGS = load_settings()
CATEGORIES: tuple[str, ...] = tuple(_INITIAL_SETTINGS["categories"])
DEFAULT_DEGREE: str = str(_INITIAL_SETTINGS["default_degree"])
DEFAULT_REMOTE: str = str(_INITIAL_SETTINGS["gdrive"]["remote"]).rstrip("/")
