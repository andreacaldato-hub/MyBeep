"""Client HTTP veloce per l'Archivio registrazioni didattica PoliMi (id_servizio=2314).

Usa i cookie di sessione salvati in session/state.json (aggiornandoli dal profilo
Firefox locale se necessario) per interrogare ArchivioListActivity.do con i filtri
di Anno Accademico e Corso, elencare tutte le registrazioni e risolvere al volo il
link di riproduzione (SharePoint / Webex) di ciascun video.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from scraper.auth import default_state_path, import_firefox_session

ARCHIVE_ENTRY_URL = "https://aunicalogin.polimi.it/aunicalogin/getservizio.xml?id_servizio=2314"
ARCHIVE_HOST = "onlineservices.polimi.it"
WEBEEP_HOST = "webeep.polimi.it"
WEBEEP_SHIB_URL = "https://webeep.polimi.it/auth/shibboleth/index.php"
SESSION_TTL_SECONDS = 900  # 15 minuti
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"


class PolimiAuthError(RuntimeError):
    """Sessione PoliMi mancante o scaduta."""


class PolimiRecordingsError(RuntimeError):
    """Errore durante la comunicazione con l'archivio PoliMi."""


def _force_https(request: httpx.Request) -> None:
    if request.url.scheme == "http" and request.url.host.endswith("polimi.it"):
        request.url = request.url.copy_with(scheme="https")


def _extract_teacher_from_course(course_text: str) -> str:
    """Estrae il nome del docente dalla colonna Corso (es. '082740 - ANALISI 1 (RIZZI CECILIA)')."""
    groups = re.findall(r"\(([A-ZÀ-ÖØ-Ý' .,\-]{3,})\)", course_text or "")
    for grp in reversed(groups):
        low = grp.lower()
        if any(
            skip in low
            for skip in ("modulo", "ing.", "ingegneria", "progetto", "settore", "sezione", "semestre")
        ):
            continue
        parts = grp.strip().split()
        out = []
        for p in parts:
            if "'" in p:
                out.append("'".join(x.capitalize() for x in p.split("'")))
            else:
                out.append(p.capitalize())
        return " ".join(out)
    return ""


def _parse_transfer_id(href: str) -> str:
    m = re.search(r"transfer_id=(\d+)", href or "")
    return m.group(1) if m else ""


_ACCENT_TO_APOS = str.maketrans({
    "à": "a'", "è": "e'", "é": "e'", "ì": "i'", "ò": "o'", "ù": "u'",
    "À": "A'", "È": "E'", "É": "E'", "Ì": "I'", "Ò": "O'", "Ù": "U'",
})


def _alternate_accent_query(text: str) -> str | None:
    """Alterna vocali accentate <-> apostrofo (es. PROBABILITÀ <-> PROBABILITA')."""
    if not text:
        return None
    if any(ch in _ACCENT_TO_APOS for ch in text):
        alt = text.translate(_ACCENT_TO_APOS)
        return alt if alt != text else None
    apos_map = [("A'", "À"), ("E'", "È"), ("I'", "Ì"), ("O'", "Ò"), ("U'", "Ù"),
                ("a'", "à"), ("e'", "è"), ("i'", "ì"), ("o'", "ò"), ("u'", "ù")]
    alt = text
    for src, dst in apos_map:
        alt = alt.replace(src, dst)
    return alt if alt != text else None


def _load_polimi_cookies(*, refresh_firefox: bool = False) -> httpx.Cookies:
    state_path: Path = default_state_path()
    if refresh_firefox or not state_path.exists():
        try:
            import_firefox_session(state_path, verify=False)
        except Exception:
            pass
    if not state_path.exists():
        raise PolimiAuthError(
            "Sessione PoliMi non trovata. Accedi a Servizi Online / WeBeep su Firefox "
            "oppure esegui `python run.py --login`."
        )
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PolimiAuthError(f"File sessione non leggibile: {exc}") from exc

    jar = httpx.Cookies()
    for c in payload.get("cookies") or []:
        name = c.get("name")
        if not name:
            continue
        jar.set(
            name,
            str(c.get("value") or ""),
            domain=str(c.get("domain") or ""),
            path=str(c.get("path") or "/"),
        )
    return jar


class _PolimiArchiveSession:
    """Gestisce una sessione httpx persistente verso ArchivioListActivity.do."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client: httpx.Client | None = None
        self._form_action: str | None = None
        self._created_at: float = 0.0
        # transfer_id -> preview_href relativo alla sessione corrente
        self._preview_links: dict[str, str] = {}

    def _close_unlocked(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
        self._client = None
        self._form_action = None
        self._created_at = 0.0
        self._preview_links.clear()

    def _load_cookies(self, refresh_firefox: bool = False) -> httpx.Cookies:
        return _load_polimi_cookies(refresh_firefox=refresh_firefox)

    def _open_archive_unlocked(self, *, refresh_firefox: bool = False) -> None:
        self._close_unlocked()
        jar = self._load_cookies(refresh_firefox=refresh_firefox)
        client = httpx.Client(
            cookies=jar,
            follow_redirects=True,
            timeout=30.0,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"},
            event_hooks={"request": [_force_https]},
        )
        try:
            resp = client.get(ARCHIVE_ENTRY_URL)
            for _ in range(5):
                if "ArchivioListActivity.do" in str(resp.url):
                    break
                soup = BeautifulSoup(resp.text, "html.parser")
                form = (
                    soup.find("form", attrs={"name": "automaticaRedirectForm"})
                    or soup.find("form")
                )
                if form is None:
                    break
                action = form.get("action") or ""
                if not action:
                    break
                act_url = urllib.parse.urljoin(str(resp.url), action)
                inputs = {
                    inp.get("name"): inp.get("value", "")
                    for inp in form.find_all("input")
                    if inp.get("name")
                }
                method = (form.get("method") or "post").strip().lower()
                if method == "get":
                    resp = client.get(act_url, params=inputs)
                else:
                    resp = client.post(act_url, data=inputs)

            if "ArchivioListActivity.do" not in str(resp.url) or resp.status_code >= 400:
                client.close()
                raise PolimiAuthError(
                    "Sessione PoliMi scaduta o non autenticata sui Servizi Online. "
                    "Apri Servizi Online su Firefox o rilancia il login."
                )

            soup = BeautifulSoup(resp.text, "html.parser")
            form = soup.find("form")
            if form is None or not form.get("action"):
                client.close()
                raise PolimiRecordingsError("Form filtri non trovato su ArchivioListActivity.do.")

            self._client = client
            self._form_action = urllib.parse.urljoin(str(resp.url), form.get("action"))
            self._created_at = time.monotonic()
        except Exception:
            try:
                client.close()
            except Exception:
                pass
            raise

    def _ensure_session_unlocked(self, force_reopen: bool = False) -> None:
        expired = (time.monotonic() - self._created_at) > SESSION_TTL_SECONDS
        if not force_reopen and self._client is not None and self._form_action and not expired:
            return
        try:
            self._open_archive_unlocked(refresh_firefox=False)
        except PolimiAuthError:
            self._open_archive_unlocked(refresh_firefox=True)

    def search(
        self,
        *,
        contesto: str = "",
        aa: str = "",
        tipologia: str = "",
        argomento: str = "",
    ) -> dict:
        contesto_clean = (contesto or "").strip()
        aa_clean = (aa or "").strip()
        if re.match(r"^(20\d{2})\s*[-/]", aa_clean):
            aa_clean = aa_clean[:4]
        elif aa_clean and not re.match(r"^20\d{2}$", aa_clean):
            aa_clean = ""
        tip_clean = (tipologia or "").strip().upper()
        if tip_clean not in ("", "LE", "LA", "ES", "OT"):
            tip_clean = ""
        arg_clean = (argomento or "").strip()

        with self._lock:
            last_err: Exception | None = None
            for attempt in range(2):
                try:
                    self._ensure_session_unlocked(force_reopen=(attempt > 0))
                    assert self._client is not None and self._form_action is not None

                    resp = self._client.post(
                        self._form_action,
                        data={
                            "aa": aa_clean,
                            "fromDateReg": "",
                            "toDateReg": "",
                            "argomento": arg_clean,
                            "tipologia": tip_clean,
                            "contesto": contesto_clean,
                            "EVN_SEARCH": "",
                        },
                    )
                    if "ArchivioListActivity.do" not in str(resp.url) or resp.status_code >= 400:
                        raise PolimiAuthError("Sessione archivio scaduta.")

                    soup = BeautifulSoup(resp.text, "html.parser")
                    new_form = soup.find("form")
                    if new_form is not None and new_form.get("action"):
                        self._form_action = urllib.parse.urljoin(str(resp.url), new_form.get("action"))

                    truncated = "Troppi risultati" in resp.text
                    total_match = re.search(r"totale\s*:\s*(\d+)", resp.text, re.I)

                    # Espande su tutte le righe ("tutte") se presente la paginazione
                    tutte = soup.find("a", string=re.compile(r"^\s*tutte\s*$", re.I))
                    if tutte is not None and tutte.get("href"):
                        tutte_url = urllib.parse.urljoin(str(resp.url), tutte["href"])
                        resp_all = self._client.get(tutte_url)
                        if resp_all.status_code < 400 and "ArchivioListActivity.do" in str(resp_all.url):
                            resp = resp_all
                            truncated = truncated or ("Troppi risultati" in resp.text)
                            soup = BeautifulSoup(resp.text, "html.parser")
                            f2 = soup.find("form")
                            if f2 is not None and f2.get("action"):
                                self._form_action = urllib.parse.urljoin(str(resp.url), f2.get("action"))

                    items: list[dict] = []
                    teacher_counts: dict[str, int] = {}
                    for a in soup.select("a[href*='evn_preview_link']"):
                        raw_href = a.get("href") or ""
                        preview_href = urllib.parse.urljoin(str(resp.url), raw_href)
                        tid = _parse_transfer_id(preview_href)
                        if not tid:
                            continue
                        self._preview_links[tid] = preview_href

                        tr = a.find_parent("tr")
                        tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")] if tr else []
                        # Colonne: [Riproduci, Anno Accademico, Data, Corso, Forma didattica, Argomento, Ospiti, Durata, Dimensione]
                        ay_col = tds[1] if len(tds) > 1 else ""
                        date_col = tds[2] if len(tds) > 2 else ""
                        course_col = tds[3] if len(tds) > 3 else ""
                        kind_col = tds[4] if len(tds) > 4 else ""
                        topic_col = tds[5] if len(tds) > 5 else ""
                        guests_col = tds[6] if len(tds) > 6 else ""
                        dur_col = tds[7] if len(tds) > 7 else ""
                        size_col = tds[8] if len(tds) > 8 else ""

                        teacher = _extract_teacher_from_course(course_col)
                        if teacher:
                            teacher_counts[teacher] = teacher_counts.get(teacher, 0) + 1

                        items.append({
                            "transfer_id": tid,
                            "academic_year": ay_col,
                            "date": date_col,
                            "course": course_col,
                            "teacher": teacher,
                            "kind": kind_col,
                            "topic": topic_col,
                            "guests": guests_col,
                            "duration": dur_col,
                            "size": size_col,
                        })

                    # Estrae gli anni disponibili dal dropdown
                    years = []
                    aa_select = soup.find("select", attrs={"name": "aa"})
                    if aa_select is not None:
                        for opt in aa_select.find_all("option"):
                            val = (opt.get("value") or "").strip()
                            lbl = opt.get_text(" ", strip=True)
                            years.append({"value": val, "label": lbl})

                    teachers = [
                        {"name": name, "count": cnt}
                        for name, cnt in sorted(teacher_counts.items(), key=lambda kv: (-kv[1], kv[0]))
                    ]
                    return {
                        "items": items,
                        "total": int(total_match.group(1)) if total_match else len(items),
                        "truncated": truncated,
                        "teachers": teachers,
                        "years": years,
                        "filters": {
                            "aa": aa_clean,
                            "contesto": contesto_clean,
                            "tipologia": tip_clean,
                            "argomento": arg_clean,
                        },
                        "archive_url": ARCHIVE_ENTRY_URL,
                    }
                except (PolimiAuthError, httpx.HTTPError) as exc:
                    last_err = exc
                    self._close_unlocked()
                    if attempt == 0:
                        continue
            if isinstance(last_err, PolimiAuthError):
                raise last_err
            raise PolimiRecordingsError(f"Errore archivio PoliMi: {last_err}")

    def resolve_playback_url(
        self,
        transfer_id: str,
        *,
        contesto: str = "",
        aa: str = "",
    ) -> str:
        tid = re.sub(r"[^0-9]", "", transfer_id or "")
        if not tid:
            raise PolimiRecordingsError("transfer_id non valido.")

        def _try_resolve_unlocked() -> str | None:
            href = self._preview_links.get(tid)
            if not href or self._client is None:
                return None
            resp = self._client.get(href, follow_redirects=False)
            loc = resp.headers.get("location")
            if resp.status_code in (301, 302, 303, 307, 308) and loc:
                return urllib.parse.urljoin(str(resp.url), loc)
            return None

        with self._lock:
            try:
                loc = _try_resolve_unlocked()
                if loc:
                    return loc
            except httpx.HTTPError:
                self._close_unlocked()

        # Cache scaduta o server riavviato: riesegue la ricerca per ottenere un preview_href fresco
        self.search(contesto=contesto, aa=aa)
        with self._lock:
            loc = _try_resolve_unlocked()
            if loc:
                return loc
        raise PolimiRecordingsError(
            "Impossibile aprire la registrazione (link scaduto o non trovato con questi filtri)."
        )


_archive_session = _PolimiArchiveSession()
_pending_logins_lock = threading.Lock()
_pending_logins: dict[str, dict] = {}
PENDING_LOGIN_TTL = 300


def _prune_pending_logins_unlocked() -> None:
    now = time.monotonic()
    expired = [k for k, v in _pending_logins.items() if (now - v["created_at"]) > PENDING_LOGIN_TTL]
    for k in expired:
        entry = _pending_logins.pop(k, None)
        if entry and entry.get("client"):
            try:
                entry["client"].close()
            except Exception:
                pass


def _save_client_cookies_to_state(client: httpx.Client) -> int:
    """Salva/aggiorna i cookie *.polimi.it del client in session/state.json (chmod 600)."""
    state_path: Path = default_state_path()
    existing_cookies: list[dict] = []
    if state_path.exists():
        try:
            payload = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(payload.get("cookies"), list):
                existing_cookies = payload["cookies"]
        except (OSError, json.JSONDecodeError):
            existing_cookies = []

    by_key: dict[tuple[str, str, str], dict] = {}
    for c in existing_cookies:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        by_key[(str(c.get("domain") or ""), str(c.get("path") or "/"), str(c["name"]))] = c

    saved_count = 0
    for ck in client.cookies.jar:
        dom = (ck.domain or "").strip()
        if not dom or not (dom.lstrip(".") == "polimi.it" or dom.lstrip(".").endswith(".polimi.it")):
            continue
        rest = getattr(ck, "_rest", None) or {}
        httponly = any(str(k).lower() == "httponly" for k in rest.keys())
        samesite = "Lax"
        for k, v in rest.items():
            if str(k).lower() == "samesite" and v:
                low = str(v).strip().lower()
                if low == "strict":
                    samesite = "Strict"
                elif low == "none" and ck.secure:
                    samesite = "None"
                else:
                    samesite = "Lax"
        cookie_dict = {
            "name": ck.name,
            "value": ck.value or "",
            "domain": dom,
            "path": ck.path or "/",
            "expires": int(ck.expires) if ck.expires is not None else -1,
            "httpOnly": httponly,
            "secure": bool(ck.secure),
            "sameSite": samesite,
        }
        by_key[(dom, cookie_dict["path"], ck.name)] = cookie_dict
        saved_count += 1

    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_path.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps({"cookies": list(by_key.values()), "origins": []}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp_path, state_path)
    try:
        os.chmod(state_path, 0o600)
    except OSError:
        pass
    return saved_count


def _follow_auto_forms(client: httpx.Client, resp: httpx.Response, max_hops: int = 6) -> httpx.Response:
    for _ in range(max_hops):
        if "ArchivioListActivity.do" in str(resp.url):
            break
        soup = BeautifulSoup(resp.text, "html.parser")
        auto_form = soup.find("form", attrs={"name": "automaticaRedirectForm"})
        if auto_form is None:
            # Controlla anche form SAML/auto-submit con onload/submit()
            scripts = " ".join((s.string or "") for s in soup.find_all("script"))
            if "submit()" in scripts and len(soup.find_all("form")) == 1:
                cand = soup.find("form")
                # Non auto-inviare se è la pagina di login con input login/password
                if cand and not cand.find("input", attrs={"name": "login"}) and not cand.find("input", attrs={"type": "password"}):
                    auto_form = cand
        if auto_form is None or not auto_form.get("action"):
            break
        act_url = urllib.parse.urljoin(str(resp.url), auto_form.get("action"))
        inputs = {
            inp.get("name"): inp.get("value", "")
            for inp in auto_form.find_all("input")
            if inp.get("name")
        }
        method = (auto_form.get("method") or "post").strip().lower()
        if method == "get":
            resp = client.get(act_url, params=inputs)
        else:
            resp = client.post(act_url, data=inputs)
    return resp


def _extract_polimi_error(soup: BeautifulSoup) -> str:
    for sel in (
        ".MessaggioErrore",
        ".jaf-error",
        ".error",
        ".alert-danger",
        ".messaggio-errore",
        "#errorMessage",
    ):
        el = soup.select_one(sel)
        if el:
            txt = el.get_text(" ", strip=True)
            if txt and len(txt) < 300:
                return txt
    return ""


def _finalize_logged_client(client: httpx.Client, resp: httpx.Response) -> dict:
    soup = BeautifulSoup(resp.text, "html.parser")
    form = soup.find("form")
    if form is None or not form.get("action"):
        raise PolimiRecordingsError("Accesso riuscito ma pagina archivio non riconosciuta.")
    form_action = urllib.parse.urljoin(str(resp.url), form.get("action"))
    saved = _save_client_cookies_to_state(client)
    with _archive_session._lock:
        _archive_session._close_unlocked()
        _archive_session._client = client
        _archive_session._form_action = form_action
        _archive_session._created_at = time.monotonic()
    _webeep_session.reset()
    return {
        "status": "ok",
        "cookies_saved": saved,
        "message": "Accesso PoliMi completato! Sessione salvata e attiva su PC, tablet e telefono.",
    }


def login_start(username: str, password: str, *, remember: bool = True) -> dict:
    """Esegue il login PoliMi con Codice Persona e Password (senza salvare le credenziali)."""
    user = (username or "").strip()
    if not user or not password:
        raise PolimiAuthError("Inserisci Codice Persona e Password PoliMi.")

    client = httpx.Client(
        follow_redirects=True,
        timeout=30.0,
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"},
        event_hooks={"request": [_force_https]},
    )
    keep_client = False
    try:
        resp = client.get(ARCHIVE_ENTRY_URL)
        soup = BeautifulSoup(resp.text, "html.parser")
        form = None
        for f in soup.find_all("form"):
            if f.find("input", attrs={"name": "login"}) and f.find("input", attrs={"name": "password"}):
                form = f
                break
        if form is None or not form.get("action"):
            raise PolimiRecordingsError("Form di accesso PoliMi non trovato.")

        action_url = urllib.parse.urljoin(str(resp.url), form.get("action"))
        payload: dict[str, str] = {}
        for inp in form.find_all("input"):
            name = inp.get("name")
            if not name:
                continue
            itype = (inp.get("type") or "").lower()
            if itype == "hidden":
                payload[name] = inp.get("value", "")
        payload["login"] = user
        payload["password"] = password
        payload["evn_conferma"] = ""
        if remember:
            chk = form.find("input", attrs={"name": "RESTA_CONNESSO"})
            if chk is not None:
                payload["RESTA_CONNESSO"] = chk.get("value") or "-9223372036854775808"

        resp2 = client.post(action_url, data=payload)
        resp2 = _follow_auto_forms(client, resp2)

        if "ArchivioListActivity.do" in str(resp2.url) and resp2.status_code < 400:
            keep_client = True
            return _finalize_logged_client(client, resp2)

        soup2 = BeautifulSoup(resp2.text, "html.parser")
        # Controlla se siamo ancora sul form login/password (credenziali errate)
        if soup2.find("input", attrs={"name": "login"}) and soup2.find("input", attrs={"name": "password"}):
            err_msg = _extract_polimi_error(soup2) or "Credenziali PoliMi non valide o accesso rifiutato."
            raise PolimiAuthError(err_msg)

        # Controlla se PoliMi richiede un secondo fattore (OTP / 2FA)
        otp_form = None
        otp_field = None
        for f in soup2.find_all("form"):
            if not f.get("action"):
                continue
            vis = [
                inp for inp in f.find_all("input")
                if inp.get("name") and (inp.get("type") or "text").lower() in ("text", "tel", "number", "password")
            ]
            if vis:
                otp_form = f
                otp_field = vis[0].get("name")
                break

        if otp_form is not None and otp_field:
            hidden_inputs = {
                inp.get("name"): inp.get("value", "")
                for inp in otp_form.find_all("input")
                if inp.get("name") and (inp.get("type") or "").lower() == "hidden"
            }
            btn = otp_form.find("button", attrs={"type": "submit"}) or otp_form.find("input", attrs={"type": "submit"})
            submit_name = btn.get("name") if btn and btn.get("name") else "evn_conferma"
            token = secrets.token_urlsafe(24)
            with _pending_logins_lock:
                _prune_pending_logins_unlocked()
                _pending_logins[token] = {
                    "client": client,
                    "action": urllib.parse.urljoin(str(resp2.url), otp_form.get("action")),
                    "hidden": hidden_inputs,
                    "otp_field": otp_field,
                    "submit_name": submit_name,
                    "created_at": time.monotonic(),
                }
            keep_client = True
            err_hint = _extract_polimi_error(soup2)
            prompt_msg = err_hint or "PoliMi richiede il codice di verifica 2FA (OTP)."
            return {
                "status": "otp_required",
                "login_token": token,
                "message": prompt_msg,
            }

        err_msg = _extract_polimi_error(soup2) or "Accesso PoliMi non completato (potrebbe essere richiesta conferma 2FA o CIE/SPID)."
        raise PolimiAuthError(err_msg)
    except httpx.HTTPError as exc:
        raise PolimiRecordingsError(f"Errore di rete durante l'accesso PoliMi: {exc}") from None
    finally:
        if not keep_client:
            try:
                client.close()
            except Exception:
                pass


def login_otp(login_token: str, otp_code: str) -> dict:
    """Completa il login PoliMi inviando il codice OTP 2FA."""
    code = (otp_code or "").strip()
    if not login_token or not code:
        raise PolimiAuthError("Inserisci il codice OTP.")

    with _pending_logins_lock:
        _prune_pending_logins_unlocked()
        entry = _pending_logins.pop(login_token, None)
    if entry is None:
        raise PolimiAuthError("Sessione di verifica 2FA scaduta. Riprova l'accesso.")

    client: httpx.Client = entry["client"]
    keep_client = False
    try:
        payload = dict(entry["hidden"])
        payload[entry["otp_field"]] = code
        if entry.get("submit_name"):
            payload[entry["submit_name"]] = ""
        resp = client.post(entry["action"], data=payload)
        resp = _follow_auto_forms(client, resp)
        if "ArchivioListActivity.do" in str(resp.url) and resp.status_code < 400:
            keep_client = True
            return _finalize_logged_client(client, resp)
        soup = BeautifulSoup(resp.text, "html.parser")
        err_msg = _extract_polimi_error(soup) or "Codice OTP non valido o scaduto."
        raise PolimiAuthError(err_msg)
    except httpx.HTTPError as exc:
        raise PolimiRecordingsError(f"Errore di rete durante la verifica OTP: {exc}") from None
    finally:
        if not keep_client:
            try:
                client.close()
            except Exception:
                pass


def import_session_from_firefox() -> dict:
    """Importa i cookie *.polimi.it dal profilo Firefox del PC e verifica la sessione."""
    ok_import, count = import_firefox_session(verify=False)
    if not ok_import or count == 0:
        raise PolimiAuthError("Nessun cookie PoliMi trovato nel profilo Firefox del PC.")
    with _archive_session._lock:
        _archive_session._open_archive_unlocked(refresh_firefox=False)
    _webeep_session.reset()
    return {
        "status": "ok",
        "cookies_saved": count,
        "message": f"Sessione PoliMi importata da Firefox ({count} cookie) e attiva su tutti i dispositivi.",
    }


def get_session_status() -> dict:
    """Verifica rapidamente se la sessione PoliMi sul server è valida."""
    try:
        with _archive_session._lock:
            _archive_session._ensure_session_unlocked(force_reopen=False)
        return {"logged_in": True}
    except (PolimiAuthError, PolimiRecordingsError):
        return {"logged_in": False}


def logout_session() -> dict:
    """Rimuove la sessione PoliMi salvata (in memoria e su disco)."""
    with _archive_session._lock:
        _archive_session._close_unlocked()
    _webeep_session.reset()
    state_path = default_state_path()
    removed = False
    if state_path.exists():
        try:
            state_path.unlink()
            removed = True
        except OSError:
            pass
    return {"logged_out": True, "removed_file": removed}


def search_recordings(
    *,
    contesto: str = "",
    aa: str = "",
    tipologia: str = "",
    argomento: str = "",
) -> dict:
    res = _archive_session.search(
        contesto=contesto,
        aa=aa,
        tipologia=tipologia,
        argomento=argomento,
    )
    if not res.get("items") and contesto:
        alt = _alternate_accent_query(contesto.strip())
        if alt:
            res_alt = _archive_session.search(
                contesto=alt,
                aa=aa,
                tipologia=tipologia,
                argomento=argomento,
            )
            if res_alt.get("items"):
                return res_alt
    return res


def resolve_playback_url(
    transfer_id: str,
    *,
    contesto: str = "",
    aa: str = "",
) -> str:
    return _archive_session.resolve_playback_url(
        transfer_id,
        contesto=contesto,
        aa=aa,
    )


# ---------------- Registrazioni da sezione WeBeep ----------------


def normalize_webeep_url(raw_url: str) -> str:
    """Valida e normalizza un URL di webeep.polimi.it."""
    text = (raw_url or "").strip()
    if not text:
        raise PolimiRecordingsError("URL WeBeep mancante.")
    if not re.match(r"^https?://", text, re.I):
        text = "https://" + text.lstrip("/")
    parsed = urllib.parse.urlparse(text)
    host = (parsed.hostname or "").strip().lower()
    if host != WEBEEP_HOST:
        raise PolimiRecordingsError("L'URL deve appartenere a webeep.polimi.it.")
    return urllib.parse.urlunparse(parsed._replace(scheme="https"))


def _is_webeep_login_url(url_str: str) -> bool:
    low = (url_str or "").lower()
    return any(m in low for m in ("/login/", "login/index.php", "aunicalogin", "shibidp", "/auth/shibboleth"))


def _is_webeep_login_response(resp: httpx.Response) -> bool:
    if _is_webeep_login_url(str(resp.url)):
        return True
    loc = resp.headers.get("location") or ""
    if loc and _is_webeep_login_url(loc):
        return True
    if resp.status_code == 200 and "text/html" in (resp.headers.get("content-type") or "").lower():
        head = resp.text[:25000].lower()
        if "login/index.php" in head and ("polimi login" in head or "id=\"login\"" in head):
            return True
    return False


def _infer_recording_kind(title: str) -> str:
    low = (title or "").lower()
    if "esercit" in low or re.search(r"\bes\.?\s*\d+", low):
        return "Esercitazione"
    if "laborat" in low or re.search(r"\blab\.?\b", low):
        return "Laboratorio"
    if any(k in low for k in ("lezione", "lez.", "introduzione", "ripasso", "recap", "seminario", "teoria")):
        return "Lezione"
    return ""


def _infer_recording_date(title: str, ay_start: int | None) -> str:
    """Estrae una data DD/MM/YYYY dal titolo della registrazione su WeBeep, se presente."""
    txt = title or ""
    # 1) DD/MM/YYYY o DD-MM-YYYY o DD.MM.YYYY
    m = re.search(r"(?<!\d)(\d{1,2})[./\-](\d{1,2})[./\-](20\d{2})(?!\d)", txt)
    if m:
        dd, mm, yyyy = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= dd <= 31 and 1 <= mm <= 12:
            return f"{dd:02d}/{mm:02d}/{yyyy}"

    # 2) DD/MM/YY o DD.MM.YY
    m = re.search(r"(?<!\d)(\d{1,2})[./\-](\d{1,2})[./\-](\d{2})(?!\d)", txt)
    if m:
        dd, mm, yy = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= dd <= 31 and 1 <= mm <= 12:
            return f"{dd:02d}/{mm:02d}/20{yy:02d}"

    def _year_for_month(month: int) -> int | None:
        if ay_start is None:
            return None
        return ay_start if month >= 9 else ay_start + 1

    # 3) DD/MM o DD.MM
    m = re.search(r"(?<!\d)(\d{1,2})[./](\d{1,2})(?!\d)", txt)
    if m:
        dd, mm = int(m.group(1)), int(m.group(2))
        if 1 <= dd <= 31 and 1 <= mm <= 12:
            yyyy = _year_for_month(mm)
            return f"{dd:02d}/{mm:02d}/{yyyy}" if yyyy else f"{dd:02d}/{mm:02d}"

    # 4) 4 cifre compatte DDMM (es. 'Lezione 1409', 'Lezione 2209 parte1', 'Lezione 1512')
    for m in re.finditer(r"(?<!\d)([0-3]\d)([01]\d)(?!\d)", txt):
        dd, mm = int(m.group(1)), int(m.group(2))
        val = int(m.group(0))
        # Evita di confondere anni come 2026 o 2012 (se 2000..2035 senza contesto lezione)
        if 2000 <= val <= 2035 and not re.search(r"\b(?:lezione|lez\.?|esercitazione|lab\.?)\b", txt[: m.start()], re.I):
            continue
        if 1 <= dd <= 31 and 1 <= mm <= 12:
            yyyy = _year_for_month(mm)
            return f"{dd:02d}/{mm:02d}/{yyyy}" if yyyy else f"{dd:02d}/{mm:02d}"

    return ""


def _parse_webeep_page_meta(soup: BeautifulSoup, fallback_ay: str = "") -> dict:
    raw_title = soup.title.get_text(" ", strip=True) if soup.title else ""
    clean_title = re.sub(r"\s*\|\s*WeBeep\s*$", "", raw_title, flags=re.I).strip()
    course_label = re.sub(r",\s*Sezione\s*:.*$", "", clean_title, flags=re.I).strip()
    sec_el = soup.select_one(".sectionname, h1")
    section_name = sec_el.get_text(" ", strip=True) if sec_el else ""
    if not section_name:
        ms = re.search(r"Sezione\s*:\s*(.+)$", clean_title, flags=re.I)
        if ms:
            section_name = ms.group(1).strip()

    ay_start: int | None = None
    ay_label = ""
    m_ay = re.search(r"\[(20\d{2})\s*[-/]\s*(\d{2,4})\]", course_label)
    if m_ay:
        ay_start = int(m_ay.group(1))
        ay_label = f"{ay_start}/{str(ay_start + 1)[-2:]}"
    elif fallback_ay:
        m_fb = re.search(r"(20\d{2})", fallback_ay)
        if m_fb:
            ay_start = int(m_fb.group(1))
            ay_label = f"{ay_start}/{str(ay_start + 1)[-2:]}"

    teacher = _extract_teacher_from_course(course_label)
    return {
        "course_label": course_label,
        "section_name": section_name or "Registrazioni",
        "academic_year": ay_label,
        "ay_start": ay_start,
        "teacher": teacher,
    }


def _detect_video_provider(url: str) -> str:
    low = (url or "").lower()
    if "webex.com" in low:
        return "webex"
    if "sharepoint.com" in low or "microsoftstream.com" in low:
        return "sharepoint"
    if "youtube.com" in low or "youtu.be" in low:
        return "youtube"
    return "other"


class _WeBeepSession:
    """Gestisce una sessione httpx autenticata verso webeep.polimi.it via SSO PoliMi."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client: httpx.Client | None = None
        self._created_at: float = 0.0

    def _close_unlocked(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
        self._client = None
        self._created_at = 0.0

    def reset(self) -> None:
        with self._lock:
            self._close_unlocked()

    def _new_client_unlocked(self, *, refresh_firefox: bool = False) -> httpx.Client:
        self._close_unlocked()
        jar = _load_polimi_cookies(refresh_firefox=refresh_firefox)
        client = httpx.Client(
            cookies=jar,
            follow_redirects=True,
            timeout=30.0,
            headers={"User-Agent": USER_AGENT},
            event_hooks={"request": [_force_https]},
        )
        self._client = client
        self._created_at = time.monotonic()
        return client

    def _ensure_client_unlocked(self, *, force_new: bool = False, refresh_firefox: bool = False) -> httpx.Client:
        expired = (time.monotonic() - self._created_at) > SESSION_TTL_SECONDS
        if not force_new and self._client is not None and not expired:
            return self._client
        return self._new_client_unlocked(refresh_firefox=refresh_firefox)

    def _sso_login_unlocked(self, client: httpx.Client) -> None:
        resp = client.get(WEBEEP_SHIB_URL, follow_redirects=True)
        for _ in range(8):
            if urllib.parse.urlparse(str(resp.url)).hostname == WEBEEP_HOST and not _is_webeep_login_response(resp):
                _save_client_cookies_to_state(client)
                return
            soup = BeautifulSoup(resp.text, "html.parser")
            form = None
            for cand in soup.find_all("form"):
                if not cand.get("action"):
                    continue
                if cand.find("input", attrs={"type": "password"}) or cand.find("input", attrs={"name": "login"}):
                    continue
                form = cand
                break
            if form is None:
                break
            act = urllib.parse.urljoin(str(resp.url), form.get("action") or "")
            data = {
                inp.get("name"): inp.get("value", "")
                for inp in form.find_all("input")
                if inp.get("name")
            }
            method = (form.get("method") or "post").strip().lower()
            if method == "get":
                resp = client.get(act, params=data, follow_redirects=True)
            else:
                resp = client.post(act, data=data, follow_redirects=True)
        if urllib.parse.urlparse(str(resp.url)).hostname == WEBEEP_HOST and not _is_webeep_login_response(resp):
            _save_client_cookies_to_state(client)
            return
        raise PolimiAuthError(
            "Sessione WeBeep/PoliMi scaduta o non autenticata. "
            "Accedi con il pulsante Login PoliMi oppure importa i cookie da Firefox."
        )

    def _request_unlocked(self, url: str, *, follow_redirects: bool = True) -> httpx.Response:
        last_auth_err: PolimiAuthError | None = None
        for refresh_ff in (False, True):
            try:
                client = self._ensure_client_unlocked(
                    force_new=refresh_ff,
                    refresh_firefox=refresh_ff,
                )
            except PolimiAuthError as exc:
                last_auth_err = exc
                continue
            try:
                resp = client.get(url, follow_redirects=follow_redirects)
                if _is_webeep_login_response(resp):
                    self._sso_login_unlocked(client)
                    resp = client.get(url, follow_redirects=follow_redirects)
                if not _is_webeep_login_response(resp):
                    return resp
                last_auth_err = PolimiAuthError("Sessione WeBeep scaduta.")
            except PolimiAuthError as exc:
                last_auth_err = exc
                self._close_unlocked()
            except httpx.HTTPError as exc:
                self._close_unlocked()
                raise PolimiRecordingsError(f"Errore di rete verso WeBeep: {exc}") from None
        raise last_auth_err or PolimiAuthError("Sessione WeBeep scaduta o non autenticata.")

    def fetch_recordings(self, raw_url: str, *, academic_year: str = "") -> dict:
        url = normalize_webeep_url(raw_url)
        with self._lock:
            resp = self._request_unlocked(url, follow_redirects=True)
            if resp.status_code >= 400:
                raise PolimiRecordingsError(
                    f"WeBeep ha restituito errore HTTP {resp.status_code} per questa sezione."
                )

        soup = BeautifulSoup(resp.text, "html.parser")
        meta = _parse_webeep_page_meta(soup, fallback_ay=academic_year)
        main = soup.select_one("#region-main") or soup

        items: list[dict] = []
        seen_keys: set[str] = set()
        order = 0

        for li in main.select("li.activity"):
            a = li.select_one("a.aalink") or li.select_one("a[href*='/mod/url/view.php']")
            if a and a.get("href"):
                href = urllib.parse.urljoin(str(resp.url), a["href"])
                m_mod = re.search(r"/mod/url/view\.php\?[^#]*\bid=(\d+)", href)
                if m_mod:
                    mod_id = m_mod.group(1)
                    key = f"mod:{mod_id}"
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    inst = li.select_one(".instancename")
                    if inst:
                        for hidden in inst.select(".accesshide"):
                            hidden.decompose()
                        title = inst.get_text(" ", strip=True)
                    else:
                        title = a.get_text(" ", strip=True)
                    title = re.sub(r"\s+", " ", title).strip() or f"Registrazione {order + 1}"
                    order += 1
                    items.append({
                        "source": "webeep",
                        "mod_id": mod_id,
                        "webeep_url": href,
                        "direct_url": "",
                        "topic": title,
                        "date": _infer_recording_date(title, meta["ay_start"]),
                        "academic_year": meta["academic_year"],
                        "kind": _infer_recording_kind(title),
                        "course": meta["course_label"],
                        "teacher": meta["teacher"],
                        "order": order,
                    })
                    continue

            # Fallback: link esterni diretti (Webex/SharePoint/YouTube) dentro etichette o descrizioni
            for ext_a in li.select("a[href]"):
                raw_href = (ext_a.get("href") or "").strip()
                if not raw_href or raw_href.startswith("#"):
                    continue
                abs_href = urllib.parse.urljoin(str(resp.url), raw_href)
                low_href = abs_href.lower()
                if not any(h in low_href for h in ("webex.com", "sharepoint.com", "microsoftstream.com", "youtu.be", "youtube.com")):
                    continue
                key = f"ext:{abs_href}"
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                label = re.sub(r"\s+", " ", ext_a.get_text(" ", strip=True)).strip()
                if not label or label.startswith("http"):
                    inst = li.select_one(".instancename")
                    label = inst.get_text(" ", strip=True) if inst else f"Registrazione {order + 1}"
                order += 1
                items.append({
                    "source": "webeep",
                    "mod_id": "",
                    "webeep_url": url,
                    "direct_url": abs_href,
                    "provider": _detect_video_provider(abs_href),
                    "topic": label,
                    "date": _infer_recording_date(label, meta["ay_start"]),
                    "academic_year": meta["academic_year"],
                    "kind": _infer_recording_kind(label),
                    "course": meta["course_label"],
                    "teacher": meta["teacher"],
                    "order": order,
                })

        return {
            "source": "webeep",
            "url": url,
            "course": meta["course_label"],
            "section": meta["section_name"],
            "academic_year": meta["academic_year"],
            "teacher": meta["teacher"],
            "total": len(items),
            "items": items,
        }

    def resolve_recording_url(self, mod_id: str) -> str:
        clean_id = re.sub(r"[^0-9]", "", mod_id or "")
        if not clean_id:
            raise PolimiRecordingsError("ID attività WeBeep non valido.")
        target_url = f"https://{WEBEEP_HOST}/mod/url/view.php?id={clean_id}&redirect=1"
        with self._lock:
            resp = self._request_unlocked(target_url, follow_redirects=False)
            loc = resp.headers.get("location") or ""
            if resp.status_code in (301, 302, 303, 307, 308) and loc:
                resolved = urllib.parse.urljoin(str(resp.url), loc)
                if not _is_webeep_login_url(resolved):
                    return resolved
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, "html.parser")
                wm = soup.select_one(".urlworkaround a[href]")
                if wm and wm.get("href"):
                    return urllib.parse.urljoin(str(resp.url), wm["href"])
                for a in soup.select("#region-main a[href]"):
                    href = (a.get("href") or "").strip()
                    if href.startswith("http") and WEBEEP_HOST not in urllib.parse.urlparse(href).netloc.lower():
                        return href
        raise PolimiRecordingsError("Impossibile risolvere il link della registrazione su WeBeep.")


_webeep_session = _WeBeepSession()


def fetch_webeep_recordings(url: str, *, academic_year: str = "") -> dict:
    return _webeep_session.fetch_recordings(url, academic_year=academic_year)


def resolve_webeep_recording_url(mod_id: str) -> tuple[str, str]:
    url = _webeep_session.resolve_recording_url(mod_id)
    return url, _detect_video_provider(url)
