"""Scraper WeBeep: selezione univoca dell'edizione e download dei materiali.

Pipeline di selezione (1 solo corso per insegnamento):
  STEP 1 — Esclude categoricamente le edizioni dell'anno accademico corrente
           (config.current_academic_year, es. 2026/2027).
  STEP 2 — Tra le edizioni rimanenti tiene solo quelle dell'anno accademico più
           recente (l'anno immediatamente precedente a quello corrente).
  STEP 3 — Se nello stesso AA ci sono più scaglioni, sceglie il docente con il
           ranking migliore in preferred_professors (indice più basso = migliore).
           A parità di punteggio (o docente non in lista) sceglie il corso con
           più materiali; a ulteriore parità, l'ID più basso (scelta deterministica).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import shutil
import tempfile
import unicodedata
import urllib.parse
import zipfile
from pathlib import Path

import httpx
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from config import DEFAULT_DEGREE

from . import auth
from .syllabus_parser import build_books, extract_text_from_pdf

DEFAULT_EXTENSIONS = (
    ".pdf", ".zip", ".pptx", ".ppt", ".docx", ".doc", ".xlsx", ".xls",
    ".csv", ".txt", ".tex", ".ipynb", ".md", ".7z", ".rar",
    ".py", ".m", ".c", ".cpp", ".h", ".java", ".vhd", ".vhdl", ".sql",
    ".png", ".jpg", ".jpeg",
)

CATEGORIES = {
    "Slide_e_Appunti_Lezioni": (
        "lezione", "lez", "slide", "appunt", "lecture", "lesson", "notes",
        "lucidi", "lavagna", "teoria", "handout",
    ),
    "Esercitazioni": (
        "esercitaz", "eserciz", "eser", "ese", "tut", "tutorat", "temi",
        "tema", "esame", "esami", "soluzion", "svolt", "exercise", "exam",
        "appell", "compit", "problem", "lab",
    ),
    "Materiali_Extra_e_Dispense": (
        "dispensa", "dispens", "libro", "book", "testo", "manuale",
        "formulario", "syllabus", "programma", "approfondiment", "articol",
        "extra", "bibliograf", "reference",
    ),
}


class ScrapeError(RuntimeError):
    """Errore generico di scraping (corso non trovato, non accessibile...)."""


class NoPastEditionError(ScrapeError):
    """Esiste solo l'edizione dell'AA corrente: nessuna edizione precedente."""


def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _norm(text: str) -> str:
    """Normalizza per confronto titoli: minuscolo, senza accenti/punteggiatura.

    I numeri romani autonomi (I, II, III, IV) diventano cifre, così
    "Fisica Sperimentale I" non collide con "Fisica Sperimentale II".
    """
    decomposed = unicodedata.normalize("NFKD", text or "")
    cleaned = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    cleaned = re.sub(r"\biii\b", "3", cleaned)
    cleaned = re.sub(r"\bii\b", "2", cleaned)
    cleaned = re.sub(r"\biv\b", "4", cleaned)
    cleaned = re.sub(r"\bi\b", "1", cleaned)
    return re.sub(r"[^a-z0-9]", "", cleaned)


def matches_title(title: str, terms: list[str]) -> bool:
    """True se il titolo del corso contiene (normalizzato) uno dei termini."""
    norm_title = _norm(title)
    if not norm_title:
        return False
    return any(term and _norm(term) in norm_title for term in terms)


def slugify(name: str) -> str:
    decomposed = unicodedata.normalize("NFKD", name)
    ascii_name = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    slug = re.sub(r"[^A-Za-z0-9]+", "_", ascii_name).strip("_")
    return slug or "corso"


def sanitize_filename(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]', "_", name).strip()
    name = re.sub(r"\s+", " ", name)
    if len(name) > 180:
        stem, ext = Path(name).stem, Path(name).suffix
        name = stem[: 180 - len(ext) - 3] + "…" + ext
    return name or "file"


def parse_academic_year(title: str) -> tuple[int, int, str] | None:
    """Estrae (anno_inizio, anno_fine_2cifre, etichetta) da '[2025-26]' ecc."""
    match = re.search(r"(\d{4})\s*[-/]\s*(\d{2,4})(?=\]|\)|\s|$)", title or "")
    if not match:
        return None
    start = int(match.group(1))
    end = int(match.group(2))
    if end < 100:
        end = 2000 + end
    return start, end, f"{start}/{end}"


def extract_teacher(title: str) -> str:
    """Estrae il docente dalla parentesi che precede l'anno accademico."""
    match = re.search(r"\(([^()]+)\)\s*(?:\[|$)", title or "")
    return match.group(1).strip() if match else ""


_SURNAME_PARTICLES = frozenset({
    "DA", "DAL", "DALLA", "DE", "DEGLI", "DEI", "DEL", "DELLA", "DELLO",
    "DI", "LA", "LE", "LI", "LO", "MAC", "MC", "SAN", "SANTA", "VAN", "VON",
})


def _extract_surname(full_name: str) -> str:
    """Estrae il cognome da 'Cognome Nome', preservando particelle (es. 'De Falco')."""
    tokens = [tok for tok in (full_name or "").upper().split() if tok]
    if not tokens:
        return ""
    if len(tokens) >= 2 and tokens[0] in _SURNAME_PARTICLES:
        return f"{tokens[0]} {tokens[1]}"
    return tokens[0]


def rank_teacher(teacher: str, preferred: list[str]) -> int:
    """Punteggio: indice del docente nella lista (più basso = migliore).

    Un docente non presente in lista riceve un punteggio pari alla lunghezza
    della lista (peggiore di tutti i preferiti, pari agli altri sconosciuti).
    Gestisce anche cognomi composti con particella (es. 'De Falco', 'Di Fonzo').
    """
    decomposed = unicodedata.normalize("NFKD", teacher or "")
    teacher_norm = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).upper()
    teacher_norm = re.sub(r"\s+", " ", teacher_norm).strip()
    for index, name in enumerate(preferred):
        name_clean = "".join(
            ch for ch in unicodedata.normalize("NFKD", name or "")
            if not unicodedata.combining(ch)
        )
        surname = _extract_surname(name_clean)
        if surname and re.search(rf"\b{re.escape(surname)}\b", teacher_norm):
            return index
    return len(preferred)


def _normalize_words(text: str) -> list[str]:
    decomposed = unicodedata.normalize("NFKD", text or "")
    cleaned = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.findall(r"[a-z0-9]+", cleaned.lower())


def classify(section: str, title: str, filename: str = "") -> str:
    """Classifica una risorsa in una delle 3 categorie usando parole chiave.

    Il testo considerato è sezione + titolo attività + nome file; il match è
    per parola intera o prefisso di parola (es. "lez" → "Lezione01", "ese" →
    "Esercitazione"), così gli zip con nomi tipo "Lez01" finiscono nel posto
    giusto e, dopo l'estrazione, conta anche il nome del file interno.
    """
    words = set(_normalize_words(f"{section} {title} {filename}"))

    def has(keywords: tuple[str, ...]) -> bool:
        return any(
            any(word == keyword or word.startswith(keyword) for keyword in keywords)
            for word in words
        )

    if has(CATEGORIES["Esercitazioni"]):
        return "Esercitazioni"
    if has(CATEGORIES["Slide_e_Appunti_Lezioni"]):
        return "Slide_e_Appunti_Lezioni"
    return "Materiali_Extra_e_Dispense"


def ensure_session(url: str, html: str = "") -> None:
    """Solleva SessionExpiredError se la risposta è una pagina di login."""
    if not auth.is_logged_page(url, html):
        raise auth.SessionExpiredError(
            "Sessione WeBeep scaduta o non valida durante lo scraping.\n"
            "Rilancia il login con: python run.py --login"
        )


class SyncStatus:
    """Scrive lo stato della sincronizzazione su data/sync_status.json."""

    def __init__(self, status_file: Path):
        self.path = Path(status_file)

    def read(self) -> dict:
        if self.path.exists():
            data = None
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                data = None
            if data is not None:
                return data
        return {"status": "idle", "message": "Nessuna sincronizzazione eseguita"}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def start(self, total: int) -> None:
        self._write({
            "status": "running",
            "message": "Avvio sincronizzazione…",
            "current": None,
            "done": 0,
            "total": total,
            "started_at": now_iso(),
            "finished_at": None,
        })

    def update(self, message: str, current: str | None = None, done: int | None = None) -> None:
        base = self.read()
        base.update({"status": "running", "message": message, "current": current})
        if done is not None:
            base["done"] = done
        self._write(base)

    def error(self, message: str) -> None:
        base = self.read()
        base.update({"status": "error", "message": message, "finished_at": now_iso()})
        self._write(base)

    def finish(self, ok: bool, message: str) -> None:
        base = self.read()
        base.update({
            "status": "done" if ok else "error",
            "message": message,
            "finished_at": now_iso(),
        })
        if ok:
            base["current"] = None
        self._write(base)


def search_courses(
    context,
    base_url: str,
    term: str,
    max_pages: int,
    status: SyncStatus | None = None,
) -> dict[str, dict]:
    """Cerca corsi su WeBeep e ritorna {course_id: info} su più pagine."""
    found: dict[str, dict] = {}
    query = urllib.parse.quote_plus(term)
    for page_number in range(max_pages):
        url = f"{base_url}/course/search.php?search={query}&page={page_number}"
        page = context.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(1200)
            html = page.content()
            final_url = page.url
        except Exception:
            page.close()
            break
        finally:
            page.close()

        ensure_session(final_url)
        soup = BeautifulSoup(html, "html.parser")
        cards = soup.select("[data-region='course-content']")
        if not cards:
            break
        for card in cards:
            anchors = card.select("a[href*='/course/view.php?id=']")
            if not anchors:
                continue
            title_anchor = next(
                (a for a in anchors if "Titolo del corso" in a.get_text(" ", strip=True)),
                None,
            )
            if title_anchor is None:
                title_anchor = anchors[-1]
            href = title_anchor.get("href", "")
            id_match = re.search(r"id=(\d+)", href)
            if not id_match:
                continue
            course_id = id_match.group(1)
            text = title_anchor.get_text(" ", strip=True)
            if "Titolo del corso" in text:
                text = text.split("Titolo del corso", 1)[1].strip().lstrip('"').strip()
            year = parse_academic_year(text)
            found[course_id] = {
                "course_id": course_id,
                "title": re.sub(r"\s+", " ", text),
                "teacher": extract_teacher(text),
                "year_start": year[0] if year else None,
                "year_end": year[1] if year else None,
                "year_label": year[2] if year else None,
                "url": f"{base_url}/course/view.php?id={course_id}",
            }
        next_link = soup.find("a", attrs={"aria-label": re.compile(r"successivo|next", re.I)})
        if next_link is None:
            break
    return found


def count_resources(context, base_url: str, course_id: str) -> int:
    """Conta le attività scaricabili (risorse/cartelle/pagine) del corso."""
    page = context.new_page()
    try:
        page.goto(
            f"{base_url}/course/view.php?id={course_id}",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        ensure_session(page.url)
        page.wait_for_timeout(800)
        html = page.content()
    except Exception:
        return 0
    finally:
        page.close()
    return (
        len(re.findall(r"mod/(?:resource|folder|page)/view\.php", html))
        + html.count("pluginfile.php")
    )


def select_edition(
    context,
    base_url: str,
    course_cfg: dict,
    current_start: int,
    max_pages: int,
    status: SyncStatus | None = None,
) -> tuple[dict, dict]:
    """Applica i 3 STEP di filtro e ritorna (vincitore, tutte_le_edizioni)."""
    terms = course_cfg.get("search_terms") or [course_cfg["name"]]
    exclude_terms = course_cfg.get("exclude_terms") or []
    codes = [str(course_cfg["code"]).strip()] if course_cfg.get("code") else []
    codes.extend(str(c).strip() for c in (course_cfg.get("alt_codes") or []) if str(c).strip())
    candidates: dict[str, dict] = {}

    def _collect(query_terms: list[str]) -> None:
        for term in query_terms:
            for course_id, info in search_courses(context, base_url, term, max_pages, status).items():
                title = info["title"]
                matches_code = any(code and code in title for code in codes)
                if (matches_title(title, terms) or matches_code) and not matches_title(
                    title, exclude_terms
                ):
                    candidates.setdefault(course_id, info)

    _collect(terms)
    if not candidates and codes:
        _collect(codes)

    if not candidates:
        raise ScrapeError(
            f"nessun corso trovato per '{course_cfg['name']}' "
            f"(termini provati: {', '.join(terms)})"
        )

    with_year = {
        cid: info for cid, info in candidates.items() if info.get("year_start") is not None
    }
    if not with_year:
        raise ScrapeError(
            f"'{course_cfg['name']}': nessuna edizione con anno accademico riconoscibile nel titolo"
        )

    starts = sorted({info["year_start"] for info in with_year.values()}, reverse=True)
    # STEP 1: esclude l'anno accademico corrente
    pool = [info for info in with_year.values() if info["year_start"] != current_start]
    if not pool:
        # Fallback: se il config è disallineato, esclude comunque l'edizione
        # più recente in assoluto (per non scaricare mai l'edizione in corso).
        pool = [info for info in with_year.values() if info["year_start"] != starts[0]]
    if not pool:
        raise NoPastEditionError(
            f"'{course_cfg['name']}': disponibile solo l'edizione dell'AA corrente "
            f"({starts[0]}/{starts[0] + 1}) — nessuna edizione precedente da scaricare"
        )

    # STEP 2: tiene solo l'anno accademico più recente tra i rimanenti
    target_start = max(info["year_start"] for info in pool)
    pool = [info for info in pool if info["year_start"] == target_start]

    # STEP 3: un solo scaglione → docente con ranking migliore
    preferred = course_cfg.get("preferred_professors") or []
    for info in pool:
        info["_score"] = rank_teacher(info.get("teacher", ""), preferred)
    best_score = min(info["_score"] for info in pool)
    winners = [info for info in pool if info["_score"] == best_score]

    if len(winners) > 1:
        # Parità di ranking (o docenti non in lista): vince chi ha più materiali.
        for info in winners:
            info["_resources"] = count_resources(context, base_url, info["course_id"])
        winners.sort(key=lambda info: (-info["_resources"], int(info["course_id"])))

    return winners[0], with_year


def collect_sections(html: str, base_url: str) -> list[dict]:
    """Estrae le sezioni del corso (id + nome) dalla pagina principale."""
    soup = BeautifulSoup(html, "html.parser")
    sections: list[dict] = []
    seen: set[str] = set()
    for anchor in soup.select("a[href*='/course/section.php?id=']"):
        match = re.search(r"section\.php\?id=(\d+)", anchor.get("href", ""))
        if not match:
            continue
        section_id = match.group(1)
        if section_id in seen:
            continue
        seen.add(section_id)
        name = re.sub(r"\s+", " ", anchor.get_text(" ", strip=True)).strip()
        name = re.sub(r"^(?:vai alla sezione|go to section)\s+", "", name, flags=re.I)
        if not name:
            name = f"Sezione {section_id}"
        sections.append({
            "id": section_id,
            "name": name,
            "url": f"{base_url}/course/section.php?id={section_id}",
        })
    return sections


def parse_activities(html: str, base_url: str) -> list[dict]:
    """Estrae le attività scaricabili (resource, folder, page, url) dalla pagina."""
    soup = BeautifulSoup(html, "html.parser")
    activities: list[dict] = []
    seen: set[tuple[str, str]] = set()
    selector = ", ".join(
        f"a[href*='mod/{modtype}/view.php']"
        for modtype in ("resource", "folder", "page", "url")
    )
    for anchor in soup.select(selector):
        href = anchor.get("href", "")
        match = re.search(r"mod/(\w+)/view\.php\?id=(\d+)", href)
        if not match:
            continue
        modtype, activity_id = match.group(1), match.group(2)
        if (modtype, activity_id) in seen:
            continue
        seen.add((modtype, activity_id))

        title = ""
        node = anchor
        for _ in range(6):
            node = node.parent
            if node is None:
                break
            classes = " ".join(node.get("class") or [])
            if "activity" in classes:
                break
        if node is not None:
            instance = node.select_one(".instancename")
            if instance:
                title = re.sub(r"\s+", " ", instance.get_text(" ", strip=True)).strip()
        if not title:
            title = re.sub(r"\s+", " ", anchor.get_text(" ", strip=True)).strip()
        if not title:
            title = f"{modtype}-{activity_id}"

        activities.append({
            "modtype": modtype,
            "id": activity_id,
            "title": title,
            "url": f"{base_url}/mod/{modtype}/view.php?id={activity_id}",
        })
    return activities


def download_url(
    context,
    base_url: str,
    url: str,
    dest_dir: Path,
    fallback_name: str,
    extensions: tuple[str, ...],
    max_size_bytes: int = 2 * 1024 ** 3,
) -> tuple[Path, bool] | None:
    """Scarica una URL (pluginfile, zip, link diretto) in streaming su disco.

    Usa httpx con i cookie della sessione Playwright (streaming, senza
    bufferizzare il file in memoria) e applica la deduplicazione per
    nome+dimensione. Un eventuale form di login ritorna None.
    """
    cookies = {cookie["name"]: cookie["value"] for cookie in context.cookies()}
    headers = {
        "Referer": base_url,
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 MyBeep/1.0",
    }
    timeout = httpx.Timeout(600.0, connect=30.0)
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            with client.stream("GET", url, cookies=cookies, headers=headers) as response:
                if response.status_code != 200:
                    return None
                content_type = (response.headers.get("content-type") or "").lower()
                if "text/html" in content_type:
                    return None

                filename = ""
                disposition = response.headers.get("content-disposition", "")
                cd_match = re.search(
                    r"filename\*?=(?:UTF-8''|utf-8''|'')?\"?([^\";]+)\"?",
                    disposition,
                    re.I,
                )
                if cd_match:
                    filename = urllib.parse.unquote(cd_match.group(1)).strip()
                if not filename:
                    filename = urllib.parse.unquote(url.split("/")[-1].split("?")[0])
                if not filename or "." not in filename or filename.endswith(".php"):
                    filename = fallback_name

                allowed_ext = Path(filename).suffix.lower() in extensions
                dest_dir.mkdir(parents=True, exist_ok=True)

                # Skip anticipato: se il file esiste già con la stessa
                # dimensione (Content-Length), non si riscarica nulla.
                content_length = response.headers.get("content-length")
                if content_length and content_length.isdigit():
                    existing = dest_dir / sanitize_filename(filename)
                    if existing.exists() and existing.stat().st_size == int(content_length):
                        return existing, False

                tmp_path = dest_dir / (".tmp_" + sanitize_filename(filename))
                total = 0
                first_chunk = True
                try:
                    with open(tmp_path, "wb") as fh:
                        for chunk in response.iter_bytes(chunk_size=1 << 20):
                            if first_chunk:
                                head = chunk[:4000].lower()
                                if b"login/index.php" in head and b"webeep" in head:
                                    raise auth.SessionExpiredError(
                                        "Sessione WeBeep scaduta o non valida durante il download.\n"
                                        "Rilancia il login con: python run.py --login"
                                    )
                                if head.startswith(b"<!doctype html") or head.startswith(b"<html"):
                                    return None
                                if not allowed_ext:
                                    if head.startswith(b"%PDF"):
                                        filename += ".pdf"
                                    elif head[:2] == b"PK":
                                        filename += ".zip"
                                    else:
                                        return None
                                    allowed_ext = True
                                first_chunk = False
                            fh.write(chunk)
                            total += len(chunk)
                            if total > max_size_bytes:
                                raise ScrapeError(
                                    f"file {filename!r} supera il limite di "
                                    f"{max_size_bytes // (1024 ** 2)} MB: download saltato"
                                )
                except auth.SessionExpiredError:
                    tmp_path.unlink(missing_ok=True)
                    raise
                except ScrapeError:
                    tmp_path.unlink(missing_ok=True)
                    print(f"  ⚠ {filename} supera il limite: saltato")
                    return None

                if total == 0:
                    tmp_path.unlink(missing_ok=True)
                    return None

                # Deduplicazione per nome+dimensione
                final_name = sanitize_filename(filename)
                final_path = dest_dir / final_name
                if final_path.exists() and final_path.stat().st_size == total:
                    tmp_path.unlink(missing_ok=True)
                    return final_path, False
                if final_path.exists():
                    stem, ext = final_path.stem, final_path.suffix
                    index = 2
                    while (dest_dir / f"{stem} ({index}){ext}").exists():
                        index += 1
                    final_path = dest_dir / f"{stem} ({index}){ext}"
                tmp_path.replace(final_path)
                return final_path, True
    except httpx.HTTPError:
        return None


def download_activity(
    context,
    base_url: str,
    activity: dict,
    course_dir: Path,
    section_name: str,
    extensions: tuple[str, ...],
    max_size_bytes: int = 2 * 1024 ** 3,
) -> tuple[list[str], list[str], list[str]]:
    """Scarica una singola attività e smista i file nelle 3 categorie.

    Ritorna (nomi_file_salvati, link_esterni, path_relativi_da_cartella_libro).

    Le cartelle Moodle vengono esplorate prima file-per-file (link pluginfile)
    e, solo se non si ricava nulla, si scarica lo zip completo che viene
    estratto: ogni file interno è classificato in base al proprio nome e
    lo zip viene rimosso (niente duplicati).
    """
    saved: list[str] = []
    external: list[str] = []
    textbook_paths: list[str] = []
    title = activity["title"]

    tmp_dir = Path(tempfile.mkdtemp(prefix=".tmp_", dir=str(course_dir)))
    cookies = {cookie["name"]: cookie["value"] for cookie in context.cookies()}
    headers = {
        "Referer": base_url,
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 MyBeep/1.0",
    }

    def fetch_html(url: str) -> tuple[str, str]:
        with httpx.Client(
            follow_redirects=True, timeout=httpx.Timeout(120.0, connect=30.0)
        ) as client:
            response = client.get(url, cookies=cookies, headers=headers)
            final_url = str(response.url)
            if response.status_code != 200:
                return "", final_url
            content_type = (response.headers.get("content-type") or "").lower()
            if "text/html" not in content_type:
                return "", final_url
            return response.text, final_url

    def is_textbook_name(name: str) -> bool:
        words = _normalize_words(name)
        return any(
            word in ("libro", "book", "testo", "textbook", "manuale", "volume")
            for word in words
        )

    def place_file(tmp_path: Path, filename: str) -> tuple[Path, bool] | None:
        """Sposta un file scaricato nella categoria corretta (dedupe)."""
        category = classify(section_name, title, filename)
        dest = course_dir / category
        dest.mkdir(parents=True, exist_ok=True)
        final_name = sanitize_filename(filename)
        size = tmp_path.stat().st_size
        final_path = dest / final_name
        if final_path.exists() and final_path.stat().st_size == size:
            tmp_path.unlink(missing_ok=True)
            return final_path, False
        if final_path.exists():
            stem, ext = final_path.stem, final_path.suffix
            index = 2
            while (dest / f"{stem} ({index}){ext}").exists():
                index += 1
            final_path = dest / f"{stem} ({index}){ext}"
        tmp_path.replace(final_path)
        return final_path, True

    def record(path: Path, created: bool) -> None:
        rel = str(path.relative_to(course_dir))
        if created:
            saved.append(path.name)
        if is_textbook_name(title):
            textbook_paths.append(rel)

    def handle_downloaded(path: Path) -> None:
        """Estrae gli zip scaricati e smista i file nelle categorie."""
        if path.suffix.lower() == ".zip":
            extracted = extract_zip(course_dir, path, title, section_name)
            if extracted:
                for name, rel, was_created in extracted:
                    if was_created:
                        saved.append(name)
                    if is_textbook_name(title):
                        textbook_paths.append(rel)
                # Rimuove sia la copia temporanea sia eventuali copie già
                # presenti nelle categorie (zip scaricati da sync precedenti).
                stale_name = sanitize_filename(path.name)
                path.unlink(missing_ok=True)
                for category in CATEGORIES:
                    stale = course_dir / category / stale_name
                    stale.unlink(missing_ok=True)
                return
        placed = place_file(path, path.name)
        if placed:
            record(*placed)

    def cleanup() -> None:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    # ---------------- Cartella Moodle ----------------
    if activity["modtype"] == "folder":
        # 1) File individuali dalla pagina della cartella (più leggero dello
        #    zip completo e deduplicabile a ogni sync).
        html, _final_url = fetch_html(activity["url"])
        placed_any = False
        if html:
            soup = BeautifulSoup(html, "html.parser")
            plugin_links: list[str] = []
            for anchor in soup.select("a[href*='pluginfile.php']"):
                href = anchor.get("href", "")
                if href not in plugin_links:
                    plugin_links.append(href)
            for href in plugin_links:
                ext = Path(urllib.parse.urlparse(href).path).suffix.lower()
                if ext and ext not in extensions:
                    continue
                result = download_url(
                    context, base_url, href, tmp_dir, title, extensions, max_size_bytes
                )
                if result:
                    path, _created = result
                    handle_downloaded(path)
                    placed_any = True
            if placed_any:
                cleanup_stale_zips(course_dir, title)
                cleanup()
                return saved, external, textbook_paths

        # 2) Fallback: zip completo → estrazione e classificazione dei contenuti.
        zip_url = f"{base_url}/mod/folder/download_folder.php?id={activity['id']}"
        result = download_url(
            context, base_url, zip_url, tmp_dir, f"{title}.zip", extensions, max_size_bytes
        )
        if result:
            zip_path, _ = result
            if zip_path.suffix.lower() == ".zip":
                extracted = extract_zip(course_dir, zip_path, title, section_name)
                if extracted:
                    for name, rel, created in extracted:
                        if created:
                            saved.append(name)
                        if is_textbook_name(title):
                            textbook_paths.append(rel)
                    cleanup_stale_zips(course_dir, title)
                    cleanup()
                    return saved, external, textbook_paths
            placed = place_file(zip_path, zip_path.name)
            if placed:
                record(*placed)
        cleanup()
        return saved, external, textbook_paths

    # ---------------- Risorsa / pagina / link ----------------
    # Molti reindirizzano direttamente al file (forcedownload): in quel caso
    # download_url ottiene subito il file.
    result = download_url(
        context, base_url, activity["url"], tmp_dir, title, extensions, max_size_bytes
    )
    if result:
        path, _created = result
        handle_downloaded(path)
        cleanup()
        return saved, external, textbook_paths

    html, final_url = fetch_html(activity["url"])
    if not html:
        if (
            activity["modtype"] == "url"
            and final_url.startswith("http")
            and "webeep.polimi.it" not in final_url
            and final_url not in external
        ):
            external.append(final_url)
        # Alcune risorse usano il forcedownload nativo del browser.
        if activity["modtype"] == "resource" and "login/index.php" in final_url:
            result = download_via_browser(
                context, base_url, activity["url"], tmp_dir, title, extensions
            )
            if result:
                path, _created = result
                handle_downloaded(path)
        cleanup()
        return saved, external, textbook_paths

    soup = BeautifulSoup(html, "html.parser")
    plugin_links = []
    for anchor in soup.select("a[href*='pluginfile.php']"):
        href = anchor.get("href", "")
        if href not in plugin_links:
            plugin_links.append(href)
    if plugin_links:
        for href in plugin_links:
            ext = Path(urllib.parse.urlparse(href).path).suffix.lower()
            if ext and ext not in extensions:
                continue
            result = download_url(
                context, base_url, href, tmp_dir, title, extensions, max_size_bytes
            )
            if result:
                path, _created = result
                handle_downloaded(path)
        cleanup()
        return saved, external, textbook_paths

    if activity["modtype"] == "url":
        # Collegamento esterno: si scarica solo se punta direttamente a un file.
        container = soup.select_one("#region-main") or soup
        for anchor in container.select("a[href]"):
            href = anchor.get("href", "")
            if "webeep.polimi.it" in href or "mod/url" in href or href.startswith("#"):
                continue
            if any(href.lower().split("?")[0].endswith(ext) for ext in extensions):
                result = download_url(
                    context, base_url, href, tmp_dir, title, extensions, max_size_bytes
                )
                if result:
                    path, _created = result
                    handle_downloaded(path)
                    cleanup()
                    return saved, external, textbook_paths
            if (
                href.startswith("http")
                and href not in external
                and not any(
                    noise in href
                    for noise in ("docs.moodle.org", "livehelp", "webcommons", "pok.polimi.it", "powerbi")
                )
            ):
                external.append(href)
    cleanup()
    return saved, external, textbook_paths


def extract_zip(
    course_dir: Path,
    zip_path: Path,
    title: str,
    section_name: str,
) -> list[tuple[str, str, bool]]:
    """Estrae uno zip e smista i file interni nelle categorie.

    Ritorna una lista di (nome, path_relativo, creato). Gli zip annidati
    vengono estratti ricorsivamente (un solo livello in più). Guardia
    anti zip-slip: i path che escono dalla cartella di estrazione vengono
    scartati.
    """
    placed: list[tuple[str, str, bool]] = []
    extract_dir = Path(tempfile.mkdtemp(prefix=".tmp_extract_", dir=str(course_dir)))
    try:
        with zipfile.ZipFile(zip_path) as archive:
            names = [
                name
                for name in archive.namelist()
                if not name.endswith("/")
                and "__MACOSX" not in name
                and not Path(name).name.startswith(".")
            ]
            archive.extractall(extract_dir)
        extract_root = extract_dir.resolve()
        for name in names:
            path = (extract_dir / name).resolve()
            if not path.is_relative_to(extract_root) or not path.is_file():
                continue
            if path.suffix.lower() == ".zip":
                placed.extend(extract_zip(course_dir, path, title, section_name))
                continue
            category = classify(section_name, title, path.name)
            dest = course_dir / category
            dest.mkdir(parents=True, exist_ok=True)
            final_name = sanitize_filename(path.name)
            size = path.stat().st_size
            final_path = dest / final_name
            if final_path.exists() and final_path.stat().st_size == size:
                placed.append((final_name, str(final_path.relative_to(course_dir)), False))
                path.unlink(missing_ok=True)
                continue
            if final_path.exists():
                stem, ext = final_path.stem, final_path.suffix
                index = 2
                while (dest / f"{stem} ({index}){ext}").exists():
                    index += 1
                final_path = dest / f"{stem} ({index}){ext}"
            path.replace(final_path)
            placed.append((final_path.name, str(final_path.relative_to(course_dir)), True))
    except (zipfile.BadZipFile, OSError):
        return []
    finally:
        shutil.rmtree(extract_dir, ignore_errors=True)
    return placed


def cleanup_stale_zips(course_dir: Path, folder_title: str) -> None:
    """Rimuove gli zip già estratti (stesso titolo della cartella) dalle categorie."""
    prefix = slugify(folder_title).lower()
    if not prefix:
        return
    for category in CATEGORIES:
        category_dir = course_dir / category
        if not category_dir.is_dir():
            continue
        for path in category_dir.glob("*.zip"):
            if slugify(path.stem).lower().startswith(prefix):
                path.unlink(missing_ok=True)


def _natural_key(name: str) -> list:
    """Chiave di ordinamento naturale: 'Lezione2' prima di 'Lezione10'."""
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", name)
    ]


STRICT_EXERCISE_CONTAINS = (
    "appell", "esame", "tutor", "temi", "eserciz", "soluzion", "svolt",
    "compit", "problem", "workbook", "laboratorio",
)
STRICT_SLIDE_CONTAINS = (
    "lezione", "slide", "appunt", "lecture", "teoria", "lucidi", "lavagna",
)


def strict_category(filename: str) -> str:
    """Classificazione stretta basata SOLO sul nome file.

    Lezioni → Slide; esercizi/temi d'esame → Esercitazioni; tutto il resto
    → Materiali Extra. I nomi puramente numerici (es. '1.pdf' dentro una
    cartella di lezioni) restano dove sono: ritorna '' per non spostarli.
    """
    words = _normalize_words(filename)
    alpha_words = [word for word in words if any(ch.isalpha() for ch in word)]
    if not alpha_words:
        return ""

    def starts(keywords: tuple[str, ...]) -> bool:
        return any(
            any(word == keyword or word.startswith(keyword) for keyword in keywords)
            for word in alpha_words
        )

    def contains(keywords: tuple[str, ...]) -> bool:
        return any(any(keyword in word for keyword in keywords) for word in alpha_words)

    if starts(CATEGORIES["Esercitazioni"]) or contains(STRICT_EXERCISE_CONTAINS):
        return "Esercitazioni"
    if starts(CATEGORIES["Slide_e_Appunti_Lezioni"]) or contains(STRICT_SLIDE_CONTAINS):
        return "Slide_e_Appunti_Lezioni"
    return "Materiali_Extra_e_Dispense"


def normalize_course_files(course_dir: Path) -> tuple[int, int]:
    """Pulizia locale di un corso: deduplica per contenuto e riclassifica.

    Ritorna (duplicati_rimossi, file_spostati).
    - Duplicati: file identici (stessa dimensione + stesso hash SHA-256)
      vengono ridotti a una sola copia, tenendo il nome migliore.
    - Riclassificazione stretta: nelle Lezioni restano solo lezioni/slide,
      nelle Esercitazioni solo esercizi/temi d'esame, tutto il resto finisce
      nei Materiali Extra.
    """
    entries: list[tuple[str, Path]] = []
    for category in CATEGORIES:
        category_dir = course_dir / category
        if not category_dir.is_dir():
            continue
        for path in category_dir.iterdir():
            if path.is_file():
                entries.append((category, path))

    def sha256_chunks(path: Path) -> str:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(1 << 20)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()

    # 1) Deduplicazione per contenuto
    size_map: dict[int, list[tuple[str, Path]]] = {}
    for category, path in entries:
        size_map.setdefault(path.stat().st_size, []).append((category, path))

    keep: dict[str, tuple[str, Path]] = {}
    removed = 0
    for size, group in size_map.items():
        if len(group) == 1:
            category, path = group[0]
            keep[f"{size}:{path.name}"] = (category, path)
            continue
        by_hash: dict[str, list[tuple[str, Path]]] = {}
        for category, path in group:
            by_hash.setdefault(sha256_chunks(path), []).append((category, path))
        for digest, duplicates in by_hash.items():
            def name_rank(item: tuple[str, Path]) -> tuple:
                _, path = item
                suffixed = 1 if re.search(r"\(\d+\)$", path.stem) else 0
                return (suffixed, len(path.name), path.name.lower())

            ordered = sorted(duplicates, key=name_rank)
            category, chosen = ordered[0]
            keep[digest] = (category, chosen)
            for _other_category, other_path in ordered[1:]:
                other_path.unlink(missing_ok=True)
                removed += 1

    # 2) Riclassificazione stretta
    moved = 0
    for _digest, (category, path) in keep.items():
        target = strict_category(path.name)
        if not target or target == category:
            continue
        dest = course_dir / target
        dest.mkdir(parents=True, exist_ok=True)
        final_path = dest / path.name
        if final_path.exists():
            if final_path.stat().st_size == path.stat().st_size:
                path.unlink(missing_ok=True)
                removed += 1
                continue
            stem, ext = final_path.stem, final_path.suffix
            index = 2
            while (dest / f"{stem} ({index}){ext}").exists():
                index += 1
            final_path = dest / f"{stem} ({index}){ext}"
        path.replace(final_path)
        moved += 1
    return removed, moved


def download_via_browser(
    context,
    base_url: str,
    url: str,
    dest_dir: Path,
    fallback_name: str,
    extensions: tuple[str, ...],
) -> tuple[Path, bool] | None:
    """Fallback: usa il download nativo del browser (gestisce forcedownload).

    Ritorna (path, creato) come download_url, o None se non parte alcun
    download (in tal caso l'URL non è una risorsa scaricabile così).
    """
    page = context.new_page()
    try:
        try:
            with page.expect_download(timeout=60000) as download_info:
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=60000)
                except Exception:
                    # Il download è partito: page.goto solleva "Download is starting".
                    page.wait_for_timeout(500)
        except Exception:
            return None
        download = download_info.value
        if download is None:
            return None
        filename = sanitize_filename(download.suggested_filename or fallback_name)
        if Path(filename).suffix.lower() not in extensions:
            return None
        dest_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = dest_dir / (".tmp_" + filename)
        download.save_as(str(tmp_path))
        size = tmp_path.stat().st_size
        if size == 0:
            tmp_path.unlink(missing_ok=True)
            return None
        final_path = dest_dir / filename
        if final_path.exists() and final_path.stat().st_size == size:
            tmp_path.unlink(missing_ok=True)
            return final_path, False
        if final_path.exists():
            stem, ext = final_path.stem, final_path.suffix
            index = 2
            while (dest_dir / f"{stem} ({index}){ext}").exists():
                index += 1
            final_path = dest_dir / f"{stem} ({index}){ext}"
        tmp_path.replace(final_path)
        return final_path, True
    finally:
        page.close()


def auto_enrol(context, base_url: str, course_id: str) -> tuple[bool, str]:
    """Tenta l'iscrizione spontanea (self-enrolment Moodle) al corso.

    Ritorna (esito, messaggio). Se il corso richiede una chiave di iscrizione
    o non ammette iscrizione spontanea, ritorna (False, motivo) senza errori.
    """
    page = context.new_page()
    try:
        page.goto(
            f"{base_url}/enrol/index.php?id={course_id}",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        ensure_session(page.url)
        page.wait_for_load_state("load", timeout=30000)
        page.wait_for_timeout(1500)

        html = page.content()
        soup = BeautifulSoup(html, "html.parser")
        # La pagina può reindirizzare a un "corso hub" che gestisce l'iscrizione.
        target_form = None
        for form in soup.find_all("form"):
            has_button = any(
                "iscriv" in ((el.get("value") or "") + " " + el.get_text()).lower()
                for el in form.find_all(["input", "button"])
            )
            if has_button:
                target_form = form
                break
        if target_form is None:
            return False, "nessun pulsante di iscrizione spontanea disponibile"
        if target_form.find("input", {"type": "password"}):
            return False, "il corso richiede una chiave di iscrizione (password) non disponibile"

        # Clic via JavaScript: include il valore del submit nel POST ed è
        # immune a overlay (es. banner cookie) che intercettano i click.
        submitted = page.evaluate(
            """() => {
                for (const f of document.querySelectorAll('form')) {
                    for (const b of f.querySelectorAll('input[type=submit], button[type=submit]')) {
                        const label = (b.value || b.textContent || '').toLowerCase();
                        if (label.includes('iscriv')) { b.click(); return true; }
                    }
                }
                return false;
            }"""
        )
        if not submitted:
            return False, "nessun pulsante di iscrizione spontanea trovato"
        page.wait_for_timeout(2500)

        # Verifica: la pagina del corso deve risultare con iscrizione attiva
        page.goto(
            f"{base_url}/course/view.php?id={course_id}",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        ensure_session(page.url)
        page.wait_for_timeout(1500)
        html = page.content()
        if "unenrolself.php" in html or "disiscriv" in html.lower():
            return True, "iscrizione completata"
        if "enrol/index.php" in page.url:
            return False, "iscrizione non riuscita (pagina di iscrizione ancora presente)"
        return False, "esito dell'iscrizione non verificabile"
    finally:
        page.close()


def auto_unenrol(context, base_url: str, course_id: str) -> tuple[bool, str]:
    """Disiscrive l'utente dal corso (self-enrolment Moodle) dopo il download.

    Ritorna (esito, messaggio). Da usare solo per i corsi in cui MyBeep ha
    effettuato l'auto-iscrizione: non tocca le iscrizioni preesistenti.
    """
    page = context.new_page()
    try:
        page.goto(
            f"{base_url}/enrol/index.php?id={course_id}",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        ensure_session(page.url)
        page.wait_for_load_state("load", timeout=30000)
        page.wait_for_timeout(1500)

        # 1) Eventuale link diretto "Disiscrivimi" (la pagina di iscrizione
        #    reindirizza alla pagina corso quando si è già iscritti).
        soup = BeautifulSoup(page.content(), "html.parser")
        anchor = next(
            (a for a in soup.find_all("a", href=True) if "unenrolself.php" in a["href"]),
            None,
        )
        if anchor is not None:
            page.goto(anchor["href"], wait_until="domcontentloaded", timeout=60000)
            page.wait_for_load_state("load", timeout=30000)
            page.wait_for_timeout(1500)
        else:
            low = page.content().lower()
            if "iscrivimi" in low:
                return True, "non risultava iscritto (nessuna disiscrizione necessaria)"

        # 2) Eventuale pagina di conferma: invio del form "Continua/Disiscrivimi"
        #    via JavaScript (il bottone può essere coperto da overlay).
        submitted = page.evaluate(
            """() => {
                const f = document.querySelector("form[action*='unenrolself.php']");
                if (!f) return false;
                const b = f.querySelector('input[type=submit], button[type=submit]');
                if (!b) return false;
                b.click();
                return true;
            }"""
        )
        if not submitted:
            return False, "pagina di conferma disiscrizione non trovata"
        page.wait_for_timeout(2500)

        # 3) Verifica finale: non deve più risultare iscritto
        page.goto(
            f"{base_url}/enrol/index.php?id={course_id}",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        ensure_session(page.url)
        page.wait_for_timeout(1500)
        low = page.content().lower()
        if "unenrolself.php" in low or "disiscriv" in low:
            return False, "disiscrizione non riuscita (il corso risulta ancora attivo)"
        if "iscrivimi" in low:
            return True, "disiscrizione completata"
        return False, "esito della disiscrizione non verificabile"
    finally:
        page.close()


def scrape_course(
    context,
    base_url: str,
    course_cfg: dict,
    year_index: int,
    year_label: str,
    chosen: dict,
    data_dir: Path,
    config: dict,
    status: SyncStatus,
) -> dict:
    """Scarica tutti i materiali dell'edizione selezionata e scrive course_info.json."""
    extensions = tuple(config.get("download", {}).get("extensions", DEFAULT_EXTENSIONS))
    max_files = int(config.get("download", {}).get("max_files_per_course", 500))
    max_size_bytes = int(config.get("download", {}).get("max_file_size_mb", 2000)) * 1024 * 1024

    slug = slugify(course_cfg["name"])
    course_dir = data_dir / f"Anno_{year_index}" / slug

    prev = None
    if (course_dir / "course_info.json").exists():
        try:
            prev = json.loads((course_dir / "course_info.json").read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            prev = None

    def load_course_page() -> tuple[str, str]:
        course_page = context.new_page()
        try:
            course_page.goto(chosen["url"], wait_until="domcontentloaded", timeout=60000)
            ensure_session(course_page.url)
            course_page.wait_for_timeout(1000)
            return course_page.content(), course_page.url
        finally:
            course_page.close()

    html, final_url = load_course_page()
    auto_enrolled = False

    # Rilevazione dello stato di iscrizione: redirect alla pagina di
    # iscrizione oppure banner "Iscrivimi" senza link di disiscrizione.
    enrolled_marker = "unenrolself.php" in html or "disiscriv" in html.lower()
    needs_enrolment = "enrol/index.php" in final_url or (
        not enrolled_marker and "iscrivimi" in html.lower()
    )
    if needs_enrolment:
        if not config.get("download", {}).get("auto_enrol", True):
            raise ScrapeError(
                f"non iscritto al corso {chosen['course_id']} — impossibile accedere ai materiali "
                "(auto-iscrizione disabilitata: config.download.auto_enrol)"
            )
        status.update(
            f"Auto-iscrizione al corso {chosen['course_id']} …",
            current=course_cfg["name"],
        )
        enrolled, reason = auto_enrol(context, base_url, chosen["course_id"])
        if enrolled:
            auto_enrolled = True
            print(f"  → auto-iscrizione completata per il corso {chosen['course_id']}")
        else:
            # Tolleranza: se il corso risulta comunque navigabile, si prosegue.
            html, final_url = load_course_page()
            if "enrol/index.php" in final_url or "course/section.php" not in html:
                raise ScrapeError(
                    f"non iscritto al corso {chosen['course_id']} e auto-iscrizione fallita: {reason}"
                )
            print(f"  ⚠ auto-iscrizione: {reason} — il corso risulta comunque accessibile, proseguo")
        html, final_url = load_course_page()
        if "enrol/index.php" in final_url:
            raise ScrapeError(
                f"auto-iscrizione completata ma il corso {chosen['course_id']} resta inaccessibile"
            )

    # Crea/pulisce la cartella del corso solo dopo aver verificato l'accesso,
    # evitando cartelle vuote orfane quando l'auto-iscrizione fallisce.
    if prev is not None and prev.get("demo"):
        for category in CATEGORIES:
            shutil.rmtree(course_dir / category, ignore_errors=True)
    for category in CATEGORIES:
        (course_dir / category).mkdir(parents=True, exist_ok=True)

    soup = BeautifulSoup(html, "html.parser")
    description_texts: list[str] = []
    for selector in ("#region-main", ".course-content", ".summary"):
        node = soup.select_one(selector)
        if node:
            description_texts.append(node.get_text(" ", strip=True))

    # Nome docente pulito dal <title> della pagina (il letter-spacing del tema
    # WeBeep spezza i nomi nei risultati di ricerca, il <title> è integro).
    title_tag = soup.find("title")
    if title_tag is not None:
        page_title = title_tag.get_text(strip=True)
        teacher_match = re.search(r"\(([^()]*)\)\s*\[", page_title)
        if teacher_match:
            clean_teacher = re.sub(r"\s+", " ", teacher_match.group(1)).strip()
            if clean_teacher:
                chosen["teacher"] = clean_teacher

    sections = collect_sections(html, base_url)

    external_links: list[str] = []
    textbook_candidates: list[str] = []
    total_downloaded = 0

    def handle_activities(activities: list[dict], section_name: str) -> None:
        nonlocal total_downloaded
        for activity in activities:
            key = (activity["modtype"], activity["id"])
            if key in seen_activities:
                continue
            seen_activities.add(key)
            if total_downloaded >= max_files:
                raise ScrapeError(
                    f"superato il limite di {max_files} file per corso (config.download.max_files_per_course)"
                )
            saved, external, textbook_paths = download_activity(
                context, base_url, activity, course_dir, section_name,
                extensions, max_size_bytes,
            )
            total_downloaded += len(saved)
            textbook_candidates.extend(
                path for path in textbook_paths if path not in textbook_candidates
            )
            external_links.extend(link for link in external if link not in external_links)

    seen_activities: set[tuple[str, str]] = set()
    handle_activities(parse_activities(html, base_url), "Generale")

    for section in sections:
        section_page = context.new_page()
        try:
            section_page.goto(section["url"], wait_until="domcontentloaded", timeout=60000)
            ensure_session(section_page.url)
            section_page.wait_for_timeout(600)
            section_html = section_page.content()
        finally:
            section_page.close()
        handle_activities(parse_activities(section_html, base_url), section["name"])

    # Pulizia locale: deduplica per contenuto e riclassificazione stretta.
    removed_dups, moved_files = normalize_course_files(course_dir)
    if removed_dups or moved_files:
        print(
            f"  → normalizzazione locale: {removed_dups} duplicati rimossi, "
            f"{moved_files} file riclassificati"
        )

    all_files: list[str] = []
    files_manifest: dict[str, list[dict]] = {}
    for category in CATEGORIES:
        entries = []
        for path in sorted(
            (course_dir / category).iterdir(), key=lambda p: _natural_key(p.name)
        ):
            if path.is_file():
                rel = str(path.relative_to(course_dir))
                all_files.append(rel)
                entries.append({"name": path.name, "size": path.stat().st_size, "path": rel})
        files_manifest[category] = entries

    # Libri di testo: se il syllabus non ha riferimenti, si prova a leggere il
    # testo delle prime slide e dei PDF extra (la bibliografia è spesso nella
    # prima lezione o in un file "Testi.pdf").
    pdf_texts: list[str] = []
    pdf_candidates = (
        files_manifest["Slide_e_Appunti_Lezioni"][:3]
        + files_manifest["Materiali_Extra_e_Dispense"][:2]
    )
    for entry in pdf_candidates:
        if entry["name"].lower().endswith(".pdf"):
            pdf_texts.append(extract_text_from_pdf(course_dir / entry["path"]))
    books, textbook_pdf_path = build_books(
        description_texts,
        all_files,
        scheda_url=course_cfg.get("scheda_url"),
        pdf_texts=pdf_texts,
    )
    if textbook_pdf_path is None and textbook_candidates:
        # Il libro è presente come cartella su WeBeep (es. cartella "Libro"
        # con i capitoli): si segnala il primo PDF come libro di testo.
        first_pdf = next(
            (path for path in textbook_candidates if path.lower().endswith(".pdf")),
            None,
        )
        if first_pdf:
            textbook_pdf_path = first_pdf

    # Disiscrizione automatica: solo per i corsi in cui MyBeep si è auto-iscritto,
    # dopo aver completato il download dei materiali.
    unenrolled = None
    if auto_enrolled and config.get("download", {}).get("auto_unenrol", True):
        ok, message = auto_unenrol(context, base_url, chosen["course_id"])
        unenrolled = ok
        if ok:
            print(f"  → {message}")
        else:
            print(f"  ⚠ {message}")

    degree = str(
        course_cfg.get("degree")
        or (prev.get("degree") if isinstance(prev, dict) else None)
        or config.get("degree")
        or DEFAULT_DEGREE
    ).strip() or DEFAULT_DEGREE

    info = {
        "name": course_cfg["name"],
        "degree": degree,
        "code": course_cfg.get("code"),
        "cfu": course_cfg.get("cfu"),
        "period": course_cfg.get("period"),
        "year_index": year_index,
        "year_label": year_label,
        "type": course_cfg.get("type", "obbligatorio"),
        "academic_year": chosen.get("year_label") or "",
        "teacher": chosen.get("teacher") or "",
        "teacher_note": "Scelto in base ai dati didattici (preferred_professors)",
        "webeep_course_id": chosen.get("course_id"),
        "webeep_url": chosen.get("url"),
        "auto_enrolled": auto_enrolled,
        "auto_unenrolled": unenrolled,
        "books": books,
        "textbook_pdf": textbook_pdf_path,
        "links": external_links,
        "files": files_manifest,
        "notes": course_cfg.get("notes", ""),
        "last_sync": now_iso(),
        "demo": False,
    }
    if course_cfg.get("alt_codes"):
        info["alt_codes"] = list(course_cfg["alt_codes"])
    if isinstance(prev, dict) and prev.get("display_name"):
        info["display_name"] = prev["display_name"]
    if isinstance(prev, dict) and prev.get("exam_status"):
        info["exam_status"] = prev["exam_status"]
    if isinstance(prev, dict) and prev.get("exam_grade") is not None:
        info["exam_grade"] = prev["exam_grade"]
    (course_dir / "course_info.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return info


def run_sync(
    config_path: Path | str,
    state_path: Path | str,
    data_dir: Path | str,
    status_file: Path | str,
) -> bool:
    """Esegue la sincronizzazione completa di tutti gli insegnamenti del config."""
    config_path = Path(config_path)
    state_path = Path(state_path)
    data_dir = Path(data_dir)
    status = SyncStatus(Path(status_file))

    config = json.loads(config_path.read_text(encoding="utf-8"))
    base_url = config.get("base_url", "https://webeep.polimi.it")
    current_start = int(str(config.get("current_academic_year", "2026/2027")).split("/")[0])
    max_pages = int(config.get("search", {}).get("max_pages", 6))

    if not state_path.exists():
        message = (
            "Sessione non trovata: esegui prima il login con `python run.py --login` "
            "e riprova la sincronizzazione."
        )
        print(f"ERRORE: {message}")
        status.error(message)
        return False

    all_courses = [
        (int(year_key), year_config, course)
        for year_key, year_config in sorted(config.get("years", {}).items(), key=lambda kv: int(kv[0]))
        for course in year_config.get("courses", [])
        if course.get("enabled", True)
    ]
    disabled_count = sum(
        1
        for year_config in config.get("years", {}).values()
        for course in year_config.get("courses", [])
        if not course.get("enabled", True)
    )
    total = len(all_courses)
    extra = f" ({disabled_count} disabilitati saltati)" if disabled_count else ""
    print(f"Sincronizzazione MyBeep — {total} insegnamenti da elaborare{extra}")
    status.start(total)

    with sync_playwright() as p:
        try:
            browser, context = auth.create_logged_context(p, state_path, headless=True)
        except auth.SessionMissingError as exc:
            status.error(str(exc))
            print(f"ERRORE: {exc}")
            return False
        except Exception as exc:
            status.error(f"Impossibile avviare il browser: {exc}")
            print(f"ERRORE: impossibile avviare il browser: {exc}")
            return False

        try:
            auth.ensure_valid_session(context, base_url)
        except auth.SessionExpiredError as exc:
            status.error(str(exc))
            print(f"ERRORE: {exc}")
            browser.close()
            return False

        ok_all = True
        done = 0
        try:
            for year_index, year_config, course in all_courses:
                done += 1
                print(f"[{done}/{total}] {course['name']} …")
                status.update(
                    f"[{done}/{total}] {course['name']}",
                    current=course["name"],
                    done=done - 1,
                )
                try:
                    chosen, _ = select_edition(
                        context, base_url, course, current_start, max_pages, status
                    )
                    info = scrape_course(
                        context, base_url, course, year_index,
                        year_config.get("label", f"{year_index}° Anno"),
                        chosen, data_dir, config, status,
                    )
                    n_files = sum(len(v) for v in info["files"].values())
                    print(
                        f"  OK: A.A. {chosen['year_label']} · docente {chosen.get('teacher') or 'n/d'} · "
                        f"{n_files} file → data/Anno_{year_index}/{slugify(course['name'])}"
                    )
                    status.update(
                        f"OK: {course['name']} (A.A. {chosen['year_label']})",
                        current=course["name"],
                        done=done,
                    )
                except NoPastEditionError as exc:
                    print(f"  SKIP: {exc}")
                    status.update(f"SKIP: {course['name']}", current=course["name"], done=done)
                except auth.SessionExpiredError as exc:
                    ok_all = False
                    status.error(str(exc))
                    print(f"ERRORE: {exc}")
                    break
                except ScrapeError as exc:
                    ok_all = False
                    print(f"  ERRORE: {exc}")
                    status.update(
                        f"ERRORE: {course['name']} — {exc}",
                        current=course["name"],
                        done=done,
                    )
        finally:
            browser.close()

    if ok_all:
        message = "Sincronizzazione completata."
        status.finish(True, message)
        print(message)
    else:
        message = "Sincronizzazione completata con errori (vedi log)."
        status.finish(False, message)
        print(message)
    return ok_all
