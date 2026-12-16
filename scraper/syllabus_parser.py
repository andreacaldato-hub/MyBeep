"""Estrazione dei libri di testo dal syllabus WeBeep.

Regola di fallback: se tra i materiali scaricati non è presente il PDF del
libro di testo, si analizza il testo del syllabus/descrizione del corso su
WeBeep (e, se configurata, la scheda insegnamento pubblica PoliMi) per
distinguere il libro consigliato per le Lezioni/Teoria da quello per le
Esercitazioni.
"""
from __future__ import annotations

import re
import unicodedata

import httpx

PDF_EXT = ".pdf"

PRACTICE_KEYWORDS = (
    "eserciz", "tutor", "temi d'esame", "tema d'esame", "problemi", "problem",
    "svolti", "exercise", "workbook",
)
THEORY_KEYWORDS = ("teoria", "lezion", "consigliat", "raccomandat", "riferimento", "reference")

BOOK_MARKERS = (
    "testi", "bibliografia", "libri", "testo consigliato", "testo di riferimento",
    "riferimenti bibliografici", "libro di testo",
)
PUBLISHERS = (
    "zanichelli", "edises", "springer", "wiley", "pearson", "mcgraw", "mc graw",
    "esculapio", "hoepli", "cea", "pitagora", "bollati", "citta studi", "città studi",
    "mcgraw-hill", "oxford", "cambridge", "de gruyter", "dover", "apogeo", "monduzzi",
    "ambrosiana", "maggese",
)


def _clean(text: str) -> str:
    return " ".join(text.split())


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def textbook_pdf(files: list[str]) -> str | None:
    """Ritorna il path relativo del PDF del libro di testo, se presente.

    Il match è per parola intera (es. "libro", "book", "testo" come parola):
    evita falsi positivi come "TestoAppello" (tema d'esame).
    """
    for rel in files:
        name = rel.split("/")[-1].lower()
        if not name.endswith(PDF_EXT):
            continue
        words = re.findall(r"[a-z0-9]+", _strip_accents(name))
        if any(
            word in ("testo", "testi", "book", "textbook", "manuale", "volume", "vol")
            or word.startswith("libro")
            for word in words
        ):
            return rel
    return None


def extract_text_from_pdf(path) -> str:
    """Estrae il testo delle prime pagine di un PDF (per cercare la bibliografia)."""
    import logging

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        parts: list[str] = []
        for page in reader.pages[:10]:
            try:
                parts.append(page.extract_text() or "")
            except Exception:
                continue
        return "\n".join(parts)
    except Exception:
        return ""


def _parse_book_line(line: str) -> dict:
    """Best-effort: separa titolo e autore da una riga bibliografica."""
    result = {"title": None, "author": None, "raw": None, "source": "WeBeep (syllabus)"}
    line = _clean(line)
    if not line:
        return result
    marker_re = re.compile(
        r"^(?:testi di riferimento|bibliografia|libri di testo|testo consigliato|"
        r"testo di riferimento|riferimenti bibliografici|libro di testo)\s*[:—-]*\s*",
        re.IGNORECASE,
    )
    line = marker_re.sub("", line).strip(" -:•–—\t\n")
    if not line:
        return result

    author = None
    title = line
    # Pattern: "Autore Cognome[, Nome], Titolo"
    author_first = re.match(
        r"^(?P<auth>[A-ZÀ-Ÿ][A-Za-zÀ-ÿ'’.\-]+(?:\s+[A-ZÀ-Ÿ][A-Za-zÀ-ÿ'’.\-]+){0,4})\s*[,:]\s*(?P<t>.+)$",
        line,
    )
    if author_first and len(author_first.group("auth").split()) <= 4:
        author = author_first.group("auth")
        title = author_first.group("t")
    else:
        # Pattern: "Titolo, di Autore" / "Titolo - Autore"
        title_first = re.search(
            r"^(?P<t>.+?)\s*(?:,|\s-\s)+\s*(?:di|by|a cura di)\s+"
            r"(?P<auth>[A-ZÀ-Ÿ][A-Za-zÀ-ÿ'’.\-]+(?:\s+[A-ZÀ-Ÿ][A-Za-zÀ-ÿ'’.\-]+){0,3})$",
            line,
        )
        if title_first:
            title = title_first.group("t")
            author = title_first.group("auth")

    # Pulisce l'editore tra parentesi in coda al titolo
    title = re.sub(r"\s*\([^)]{0,80}\)\s*$", "", title).strip(" ,.:;")

    result["title"] = title or None
    result["author"] = author
    result["raw"] = line
    return result


def extract_books(texts: list[str]) -> dict:
    """Estrae i libri consigliati dai testi forniti (teoria vs esercitazioni)."""
    theory_raw: list[str] = []
    practice_raw: list[str] = []
    text = "\n".join(texts)
    for paragraph in re.split(r"\n\s*\n|\r\n", text):
        paragraph = _clean(paragraph)
        if len(paragraph) < 12:
            continue
        # I testi estratti dai PDF sono un unico blocco: si dividono in frasi.
        if len(paragraph) > 400:
            chunks = [
                chunk
                for chunk in re.split(r"(?<=[.;:])\s+(?=[A-ZÀ-Ÿ0-9«])", paragraph)
                if chunk.strip()
            ]
        else:
            chunks = [paragraph]
        for chunk in chunks:
            chunk = _clean(chunk)
            low = chunk.lower()
            if len(chunk) < 12:
                continue
            is_book = any(marker in low for marker in BOOK_MARKERS) or any(
                pub in low for pub in PUBLISHERS
            )
            if not is_book:
                continue
            is_practice = any(kw in low for kw in PRACTICE_KEYWORDS) and not any(
                kw in low for kw in THEORY_KEYWORDS
            )
            if is_practice:
                practice_raw.append(chunk)
            else:
                theory_raw.append(chunk)
    return {
        "theory": _parse_book_line(theory_raw[0] if theory_raw else ""),
        "practice": _parse_book_line(practice_raw[0] if practice_raw else ""),
    }


def fetch_public_scheda(url: str) -> str | None:
    """Scarica la scheda insegnamento pubblica PoliMi (best-effort)."""
    if not url:
        return None
    try:
        response = httpx.get(
            url,
            timeout=30.0,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) MyBeep/1.0"},
        )
        if response.status_code == 200:
            return response.text
    except Exception:
        return None
    return None


def build_books(
    desc_texts: list[str],
    files: list[str],
    scheda_url: str | None = None,
    pdf_texts: list[str] | None = None,
) -> tuple[dict, str | None]:
    """Ritorna (libri, pdf_libro) secondo la regola di fallback.

    Se esiste già il PDF del libro tra i file scaricati, i riquadri dei libri
    non servono (il PDF è presente); altrimenti si estraggono i riferimenti
    dal syllabus e, se necessario, dal testo delle prime slide (pdf_texts).
    """
    pdf = textbook_pdf(files)
    books = {"theory": {"title": None, "author": None, "source": None, "raw": None},
             "practice": {"title": None, "author": None, "source": None, "raw": None}}
    if pdf:
        return books, pdf

    texts = list(desc_texts) + [text for text in (pdf_texts or []) if text]
    extracted = extract_books(texts)
    books["theory"] = extracted["theory"]
    books["practice"] = extracted["practice"]

    # Fallback ulteriore: scheda insegnamento pubblica PoliMi, se configurata
    missing = not books["theory"]["title"] or not books["practice"]["title"]
    if missing and scheda_url:
        html = fetch_public_scheda(scheda_url)
        if html:
            plain = re.sub(r"<[^>]+>", " ", html)
            extra = extract_books([plain])
            if not books["theory"]["title"] and extra["theory"]["title"]:
                extra["theory"]["source"] = "Scheda pubblica PoliMi"
                books["theory"] = extra["theory"]
            if not books["practice"]["title"] and extra["practice"]["title"]:
                extra["practice"]["source"] = "Scheda pubblica PoliMi"
                books["practice"] = extra["practice"]
    return books, pdf
