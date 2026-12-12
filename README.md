# OpenEdu Studio Engine (`OpenEdu-Studio` v2.0)

> A zero-OPEX, headless educational media and exam-prep pipeline built for 4GB RAM Linux laptops and Android Termux. Pure Python, SQLite FTS5, PyMuPDF, ReportLab/WeasyPrint, FFmpeg, and standalone static HTML — zero Docker, zero vector DBs, zero proprietary data or API keys.

![OpenEdu PDF Output](assets/demo_output.jpg)

## Architecture Overview (v2.0)

1. **Local Offline PDF Corpus Indexer & Correlator (`core/corpus_engine.py`):**
   - Streaming, bounded-memory ingestion (`PyMuPDF` + SQLite WAL + 16MB page cache cap) with SHA-256/`mtime` incremental skipping so multi-GB corpora of syllabi, textbooks, past papers, and examiner error reports index cleanly on 4GB RAM hardware.
   - SQLite **FTS5 + weighted BM25** search, topic-level past-paper question frequency & recency yield analysis, deduplicated examiner error pattern mining, and automatic diagram PNG extraction & auto-matching (embedded PDF images + standalone PNG folders).
   - Exports clean, deduplicated, token-budgeted **Markdown / JSON chapter context bundles**.
2. **Static Interactive "Exam-Trap Simulator" Generator (`core/exam_simulator.py`):**
   - Compiles structured Q&A/trap JSON into a single, standalone OLED dark-mode (`#000000`) HTML/CSS/JS web app with zero external CDNs (deployable free on GitHub Pages or offline).
   - Includes per-question countdown timers, keyboard shortcuts (`A`–`D`, `Enter`, `S`), side-by-side **Wrong vs. Model Examiner Rubric** comparison with mark-scheme stamps (`M1`, `A1`), weak-spot retesting, and client-side shareable **PNG canvas / text / URL-hash scorecards**.
   - Includes `scaffold-sim` to bootstrap a starter traps JSON directly from a corpus context bundle.
3. **Dual-Backend OLED PDF Compiler & Atomic Link Stamper (`core/vault_engine.py`, `core/link_stamper.py`):**
   - Supports rich HTML/CSS layouts via **WeasyPrint** alongside the upgraded **ReportLab** backend (tables, fenced code blocks, lists, diagrams, semantic trap/rubric/note callouts) with automatic fallback when system Pango/Cairo libraries are absent.
   - Atomic safe-write link injection (`pypdf` 4.x–7.x compatible) overlays clickable YouTube/Telegram links across both ReportLab and WeasyPrint PDFs.
4. **Automated Silence-Cutter & 9:16 Vertical Shorts/Reels Slicer (`studio_engine.sh`, `core/media_tools.py`):**
   - **Two-pass Dead-Silence Removal (`cut_dead_silence`):** runs `silencedetect`, pads & merges speech intervals, and renders via `-filter_complex_script` (avoiding OS `ARG_MAX` limits) with atomic file moves.
   - **9:16 Vertical Shorts Slicer (`slice_vertical_shorts`, `batch_slice_shorts`):** stacks a burned-in top hook banner, upper slide view, and center-cropped bottom facecam (dual-source or single-source PiP crop) with styled **ASS captions** from timestamp pairs.
   - Retains v1.x wireless tablet HTTP ingestion (`wireless_ingest`) and 720p PiP lecture rendering (`render_pip_lecture`).

## Repository Structure

```text
OpenEdu-Studio/
├── openedu.py                   # Unified v2.0 CLI entrypoint
├── studio_engine.sh             # Bash/FFmpeg ingestion, PiP, silence-cutter & 9:16 Shorts engine
├── config.json.example          # Brand, links, PDF engine, corpus & FFmpeg defaults
├── requirements.txt             # Core lightweight Python dependencies
├── requirements-optional.txt    # Optional WeasyPrint HTML/CSS PDF backend
├── core/
│   ├── __init__.py
│   ├── config.py                # Shared configuration loader
│   ├── corpus_engine.py         # SQLite FTS5 + BM25 + PyMuPDF corpus indexer & correlator
│   ├── exam_simulator.py        # Standalone OLED Exam-Trap Simulator HTML compiler
│   ├── vault_engine.py          # Dual-backend PDF compiler (WeasyPrint + ReportLab)
│   ├── link_stamper.py          # Atomic clickable PDF link stamper
│   └── media_tools.py           # Silence-cut filtergraph planner & ASS caption generator
├── examples/
│   ├── sample_chapter.md        # Sample dark-mode chapter note
│   ├── sample_traps.json        # Sample Exam-Trap Simulator deck
│   └── sample_shorts_clips.json # Sample batch 9:16 Shorts manifest
└── tests/                       # Unit + end-to-end SQLite, PDF & FFmpeg test suite
```

## Setup & Installation

**Prerequisites:** Python 3.10+, FFmpeg (`libx264`, `libass`/`freetype`), `curl`, `wget`

```bash
git clone https://github.com/JayNavale09/OpenEdu-Studio.git
cd OpenEdu-Studio
pip install -r requirements.txt
# Optional: enable WeasyPrint HTML/CSS PDF engine (requires system pango + cairo)
pip install -r requirements-optional.txt
cp config.json.example config.json
```

## Usage

### 1. Offline PDF Corpus Indexer & Chapter Context Bundler
```bash
# Index a folder of syllabi, textbooks, past papers & examiner reports (+ optional diagram PNG folder)
python3 openedu.py index ./my_corpus --subject Physics --diagram-dir ./my_diagrams

# Inspect topic-level question frequency across past papers
python3 openedu.py query "Kirchhoff loop rule" --mode frequency --subtopics "Wheatstone bridge" "sign convention"

# Mine deduplicated examiner error patterns
python3 openedu.py query "Kirchhoff sign convention" --mode errors

# Export a token-optimized chapter bundle (Markdown or JSON)
python3 openedu.py bundle "Kirchhoff Laws" --token-budget 3500 --format markdown -o kirchhoff_bundle.md
python3 openedu.py bundle "Kirchhoff Laws" --token-budget 3500 --format json -o kirchhoff_bundle.json
```

### 2. Static Interactive "Exam-Trap Simulator" (Zero-OPEX HTML)
```bash
# Compile a structured traps JSON deck into a standalone OLED web app (GitHub Pages ready)
python3 openedu.py build-sim examples/sample_traps.json -o dist/kirchhoff_simulator.html

# Or scaffold a starter traps JSON directly from a Pillar-1 corpus bundle
python3 openedu.py scaffold-sim kirchhoff_bundle.json -o kirchhoff_traps.json
```

### 3. Dark-Mode PDF Compiler (WeasyPrint + ReportLab + Link Stamper)
```bash
# Auto mode uses WeasyPrint if Pango/Cairo are installed, otherwise falls back to ReportLab
python3 openedu.py compile-pdf examples/sample_chapter.md -o out_vault.pdf --engine auto
python3 openedu.py compile-pdf examples/sample_chapter.md -o out_rl.pdf --engine reportlab
```

Python API (backward-compatible with v1.x):
```python
from core.vault_engine import compile_vault_pdf
compile_vault_pdf("# Sample Chapter\n> **[CRITICAL TRAP]:** Sample note.", "output.pdf")
```

### 4. Dead-Silence Removal & 9:16 Vertical Shorts/Reels Slicer
```bash
# Direct CLI mode (non-interactive)
./studio_engine.sh silence lecture_raw.mp4 lecture_clean.mp4 --noise -32 --min-silence 0.6 --pad 0.12 --denoise

./studio_engine.sh shorts \
  --slide lecture_slides.mp4 \
  --facecam facecam_raw.mp4 \
  --start 00:00:05 --end 00:00:35 \
  --hook "68% Miss This KVL Sign Trap" \
  --captions captions.json \
  --resolution 720x1280 \
  --output short_01.mp4

./studio_engine.sh batch-shorts examples/sample_shorts_clips.json

# Or interactive Termux/Linux shell mode (v1.x compatible)
source studio_engine.sh
wireless_ingest
render_pip_lecture
cut_dead_silence
slice_vertical_shorts
```

## Running Tests

```bash
pytest -v
```

## License

Distributed under the **GPL-3.0 License**.
