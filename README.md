# Telugu Media Catalog

Production-grade, incremental Telugu movie and web-series catalog builder with SQLite persistence, rotating UTF-8 logging, strict release/codec filtering, and Stremio/Nuvio-compatible FastAPI endpoints.

## Features

- **Two-Phase Scraper**
  - **Phase 1 (`scraper/homepage.py`)**: Reads `BASE_URL` and extracts release URLs strictly from `TOP RELEASES THIS WEEK` and `RECENTLY ADDED`, ignoring all other forum sections.
  - **Phase 2 (`scraper/detail_page.py`)**: Opens only newly discovered topic IDs (`processed_topics` tracking), extracts metadata, applies classification rules, selects optimal magnets, and persists to SQLite.
- **Language & Release Classification (`scraper/classifiers.py`)**
  - Processes only entries explicitly containing **Telugu** (`Telugu`, `TELUGU`, `Multi Audio Telugu`, `Tamil + Telugu`, `Hindi + Telugu`).
  - Strict **PRE-RELEASE** precedence (`[PRE]`, `CAM`, `HDTS`, `TC`, `DVDScr`, `Pre-DVD`, `PDVD`, `HQ Audio`) over **RELEASED** (`[WEB]`, `WEB-DL`, `WEBRip`, `[BluRay]`, `Blu-Ray`, `BDRip`, `BRRip`, `[HDTV]`, `HDTV`, `[DVD]`, `DVDRip`, `[HDRip]`, `HDRip`).
- **Resolution & Codec Selection (`scraper/magnet_extractor.py`)**
  - Supports `2160p` (`4K`), `1080p`, and `720p` in display order `1080p`, `2160p`, `720p`.
  - Normalizes `HEVC` / `H265` → `x265` and `AVC` / `H264` → `x264`.
  - Enforces **one magnet per resolution**, preferring `x265` and keeping `x264` only when `x265` is unavailable.
- **Deduplication & Incremental Series Tracking (`database/`)**
  - Movies deduplicated on `(title, year)` with status upgrade (`pre-release` → `released`).
  - Series deduplicated without creating duplicate series records; new episodes (`S01E01`, `Season 1 Episode 4`, `EP10`, `S01 EP (01-12)`) append incrementally.
- **Future Stremio / Nuvio Addon API (`api/`)**
  - Ready-to-run FastAPI service implementing `/manifest.json`, `/catalog/{type}/{id}.json`, `/meta/{type}/{id}.json`, and `/stream/{type}/{id}.json`.
- **Error Handling & State (`data/`)**
  - Unresolved items (missing magnets, malformed titles, unknown release keywords, HTTP errors) are logged and recorded in `data/unresolved.json`.
  - Incremental state stored in SQLite (`processed_topics`) and mirrored to `data/state.json`.

---

## Project Structure

```text
telugu_catalog/
├─ main.py
├─ config.py
├─ schema.sql
├─ requirements.txt
├─ .env
├─ scraper/
│  ├─ homepage.py
│  ├─ detail_page.py
│  ├─ classifiers.py
│  ├─ parser.py
│  └─ magnet_extractor.py
├─ database/
│  ├─ db.py
│  ├─ movies.py
│  ├─ series.py
│  ├─ episodes.py
│  └─ streams.py
├─ metadata/
│  ├─ matcher.py
│  └─ tmdb.py
├─ api/
│  ├─ app.py
│  ├─ catalog.py
│  ├─ stream.py
│  └─ meta.py
├─ models/
│  ├─ movie.py
│  ├─ series.py
│  ├─ episode.py
│  └─ stream.py
├─ reports/
│  └─ dashboard.py
├─ utils/
│  ├─ logger.py
│  ├─ helpers.py
│  └─ normalize.py
├─ data/
│  ├─ catalog.db
│  ├─ state.json
│  ├─ unresolved.json
│  └─ cache.json
└─ tests/
```

---

## Quick Start (Windows / PowerShell)

```powershell
cd telugu_catalog
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

Or run directly with your global Python 3.12+ interpreter:

```powershell
cd telugu_catalog
pip install -r requirements.txt
python main.py
```

### CLI Modes

```powershell
# Incremental scan + unified catalog output
python main.py

# Filter/sort the unified catalog by argument (combine with --report-only to skip scraping)
python main.py --report-only --recent            # Added/updated in the last 7 days
python main.py --report-only --recent --days 14  # Custom lookback window
python main.py --report-only --top-rated         # Sorted by TMDB rating & TVDB score
python main.py --report-only --trending          # TMDB weekly trending + TOP RELEASES THIS WEEK

# Backfill TMDB ratings, TVDB scores, and weekly trending ranks on existing records
python main.py --enrich --report-only --top-rated

# Continuous polling mode (uses SCAN_INTERVAL_SECONDS from .env)
python main.py --continuous

# Start FastAPI Stremio/Nuvio addon API (http://127.0.0.1:8000/manifest.json)
python main.py --api
```

---

## Visual Studio Code Execution Steps

1. Open the `telugu_catalog` folder in Visual Studio Code (`File -> Open Folder...`).
2. Select your Python 3.12+ interpreter (`Ctrl+Shift+P` → `Python: Select Interpreter`).
3. Open the integrated terminal (`Ctrl+` `) and install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
4. Press `F5` (or open the **Run and Debug** panel) and choose one of the preconfigured launch profiles from `.vscode/launch.json`:
   - **Run Telugu Catalog (Single Incremental Scan)**
   - **Run Telugu Catalog (Continuous Watch Mode)**
   - **Run Stremio/Nuvio FastAPI Server**
5. Run unit and integration tests via the **Testing** sidebar or terminal:
   ```powershell
   pytest
   ```

---

## Configuration (`.env`)

```dotenv
BASE_URL=https://www.1tamilmv.money
REQUEST_TIMEOUT=20
USER_AGENT=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36
DB_PATH=data/catalog.db
SCAN_INTERVAL_SECONDS=300
RECENT_DAYS=7
CATALOG_PAGE_SIZE=100
ADDON_PREFERRED_RESOLUTIONS=1080p,720p
ADDON_MAX_STREAMS=1
POSTER_OVERLAY=true
POSTER_CACHE_DIR=data/posters_cache
TMDB_API_KEY=
TVDB_API_KEY=
TVDB_PIN=
```

---

## Database Schema SQL

See [`schema.sql`](schema.sql) for the complete SQLite DDL covering `movies`, `series`, `episodes`, `streams`, and `processed_topics`.
