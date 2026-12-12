"""Tests for Pillar 3a: Dual-Backend PDF Compiler (WeasyPrint + ReportLab) & Link Stamper."""

from __future__ import annotations

from pathlib import Path

import pytest
from pypdf import PdfReader

from core.link_stamper import STAMP_KEY, stamp_pdf
from core.vault_engine import (
    compile_vault_html,
    compile_vault_pdf,
    render_vault_html,
    weasyprint_available,
)


SAMPLE_MD = (Path(__file__).resolve().parent.parent / "examples" / "sample_chapter.md").read_text(encoding="utf-8")


def _count_link_annotations(pdf_path: Path) -> int:
    reader = PdfReader(str(pdf_path))
    total = 0
    for page in reader.pages:
        annots = page.get("/Annots") or []
        for annot in annots:
            obj = annot.get_object()
            if obj.get("/Subtype") == "/Link":
                total += 1
    return total


def test_reportlab_engine_compiles_rich_markdown_and_stamps_links(tmp_path: Path) -> None:
    out_pdf = tmp_path / "reportlab_vault.pdf"
    result = compile_vault_pdf(SAMPLE_MD, out_pdf, engine="reportlab", stamp=True)
    assert Path(result).exists()

    reader = PdfReader(str(out_pdf))
    assert len(reader.pages) >= 2
    assert STAMP_KEY in (reader.metadata or {})
    assert _count_link_annotations(out_pdf) >= 2

    # Idempotency: stamping again without force returns False
    assert stamp_pdf(out_pdf, out_pdf, force=False) is False
    assert stamp_pdf(out_pdf, out_pdf, mode="band", force=True) is True


def test_render_vault_html_classifies_semantic_callouts() -> None:
    html_str = render_vault_html(SAMPLE_MD)
    assert 'class="callout-trap"' in html_str
    assert 'class="callout-rubric"' in html_str
    assert 'class="callout-note"' in html_str
    assert "OpenEdu Vault" in html_str


@pytest.mark.skipif(not weasyprint_available(), reason="WeasyPrint native libraries unavailable")
def test_weasyprint_engine_compiles_dark_mode_pdf_with_link_stamper(tmp_path: Path) -> None:
    out_pdf = tmp_path / "weasyprint_vault.pdf"
    compile_vault_pdf(SAMPLE_MD, out_pdf, engine="weasyprint", stamp=True)
    assert out_pdf.exists()

    reader = PdfReader(str(out_pdf))
    assert len(reader.pages) >= 2
    assert STAMP_KEY in (reader.metadata or {})
    assert _count_link_annotations(out_pdf) >= 2


@pytest.mark.skipif(not weasyprint_available(), reason="WeasyPrint native libraries unavailable")
def test_compile_custom_html_css_directly(tmp_path: Path) -> None:
    out_pdf = tmp_path / "custom_html.pdf"
    html_doc = """
    <html><head><style>
      @page { size: A4; background: #000; margin: 20mm; }
      body { color: #ededed; font-family: sans-serif; }
      h1 { color: #00FF88; }
    </style></head>
    <body><h1>Custom WeasyPrint Layout</h1><p>Direct HTML/CSS compilation test.</p></body></html>
    """
    compile_vault_html(html_doc, out_pdf, stamp=True, skip_last=False)
    reader = PdfReader(str(out_pdf))
    assert len(reader.pages) == 1
    assert _count_link_annotations(out_pdf) >= 2


def test_auto_engine_graceful_fallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import core.vault_engine as ve

    monkeypatch.setattr(ve, "weasyprint_available", lambda: False)
    out_pdf = tmp_path / "auto_fallback.pdf"
    ve.compile_vault_pdf("# Fallback Check\n> **[CRITICAL TRAP]:** Works without Pango.", out_pdf, engine="auto")
    assert out_pdf.exists()
    assert len(PdfReader(str(out_pdf)).pages) >= 2
