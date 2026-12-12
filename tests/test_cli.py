"""Tests for the unified OpenEdu-Studio v2.0 CLI (`openedu.py`)."""

from __future__ import annotations

import json
from pathlib import Path

from openedu import main as cli_main


def test_cli_build_sim_and_compile_pdf(tmp_path: Path, capsys) -> None:
    repo = Path(__file__).resolve().parent.parent

    sim_out = tmp_path / "cli_sim.html"
    rc = cli_main(["build-sim", str(repo / "examples" / "sample_traps.json"), "-o", str(sim_out)])
    assert rc == 0
    assert sim_out.exists()
    payload = json.loads(capsys.readouterr().out)
    assert payload["bytes"] > 5000

    pdf_out = tmp_path / "cli_vault.pdf"
    rc2 = cli_main(
        [
            "compile-pdf",
            str(repo / "examples" / "sample_chapter.md"),
            "-o",
            str(pdf_out),
            "--engine",
            "reportlab",
        ]
    )
    assert rc2 == 0
    assert pdf_out.exists()
    payload2 = json.loads(capsys.readouterr().out)
    assert payload2["stamped"] is True
