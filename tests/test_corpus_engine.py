"""Tests for Pillar 1: Local Offline PDF Corpus Indexer & Correlator."""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import pytest

try:
    import pymupdf
except ImportError:
    import fitz as pymupdf

from core.corpus_engine import (
    CorpusEngine,
    build_fts_query,
    estimate_tokens,
    infer_doc_type,
)


def _make_solid_png(width: int, height: int, rgb: tuple[int, int, int] = (0, 229, 255)) -> bytes:
    """Create a valid minimal PNG image in pure Python stdlib (no Pillow required)."""
    r, g, b = rgb
    raw_row = b"\x00" + bytes([r, g, b]) * width
    raw = raw_row * height

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _create_pdf(path: Path, pages: list[str], *, embed_png: bytes | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for idx, text in enumerate(pages):
        page = doc.new_page(width=595, height=842)
        page.insert_text((50, 70), text, fontsize=11)
        if embed_png and idx == 0:
            page.insert_image(pymupdf.Rect(50, 420, 290, 620), stream=embed_png)
    doc.save(str(path))
    doc.close()
    return path


def test_build_fts_query_sanitizes_special_chars() -> None:
    q = build_fts_query('Kirchhoff\'s "Voltage Law" (sign-convention): + / *?')
    assert '"Voltage Law"' in q
    assert '"kirchhoff"*' in q
    assert ":" not in q
    assert build_fts_query("   ") == ""


def test_infer_doc_type_heuristics() -> None:
    assert infer_doc_type(Path("corpus/past_papers/physics_2024_pyq.pdf")) == "past_paper"
    assert infer_doc_type(Path("corpus/examiner_reports/chief_examiner_2023.pdf")) == "examiner_report"
    assert infer_doc_type(Path("corpus/syllabus/cbse_syllabus_2025.pdf")) == "syllabus"
    assert infer_doc_type(Path("corpus/textbooks/ncert_ch03.pdf")) == "textbook"


def test_end_to_end_corpus_indexing_correlation_and_bundling(tmp_path: Path) -> None:
    corpus_dir = tmp_path / "corpus"
    diag_png = _make_solid_png(240, 180, (0, 255, 136))

    _create_pdf(
        corpus_dir / "syllabus" / "physics_syllabus_2025.pdf",
        [
            "UNIT 2 CURRENT ELECTRICITY\n\n"
            "Syllabus scope: Kirchhoff's rules (junction and loop rules), Wheatstone bridge, "
            "meter bridge balance condition, and internal resistance of cells."
        ],
    )
    _create_pdf(
        corpus_dir / "textbooks" / "physics_ch03_kirchhoff.pdf",
        [
            "CHAPTER 3 KIRCHHOFF LAWS\n\n"
            "Kirchhoff's Voltage Law states that the algebraic sum of potential differences "
            "around any closed loop is zero. Fig. 3.2 Kirchhoff closed loop circuit diagram "
            "showing cell polarity and resistor current arrows."
        ],
        embed_png=diag_png,
    )
    _create_pdf(
        corpus_dir / "past_papers" / "physics_pyq_2022.pdf",
        [
            "Q1. State Kirchhoff's loop rule and apply it to find current in a two-loop circuit [3 marks].\n\n"
            "Q2. Derive the balance condition for a Wheatstone bridge using Kirchhoff rules [3 marks]."
        ],
    )
    _create_pdf(
        corpus_dir / "past_papers" / "physics_pyq_2024.pdf",
        [
            "Q4. Using Kirchhoff's Voltage Law, calculate the terminal potential difference across a 6V cell [3 marks].\n\n"
            "Q9. Calculate the equivalent capacitance with a dielectric slab inserted [2 marks]."
        ],
    )
    _create_pdf(
        corpus_dir / "examiner_reports" / "examiner_error_report_2024.pdf",
        [
            "EXAMINER REPORT 2024 — KIRCHHOFF CIRCUITS\n\n"
            "Common error: Candidates frequently reversed the sign convention when traversing a cell "
            "from positive to negative terminal in Kirchhoff loop equations.\n\n"
            "Candidates also forgot to include SI units in the final current value and marks were lost."
        ],
    )

    # Also add an external standalone diagram directory
    ext_diag_dir = tmp_path / "external_diagrams"
    ext_diag_dir.mkdir()
    (ext_diag_dir / "kirchhoff_wheatstone_bridge.png").write_bytes(_make_solid_png(300, 200, (56, 189, 248)))
    (ext_diag_dir / "kirchhoff_wheatstone_bridge.txt").write_text(
        "Balanced Wheatstone bridge circuit diagram for Kirchhoff loop derivation",
        encoding="utf-8",
    )

    db_path = tmp_path / "index" / "corpus.db"
    with CorpusEngine(db_path, diagrams_dir=tmp_path / "index" / "diagrams") as engine:
        stats = engine.ingest_directory(corpus_dir, subject="Physics")
        assert stats.indexed == 5
        assert stats.failed == 0
        assert stats.diagrams_extracted >= 1
        assert stats.error_patterns_extracted >= 1

        # Incremental re-index skips unchanged files
        stats2 = engine.ingest_directory(corpus_dir, subject="Physics")
        assert stats2.skipped == 5
        assert stats2.indexed == 0

        ext_cnt = engine.ingest_diagram_directory(ext_diag_dir)
        assert ext_cnt == 1

        # Topic frequency across past papers
        freq = engine.topic_frequency(
            "Kirchhoff loop rule",
            subtopics=["Wheatstone bridge", "sign convention"],
            subject="Physics",
        )
        assert freq["total_appearances"] >= 2
        assert freq["unique_years"] == 2
        assert "2022" in freq["year_distribution"]
        assert "2024" in freq["year_distribution"]
        assert freq["avg_marks"] == 3.0
        assert freq["yield_score"] > 0

        # Examiner error pattern mining
        errors = engine.common_error_patterns("Kirchhoff sign convention", subject="Physics")
        assert len(errors) >= 1
        assert any(e["pattern_type"] == "sign_or_unit_error" for e in errors)

        # Diagram auto-matching (both extracted PDF diagram and external PNG)
        diags = engine.match_diagrams("Kirchhoff Wheatstone bridge loop circuit", limit=5)
        assert len(diags) >= 2
        assert all(Path(d["image_path"]).exists() for d in diags)

        # Token-budgeted context bundle (Markdown + JSON)
        bundle = engine.build_context_bundle(
            "Kirchhoff Laws",
            subtopics=["Wheatstone bridge"],
            subject="Physics",
            token_budget=900,
        )
        assert bundle["estimated_tokens"] <= 900
        assert len(bundle["common_error_patterns"]) >= 1
        assert len(bundle["matched_diagrams"]) >= 1

        md_out = engine.export_bundle(bundle, tmp_path / "out" / "kirchhoff_bundle.md", fmt="markdown")
        json_out = engine.export_bundle(bundle, tmp_path / "out" / "kirchhoff_bundle.json", fmt="json")
        md_text = md_out.read_text(encoding="utf-8")
        assert "# Kirchhoff Laws" in md_text
        assert "## Examiner Error Patterns & Critical Traps" in md_text
        assert "## Auto-Matched Diagrams" in md_text
        assert estimate_tokens(md_text) > 50

        loaded_json = json.loads(json_out.read_text(encoding="utf-8"))
        assert loaded_json["chapter"] == "Kirchhoff Laws"
