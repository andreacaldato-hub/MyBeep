#!/usr/bin/env python3
"""Genera un dataset demo realistico in data/ per testare la UI senza login.

Crea 4 corsi demo (2 per anno, nomi ufficiali del Manifesto degli Studi
2026/2027 - percorso F1P Propedeutico) con course_info.json completi e PDF
generati localmente, così la dashboard è navigabile prima del primo --login.
"""
from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import CATEGORIES, DATA_DIR as DATA, DEFAULT_DEGREE  # noqa: E402


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(path: Path, title: str, lines: list[str]) -> None:
    """Genera un PDF minimale ma valido (visualizzabile dal browser)."""
    stream_lines = [title] + list(lines)
    stream_lines = [
        line.encode("latin-1", errors="replace").decode("latin-1") for line in stream_lines
    ]
    stream = "\n".join(
        f"BT /F1 12 Tf 60 {780 - i * 26} Td ({_esc(line[:95])}) Tj ET"
        for i, line in enumerate(stream_lines)
    )
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream.encode('latin-1'))} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n{obj}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    path.write_bytes(out)


def build_demo_course(spec: dict) -> None:
    slug = spec["slug"]
    course_dir = DATA / f"Anno_{spec['year_index']}" / slug
    files: dict[str, list[dict]] = {}
    for category in CATEGORIES:
        (course_dir / category).mkdir(parents=True, exist_ok=True)
        entries: list[dict] = []
        for filename, lines in spec["files"].get(category, []):
            path = course_dir / category / filename
            make_pdf(path, f"MyBeep demo — {spec['name']}", lines)
            rel = str(path.relative_to(course_dir))
            entries.append({"name": filename, "size": path.stat().st_size, "path": rel})
        files[category] = entries

    textbook_rel = None
    if spec.get("textbook_pdf"):
        filename = spec["textbook_pdf"]
        path = course_dir / "Materiali_Extra_e_Dispense" / filename
        make_pdf(
            path,
            f"MyBeep demo — libro di testo: {spec['name']}",
            ["Questo file simula il PDF del libro di testo del corso."],
        )
        textbook_rel = str(path.relative_to(course_dir))
        files["Materiali_Extra_e_Dispense"].append({
            "name": filename, "size": path.stat().st_size, "path": textbook_rel,
        })

    info = {
        "name": spec["name"],
        "degree": DEFAULT_DEGREE,
        "code": spec["code"],
        "cfu": spec["cfu"],
        "year_index": spec["year_index"],
        "year_label": spec["year_label"],
        "type": spec["type"],
        "academic_year": spec["academic_year"],
        "teacher": spec["teacher"],
        "teacher_note": "Scelto in base ai dati didattici (preferred_professors)",
        "webeep_course_id": spec["webeep_course_id"],
        "webeep_url": f"https://webeep.polimi.it/course/view.php?id={spec['webeep_course_id']}",
        "books": spec["books"],
        "textbook_pdf": textbook_rel,
        "links": [],
        "files": files,
        "notes": spec.get("notes", ""),
        "last_sync": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "demo": True,
    }
    (course_dir / "course_info.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"  ✓ {info['name']} ({info['year_label']}) → data/Anno_{spec['year_index']}/{slug}")


DEMO_COURSES = [
    {
        "name": "Analisi Matematica I",
        "code": "062332",
        "cfu": "10",
        "slug": "Analisi_Matematica_I",
        "year_index": 1,
        "year_label": "1° Anno",
        "type": "obbligatorio",
        "academic_year": "2025/2026",
        "teacher": "Gazzola Francesco",
        "webeep_course_id": 99001,
        "books": {
            "theory": {
                "title": "Analisi Matematica 1",
                "author": "M. Bramanti, C. D. Pagani, S. Salsa",
                "source": "Demo (WeBeep syllabus)",
            },
            "practice": {
                "title": "Esercitazioni di Analisi Matematica 1",
                "author": "M. Bramanti",
                "source": "Demo (WeBeep syllabus)",
            },
        },
        "textbook_pdf": None,
        "notes": "Dati demo. Ranking docenti da verificare con OPIS.",
        "files": {
            "Slide_e_Appunti_Lezioni": [
                ("01 - Lezione introduttiva e insiemi numerici.pdf", ["Lezione 1: insiemi numerici, estremi, induzione."]),
                ("02 - Limiti e continuità.pdf", ["Lezione 2: definizione di limite, continuità, teoremi."]),
                ("Appunti - Teorema di Weierstrass.pdf", ["Appunti: enunciato e dimostrazione del teorema di Weierstrass."]),
            ],
            "Esercitazioni": [
                ("Esercitazione 1 - Soluzioni.pdf", ["Esercizi su successioni e limiti, con soluzioni."]),
                ("Tema d'esame - Gennaio 2025.pdf", ["Tema d'esame del gennaio 2025 con tracce di soluzione."]),
            ],
            "Materiali_Extra_e_Dispense": [
                ("Dispensa - Formulario di Analisi 1.pdf", ["Formulario: limiti notevoli, derivate, integrali."]),
            ],
        },
    },
    {
        "name": "Fisica Sperimentale I",
        "code": "054215",
        "cfu": "10",
        "slug": "Fisica_Sperimentale_I",
        "year_index": 1,
        "year_label": "1° Anno",
        "type": "obbligatorio",
        "academic_year": "2025/2026",
        "teacher": "Rebuzzi Daniela",
        "webeep_course_id": 99002,
        "books": {
            "theory": {
                "title": "Fisica Generale — Meccanica e Termodinamica",
                "author": "P. Mazzoldi, M. Nigro, C. Voci",
                "source": "Demo (WeBeep syllabus)",
            },
            "practice": {
                "title": "Esercizi di Fisica 1",
                "author": "S. Longhi, M. Nisoli, R. Osellame, S. Stagira",
                "source": "Demo (WeBeep syllabus)",
            },
        },
        "textbook_pdf": None,
        "notes": "Dati demo. Ranking docenti da verificare con OPIS.",
        "files": {
            "Slide_e_Appunti_Lezioni": [
                ("Lezione 01 - Cinematica del punto.pdf", ["Cinematica: posizione, velocità, accelerazione."]),
                ("Lezione 02 - Dinamica e leggi di Newton.pdf", ["Dinamica: le leggi di Newton, forze, attrito."]),
            ],
            "Esercitazioni": [
                ("Esercitazione 1 - Cinematica (soluzioni).pdf", ["Esercizi di cinematica svolti passo-passo."]),
                ("Esercitazione 2 - Termodinamica (soluzioni).pdf", ["Esercizi su gas perfetti e primo principio."]),
            ],
            "Materiali_Extra_e_Dispense": [
                ("Formulario - Meccanica e Termodinamica.pdf", ["Formulario completo del corso."]),
            ],
        },
    },
    {
        "name": "Meccanica Applicata",
        "code": "096213",
        "cfu": "5",
        "slug": "Meccanica_Applicata",
        "year_index": 2,
        "year_label": "2° Anno",
        "type": "obbligatorio",
        "academic_year": "2025/2026",
        "teacher": "Collina Andrea",
        "webeep_course_id": 99003,
        "books": {
            "theory": {
                "title": "Meccanica Applicata alle Macchine",
                "author": "C. Ferraresi, T. Raparelli",
                "source": "Demo (WeBeep syllabus)",
            },
            "practice": {
                "title": "Esercizi svolti di Meccanica Applicata",
                "author": "A. Collina (dispensa del corso)",
                "source": "Demo (WeBeep syllabus)",
            },
        },
        "textbook_pdf": "Libro - Meccanica Applicata alle Macchine.pdf",
        "notes": "Dati demo. In questo corso il PDF del libro è già presente.",
        "files": {
            "Slide_e_Appunti_Lezioni": [
                ("Lezione 1 - Cinematica dei corpi rigidi.pdf", ["Cinematica del corpo rigido, atti di moto."]),
                ("Lezione 2 - Dinamica delle macchine.pdf", ["Dinamica dei sistemi meccanici, forze di inerzia."]),
            ],
            "Esercitazioni": [
                ("Esercitazione 1 - Atti di moto.pdf", ["Esercizi su atti di moto e centri di istantanea rotazione."]),
            ],
            "Materiali_Extra_e_Dispense": [],
        },
    },
    {
        "name": "Introduzione alla Fisica dei Quanti",
        "code": "081076",
        "cfu": "10",
        "slug": "Introduzione_alla_Fisica_dei_Quanti",
        "year_index": 2,
        "year_label": "2° Anno",
        "type": "obbligatorio",
        "academic_year": "2025/2026",
        "teacher": "Ciccacci Franco",
        "webeep_course_id": 99004,
        "books": {
            "theory": {
                "title": "Introduzione alla meccanica quantistica",
                "author": "D. J. Griffiths",
                "source": "Demo (WeBeep syllabus)",
            },
            "practice": {
                "title": "Problemi di Fisica dei Quanti (dispensa del docente)",
                "author": "F. Ciccacci",
                "source": "Demo (WeBeep syllabus)",
            },
        },
        "textbook_pdf": None,
        "notes": "Dati demo. Ranking docenti da verificare con OPIS.",
        "files": {
            "Slide_e_Appunti_Lezioni": [
                ("Lezione 1 - Funzione d'onda ed equazione di Schrodinger.pdf", ["Funzione d'onda, equazione di Schrodinger, pacchetti."]),
                ("Lezione 2 - Sistemi unidimensionali.pdf", ["Buca infinita, gradino, barriera, effetto tunnel."]),
            ],
            "Esercitazioni": [
                ("Esercitazione 1 - Sistemi unidimensionali.pdf", ["Esercizi su buca, barriera e armonico quantistico."]),
            ],
            "Materiali_Extra_e_Dispense": [
                ("Dispensa - Complementi di algebra degli operatori.pdf", ["Complementi: operatori, commutatori, valori medi."]),
            ],
        },
    },
]


def main() -> None:
    print("Generazione dataset demo in data/ …")
    for spec in DEMO_COURSES:
        build_demo_course(spec)
    print("Fatto. Avvia la UI con: python run.py --serve")


if __name__ == "__main__":
    main()
