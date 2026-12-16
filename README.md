# MyBeep

Mirror locale organizzato dei materiali didattici del Politecnico di Milano
(nato per **Ingegneria Fisica** e compatibile con più percorsi di studi),
estratti dal portale **WeBeep** (Moodle) o importati da **WeBeep Sync**, con
sincronizzazione opzionale verso **Google Drive** tramite `rclone`.

## Struttura

```
MyBeep/
├── config/
│   ├── settings.json            # impostazioni globali (server, categorie, WeBeep Sync, Google Drive)
│   ├── courses_config.json      # catalogo corsi dal Manifesto degli Studi, ranking docenti, limiti download
│   └── loader.py                # caricamento configurazioni + override da variabili d'ambiente
├── scraper/
│   ├── auth.py                  # login SSO PoliMi/WeBeep (Playwright) + sessione
│   ├── webeep_scraper.py        # ricerca, filtro AA, selezione docente, download
│   ├── syllabus_parser.py       # estrazione legacy dei libri dal syllabus
│   └── book_finder.py           # rilevamento libri consigliati nei PDF + cache
├── web/
│   ├── app.py                   # server FastAPI (UI + API + gestione corsi/file)
│   ├── webeepsync.py            # integrazione bridge locale WeBeep Sync
│   ├── gdrive.py                # sincronizzazione locale → Google Drive via rclone
│   ├── templates/index.html     # frontend Tailwind + Vanilla JS
│   └── static/                  # asset statici (app.js, custom.css)
├── scripts/
│   ├── generate_demo.py         # genera il dataset demo in data/
│   └── scan_books.py            # scansione libri da CLI (dry-run / --apply)
├── data/                        # degrees.json + Anno_X/Nome_Corso/Categoria/* (generata)
├── webeep_downloads/            # cartella di lavoro WeBeep Sync (gitignored)
├── session/                     # storage_state Playwright (gitignored)
├── requirements.txt
└── run.py                       # entrypoint unico
```

## Setup

```bash
cd ~/MyBeep
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
```

## Comandi

```bash
python run.py --login       # login interattivo SSO (salva la sessione in session/state.json)
python run.py --sync        # scarica i materiali dei corsi abilitati: 1 sola edizione per insegnamento
python run.py --normalize   # pulizia locale di data/ (deduplica e riclassifica senza rete)
python run.py --serve       # sito locale su http://127.0.0.1:8000
python run.py --move-folder --year 1 --course Analisi_Matematica_I \
  --from-section Slide_e_Appunti_Lezioni --from-subdir Modulo_1 --to-section Esercitazioni
```

## Configurazione

* **`config/settings.json`**: centralizza host/porta del server, percorso di
  studi predefinito, categorie, path del bridge WeBeep Sync e parametri `rclone`
  per Google Drive (`remote`, `transfers`, `checkers`, `tpslimit`, `drive_chunk_size`, ecc.).
* **`config/courses_config.json`**: definisce i corsi da sincronizzare con
  `run.py --sync` (codice, CFU, periodo, termini di ricerca/esclusione,
  `preferred_professors`, limiti ed estensioni di download). Imposta
  `"enabled": false` su un singolo corso per saltarlo durante lo sync.
* **`data/degrees.json`**: elenco dei percorsi di studi gestiti dalla UI (es.
  *Ingegneria Fisica*, *Ingegneria Informatica*).

### Variabili d'ambiente (override opzionali)

| Variabile | Default | Descrizione |
| --- | --- | --- |
| `MYBEEP_HOST` | `127.0.0.1` | Indirizzo di ascolto del server web |
| `MYBEEP_PORT` | `8000` | Porta del server web |
| `MYBEEP_DEFAULT_DEGREE` | `Ingegneria Fisica` | Percorso di studi predefinito |
| `MYBEEP_BRIDGE_CONFIG` | `~/.config/WeBeep Sync/bridge.json` | File di configurazione del bridge WeBeep Sync |
| `MYBEEP_REMOTE` | `gdrive:MyBeep` | Destinazione remota `rclone` su Google Drive |
| `RCLONE_BIN` | *(ricerca automatica)* | Percorso esplicito del binario `rclone` |
| `XDG_STATE_HOME` | `~/.local/state` | Directory usata per lock e log esterni di `rclone` |

## Regole di sincronizzazione e libri

La regola di selezione scarica **un solo corso per insegnamento**: esclude l'anno
accademico corrente (`current_academic_year`), prende l'anno accademico
immediatamente precedente e, tra gli scaglioni dello stesso anno, sceglie il
docente con il ranking migliore in `preferred_professors` (gestendo anche cognomi
composti come *De Falco* / *Di Fonzo*; a parità, vince il corso con più materiali).

Se l'edizione scelta richiede iscrizione, MyBeep si **auto-iscrive** (self-enrolment
Moodle) prima del download e si **disiscrive automaticamente** al termine
(`download.auto_enrol` / `download.auto_unenrol` in `courses_config.json`).
I corsi che richiedono una chiave di iscrizione vengono saltati senza creare
cartelle vuote.

Gli **zip vengono estratti automaticamente**: i file interni sono classificati in
base al loro nome (es. `Lez01` → Slide, `Appello...` → Esercitazioni) e lo zip
viene rimosso.

I **libri consigliati** sono rilevati in modo conservativo dai PDF del corso
(`scraper/book_finder.py`): vengono riconosciute le sezioni “Bibliografia”,
“Testi consigliati”, “Libri di testo” e simili, con distinzione tra teoria ed
esercizi. La scansione avviene anche dopo un import da WeBeep Sync e può essere
lanciata a mano con:

```bash
.venv/bin/python scripts/scan_books.py            # prova, non scrive
.venv/bin/python scripts/scan_books.py --apply    # aggiorna course_info.json
.venv/bin/python scripts/scan_books.py --course Nome_Corso --force --verbose
```

## Note

* I ranking docenti in `courses_config.json` sono indicativi: aggiornali con le
  valutazioni OPIS.
* `session/` contiene i cookie di sessione: non versionarlo né condividerlo.
* Il dataset demo in `data/` (rigenerabile con `scripts/generate_demo.py`) permette
  di testare la UI prima del primo login.
