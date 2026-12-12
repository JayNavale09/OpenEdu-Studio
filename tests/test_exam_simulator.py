"""Tests for Pillar 2: Static Interactive Exam-Trap Simulator Generator."""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import pytest

from core.exam_simulator import (
    SimulatorValidationError,
    compile_exam_simulator,
    scaffold_traps_from_bundle,
    validate_simulator_deck,
)


def _tiny_png_bytes() -> bytes:
    ihdr = struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0)
    raw = (b"\x00" + b"\x00\xff\x88" * 4) * 4

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def test_compile_sample_traps_standalone_html(tmp_path: Path) -> None:
    sample_json = Path(__file__).resolve().parent.parent / "examples" / "sample_traps.json"
    out_html = tmp_path / "simulator.html"
    compiled = compile_exam_simulator(sample_json, out_html)

    assert compiled.exists()
    content = compiled.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in content
    # Must be 100% standalone offline (no external CDN <script src> or <link rel="stylesheet">)
    assert '<script src="http' not in content
    assert '<link rel="stylesheet" href="http' not in content
    assert "--bg-void: #000000" in content
    assert "phy_kirchhoff_sign" in content
    assert "rubricPanel" in content
    assert "scoreCanvas" in content


def test_xss_script_breakout_is_safely_escaped(tmp_path: Path) -> None:
    deck = {
        "title": "XSS Safety </script><script>alert(1)</script>",
        "subject": "Security",
        "questions": [
            {
                "id": "xss_1",
                "prompt": "Check </script><img src=x onerror=alert(1)> handling",
                "options": ["Safe option", "Trap </script> option"],
                "correct_index": 0,
                "trap_option_index": 1,
                "wrong_rubric": "<!-- comment --> </script>",
                "right_rubric": "Escaped cleanly",
            }
        ],
    }
    out_html = tmp_path / "xss_sim.html"
    compile_exam_simulator(deck, out_html)
    html_text = out_html.read_text(encoding="utf-8")
    assert "</script><script>alert(1)</script>" not in html_text
    assert "<\\/script>" in html_text


def test_inline_diagram_data_uri_embedding(tmp_path: Path) -> None:
    img = tmp_path / "circuit.png"
    img.write_bytes(_tiny_png_bytes())
    deck_path = tmp_path / "deck.json"
    deck_path.write_text(
        json.dumps(
            {
                "title": "Diagram Inline Test",
                "questions": [
                    {
                        "id": "d1",
                        "prompt": "Inspect the circuit",
                        "options": ["A", "B"],
                        "correct_index": 0,
                        "diagram_path": "circuit.png",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    out_html = tmp_path / "with_diagram.html"
    compile_exam_simulator(deck_path, out_html, inline_diagrams=True)
    assert "data:image/png;base64," in out_html.read_text(encoding="utf-8")


def test_validation_errors_catch_bad_schema() -> None:
    with pytest.raises(SimulatorValidationError):
        validate_simulator_deck({"title": "", "questions": []})

    with pytest.raises(SimulatorValidationError):
        validate_simulator_deck(
            {
                "title": "Bad Trap Index",
                "questions": [
                    {
                        "id": "q1",
                        "prompt": "Test",
                        "options": ["A", "B"],
                        "correct_index": 1,
                        "trap_option_index": 1,
                    }
                ],
            }
        )


def test_scaffold_traps_from_corpus_bundle(tmp_path: Path) -> None:
    fake_bundle = {
        "chapter": "Gauss Law",
        "subject": "Physics",
        "common_error_patterns": [
            {
                "pattern_type": "concept_confusion",
                "summary": "Students assumed off-center cavity charge causes non-uniform outer charge.",
                "years": [2023],
                "source": "examiner_2023.pdf",
                "page": 2,
            }
        ],
        "matched_diagrams": [],
    }
    deck = scaffold_traps_from_bundle(fake_bundle)
    out = compile_exam_simulator(deck, tmp_path / "scaffolded.html")
    assert out.exists()
    assert "Gauss Law" in out.read_text(encoding="utf-8")
