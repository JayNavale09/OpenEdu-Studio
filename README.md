# OpenEdu Studio Engine (`OpenEdu-Studio`)

> A headless educational media pipeline built for Linux and Termux environments. Automates document generation, coordinate-based PDF link injection, wireless HTTP asset ingestion, and atomic-safe FFmpeg video composition.

![OpenEdu PDF Output](assets/demo_output.jpg)

## Architecture Overview

1. **Document Automation (`core/vault_engine.py`):** Parses structured Markdown files, compiles publication-grade dark-mode A4 PDFs via ReportLab, and appends a community CTA card.
2. **Link Stamper (`core/link_stamper.py`):** Injects clickable hyperlinks into PDF layers using `pypdf` spatial coordinate calculations without breaking layout integrity.
3. **Wireless HTTP Ingestion (`studio_engine.sh`):** Polls local capture devices over Wi-Fi via `wget`, fetching raw assets cleanly into isolated workspaces.
4. **Atomic-Safe Video Compositor (`studio_engine.sh`):** Headless Bash/FFmpeg pipeline optimized for 720p rendering with zero-latency FFT audio noise reduction (`afftdn`), dynamic normalization, and Picture-in-Picture (PiP) layering with atomic file writes.

## Repository Structure

```text
OpenEdu-Studio/
├── config.json.example
├── .gitignore
├── requirements.txt
├── core/
│   ├── __init__.py
│   ├── link_stamper.py
│   └── vault_engine.py
└── studio_engine.sh
```

## Setup & Installation

**Prerequisites:** Python 3.9+, FFmpeg (`libx264`), `curl`, `wget`

```bash
git clone https://github.com/JayNavale09/OpenEdu-Studio.git
cd OpenEdu-Studio
pip install -r requirements.txt
cp config.json.example config.json
```

## Usage

**Wireless Ingestion & Video Render:**
```bash
source studio_engine.sh
wireless_ingest
render_pip_lecture
```

**Compile Styled PDF Note:**
```python
from core.vault_engine import compile_vault_pdf
compile_vault_pdf("# Sample Chapter\n> **[CRITICAL WARNING]:** Sample note.", "output.pdf")
```

## License

Distributed under the **GPL-3.0 License**.
