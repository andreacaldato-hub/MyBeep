"""Autenticazione SSO PoliMi/WeBeep via Playwright.

WeBeep (https://webeep.polimi.it) usa SSO Shibboleth/PoliMi, spesso con 2FA.
Il login è interattivo: viene aperto Chromium in modalità non-headless, l'utente
completa il login universitario e al termine lo stato completo della sessione
(cookie Moodle, Shibboleth, sesskey) viene salvato in session/state.json.

Tutti gli scraping successivi riusano storage_state=session/state.json in
modalità headless.
"""
from __future__ import annotations

import configparser
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from config import get_browser

WEBBEEP_URL = "https://webeep.polimi.it"

# Domini autorizzati quando si importa la sessione dal profilo Firefox dell'utente.
ALLOWED_COOKIE_DOMAIN_SUFFIX = "polimi.it"

# Pattern che indicano che NON si è autenticati
LOGIN_MARKERS = ("/login/", "login/index.php", "aunicalogin")


def _launch_browser(playwright, *, headless: bool, browser_name: str | None = None):
    name = (browser_name or get_browser()).strip().lower()
    if name not in ("firefox", "chromium", "webkit"):
        name = "firefox"
    return getattr(playwright, name).launch(headless=headless), name


def _is_polimi_host(host: str) -> bool:
    h = (host or "").strip().lower().lstrip(".")
    return h == ALLOWED_COOKIE_DOMAIN_SUFFIX or h.endswith("." + ALLOWED_COOKIE_DOMAIN_SUFFIX)


def _decompress_mozlz4(data: bytes) -> bytes:
    """Decomprime un file Firefox .jsonlz4 (header mozLz40\\0 + LZ4 block)."""
    if len(data) < 12 or data[:8] != b"mozLz40\x00":
        raise ValueError("Formato mozLz4 non valido")
    expected_len = struct.unpack("<I", data[8:12])[0]
    src = data[12:]
    src_len = len(src)
    pos = 0
    out = bytearray()

    while pos < src_len:
        token = src[pos]
        pos += 1

        lit_len = token >> 4
        if lit_len == 15:
            while pos < src_len:
                b = src[pos]
                pos += 1
                lit_len += b
                if b != 255:
                    break
        if lit_len:
            out.extend(src[pos : pos + lit_len])
            pos += lit_len

        if pos >= src_len:
            break

        if pos + 2 > src_len:
            raise ValueError("Blocco LZ4 troncato")
        offset = src[pos] | (src[pos + 1] << 8)
        pos += 2
        if offset == 0 or offset > len(out):
            raise ValueError("Offset LZ4 non valido")

        match_len = (token & 0x0F) + 4
        if (token & 0x0F) == 15:
            while pos < src_len:
                b = src[pos]
                pos += 1
                match_len += b
                if b != 255:
                    break

        start = len(out) - offset
        if offset >= match_len:
            out.extend(out[start : start + match_len])
        else:
            for i in range(match_len):
                out.append(out[start + i])

    if len(out) != expected_len:
        raise ValueError(f"Dimensione decompressa inattesa ({len(out)} != {expected_len})")
    return bytes(out)


def find_firefox_profile(profile_override: str | Path | None = None) -> Path | None:
    """Individua il profilo Firefox predefinito dell'utente."""
    env_override = profile_override or os.environ.get("MYBEEP_FIREFOX_PROFILE")
    if env_override:
        p = Path(env_override).expanduser()
        if p.is_dir():
            return p

    roots = [
        Path.home() / ".mozilla" / "firefox",
        Path.home() / ".config" / "mozilla" / "firefox",
        Path.home() / "snap" / "firefox" / "common" / ".mozilla" / "firefox",
        Path.home() / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox",
    ]
    for root in roots:
        if not root.is_dir():
            continue
        ini = root / "profiles.ini"
        if ini.is_file():
            cfg = configparser.RawConfigParser()
            try:
                cfg.read(ini, encoding="utf-8")
            except (OSError, configparser.Error):
                cfg = None
            if cfg is not None:
                # 1) Sezione [Install*] -> profilo attivo del Firefox di sistema
                for section in cfg.sections():
                    if section.startswith("Install") and cfg.has_option(section, "Default"):
                        rel = cfg.get(section, "Default").strip()
                        candidate = (root / rel) if not os.path.isabs(rel) else Path(rel)
                        if candidate.is_dir():
                            return candidate
                # 2) Sezione [Profile*] con Default=1
                for section in cfg.sections():
                    if section.startswith("Profile") and cfg.get(section, "Default", fallback="0").strip() == "1":
                        raw_path = cfg.get(section, "Path", fallback="").strip()
                        is_rel = cfg.get(section, "IsRelative", fallback="1").strip() == "1"
                        candidate = (root / raw_path) if is_rel else Path(raw_path)
                        if candidate.is_dir():
                            return candidate
        # Fallback: profilo modificato più di recente con cookies.sqlite
        candidates = [p.parent for p in root.glob("*/cookies.sqlite") if p.is_file()]
        if candidates:
            return max(candidates, key=lambda d: (d / "cookies.sqlite").stat().st_mtime)
    return None


def _map_samesite(raw: object, secure: bool) -> str:
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low == "strict":
            return "Strict"
        if low == "none":
            return "None" if secure else "Lax"
        return "Lax"
    try:
        code = int(raw)
    except (TypeError, ValueError):
        return "Lax"
    if code == 2:
        return "Strict"
    if code == 1:
        return "Lax"
    return "None" if secure else "Lax"


def _read_firefox_polimi_cookies(profile_dir: Path) -> list[dict]:
    """Legge in sola lettura i soli cookie *.polimi.it dal profilo Firefox."""
    by_key: dict[tuple[str, str, str], dict] = {}

    # 1) Cookie persistenti da cookies.sqlite (copiato in temp per non bloccare Firefox)
    cookies_db = profile_dir / "cookies.sqlite"
    if cookies_db.is_file():
        with tempfile.TemporaryDirectory(prefix="mybeep_ff_") as tmp:
            tmp_dir = Path(tmp)
            for suffix in ("", "-wal", "-shm"):
                src = profile_dir / f"cookies.sqlite{suffix}"
                if src.is_file():
                    try:
                        shutil.copy2(src, tmp_dir / src.name)
                    except OSError:
                        pass
            db_copy = tmp_dir / "cookies.sqlite"
            if db_copy.is_file():
                conn = sqlite3.connect(f"file:{db_copy}?mode=ro", uri=True)
                try:
                    cur = conn.execute(
                        "SELECT host, name, value, path, expiry, isSecure, isHttpOnly, sameSite "
                        "FROM moz_cookies WHERE host = ? OR host LIKE ?",
                        (ALLOWED_COOKIE_DOMAIN_SUFFIX, f"%.{ALLOWED_COOKIE_DOMAIN_SUFFIX}"),
                    )
                    for host, name, value, path, expiry, is_secure, is_httponly, same_site in cur.fetchall():
                        if not _is_polimi_host(host):
                            continue
                        exp = int(expiry) if expiry is not None else -1
                        if exp > 10**12:
                            exp = exp // 1000
                        secure = bool(is_secure)
                        cookie = {
                            "name": str(name),
                            "value": str(value),
                            "domain": str(host),
                            "path": str(path or "/"),
                            "expires": exp if exp > 0 else -1,
                            "httpOnly": bool(is_httponly),
                            "secure": secure,
                            "sameSite": _map_samesite(same_site, secure),
                        }
                        by_key[(cookie["domain"], cookie["path"], cookie["name"])] = cookie
                except sqlite3.Error:
                    pass
                finally:
                    conn.close()

    # 2) Cookie di sessione (MoodleSession, _shibsession_*, ecc.) da sessionstore
    session_files = [
        profile_dir / "sessionstore-backups" / "recovery.jsonlz4",
        profile_dir / "sessionstore.jsonlz4",
        profile_dir / "sessionstore-backups" / "recovery.baklz4",
    ]
    existing_sessions = [p for p in session_files if p.is_file()]
    existing_sessions.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for session_file in existing_sessions:
        try:
            raw = session_file.read_bytes()
            payload = json.loads(_decompress_mozlz4(raw).decode("utf-8"))
        except (OSError, ValueError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        raw_cookies: list[dict] = []
        if isinstance(payload.get("cookies"), list):
            raw_cookies.extend(payload["cookies"])
        for win in payload.get("windows") or []:
            if isinstance(win, dict) and isinstance(win.get("cookies"), list):
                raw_cookies.extend(win["cookies"])
        for item in raw_cookies:
            if not isinstance(item, dict):
                continue
            host = str(item.get("host") or "")
            name = str(item.get("name") or "")
            if not name or not _is_polimi_host(host):
                continue
            secure = bool(item.get("secure"))
            raw_exp = item.get("expiry")
            exp = -1
            if isinstance(raw_exp, (int, float)) and raw_exp > 0:
                exp = int(raw_exp // 1000) if raw_exp > 10**12 else int(raw_exp)
            cookie = {
                "name": name,
                "value": str(item.get("value") or ""),
                "domain": host,
                "path": str(item.get("path") or "/"),
                "expires": exp,
                "httpOnly": bool(item.get("httponly")),
                "secure": secure,
                "sameSite": _map_samesite(item.get("sameSite"), secure),
            }
            by_key[(cookie["domain"], cookie["path"], cookie["name"])] = cookie
        break

    return list(by_key.values())


def import_firefox_session(
    state_path: Path | None = None,
    *,
    profile_dir: Path | None = None,
    base_url: str = WEBBEEP_URL,
    verify: bool = True,
) -> tuple[bool, int]:
    """Importa i cookie *.polimi.it dal profilo Firefox locale in session/state.json.

    Ritorna (sessione_valida, numero_cookie_salvati).
    """
    state_path = Path(state_path) if state_path else default_state_path()
    profile = profile_dir or find_firefox_profile()
    if profile is None:
        return False, 0
    cookies = _read_firefox_polimi_cookies(profile)
    if not cookies:
        return False, 0
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps({"cookies": cookies, "origins": []}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    try:
        os.chmod(state_path, 0o600)
    except OSError:
        pass
    if not verify:
        return True, len(cookies)
    return verify_session(state_path, base_url=base_url), len(cookies)


class SessionMissingError(FileNotFoundError):
    """Sessione non ancora creata (manca session/state.json)."""


class SessionExpiredError(RuntimeError):
    """La sessione salvata non è più valida."""


def default_state_path() -> Path:
    return Path(__file__).resolve().parent.parent / "session" / "state.json"


def is_logged_page(url: str, html: str = "") -> bool:
    """True se l'URL/HTML corrente non corrisponde a una pagina di login."""
    low = url.lower()
    if any(marker in low for marker in LOGIN_MARKERS):
        return False
    if html and "login/index.php" in html[:20000].lower():
        return False
    return True


def interactive_login(
    state_path: Path | None = None,
    base_url: str = WEBBEEP_URL,
    browser_name: str | None = None,
    isolated: bool = False,
) -> Path:
    """Esegue il login WeBeep e salva lo stato in session/state.json.

    Con Firefox (default) usa il Firefox di sistema dell'utente con il suo
    profilo e importa i soli cookie *.polimi.it, così account/CIE/password
    restano disponibili senza aprire un profilo vuoto. Usa `isolated=True`
    (o un altro browser) per la finestra Playwright isolata.
    """
    state_path = Path(state_path) if state_path else default_state_path()
    state_path.parent.mkdir(parents=True, exist_ok=True)

    chosen_name = (browser_name or get_browser()).strip().lower()
    if not isolated and chosen_name == "firefox":
        profile = find_firefox_profile()
        firefox_bin = shutil.which("firefox")
        if profile is not None and firefox_bin:
            print(f"Profilo Firefox rilevato: {profile}")
            ok, count = import_firefox_session(state_path, profile_dir=profile, base_url=base_url, verify=True)
            if ok:
                print(f"Sessione WeBeep già attiva nel tuo Firefox ({count} cookie importati)!")
                print(f"Sessione salvata in {state_path}")
                return state_path

            print(f"Apertura di {base_url} nel tuo Firefox...")
            subprocess.Popen(
                [firefox_bin, base_url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            print("Completa il login SSO PoliMi nel tuo Firefox (con il tuo account/CIE).")
            print("Quando vedi la home di WeBeep, attendi ~5 secondi e premi INVIO.")
            print()
            while True:
                answer = input("Premi INVIO per importare la sessione dal tuo Firefox (o 'q' per annullare): ").strip().lower()
                if answer in ("q", "quit", "exit"):
                    raise SessionExpiredError("Login annullato dall'utente.")
                # Firefox aggiorna recovery.jsonlz4 ogni ~15s: proviamo più volte se necessario.
                valid = False
                count = 0
                for attempt in range(5):
                    valid, count = import_firefox_session(
                        state_path, profile_dir=profile, base_url=base_url, verify=True
                    )
                    if valid:
                        break
                    if attempt < 4:
                        print("  In attesa che Firefox salvi i cookie di sessione (attendo 4s)...")
                        time.sleep(4)
                if valid:
                    print(f"Sessione valida importata dal tuo Firefox ({count} cookie)!")
                    print(f"Sessione salvata in {state_path}")
                    return state_path
                print("Sessione WeBeep non ancora valida nei file di Firefox.")
                print("Assicurati di aver completato il login su webeep.polimi.it nel tuo Firefox, poi riprova.")

    with sync_playwright() as p:
        browser, chosen = _launch_browser(p, headless=False, browser_name=browser_name)
        print(f"Apertura di {base_url} in {chosen.capitalize()} (non-headless)...")
        context = browser.new_context(viewport={"width": 1366, "height": 900}, locale="it-IT")
        page = context.new_page()
        page.goto(base_url, wait_until="domcontentloaded", timeout=60000)
        print("Completa il login SSO PoliMi nella finestra del browser")
        print("(inclusa l'eventuale 2FA / autenticazione multifattore).")
        print()
        while True:
            answer = input("Premi INVIO quando hai completato il login [invio] oppure 'r' per riprovare: ").strip().lower()
            if answer in ("r", "retry"):
                page.goto(base_url, wait_until="domcontentloaded", timeout=60000)
                continue
            break

        page.wait_for_timeout(1500)
        url = page.url or ""
        try:
            html = page.content()
        except Exception:
            html = ""
        if not is_logged_page(url, html):
            print("ATTENZIONE: il browser sembra ancora sulla pagina di login.")
            print("La sessione salvata potrebbe non essere valida: in tal caso rilanciare --login.")
        context.storage_state(path=str(state_path))
        browser.close()

    print(f"Sessione salvata in {state_path}")
    return state_path


def create_logged_context(
    playwright,
    state_path: Path | None = None,
    headless: bool = True,
    browser_name: str | None = None,
):
    """Crea browser+context riusando lo storage_state salvato.

    Solleva SessionMissingError se session/state.json non esiste.
    """
    state_path = Path(state_path) if state_path else default_state_path()
    if not state_path.exists():
        raise SessionMissingError(
            "Sessione non trovata in "
            f"{state_path}.\nEsegui prima: python run.py --login"
        )
    try:
        json.loads(state_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise SessionMissingError(
            f"Sessione non leggibile ({state_path}): {exc}. Rilancia: python run.py --login"
        ) from exc
    browser, _ = _launch_browser(playwright, headless=headless, browser_name=browser_name)
    context = browser.new_context(
        storage_state=str(state_path),
        viewport={"width": 1366, "height": 900},
        locale="it-IT",
    )
    return browser, context


def verify_session(state_path: Path | None = None, base_url: str = WEBBEEP_URL) -> bool:
    """Verifica in headless che la sessione salvata sia ancora valida."""
    try:
        with sync_playwright() as p:
            browser, context = create_logged_context(p, state_path, headless=True)
            try:
                page = context.new_page()
                page.goto(base_url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(1500)
                url = page.url or ""
                try:
                    html = page.content()
                except Exception:
                    html = ""
                return is_logged_page(url, html)
            finally:
                browser.close()
    except (SessionMissingError, Exception):
        return False


def ensure_valid_session(context, base_url: str = WEBBEEP_URL) -> None:
    """Naviga sulla home e solleva SessionExpiredError se si finisce sul login."""
    page = context.new_page()
    try:
        page.goto(base_url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(1200)
        url = page.url or ""
        try:
            html = page.content()
        except Exception:
            html = ""
        if not is_logged_page(url, html):
            raise SessionExpiredError(
                "Sessione WeBeep scaduta o non valida.\n"
                "Rilancia il login con: python run.py --login"
            )
    finally:
        page.close()
