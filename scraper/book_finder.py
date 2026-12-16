from __future__ import annotations

import re
import unicodedata
from pathlib import Path

# ---------------------------------------------------------------------------
# Normalizzazione libri (condivisa con l'app)
# ---------------------------------------------------------------------------

BOOK_FIELDS = ("title", "author", "note", "source", "raw", "origin", "file", "url")


def _clean_space(text: str) -> str:
    text = str(text or "").replace("\xa0", " ")
    # Artefatti tipici dell'estrazione PDF: "Probabilit`a" -> "Probabilità".
    text = re.sub(
        r"`([aeiouAEIOU])",
        lambda m: {
            "a": "à", "e": "è", "i": "ì", "o": "ò", "u": "ù",
            "A": "À", "E": "È", "I": "Ì", "O": "Ò", "U": "Ù",
        }[m.group(1)],
        text,
    )
    # Caratteri della Private Use Area usati da alcune font PDF come bullet.
    text = "".join(ch for ch in text if not (0xE000 <= ord(ch) <= 0xF8FF))
    return " ".join(text.split())


def _norm_key(text: str) -> str:
    text = _clean_space(text).casefold()
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_book(value: object) -> dict | None:
    if isinstance(value, str):
        value = {"title": value}
    if not isinstance(value, dict):
        return None
    book: dict[str, str | None] = {}
    for field in BOOK_FIELDS:
        raw = value.get(field)
        if raw is None:
            book[field] = None
        elif field in ("file", "url"):
            text = str(raw).strip()
            book[field] = text or None
        else:
            text = _clean_space(str(raw))
            book[field] = text or None
    if not any(book.get(field) for field in ("title", "author", "note", "raw", "file", "url")):
        return None
    return book


def normalize_books(value: object) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {"theory": [], "practice": []}
    if not isinstance(value, dict):
        return result
    for category in ("theory", "practice"):
        raw = value.get(category)
        candidates = raw if isinstance(raw, list) else [raw]
        for candidate in candidates:
            book = normalize_book(candidate)
            if book is not None:
                result[category].append(book)
    return result


def book_key(book: dict) -> str:
    title = _norm_key(book.get("title") or "")
    if title:
        return title
    return _norm_key(book.get("raw") or "")[:180]


# ---------------------------------------------------------------------------
# Riconoscimento sezioni bibliografiche
# ---------------------------------------------------------------------------

HEADINGS = (
    ("practice", re.compile(r"eserciziario", re.I)),
    ("practice", re.compile(r"testi?\s+(?:per\s+)?(?:le\s+)?esercitazioni", re.I)),
    ("practice", re.compile(r"libri?\s+di\s+esercizi", re.I)),
    ("practice", re.compile(r"\bworkbook\b", re.I)),
    ("theory", re.compile(r"libri?\s+di\s+testo(?:\s*\([^)]*\))?", re.I)),
    ("theory", re.compile(r"libri?\s+di\s+riferimento", re.I)),
    ("theory", re.compile(r"testi?\s+consigliat[oi]", re.I)),
    ("theory", re.compile(r"testi?\s+di\s+riferimento", re.I)),
    ("theory", re.compile(r"riferimenti\s+bibliografici", re.I)),
    ("theory", re.compile(r"bibliografia", re.I)),
    ("theory", re.compile(r"(?<![\w-])books?\b", re.I)),
    ("theory", re.compile(r"\btextbooks?\b", re.I)),
    ("theory", re.compile(r"\bbibliography\b", re.I)),
    ("theory", re.compile(r"\breferences?\b", re.I)),
)

HEADING_NOISE = re.compile(
    r"(materiale aggiuntivo|capitoli di libri|sezione|pagina|webeep|scaricabile|"
    r"disponibile|link|approfondiment|raccolta|elenco|con soluzioni)",
    re.I,
)

SECTION_BREAK_RE = re.compile(
    r"^(?:programma|modalita|modalità|esame|esami|orario|ricevimento|contatti|"
    r"obiettivi|prerequisiti|calendario|software|risorse|webeep|registrazioni|"
    r"materiale didattico|esercitazioni|laboratorio|progetto|valutazione|"
    r"introduzione|lezioni|note|avvisi|link|approfondimenti|cfu|docente|tutor|"
    r"squadre|regole|slides|lucidi|dispense|sezione materiali|sezione registrazioni)\b",
    re.I,
)

NOISE_START_RE = re.compile(
    r"^(?:appunti del corso|appunti delle lezioni|altro materiale|materiale aggiuntivo|"
    r"materiale didattico|dispense(?:\s|$)|lucidi(?:\s|$)|slide(?:\s|$)|"
    r"registrazioni(?:\s|$)|videolezioni(?:\s|$)|temi d.esame|temi di esame|"
    r"appelli(?:\s|$)|squadre di esercitazione|calendario(?:\s|$)|"
    r"risultati delle prove|bacheca(?:\s|$)|consulta gli annunci|vai alla sezione|"
    r"seleziona attivit|seleziona sezione|politecnico di milano|"
    r"approfondimenti su richiesta|lezioni alla lavagna|"
    r"testi? esercitazioni|esercitazioni(?:\s|$)|software$|testo$|testi$|libro$|libri$|"
    r"un manuale di riferimento|un libro di riferimento|un testo di riferimento|"
    r"e. consigliato|tutte le lezioni|guardai|e. previsto|solitamente|"
    r"questi testi|una ottima introduzione|un ottimo testo|libro molto sintetico|"
    r"free book|update \d|dispensa su)",
    re.I,
)

NOTE_START_RE = re.compile(
    r"^(?:tratti da|disponibile|scaricabile|in pdf|sul sito|su webeep|previa registrazione|"
    r"capitoli|titolo della versione|con soluzioni|per la preparazione|a cura di|"
    r"free book|https?://|www\.)",
    re.I,
)

PUBLISHER_RE = re.compile(
    r"\b(?:editore|editrice|ed|isbn|publisher|press|springer|wiley|pearson|"
    r"mcgraw|mc graw|zanichelli|edises|ediSES|esculapio|hoepli|cea|pitagora|bollati|"
    r"città studi|citta studi|apogeo|monduzzi|clup|liguori|carocci|unica ?press|"
    r"bocconi university press|elsevier|oxford|cambridge|dover|de gruyter|gruyter|spie press|masson|thomson|crc press|"
    r"john wiley|maggioli|il mulino|franco angeli|laterza|einaudi|mondadori|rizzoli|"
    r"feltrinelli|garzanti|bompiani|sansoni|le monnier|la nuova italia|d.anna|"
    r"loescher|petrini|atlas|cengage|società editrice|societa editrice)\b",
    re.I,
)

NOTE_WORD_RE = re.compile(
    r"\b(?:disponibile|scaricabile|online|gratuitamente|previa registrazione|"
    r"in pdf|sul sito|su webeep|solo online|free on beep|free book)\b",
    re.I,
)

EDITION_RE = re.compile(
    r"\b(?:\d{1,2}\s*(?:a|ª|°)?\s*ed(?:izione)?\.?|\d{1,2}(?:st|nd|rd|th)\s+(?:edition|ed\.?)|"
    r"(?:edizione|ed\.?)\s*\d{1,2}|"
    r"(?:prima|seconda|terza|quarta|quinta|sesta|settima|ottava|nona|decima)\s+edizione|"
    r"(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\s+edition|"
    r"(?:I|II|III|IV|V|VI|VII|VIII|IX|X)\s+edizione|"
    r"edition\s*\d+(?:\.\d+)?)\b",
    re.I,
)

YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
ISBN_RE = re.compile(r"\bISBN(?:-1[03])?:?\s*[\dXx\- ]{6,}\b", re.I)
STRICT_PUBLISHER_RE = re.compile(
    r"\b(?:springer|wiley|pearson|mcgraw|mc graw|zanichelli|edises|esculapio|"
    r"hoepli|cea|pitagora|bollati|città studi|citta studi|apogeo|monduzzi|clup|"
    r"liguori|carocci|bocconi university press|elsevier|oxford|cambridge|dover|"
    r"de gruyter|spie press|masson|thomson|john wiley|maggioli|il mulino|"
    r"franco angeli|laterza|einaudi|mondadori|rizzoli|feltrinelli|garzanti|"
    r"bompiani|sansoni|le monnier|la nuova italia|loescher|petrini|atlas|"
    r"cengage|crc press|editore|editrice|publisher|press)\b",
    re.I,
)
PAGE_RE = re.compile(r"^\s*(?:pag\.?\s*)?\d{1,4}(?:\s*/\s*\d{1,4})?\s*$", re.I)
PAGE_RANGE_RE = re.compile(r"\b\d{1,4}\s*[-–]\s*\d{1,4}\b")
DOI_RE = re.compile(r"\b10\.\d{4,9}/")
JOURNAL_RE = re.compile(
    r"(?:\bphys\.?\s*(?:rev|lett|today)|\bphysical\s+review|\bappl\.?\s*phys|"
    r"\bapplied\s+physics|\bieee\s+trans|\bopt\.?\s*lett|\bhyperfine\s+interact|"
    r"\bann\.?\s*phys|\bj\.?\s*(?:appl|opt|phys|chem|math)|\bjournal\b|"
    r"\bproceedings\b|\btransactions\b|\breview\b|\bletters\b|"
    r"\bcommunications\b|\bnuclear\b|\bchemical\b|\bdoi\b|\bnature\b|"
    r"\bscience\b|\bphysics\s+today\b|\bin\s+book\b)",
    re.I,
)
URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.I)
DATE_RE = re.compile(
    r"^\s*\d{1,2}\s+(?:gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|"
    r"settembre|ottobre|novembre|dicembre)\s+(?:19|20)\d{2}\b",
    re.I,
)

TRAILING_CONNECTORS = {
    "per", "di", "del", "della", "dei", "delle", "e", "ed", "la", "il", "lo",
    "gli", "le", "un", "uno", "una", "al", "alla", "ai", "agli", "alle", "dal",
    "dalla", "dagli", "dalle", "nel", "nella", "negli", "nelle", "the", "of",
    "and", "for", "with", "to", "in", "on", "at", "from", "by", "a", "an",
}

STOPWORDS = {
    "di", "da", "del", "della", "dei", "degli", "delle", "e", "ed", "in", "per",
    "con", "su", "tra", "fra", "a", "al", "alla", "ai", "agli", "alle", "il", "lo",
    "la", "i", "gli", "le", "un", "uno", "una", "the", "of", "and", "for", "with",
    "to", "on", "at", "from", "by", "or", "an", "as", "into", "over", "under",
    "d", "l", "dell", "nell", "all", "sul", "sulla", "nel", "nella",
}

NAME_PARTICLES = {
    "de", "del", "della", "dei", "degli", "delle", "di", "da", "van", "von",
    "bin", "ter", "e", "ed", "and", "y", "&",
}

TITLE_STOPWORDS = {
    "the", "of", "and", "for", "with", "to", "in", "on", "at", "from", "by",
    "or", "an", "as", "into", "over", "under",
}

TITLE_NOISE_WORDS = {
    "manuale", "libro", "libri", "testo", "testi", "corso", "introduzione",
    "fondamenti", "esercizi", "eserciziario", "problemi", "teoria", "appunti",
    "dispense", "dispensa", "slide", "capitoli", "editore", "edizione", "isbn",
    "anno", "università", "universita", "politecnico", "software", "engineering",
    "physics", "quantum", "materiale", "didattico", "webeep", "lezioni", "lezione",
    # Parole tipiche di corsi/titoli: non sono cognomi.
    "richiami", "geometria", "elettromagnetismo", "elettrotecnica", "segnali",
    "analisi", "calcolo", "matematica", "chimica", "informatica", "meccanica",
    "statistica", "probabilità", "probabilita", "metodi", "modelli", "sistemi",
    "reti", "controlli", "misure", "circuiti", "elettronica", "telecomunicazioni",
    "automatica", "energia", "materiali", "struttura", "laboratorio",
    "programmazione", "basi", "dati", "fisica", "quantistica", "nucleare",
    "termodinamica", "cinematica", "dinamica", "costruzioni", "architettura",
    "economia", "diritto", "aziendale", "management", "produzione", "logistica",
    "sicurezza", "progetto", "disegno", "tecnica", "tecnologie", "ingegneria",
    "scienze", "applicazioni", "principi", "elementi", "complementi", "modulo",
}

RUNNING_HEADER_RE = re.compile(
    r"^[A-Z][A-Za-zÀ-ÿ'’.\-]+(?:\s+[A-Z][A-Za-zÀ-ÿ'’.\-]+){0,4}\s*[-–—]\s*.+"
    r"\s*[-–—]\s*(?:introduzione|introduction|lezione|lesson|presentazione|presentation)$",
    re.I,
)

BULLET_CHARS = "•●▪◦\uf0a7\uf0b7\uf0d8\uf0e0\uf0fc"
INLINE_BULLET_RE = re.compile(f"[{re.escape(BULLET_CHARS)}]")
BULLET_RE = re.compile(
    r"^\s*(?:[" + re.escape(BULLET_CHARS) + r"*\-–—]|\d{1,2}(?:[.)]|\s+(?=[A-ZÀ-Ý]))|\[[A-Z]{2,5}\])\s*"
)
X_PREFIX_RE = re.compile(r"^\s*X{1,4}\s*(?=[A-ZÀ-Ý])")
LABEL_RE = re.compile(
    r"^\s*(?:eserciziario(?:\s+aggiuntivo)?(?:\s+facoltativo)?|testo(?:\s+consigliato)?|"
    r"testi(?:\s+consigliati)?|libro(?:\s+di\s+testo)?|libri(?:\s+di\s+testo)?|"
    r"volume|vol\.?)\s*[:.\-–—]\s*",
    re.I,
)


def _heading(line: str) -> tuple[str, str] | None:
    raw = _clean_space(line)
    if not raw:
        return None
    stripped = BULLET_RE.sub("", raw).strip()
    for category, regex in HEADINGS:
        m = regex.search(stripped)
        if not m:
            continue
        prefix = stripped[: m.start()].strip(" -–—:•")
        if prefix:
            # Accetta solo prefissi tipo "Interazione luce-materia:".
            if not stripped[: m.start()].rstrip().endswith((":", "-", "–", "—")):
                continue
            if len(prefix) > 80:
                continue
        rest = stripped[m.end():].strip(" :.-–—")
        if rest and HEADING_NOISE.search(rest):
            rest = ""
        return category, rest
    return None


def _is_section_break(line: str) -> bool:
    raw = _clean_space(line)
    if not raw or len(raw) > 100:
        return False
    # Un bullet ("• Dispense...") è una voce dell'elenco, non un titolo di
    # sezione: le intestazioni con bullet sono già riconosciute da _heading.
    if BULLET_RE.match(raw):
        return False
    stripped = BULLET_RE.sub("", raw).strip()
    if not stripped:
        return False
    if _heading(stripped):
        return True
    if SECTION_BREAK_RE.match(stripped):
        return True
    if stripped.endswith(":") and len(stripped.split()) <= 6:
        return True
    return False


def _is_noise_line(line: str) -> bool:
    raw = _clean_space(line)
    if not raw:
        return True
    if PAGE_RE.match(raw):
        return True
    if DATE_RE.match(raw):
        return True
    if URL_RE.search(raw) and len(raw) < 200:
        return True
    if raw.startswith(("http://", "https://", "www.")):
        return True
    if "@" in raw and " " not in raw:
        return True
    low = raw.lower()
    if NOISE_START_RE.match(low):
        return True
    if "seleziona attività" in low or "seleziona attivit" in low:
        return True
    if "materiale didattico" in low and len(raw) < 160:
        return True
    if "politecnico di milano" in low and len(raw) < 160:
        return True
    if "webeep" in low and len(raw) < 160 and not re.search(r"[,:.]", raw):
        return True
    if RUNNING_HEADER_RE.match(raw):
        return True
    if re.search(r"\b20\d{2}/\d{4}\b", raw) and len(raw.split()) <= 12 and not re.search(r"[,:]", raw):
        return True
    if raw.count(" ") <= 2 and raw.isupper() and len(raw) < 40:
        return True
    return False


def _strip_entry_prefix(text: str) -> str:
    text = _clean_space(text)
    text = X_PREFIX_RE.sub("", text)
    text = BULLET_RE.sub("", text)
    text = re.sub(
        r"^(?:(?:eserciziario|testo|libro|volume)\s+)?"
        r"(?:(?:aggiuntivo|facoltativo|consigliato|opzionale)\s+)*"
        r"(?:aggiuntivo|facoltativo|consigliato|opzionale)\s*[:.\-–—]\s*",
        "",
        text,
        flags=re.I,
    )
    text = LABEL_RE.sub("", text)
    # Etichette di bibliografia: "Blundell: S. Blundell, Magnetism...".
    label = re.match(r"^([A-Z][A-Za-zÀ-ÿ'’\-]{2,})\s*:\s*(.+)$", text)
    if label and re.search(rf"\b{re.escape(label.group(1))}\b", label.group(2), re.I):
        text = label.group(2)
    text = re.sub(r"^(?:a cura di|di|by)\s+", "", text, flags=re.I)
    return text.strip(" :.-–—")


def _is_publisher_or_note(seg: str) -> bool:
    seg = _clean_space(seg).strip(" .,:;()[]")
    if not seg:
        return True
    low = seg.lower()
    words = seg.split()
    # Deve essere un segmento *breve* che inizia con editore/nota, non una
    # voce completa che contiene "Editore:" o "ISBN:" al suo interno.
    if PUBLISHER_RE.match(low) and len(words) <= 8:
        return True
    if NOTE_WORD_RE.match(low) and len(words) <= 12:
        return True
    if EDITION_RE.match(low) and len(words) <= 6:
        return True
    if ISBN_RE.fullmatch(seg):
        return True
    if re.fullmatch(r"\d{10,13}[Xx]?", seg):
        return True
    if YEAR_RE.fullmatch(seg):
        return True
    if re.match(r"^(?:19|20)\d{2}\b", low) and len(words) <= 8:
        return True
    if re.fullmatch(r"\d{1,2}(?:st|nd|rd|th)?\s*(?:ed\.?|edition)?", low):
        return True
    if re.match(r"^(?:anno(?:\s+edizione)?|volume|vol\.?|pp\.?|pag\.?|cap\.?)\b", low) and len(words) <= 6:
        return True
    if re.match(r"^(?:titolo della versione|titolo originale|versione originale)\b", low):
        return True
    if re.match(r"^(?:disponibile|scaricabile|in pdf|sul sito|su webeep|previa registrazione|in formato|cartaceo|amazon)\b", low):
        return True
    return False


def _looks_like_name(seg: str) -> bool:
    seg = _clean_space(seg).strip(" .,:;")
    if not seg or len(seg) > 110:
        return False
    if _is_publisher_or_note(seg):
        return False
    low = seg.lower()
    if any(word in low for word in TITLE_NOISE_WORDS):
        return False
    # Nomi composti da più persone: "S. Bobbio - E. Gatti", "B.H. Bransden e C.J. Joachain".
    parts = [p.strip() for p in re.split(r"\s+[-–—]\s+|\s+e\s+|\s+and\s+", seg) if p.strip()]
    if len(parts) > 1:
        return all(_looks_like_single_name(p) for p in parts)
    return _looks_like_single_name(seg)


def _looks_like_single_name(seg: str) -> bool:
    seg = _clean_space(seg).strip(" .,:;")
    if not seg or len(seg) > 70:
        return False
    # Un nome non contiene due punti: "C.J. Joachain: Physics..." è un
    # autore seguito dal titolo, non un nome unico.
    if ":" in seg:
        return False
    words = seg.split()
    if len(words) > 6:
        return False
    if any(word.casefold() in TITLE_NOISE_WORDS for word in words):
        return False
    if re.search(r"\b[A-ZÀ-Ý]\.", seg):
        return len(words) <= 5
    if re.fullmatch(r"[A-ZÀ-Ý]{1,4}\.?", seg):
        return True
    # Parole minuscole ammesse solo come particelle (de, di, del, van...).
    for word in words:
        if word.casefold() in TITLE_NOISE_WORDS:
            return False
        if word[:1].islower() and word.casefold() not in NAME_PARTICLES:
            return False
    if all(word.isupper() for word in words) and len(words) > 3:
        return False
    return bool(re.match(r"^[A-ZÀ-Ý]", seg))


def _looks_like_title(seg: str) -> bool:
    seg = _clean_space(seg).strip(" .,:;")
    if not seg or len(seg) < 3:
        return False
    if _is_publisher_or_note(seg):
        return False
    if _is_noise_entry(seg):
        return False
    words = seg.split()
    if len(words) > 30:
        return True
    for word in words:
        clean = re.sub(r"^[^\wÀ-ÿ]+|[^\wÀ-ÿ]+$", "", word).casefold()
        if not clean:
            continue
        if clean in TITLE_STOPWORDS and len(words) >= 3:
            return True
        if word[:1].islower() and len(clean) > 2 and clean not in STOPWORDS:
            return True
    return False


def _next_nonempty(segments: list[tuple[str, str | None]], index: int) -> tuple[str, str | None] | None:
    for j in range(index + 1, len(segments)):
        if segments[j][0].strip():
            return segments[j]
    return None


def _next_is_publisher(segments, index):
    nxt = _next_nonempty(segments, index)
    return bool(nxt and _is_publisher_or_note(nxt[0]))


def _next_is_note(segments, index):
    nxt = _next_nonempty(segments, index)
    return bool(nxt and NOTE_START_RE.match(nxt[0]))



def _split_initials_title(seg: str) -> list[str]:
    """Separa "S.M. Probabilità..." in ["S.M.", "Probabilità..."].

    Serve per gli autori con iniziali puntate quando il titolo segue dopo un
    punto senza una virgola. Non separa "A. Tosi" né "L.M. e Posta".
    """
    seg = _clean_space(seg).strip(" .,:;")
    m = re.match(r"^((?:[A-ZÀ-Ý]\.\s*)+)(.+)$", seg)
    if not m:
        return [seg]
    initials, rest = m.group(1).strip(), m.group(2).strip()
    if not rest:
        return [seg]
    if re.match(r"^(?:e|and|di|de|del|della|van|von)\b", rest, re.I):
        return [seg]
    if re.search(r"\s+e\s+", rest, re.I):
        left, right = re.split(r"\s+e\s+", rest, maxsplit=1, flags=re.I)
        if _looks_like_single_name(left) and _looks_like_single_name(right):
            return [seg]
    if any(w[:1].islower() and w.casefold() not in STOPWORDS for w in rest.split()):
        return [initials, rest]
    return [seg]

def _split_segments(text: str) -> list[tuple[str, str | None]]:
    text = _clean_space(text)
    text = re.sub(r"\b(Ed|Editore|Vol|Cap|Fig|Pag|pp)\.\s*", r"\1: ", text, flags=re.I)
    text = text.replace("..", ".")
    result: list[tuple[str, str | None]] = []
    buf: list[str] = []
    depth = 0
    sep: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if depth == 0 and ch in ",;":
            part = _clean_space("".join(buf))
            if part:
                pieces = _split_initials_title(part)
                for k, piece in enumerate(pieces):
                    result.append((piece, sep if k == 0 else "."))
            buf = []
            sep = ","
            i += 1
            continue
        if depth == 0 and ch == ".":
            j = i + 1
            while j < len(text) and text[j].isspace():
                j += 1
            prev = text[i - 1] if i > 0 else ""
            prev2 = text[i - 2] if i > 1 else ""
            is_initial = prev.isupper() and (not prev2.isalpha())
            if j < len(text) and text[j].isupper() and not is_initial:
                part = _clean_space("".join(buf))
                if part:
                    pieces = _split_initials_title(part)
                    for k, piece in enumerate(pieces):
                        result.append((piece, sep if k == 0 else "."))
                buf = []
                sep = "."
                i += 1
                continue
        buf.append(ch)
        i += 1
    part = _clean_space("".join(buf))
    if part:
        pieces = _split_initials_title(part)
        for k, piece in enumerate(pieces):
            result.append((piece, sep if k == 0 else "."))
    return result


INITIALS_RE = re.compile(r"^(?:[A-ZÀ-Ý]\.?\s*)+$")


def _is_initials(seg: str) -> bool:
    seg = _clean_space(seg).strip(" .,:;")
    return bool(seg) and bool(INITIALS_RE.fullmatch(seg)) and len(seg.replace(".", "").replace(" ", "")) <= 4


def _normalize_segments(segments: list[tuple[str, str | None]]) -> list[tuple[str, str | None]]:
    """Unisce iniziali al cognome e separa gli autori uniti da "e"/"and"."""
    result: list[tuple[str, str | None]] = []
    for seg, sep in segments:
        seg = _clean_space(seg).strip(" .,:;")
        if not seg:
            continue
        pieces = [seg]
        if re.search(r"\s+(?:e|ed|and|&)\s+", seg, re.I):
            parts = [p.strip() for p in re.split(r"\s+(?:e|ed|and|&)\s+", seg, flags=re.I) if p.strip()]
            # "Fisica Atomica e Quantistica" non è una lista di autori: per
            # separare serve almeno un iniziale (es. "B.H. Bransden e C.J. Joachain").
            if (
                len(parts) > 1
                and all(_looks_like_single_name(p) for p in parts)
                and any(re.search(r"\b[A-ZÀ-Ý]\.", p) for p in parts)
            ):
                pieces = parts
        for piece in pieces:
            piece = _clean_space(piece).strip(" .,:;")
            if not piece:
                continue
            if _is_initials(piece) and result:
                prev, prev_sep = result[-1]
                result[-1] = (f"{prev}, {piece}", prev_sep)
            else:
                result.append((piece, sep))
    return result


def _looks_like_author_list(text: str) -> bool:
    text = _strip_entry_prefix(text)
    if not text or len(text) > 100:
        return False
    if "," in text or "&" in text:
        parts = [p.strip() for p in re.split(r"[,;]|\s+e\s+|\s+and\s+|\s*&\s*", text) if p.strip()]
        return bool(parts) and all(_looks_like_single_name(p) for p in parts)
    words = text.split()
    if len(words) > 6:
        return False
    if re.search(r"\b[A-ZÀ-Ý]\.", text):
        return True
    if any(word.casefold() in TITLE_NOISE_WORDS for word in words):
        return False
    for word in words:
        if word[:1].islower() and word.casefold() not in NAME_PARTICLES:
            return False
    return len(words) <= 4


def _split_colon(text: str) -> tuple[str, str] | None:
    m = re.search(r":", text)
    if not m:
        return None
    left = text[: m.start()].strip()
    right = text[m.end():].strip()
    if not left or not right:
        return None
    if _is_publisher_or_note(left) or PUBLISHER_RE.search(left):
        return None
    if not _looks_like_author_list(left):
        return None
    if not right[:1].isupper():
        return None
    if right.lower().startswith(("a ", "an ", "the ", "un ", "una ", "il ", "lo ", "la ", "i ", "gli ", "le ")):
        return None
    # Evita titoli tipo "Quantum Physics: A Guide": serve una parola minuscola
    # nel titolo, oppure un autore con iniziali, oppure un titolo di almeno
    # tre parole.
    first_words = right.split()[:5]
    has_lower = any(re.sub(r"[^\wÀ-ÿ]", "", w).islower() for w in first_words)
    has_initials = bool(re.search(r"\b[A-ZÀ-Ý]\.", left))
    if not has_lower and not has_initials and len(first_words) < 3:
        return None
    return left, right



def _split_title_and_notes(text: str) -> tuple[str, list[str]]:
    segments = _normalize_segments(_split_segments(text))
    title_parts: list[tuple[str, str | None]] = []
    notes: list[str] = []
    state = "title"
    for seg, sep in segments:
        seg = _clean_space(seg).strip(" .,:;")
        if not seg:
            continue
        if state == "title" and (_is_publisher_or_note(seg) or NOTE_START_RE.match(seg)):
            state = "notes"
        if state == "title":
            title_parts.append((seg, sep))
        else:
            notes.append(seg)
    return _clean_title(_join_segments(title_parts)), notes


def _split_commas_outside_parens(text: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf).strip())
    return [part for part in parts if part]


def _clean_title(title: str) -> str:
    title = _clean_space(title).strip(" .,:;")
    if not title:
        return ""
    # Rimuove note di disponibilità in coda.
    title = re.split(
        r"\s+(?:(?:è|e'|e’)\s+)?(?:scaricabile|disponibile|in pdf|sul sito|su webeep|"
        r"previa registrazione|free on beep|free book)\b",
        title,
        maxsplit=1,
        flags=re.I,
    )[0]
    title = re.sub(r"\s*\((?:solo\s+)?online\)\s*$", "", title, flags=re.I)
    title = re.sub(r"\s*\([^)]*(?:pdf|online|webeep|sito)[^)]*\)\s*$", "", title, flags=re.I)
    # Rimuove in coda segmenti che sono editore/anno/edizione/ISBN.
    parts = _split_commas_outside_parens(title)
    while len(parts) > 1 and _is_publisher_or_note(parts[-1]):
        parts.pop()
    title = ", ".join(parts)
    title = re.sub(r"\b(Ed|Editore|Vol|Cap|Fig|Pag|pp):\s*", r"\1. ", title, flags=re.I)
    title = re.sub(r"\s+(?:Ed|Editore|Vol|Cap|Pag|pp)\.\s*$", "", title, flags=re.I)
    title = title.strip(" .,:;–—-")
    if len(title) > 300:
        title = title[:300].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"
    return title


def _clean_author(author: str) -> str:
    author = _clean_space(author).strip(" .,:;–—-")
    author = re.sub(r"^(?:a cura di|di|by)\s+", "", author, flags=re.I)
    # "B.H. Bransden e C.J. Joachain" -> elenco con virgole, se ci sono
    # iniziali che rendono riconoscibili i singoli autori.
    if re.search(r"\b[A-ZÀ-Ý]\.", author):
        author = re.sub(r"\s+(?:e|ed|and|&)\s+", ", ", author, flags=re.I)
        author = re.sub(r"\s+[-–—]\s+", ", ", author)
        # "N. D.Mermin" -> "N. D. Mermin"
        author = re.sub(r"([A-ZÀ-Ý]\.)(?=[A-ZÀ-Ý][a-zà-ÿ])", r"\1 ", author)
    # "AA. VV" -> "AA. VV."
    author = re.sub(r"\b([A-ZÀ-Ý]{1,3})\.\s+([A-ZÀ-Ý]{1,3})$", r"\1. \2.", author)
    # "Epifani, I" -> "Epifani, I." (ma non tocca "De Sio Cesari").
    author = re.sub(r"(?<![A-Za-zÀ-ÿ])([A-ZÀ-Ý])(?![A-Za-zÀ-ÿ.])", r"\1.", author)
    if len(author) > 120:
        author = author[:120].rsplit(" ", 1)[0].rstrip(" ,.;:")
    return author


def _clean_note(notes: list[str]) -> str:
    clean: list[str] = []
    for note in notes:
        note = _clean_space(note).strip(" .,:;–—-")
        if not note:
            continue
        if note.casefold() in {n.casefold() for n in clean}:
            continue
        clean.append(note)
    text = ", ".join(clean)
    text = re.sub(r"[,;:\s]*\banno\s+edizione\s*:?\s*$", "", text, flags=re.I).strip(" ,;:")
    text = re.sub(r"[,;\s]+(?:disponibile|scaricabile)\s*$", "", text, flags=re.I).strip(" ,;:")
    if re.fullmatch(r"\d{10,13}[Xx]?", text):
        text = f"ISBN {text}"
    if len(text) > 240:
        text = text[:240].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"
    return text


def _is_journal_reference(text: str) -> bool:
    """Scarta citazioni di articoli: nei Libri servono testi, non paper."""
    text = _clean_space(text)
    if not text:
        return False
    low = text.casefold()
    if re.search(r"\bet\s+al\.?\b", low):
        return True
    if DOI_RE.search(low):
        return True
    if re.search(r"\bin\s+book\b|\bchapter\s+in\b|\beds\s*:|\beditors?\s*:", low):
        return True
    if PAGE_RANGE_RE.search(low) and (JOURNAL_RE.search(low) or re.search(r"\b(?:19|20)\d{2}\b", low)):
        return True
    if JOURNAL_RE.search(low) and re.search(r"\b(?:19|20)\d{2}\b", low):
        return True
    if re.fullmatch(r"[\d\s.,;:–—-]+", low):
        return True
    return False


def _is_noise_entry(text: str) -> bool:
    text = _clean_space(text)
    if not text or len(text) < 4:
        return True
    low = text.lower()
    if PAGE_RE.match(text) or DATE_RE.match(text):
        return True
    if re.match(r"^(?:figura|tabella|equazione|eq\.|capitolo|sezione|pagina)\b", low):
        return True
    if re.match(r"^[-–—]?\s*\d{1,2}\.?\s*(?:ed\.?|edizione)\b", low):
        return True
    if re.match(r"^[-–—]?\s*(?:milano|torino|roma|bologna|firenze|napoli|new york|london)\s*:", low):
        return True
    if NOISE_START_RE.match(low):
        return True
    if "seleziona attività" in low or "seleziona attivit" in low:
        return True
    if "materiale didattico" in low and len(text) < 160:
        return True
    if "politecnico di milano" in low and len(text) < 160:
        return True
    if "webeep" in low and len(text) < 160 and not re.search(r"[,:.]", text):
        return True
    if RUNNING_HEADER_RE.match(text):
        return True
    if re.search(r"\b20\d{2}/\d{4}\b", text) and len(text.split()) <= 12 and not re.search(r"[,:]", text):
        return True
    if URL_RE.search(text) and len(text) < 200:
        return True
    if re.match(r"^(?:e'|e’)\s+(?:inoltre\s+)?disponibile", low):
        return True
    return False



def _extract_parenthetical_authors(text: str) -> tuple[str, str, str] | None:
    """Estrae "Titolo (A. Autore), note" quando la parentesi è un autore."""
    text = _clean_space(text)
    m = re.search(r"\(([^()]{2,120})\)", text)
    if not m:
        return None
    auth = _clean_space(m.group(1)).strip(" .,:;")
    if not auth:
        return None
    # Solo se contiene iniziali o più autori: evita "(Early Objects)".
    if not re.search(r"\b[A-ZÀ-Ý]\.", auth) and "," not in auth:
        return None
    parts = [p.strip() for p in re.split(r"[,;]|\s+e\s+|\s+and\s+", auth) if p.strip()]
    if not parts or not all(_looks_like_single_name(p) for p in parts):
        return None
    title = text[: m.start()].strip(" ,:;")
    rest = text[m.end():].strip(" ,:;")
    if not title or _is_noise_entry(title):
        return None
    return title, auth, rest

def _split_title_first(segments: list[tuple[str, str | None]]) -> tuple[str, list[str], list[str]] | None:
    """Riconosce "Titolo con ACRONIMO Nome Cognome, Nome Cognome".

    Serve per voci senza punteggiatura tra titolo e autore, in cui il titolo
    contiene un acronimo (es. "Free Range VHDL Bryan Mealy").
    """
    if len(segments) < 2:
        return None
    first = _clean_space(segments[0][0]).strip(" .,:;")
    if not re.search(r"\b[A-ZÀ-Ý]{3,}\b", first):
        return None
    words = first.split()
    if len(words) < 4:
        return None
    tail = " ".join(words[-2:])
    if not _looks_like_single_name(tail):
        return None
    title = " ".join(words[:-2]).strip(" .,:;")
    if len(title.split()) < 2 or _is_publisher_or_note(title):
        return None
    authors = [tail]
    notes: list[str] = []
    for seg, _sep in segments[1:]:
        seg = _clean_space(seg).strip(" .,:;")
        if not seg:
            continue
        if _looks_like_name(seg):
            authors.append(seg)
            continue
        # "Fabrizio Tappero Description of ...": nome seguito da una nota.
        seg_words = seg.split()
        for size in (2, 3):
            name = " ".join(seg_words[:size])
            rest = " ".join(seg_words[size:]).strip(" -–—,:;")
            if (
                _looks_like_single_name(name)
                and re.match(
                    r"^(?:description|descrizione|da usare|utile|consigliato|adatto|"
                    r"per approfondire|disponibile|scaricabile)\b",
                    rest,
                    re.I,
                )
            ):
                authors.append(name)
                notes.append(rest)
                break
        else:
            return None
    if len(authors) < 2:
        return None
    return title, authors, notes


def _split_multi_book_entry(text: str) -> list[str]:
    """Divide una riga che elenca più libri: "Autore, Titolo, Autore, Titolo"."""
    segments = _normalize_segments(_split_segments(text))
    if len(segments) < 4:
        return [text]
    chunks: list[str] = []
    current: list[tuple[str, str | None]] = []
    seen_title = False
    for idx, (seg, sep) in enumerate(segments):
        seg = _clean_space(seg).strip(" .,:;")
        nxt = _next_nonempty(segments, idx)
        if (
            current
            and seen_title
            and len(seg.split()) >= 2
            and _looks_like_name(seg)
            and nxt
            and _looks_like_title(nxt[0])
            and not _is_publisher_or_note(nxt[0])
        ):
            chunks.append(_join_segments(current))
            current = []
            seen_title = False
        current.append((seg, sep))
        if _looks_like_title(seg):
            seen_title = True
    if current:
        chunks.append(_join_segments(current))
    # Se non c'è più di una voce, restituisci il testo originale: il
    # riassemblaggio dei segmenti può alterare "e"/"and" e i titoli.
    if len(chunks) <= 1:
        return [text]
    return chunks


def _join_segments(parts: list[tuple[str, str | None]]) -> str:
    if not parts:
        return ""
    text = parts[0][0]
    for seg, sep in parts[1:]:
        if sep == ".":
            text = f"{text}. {seg}"
        elif sep == ",":
            text = f"{text}, {seg}"
        else:
            text = f"{text} {seg}"
    return text


def _parse_entry(text: str, category: str, source: str) -> dict | None:
    original = _clean_space(text)
    text = _strip_entry_prefix(original)
    if _is_noise_entry(text):
        return None
    # Citazioni con etichette [Bay69], [VW94]: sono riferimenti a paper/libri
    # dentro un'altra opera, non testi consigliati dal corso.
    if re.search(r"\[[A-Za-z]{2,}\d+\]", text):
        return None
    # Campi espliciti TITOLO / AUTORE (es. dispense VHDL).
    if re.match(r"^(?:titolo|title)\s*:", text, re.I):
        return None  # gestito a livello di blocco
    authors: list[str] = []
    title_parts: list[tuple[str, str | None]] = []
    notes: list[str] = []
    # "La Fisica di Berkeley: AA. VV. La fisica di Berkeley Vol. 2..." ha il
    # titolo della collana prima dell'autore.
    berkeley = re.match(
        r"^La\s+Fisica\s+di\s+Berkeley:\s*(AA\.?\s*V\.?V\.?)\s+(.+)$",
        text,
        re.I,
    )
    parenthetical = _extract_parenthetical_authors(text)
    if berkeley:
        authors = [berkeley.group(1)]
        title, notes = _split_title_and_notes(berkeley.group(2))
        title_parts = [(title, None)]
    elif parenthetical:
        title_text, author_text, rest_text = parenthetical
        title, note_parts = _split_title_and_notes(title_text)
        authors = [author_text]
        title_parts = [(title, None)]
        notes = note_parts
        if rest_text:
            notes.append(rest_text)
    else:
        colon = _split_colon(text)
        if colon:
            author_text, title_text = colon
            # "La Fisica di Berkeley: AA. VV. La fisica di Berkeley Vol. 2..."
            # ha il titolo della collana prima dell'autore.
            m = re.match(r"^(AA\.?\s*V\.?V\.?)\s+(.+)$", title_text, re.I)
            if m and re.search(r"\bberkeley\b", author_text, re.I):
                author_text, title_text = m.group(1), m.group(2)
            title, notes = _split_title_and_notes(title_text)
            authors = [author_text]
            title_parts = [(title, None)]
        else:
            segments = _normalize_segments(_split_segments(text))
            if not segments:
                return None
            title_first = _split_title_first(segments)
            if title_first:
                title, authors, notes = title_first
                title_parts = [(title, None)]
            state = "authors"
            for idx, (seg, sep) in enumerate(segments if not title_first else []):
                seg = _clean_space(seg).strip(" .,:;")
                if not seg:
                    continue
                if state == "authors":
                    if _is_publisher_or_note(seg):
                        if authors and not title_parts:
                            title_parts.append((authors.pop(), None))
                        state = "notes"
                        notes.append(seg)
                        continue
                    if sep == "." and authors and not re.search(r"\b[A-ZÀ-Ý]\.", seg):
                        state = "title"
                        title_parts.append((seg, sep))
                        continue
                    if _looks_like_title(seg) or _next_is_publisher(segments, idx) or _next_is_note(segments, idx):
                        state = "title"
                        title_parts.append((seg, sep))
                        continue
                    if _looks_like_name(seg):
                        authors.append(seg)
                        continue
                    state = "title"
                    title_parts.append((seg, sep))
                elif state == "title":
                    if _is_publisher_or_note(seg) or NOTE_START_RE.match(seg):
                        state = "notes"
                        notes.append(seg)
                        continue
                    title_parts.append((seg, sep))
                else:
                    notes.append(seg)
    if not title_parts:
        title_first = _split_title_first(segments)
        if not title_first:
            return None
        title, authors, notes = title_first
        title_parts = [(title, None)]
    title = _clean_title(_join_segments(title_parts))
    # "(5th edition, Springer, 2009)" è una nota, non parte del titolo.
    paren = re.search(
        r"\s*\(([^()]*(?:edition|edizione|\b(?:19|20)\d{2}\b)[^()]*)\)\s*$",
        title,
        re.I,
    )
    if paren and (
        STRICT_PUBLISHER_RE.search(paren.group(1))
        or EDITION_RE.search(paren.group(1))
        or YEAR_RE.search(paren.group(1))
    ):
        notes.append(paren.group(1))
        title = title[: paren.start()].strip(" .,:;")
    author = _clean_author(", ".join(authors))
    note = _clean_note(notes)
    if author.casefold() in {"media", "scientists", "york", "gruyter", "press", "editore"}:
        return None
    if not title or len(title) < 3:
        return None
    if _is_noise_entry(title):
        return None
    if _is_journal_reference(original) or _is_journal_reference(title):
        return None
    # Le intestazioni di sezione e i paragrafi descrittivi non hanno né autore
    # né editore/anno: scartali per non riempire la sezione Libri di rumore.
    if not author and not note:
        return None
    if len(title.split()) > 14 and not note:
        return None
    low = f"{original} {title}".lower()
    is_practice = bool(re.search(r"\b(?:eserciz\w*|workbook|temi d.esame|problemi (?:svolti|risolti)|exercise|soluzioni)\b", low))
    is_theory = bool(re.search(r"\b(?:teoria|lezion|fondamenti|manuale|riferimento)\b", low))
    if is_practice and not is_theory:
        category = "practice"
    return {
        "title": title,
        "author": author or None,
        "note": note or None,
        "source": source,
        "raw": original[:1000],
        "category": category,
    }


def _parse_titolo_autore_block(lines: list[str], category: str, source: str) -> list[dict]:
    books: list[dict] = []
    current: dict[str, str | None] | None = None
    extras: list[str] = []
    for line in lines:
        raw = _clean_space(line)
        if not raw:
            continue
        m = re.match(r"^(?:titolo|title)\s*:\s*(.+)$", raw, re.I)
        if m:
            if current and current.get("title"):
                book = _make_book(current, extras, category, source)
                if book:
                    books.append(book)
            current = {"title": m.group(1).strip(), "author": None}
            extras = []
            continue
        m = re.match(r"^(?:autore|author|autori|authors)\s*:\s*(.+)$", raw, re.I)
        if m and current is not None:
            current["author"] = m.group(1).strip()
            continue
        if current is not None:
            if (
                _is_publisher_or_note(raw)
                or NOTE_START_RE.match(raw)
                or ISBN_RE.search(raw)
                or re.fullmatch(r"\d{10,13}[Xx]?", raw)
            ):
                extras.append(raw)
    if current and current.get("title"):
        book = _make_book(current, extras, category, source)
        if book:
            books.append(book)
    return books


def _make_book(current: dict, extras: list[str], category: str, source: str) -> dict | None:
    title = _clean_title(current.get("title") or "")
    if not title:
        return None
    if _is_journal_reference(title):
        return None
    author = _clean_author(current.get("author") or "")
    note = _clean_note([x for x in extras if not _is_noise_line(x)])
    low = f"{title} {note}".lower()
    if re.search(r"\b(?:eserciz\w*|workbook)\b", low) and not re.search(r"\bteoria\b", low):
        category = "practice"
    return {
        "title": title,
        "author": author or None,
        "note": note or None,
        "source": source,
        "raw": " | ".join([current.get("title") or "", current.get("author") or "", *extras])[:1000],
    }



def _strip_running_prefix(line: str) -> str:
    """Rimuove intestazioni di pagina tipo "POLITECNICO DI MI LANO ... 4 Cinzia..."""
    raw = _clean_space(line)
    low = raw.lower()
    if "politecnico" not in low[:40]:
        return raw
    # Cerca un numero di pagina seguito da un nome proprio.
    for m in re.finditer(r"\b\d{1,3}\s+(?=[A-ZÀ-Ý][a-zà-ÿ]+(?:\s+[A-ZÀ-Ý]|,))", raw):
        candidate = raw[m.end():].strip()
        if candidate and re.match(r"^[A-ZÀ-Ý][a-zà-ÿ]+", candidate):
            return candidate
    return ""

def _extract_blocks(text: str, source: str) -> list[dict]:
    # Conserva un bullet riconoscibile: serve a separare le voci, non solo le righe.
    text = INLINE_BULLET_RE.sub("\n• ", text)
    lines = [_clean_space(line) for line in text.replace("\r", "\n").split("\n")]
    blocks: list[dict] = []
    i = 0
    while i < len(lines):
        heading = _heading(lines[i])
        if not heading:
            i += 1
            continue
        category, rest = heading
        block_lines: list[str] = []
        if rest and not _is_noise_line(rest):
            block_lines.append(rest)
        j = i + 1
        char_count = sum(len(x) for x in block_lines)
        while j < len(lines) and len(block_lines) < 40 and char_count < 5000:
            line = lines[j]
            if _heading(line):
                break
            # Una riga che inizia in minuscolo è la continuazione di una frase
            # andata a capo, non un titolo di sezione (es. "software engineering
            # 2), ad esempio:").
            if not line[:1].islower() and _is_section_break(line):
                break
            if not line:
                if block_lines and block_lines[-1] != "":
                    block_lines.append("")
                j += 1
                continue
            line = _strip_running_prefix(line)
            if not line or _is_noise_line(line):
                j += 1
                continue
            block_lines.append(line)
            char_count += len(line)
            j += 1
        block_lines = [x for x in block_lines if x]
        if block_lines:
            blocks.append({"category": category, "source": source, "lines": block_lines})
        i = j
    return blocks


def _parse_block(block: dict) -> list[dict]:
    lines = block["lines"]
    category = block["category"]
    source = block["source"]
    books: list[dict] = []
    # Elenchi di riferimenti bibliografici (paper con riviste, pagine, "et al.")
    # non sono libri consigliati: evita di importarli come tali.
    numbered = sum(1 for line in lines if re.match(r"^\d{1,2}[.)]\s", line))
    labeled = sum(1 for line in lines if re.match(r"^\[[A-Za-z]+\d+\]", line))
    journal_hits = sum(
        1 for line in lines if JOURNAL_RE.search(line) or PAGE_RANGE_RE.search(line)
    )
    if (numbered >= 3 or labeled >= 3) and journal_hits >= 2:
        return []
    if any(re.match(r"^(?:titolo|title)\s*:", line, re.I) for line in lines):
        books.extend(_parse_titolo_autore_block(lines, category, source))
        lines = [line for line in lines if not re.match(r"^(?:titolo|title|autore|author|autori|authors)\s*:", line, re.I)]
    # Divide in voci: bullet/numeri espliciti oppure nuove righe che sembrano inizi.
    entries: list[str] = []
    current: list[str] = []
    pending_blank = False
    for line in lines:
        line = _clean_space(line)
        if not line:
            pending_blank = True
            continue
        starts_bullet = bool(BULLET_RE.match(line))
        starts_x = bool(X_PREFIX_RE.match(line))
        starts_entry = starts_bullet or starts_x or _starts_new_entry(line, current)
        if pending_blank and current and not starts_entry:
            # Una riga vuota non basta a chiudere una voce: il PDF può andare
            # a capo dentro una nota bibliografica.
            starts_entry = False
        pending_blank = False
        if starts_entry and current:
            entries.append(" ".join(current))
            current = [line]
        else:
            current.append(line)
    if current:
        entries.append(" ".join(current))
    for entry in entries:
        for chunk in _split_multi_book_entry(entry):
            book = _parse_entry(chunk, category, source)
            if book:
                books.append(book)
    # Dedup interno
    seen: set[str] = set()
    unique: list[dict] = []
    for book in books:
        key = book_key(book)
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(book)
    return unique


def _starts_new_entry(line: str, current: list[str]) -> bool:
    if not current:
        return True
    text = _clean_space(" ".join(current))
    low = line.lower()
    if NOTE_START_RE.match(low) or _is_publisher_or_note(line):
        return False
    if line[:1].islower():
        return False
    if text.endswith((",", "-", "–", "—")):
        return False
    last_word = re.search(r"([A-Za-zÀ-ÿ]+)\s*$", text)
    if last_word and last_word.group(1).casefold() in TRAILING_CONNECTORS:
        return False
    # Una nuova voce inizia spesso con "Iniziale. Cognome" o "Cognome, Nome".
    if re.match(r"^[A-ZÀ-Ý]\.?\s+[A-ZÀ-Ý]", line) and re.search(r"[,:.]", line):
        return True
    # "Media: Theory..." è la continuazione di un titolo, non una nuova
    # voce: una riga "Cognome: Titolo" è una voce solo se quella precedente
    # si è chiusa con un punto (es. "Sette: D. Sette, ...").
    if re.match(r"^[A-ZÀ-Ý][A-Za-zÀ-ÿ'’\-]+\s*:", line):
        return bool(re.search(r"[.!?;]\s*$", text))
    if re.match(r"^[A-ZÀ-Ý][A-Za-zÀ-ÿ'’\-]+(?:\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ'’\-]+)+\s*[,:]", line):
        return True
    if re.match(r"^[A-ZÀ-Ý][A-Za-zÀ-ÿ'’\-]+\s*,", line):
        return True
    # Se la voce corrente ha già un titolo e un ISBN/editore, una riga nuova
    # con iniziale maiuscola è probabilmente un altro libro.
    if re.search(r"\b(?:isbn|editore|ed\.)\b", text, re.I) and re.match(r"^[A-ZÀ-Ý]", line):
        return True
    return False


def _standalone_books(lines: list[str], source: str, category: str) -> list[dict]:
    """Trova voci isolate tipo "O. Svelto, Principles of Lasers (5th ed., ...)".

    Alcune slide mettono il titolo "BIBLIOGRAFIA" dopo l'elenco: in quel caso
    il parser per sezioni non vede le righe precedenti. Qui si richiede un
    autore riconoscibile e un editore/anno, per restare prudenti.
    """
    books: list[dict] = []
    for index, line in enumerate(lines):
        raw = _clean_space(line)
        if len(raw) < 12 or not re.match(r"^[A-ZÀ-Ý]", raw):
            continue
        if raw.startswith(("[", "(", "•", "-", "–", "—")):
            continue
        if re.match(r"^\d{1,3}[.)]\s", raw):
            continue
        joined = raw
        for offset in (1, 2):
            if index + offset >= len(lines):
                break
            nxt = _clean_space(lines[index + offset])
            if not nxt:
                break
            if (
                nxt[:1].islower()
                or re.match(r"^(?:19|20)\d{2}\b", nxt)
                or nxt.startswith("(")
                or _is_publisher_or_note(nxt)
            ):
                joined += " " + nxt
            else:
                break
        author_part = joined.split(",", 1)[0].strip()
        if len(author_part.split()) < 2 or not _looks_like_author_list(author_part):
            continue
        # Una riga che continua la frase precedente non è una voce autonoma.
        prev = ""
        for back in range(index - 1, -1, -1):
            prev = _clean_space(lines[back])
            if prev:
                break
        if prev:
            last_word = re.search(r"([A-Za-zÀ-ÿ]+)\s*$", prev)
            if prev.endswith((",", "-", "–", "—")) or (
                last_word and last_word.group(1).casefold() in TRAILING_CONNECTORS
            ):
                continue
        after_comma = joined.split(",", 1)[1] if "," in joined else ""
        if re.match(r"^\s*(?:\d|(?:19|20)\d{2}\b|(?:I|II|III|IV|V|VI|VII|VIII|IX|X)\s+ed)", after_comma, re.I):
            continue
        if not STRICT_PUBLISHER_RE.search(joined) and not ISBN_RE.search(joined):
            continue
        book = _parse_entry(joined, category, source)
        if not book or not book.get("author"):
            continue
        if _is_journal_reference(joined):
            continue
        books.append(book)
    return books


def find_books_in_text(text: str, source: str = "") -> tuple[list[dict], list[dict]]:
    books: list[dict] = []
    sources: list[dict] = []
    for block in _extract_blocks(text, source):
        parsed = _parse_block(block)
        for book in parsed:
            book.setdefault("category", block["category"])
        books.extend(parsed)
        if parsed:
            sources.append({
                "path": source,
                "category": block["category"],
                "title": parsed[0].get("title") or "",
                "lines": block["lines"][:12],
            })
    # Voci fuori sezione (es. libro prima del titolo "BIBLIOGRAFIA").
    all_lines = text.replace("\r", "\n").split("\n")
    standalone = _standalone_books(all_lines, source, "theory")
    known = {book_key(book) for book in books}
    standalone = [book for book in standalone if book_key(book) not in known]
    books.extend(standalone)
    if standalone:
        sources.append({
            "path": source,
            "category": "theory",
            "title": standalone[0].get("title") or "",
            "lines": [book.get("raw") or "" for book in standalone[:6]],
        })
    # Dedup globale per titolo
    seen: set[str] = set()
    unique: list[dict] = []
    for book in books:
        key = book_key(book)
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(book)
    return unique, sources


# ---------------------------------------------------------------------------
# Scansione dei materiali del corso
# ---------------------------------------------------------------------------

SCAN_VERSION = 3
MAX_CANDIDATES = 12
MAX_FILE_BYTES = 80 * 1024 * 1024
MAX_SNIPPET_CHARS = 1600

POSITIVE_HINTS = (
    ("syllabus", 140),
    ("programma", 120),
    ("program", 100),
    ("bibliografia", 140),
    ("libri", 120),
    ("libro", 120),
    ("testi", 120),
    ("testo", 120),
    ("book", 100),
    ("introduzione", 100),
    ("introduction", 90),
    ("presentazione", 90),
    ("presentation", 90),
    ("informazioni", 90),
    ("info", 80),
    ("lezione zero", 100),
    ("lezione 0", 90),
    ("lezione 00", 90),
    ("materiali_extra", 50),
    ("materiale", 40),
    ("dispense", 50),
    ("slide", 30),
    ("appunti", 30),
    ("risorse", 30),
    ("guida", 60),
)

NEGATIVE_HINTS = (
    "esame", "esami", "tema", "temi", "soluzion", "svolgimento", "homework",
    "esercitaz", "appello", "risultat", "esiti", "sagoma", "schemi", "sedati",
    "soluti", "formulario", "tabella", "grafici", "esercizi", "quiz",
)

NEGATIVE_RE = re.compile(
    r"\b(?:esam[ei]|tem[ai]|soluzion[ei]|svolgiment[oi]|homework|esercitazion[ei]|"
    r"appell[oi]|risultat[oi]|esit[oi]|sagom[ae]|schem[ai]|sedat[oi]|solut[oi]|"
    r"formulari[oi]|tabelle|grafici|esercizi|quiz|prov[ae]|valutazione)\b"
)
EXAM_FILE_RE = re.compile(
    r"(?:^|[-_ ])(?:testo[-_ ]?n?\d|(?:c|a|it|hw|h)\d{1,5}(?:[-_ ]|$))",
    re.I,
)

LEGACY_AUTO_SOURCES = {"webeep (syllabus)", "webeep"}


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _candidate_score(rel: str, name: str) -> int:
    low_name = name.casefold()
    low_rel = rel.casefold()
    score = 0
    if low_name in {"testi.pdf", "testo.pdf", "libri.pdf", "libro.pdf", "bibliografia.pdf"}:
        score += 200
    for hint, weight in POSITIVE_HINTS:
        if hint in low_name:
            score += weight
    if "materiali_extra" in low_rel or "materiale" in low_rel:
        score += 20
    if "slide" in low_rel or "appunti" in low_rel:
        score += 10
    if NEGATIVE_RE.search(low_name) or EXAM_FILE_RE.search(low_name):
        score -= 180
    return score


STRONG_INFO_RE = re.compile(
    r"(?:syllabus|programma|programmazione del corso|bibliografia|testi|testo|"
    r"libri|libro|presentazione|lezione[ _-]?zero|informazioni|info\b|"
    r"materiali aggiuntivi|guida)",
    re.I,
)


def _page_limits(name: str) -> tuple[int, int]:
    """Pagine da leggere: la coda solo per i documenti informativi del corso."""
    if STRONG_INFO_RE.search(name):
        return 14, 4
    return 12, 4


def candidate_pdfs(course_dir: Path) -> list[tuple[str, Path, int]]:
    """Sceglie i PDF più promettenti per la bibliografia, evitando temi d'esame."""
    course_dir = Path(course_dir)
    candidates: list[tuple[str, Path, int]] = []
    for path in course_dir.rglob("*.pdf"):
        if not path.is_file() or path.name.startswith("."):
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
        except OSError:
            continue
        rel_path = path.relative_to(course_dir)
        if any(part.startswith(".") for part in rel_path.parts):
            continue
        if rel_path.parts and rel_path.parts[0] == "Libri":
            continue
        rel = str(rel_path)
        candidates.append((rel, path, _candidate_score(rel, path.name)))
    candidates.sort(key=lambda item: (-item[2], item[0].casefold()))
    selected = [item for item in candidates if item[2] >= 60][:MAX_CANDIDATES]
    if not selected:
        selected = [item for item in candidates if item[2] >= 0][:4]
    return selected


def extract_pdf_text(path: Path, max_pages: int = 12, tail_pages: int = 4) -> str:
    """Estrae l'inizio e la coda del PDF: la bibliografia può stare in entrambi."""
    import logging

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        total = len(reader.pages)
        indices = list(range(min(total, max_pages)))
        if total > max_pages:
            indices.extend(range(max(total - tail_pages, max_pages), total))
        parts: list[str] = []
        for index in indices:
            try:
                parts.append(reader.pages[index].extract_text() or "")
            except Exception:
                continue
        return "\n".join(parts)
    except Exception:
        return ""


def _snippet_from_source(source: dict) -> str:
    lines = source.get("lines") or []
    text = "\n".join(str(line) for line in lines)
    if len(text) > MAX_SNIPPET_CHARS:
        text = text[:MAX_SNIPPET_CHARS].rsplit(" ", 1)[0].rstrip() + "…"
    return text


def _source_title(source: dict) -> str:
    lines = source.get("lines") or []
    for line in lines:
        text = _clean_space(line)
        if text:
            return text[:160]
    return ""


def _is_legacy_auto_book(book: dict) -> bool:
    if book.get("file"):
        return False
    if book.get("origin") == "auto":
        return True
    source = str(book.get("source") or "").strip().casefold()
    return source in LEGACY_AUTO_SOURCES


def merge_detected_books(
    existing: dict[str, list[dict]],
    detected: dict[str, list[dict]],
    ignored: set[str],
) -> dict[str, list[dict]]:
    """Mantiene i libri manuali e aggiunge quelli rilevati, senza duplicati."""
    result: dict[str, list[dict]] = {"theory": [], "practice": []}
    manual_keys: set[str] = set()
    for category in ("theory", "practice"):
        for book in existing.get(category) or []:
            if _is_legacy_auto_book(book):
                continue
            result[category].append(book)
            key = book_key(book)
            if key:
                manual_keys.add(key)

    for category in ("theory", "practice"):
        seen = set(manual_keys)
        for book in detected.get(category) or []:
            key = book_key(book)
            if not key or key in seen or key in ignored:
                continue
            seen.add(key)
            result[category].append(book)
    return result


def scan_course(
    course_dir: Path,
    info: dict,
    *,
    force: bool = False,
    reset_ignored: bool = False,
) -> dict:
    """Scansiona i PDF del corso e aggiorna libri, fonti e cache.

    La cache è per file (dimensione + mtime): i PDF invariati non vengono
    riaperti. La funzione non scrive su disco.
    """
    import json

    course_dir = Path(course_dir)
    updated = json.loads(json.dumps(info, ensure_ascii=False))
    scan = updated.get("book_scan")
    if not isinstance(scan, dict):
        scan = {}
    ignored = set(scan.get("ignored") or [])
    if reset_ignored:
        ignored = set()

    cache: dict[str, dict] = {}
    if scan.get("version") == SCAN_VERSION and isinstance(scan.get("files"), dict):
        cache = {str(key): value for key, value in scan["files"].items() if isinstance(value, dict)}

    candidates = candidate_pdfs(course_dir)
    scanned_now = 0
    for rel, path, _score in candidates:
        try:
            stat = path.stat()
        except OSError:
            continue
        cached = cache.get(rel)
        if (
            not force
            and cached
            and cached.get("version") == SCAN_VERSION
            and cached.get("size") == stat.st_size
            and abs(float(cached.get("mtime") or 0) - stat.st_mtime) < 0.001
        ):
            continue
        max_pages, tail_pages = _page_limits(path.name)
        text = extract_pdf_text(path, max_pages=max_pages, tail_pages=tail_pages)
        if text.strip():
            books, sources = find_books_in_text(text, rel)
        else:
            books, sources = [], []
        cache[rel] = {
            "version": SCAN_VERSION,
            "size": stat.st_size,
            "mtime": stat.st_mtime,
            "books": books,
            "sources": sources,
            "scanned_at": _now_iso(),
        }
        scanned_now += 1

    # Rimuove dalla cache i file spariti.
    for rel in list(cache):
        if not (course_dir / rel).is_file():
            cache.pop(rel, None)

    detected: dict[str, list[dict]] = {"theory": [], "practice": []}
    sources: list[dict] = []
    seen_sources: set[tuple[str, str, str]] = set()
    for rel, entry in sorted(cache.items()):
        for book in entry.get("books") or []:
            if not isinstance(book, dict):
                continue
            item = dict(book)
            item["origin"] = "auto"
            item["source"] = item.get("source") or rel
            category = item.get("category") if item.get("category") in detected else "theory"
            detected[category].append(item)
        for source in entry.get("sources") or []:
            if not isinstance(source, dict):
                continue
            item = dict(source)
            item["path"] = item.get("path") or rel
            item["snippet"] = _snippet_from_source(item)
            item["title"] = item.get("title") or _source_title(item)
            key = (item["path"], str(item.get("category") or ""), item["snippet"])
            if key in seen_sources:
                continue
            seen_sources.add(key)
            sources.append(item)

    existing = normalize_books(updated.get("books"))
    updated["books"] = merge_detected_books(existing, detected, ignored)
    updated["book_sources"] = sources
    updated["book_scan"] = {
        "version": SCAN_VERSION,
        "last_scan": _now_iso(),
        "files": cache,
        "ignored": sorted(ignored),
        "scanned": scanned_now,
        "candidates": [rel for rel, _path, _score in candidates],
    }
    return updated
