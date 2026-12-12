#!/usr/bin/env python3
"""
Static Interactive "Exam-Trap Simulator" Generator (Zero-OPEX Web Compiler).

Compiles structured Q&A and exam-trap JSON into a single, standalone OLED
dark-mode HTML/CSS/JS application with countdown timers, side-by-side
right-vs-wrong rubric breakdowns, keyboard navigation, weak-spot retesting,
and client-side shareable PNG/text/hash scorecards.

Zero backend, zero external CDNs, deployable free on GitHub Pages or offline.
"""

from __future__ import annotations

import base64
import html
import json
import mimetypes
import os
import tempfile
from pathlib import Path
from typing import Any

from core.config import load_config


class SimulatorValidationError(ValueError):
    """Raised when an Exam-Trap Simulator JSON deck fails schema validation."""


def _safe_json_for_script(data: Any) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("</", "<\\/")
        .replace("<!--", "<\\!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _inline_image_data_uri(image_path: str, base_dir: Path | None) -> str | None:
    if not image_path:
        return None
    if image_path.startswith("data:image/"):
        return image_path
    candidate = Path(image_path)
    if not candidate.is_absolute() and base_dir is not None:
        candidate = (base_dir / candidate).resolve()
    if not candidate.exists() or not candidate.is_file():
        return None
    mime, _ = mimetypes.guess_type(str(candidate))
    mime = mime or "image/png"
    b64 = base64.b64encode(candidate.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def validate_simulator_deck(
    deck: dict[str, Any],
    *,
    default_time_sec: int = 45,
    inline_diagrams: bool = True,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate and normalize an Exam-Trap Simulator JSON deck."""
    if not isinstance(deck, dict):
        raise SimulatorValidationError("Deck root must be a JSON object.")

    title = str(deck.get("title") or "").strip()
    if not title:
        raise SimulatorValidationError("Deck requires a non-empty 'title'.")

    questions = deck.get("questions")
    if not isinstance(questions, list) or len(questions) == 0:
        raise SimulatorValidationError("Deck requires a non-empty 'questions' array.")

    deck_time = int(deck.get("default_time_sec") or default_time_sec)
    if deck_time < 5:
        raise SimulatorValidationError("'default_time_sec' must be at least 5 seconds.")

    normalized_questions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, q in enumerate(questions):
        if not isinstance(q, dict):
            raise SimulatorValidationError(f"Question #{idx + 1} must be an object.")
        qid = str(q.get("id") or f"q{idx + 1}").strip()
        if qid in seen_ids:
            raise SimulatorValidationError(f"Duplicate question id: '{qid}'.")
        seen_ids.add(qid)

        prompt = str(q.get("prompt") or "").strip()
        if not prompt:
            raise SimulatorValidationError(f"Question '{qid}' is missing 'prompt'.")

        options = q.get("options")
        if not isinstance(options, list) or len(options) < 2 or len(options) > 6:
            raise SimulatorValidationError(f"Question '{qid}' must have 2 to 6 'options'.")
        options_clean = [str(opt).strip() for opt in options]
        if any(not o for o in options_clean):
            raise SimulatorValidationError(f"Question '{qid}' contains an empty option.")

        if "correct_index" not in q or not isinstance(q["correct_index"], int):
            raise SimulatorValidationError(f"Question '{qid}' requires integer 'correct_index'.")
        correct_idx = q["correct_index"]
        if not (0 <= correct_idx < len(options_clean)):
            raise SimulatorValidationError(f"Question '{qid}' has out-of-range 'correct_index': {correct_idx}.")

        trap_idx = q.get("trap_option_index")
        if trap_idx is not None:
            if not isinstance(trap_idx, int) or not (0 <= trap_idx < len(options_clean)):
                raise SimulatorValidationError(f"Question '{qid}' has invalid 'trap_option_index': {trap_idx}.")
            if trap_idx == correct_idx:
                raise SimulatorValidationError(f"Question '{qid}': 'trap_option_index' cannot equal 'correct_index'.")

        time_sec = int(q.get("time_sec") or deck_time)
        marks = int(q.get("marks") or 1)
        trap_rate = q.get("trap_rate_pct")
        if trap_rate is not None:
            trap_rate = max(0, min(100, int(trap_rate)))

        raw_scheme = q.get("mark_scheme") or []
        mark_scheme: list[dict[str, str]] = []
        if isinstance(raw_scheme, list):
            for step in raw_scheme:
                if isinstance(step, dict):
                    mark_scheme.append(
                        {
                            "code": str(step.get("code") or "M1").strip(),
                            "step": str(step.get("step") or "").strip(),
                        }
                    )
                elif isinstance(step, str) and step.strip():
                    mark_scheme.append({"code": "M1", "step": step.strip()})

        diagram_src = None
        raw_diagram = q.get("diagram_path") or q.get("diagram")
        if isinstance(raw_diagram, str) and raw_diagram.strip():
            if inline_diagrams:
                diagram_src = _inline_image_data_uri(raw_diagram.strip(), base_dir) or raw_diagram.strip()
            else:
                diagram_src = raw_diagram.strip()

        normalized_questions.append(
            {
                "id": qid,
                "prompt": prompt,
                "code_snippet": str(q.get("code_snippet") or "").rstrip(),
                "options": options_clean,
                "correct_index": correct_idx,
                "trap_option_index": trap_idx,
                "trap_type": str(q.get("trap_type") or "Conceptual trap").strip(),
                "trap_rate_pct": trap_rate,
                "marks": max(1, marks),
                "year": str(q.get("year") or "").strip(),
                "time_sec": max(5, time_sec),
                "wrong_rubric": str(
                    q.get("wrong_rubric")
                    or "Most candidates jump straight to the surface cue without checking boundary conditions."
                ).strip(),
                "right_rubric": str(
                    q.get("right_rubric")
                    or "Verify the governing definition and constraints before selecting the final option."
                ).strip(),
                "mark_scheme": mark_scheme,
                "examiner_note": str(q.get("examiner_note") or "").strip(),
                "diagram_src": diagram_src,
                "diagram_caption": str(q.get("diagram_caption") or "").strip(),
            }
        )

    return {
        "title": title,
        "subject": str(deck.get("subject") or "General").strip(),
        "chapter": str(deck.get("chapter") or "").strip(),
        "description": str(deck.get("description") or "Timed exam-trap drill with examiner rubric comparison").strip(),
        "default_time_sec": deck_time,
        "questions": normalized_questions,
    }


def scaffold_traps_from_bundle(
    bundle: dict[str, Any],
    *,
    default_time_sec: int = 45,
) -> dict[str, Any]:
    """Create a starter Exam-Trap Simulator JSON deck from a Pillar-1 CorpusEngine context bundle."""
    chapter = bundle.get("chapter") or "Untitled Chapter"
    subject = bundle.get("subject") or "Exam Prep"
    errors = bundle.get("common_error_patterns") or []
    diagrams = bundle.get("matched_diagrams") or []

    questions: list[dict[str, Any]] = []
    for idx, err in enumerate(errors[:8]):
        trap_label = str(err.get("pattern_type") or "general_pitfall").replace("_", " ").capitalize()
        summary = str(err.get("summary") or "").strip()
        years = err.get("years") or []
        yr_str = str(years[-1]) if years else ""
        diag = diagrams[idx] if idx < len(diagrams) else None

        questions.append(
            {
                "id": f"trap_{idx + 1}",
                "prompt": f"Identify the examiner-approved approach to avoid this recurring error in {chapter}: {summary}",
                "options": [
                    "Apply the verified boundary/sign check and show each intermediate step explicitly",
                    "Skip the verification step and rely on the shortcut value directly",
                    "Substitute values without checking units or domain constraints",
                    "Assume standard conditions apply even when not stated in the stem",
                ],
                "correct_index": 0,
                "trap_option_index": 1,
                "trap_type": trap_label,
                "trap_rate_pct": 62,
                "marks": 3,
                "year": yr_str,
                "time_sec": default_time_sec,
                "wrong_rubric": summary or "Candidates skipped explicit verification and triggered the distractor.",
                "right_rubric": "State the governing condition, check signs/units, and justify the final step.",
                "mark_scheme": [
                    {"code": "M1", "step": "State the governing law or invariant clearly"},
                    {"code": "M1", "step": "Check signs, units, and boundary conditions"},
                    {"code": "A1", "step": "Conclude with the verified answer"},
                ],
                "examiner_note": f"Sourced from {err.get('source', 'corpus')} (p.{err.get('page', 1)}). Replace options with exam-specific stems.",
                "diagram_path": diag["image_path"] if diag else "",
                "diagram_caption": diag["caption"] if diag else "",
            }
        )

    if not questions:
        questions.append(
            {
                "id": "trap_1",
                "prompt": f"Starter question for {chapter}: replace with a past-paper stem from your corpus.",
                "options": [
                    "Verified examiner method",
                    "Common shortcut trap",
                    "Incomplete intermediate result",
                    "Inverted sign or unit error",
                ],
                "correct_index": 0,
                "trap_option_index": 1,
                "trap_type": "Conceptual trap",
                "marks": 2,
                "time_sec": default_time_sec,
                "wrong_rubric": "Document the common student misconception here.",
                "right_rubric": "Document the full-mark examiner derivation here.",
                "mark_scheme": [
                    {"code": "M1", "step": "Method mark step"},
                    {"code": "A1", "step": "Accuracy mark step"},
                ],
                "examiner_note": "Auto-scaffolded from OpenEdu corpus bundle.",
            }
        )

    return {
        "title": f"{chapter} — Exam-Trap Drill",
        "subject": subject,
        "chapter": chapter,
        "description": f"Auto-scaffolded from {len(errors)} examiner error patterns in OpenEdu corpus",
        "default_time_sec": default_time_sec,
        "questions": questions,
    }


def _build_html_document(deck: dict[str, Any], brand: dict[str, Any], links: dict[str, Any]) -> str:
    page_title = html.escape(f"{deck['title']} — {brand.get('name', 'OpenEdu')}")
    brand_name = html.escape(str(brand.get("name") or "OpenEdu"))
    brand_sub = html.escape(str(brand.get("subtitle") or "Open Education Initiative"))
    payload_json = _safe_json_for_script(
        {
            "deck": deck,
            "brand": {
                "name": str(brand.get("name") or "OpenEdu"),
                "subtitle": str(brand.get("subtitle") or "Open Education Initiative"),
                "youtube": str(links.get("youtube") or ""),
                "telegram": str(links.get("telegram") or ""),
            },
        }
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<title>{page_title}</title>
<style>
:root {{
  --bg-void: #000000;
  --bg-surface: #0e0e10;
  --bg-raised: #17171a;
  --bg-hover: #1f1f23;
  --border: rgba(237, 237, 237, 0.09);
  --border-strong: rgba(237, 237, 237, 0.16);
  --text-primary: #ededed;
  --text-secondary: #a1a1a6;
  --text-muted: #85858b;
  --accent: #38bdf8;
  --accent-dim: rgba(56, 189, 248, 0.12);
  --pass: #4cc38a;
  --pass-bg: rgba(76, 195, 138, 0.08);
  --pass-border: rgba(76, 195, 138, 0.34);
  --trap: #e5484d;
  --trap-bg: rgba(229, 72, 77, 0.09);
  --trap-border: rgba(229, 72, 77, 0.36);
  --warn: #e5a93c;
  --warn-bg: rgba(229, 169, 60, 0.10);
  --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  --font-mono: ui-monospace, "SF Mono", "JetBrains Mono", Menlo, Consolas, monospace;
  --ease: cubic-bezier(0.22, 1, 0.36, 1);
}}

*, *::before, *::after {{ box-sizing: border-box; }}

html, body {{
  margin: 0;
  padding: 0;
  min-height: 100%;
  background: var(--bg-void);
  color: var(--text-primary);
  font-family: var(--font-sans);
  font-size: 15px;
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
}}

button {{
  font-family: inherit;
  font-size: inherit;
  color: inherit;
  background: none;
  border: 0;
  cursor: pointer;
}}

button:focus-visible, [tabindex]:focus-visible {{
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}}

.mono {{
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
}}

/* Top Bar */
.topbar {{
  position: sticky;
  top: 0;
  z-index: 20;
  height: 56px;
  background: rgba(0, 0, 0, 0.92);
  backdrop-filter: blur(8px);
  border-bottom: 1px solid var(--border);
}}

.topbar-inner {{
  max-width: 1240px;
  height: 100%;
  margin: 0 auto;
  padding: 0 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}}

.brand {{
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}}

.brand-mark {{
  width: 24px;
  height: 24px;
  border-radius: 6px;
  background: var(--bg-raised);
  border: 1px solid var(--border-strong);
  display: grid;
  place-items: center;
  flex-shrink: 0;
  color: var(--accent);
}}

.brand-title {{
  font-size: 15px;
  font-weight: 500;
  color: var(--text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}

.brand-sep {{
  color: var(--text-muted);
  margin: 0 4px;
}}

.brand-deck {{
  color: var(--text-secondary);
  font-weight: 400;
}}

.topbar-controls {{
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}}

.timer-readout {{
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 36px;
  padding: 0 12px;
  border-radius: 8px;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  font-size: 14px;
  color: var(--text-primary);
  transition: border-color 140ms var(--ease), color 140ms var(--ease), background-color 140ms var(--ease);
}}

.timer-readout.is-warn {{
  color: var(--warn);
  border-color: rgba(229, 169, 60, 0.36);
  background: var(--warn-bg);
}}

.timer-readout.is-expired {{
  color: var(--trap);
  border-color: var(--trap-border);
  background: var(--trap-bg);
}}

.progress-track {{
  height: 2px;
  width: 100%;
  background: var(--bg-raised);
  overflow: hidden;
}}

.progress-fill {{
  height: 100%;
  background: var(--accent);
  transform-origin: left center;
  transform: scaleX(0);
  transition: transform 240ms var(--ease);
}}

/* App Shell */
.shell {{
  max-width: 1240px;
  margin: 0 auto;
  padding: 24px;
  display: grid;
  grid-template-columns: 248px minmax(0, 1fr);
  gap: 24px;
  align-items: start;
}}

/* Left Question Ledger Sidebar */
.ledger {{
  position: sticky;
  top: 80px;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}}

.ledger-head {{
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border);
}}

.ledger-subject {{
  font-size: 12px;
  color: var(--text-muted);
}}

.ledger-name {{
  font-size: 14px;
  font-weight: 500;
  color: var(--text-primary);
}}

.ledger-meta-row {{
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--text-secondary);
}}

.ledger-list {{
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 52vh;
  overflow-y: auto;
}}

.ledger-item {{
  height: 36px;
  padding: 0 12px;
  border-radius: 8px;
  display: grid;
  grid-template-columns: 24px 1fr auto;
  align-items: center;
  gap: 8px;
  text-align: left;
  font-size: 13px;
  color: var(--text-secondary);
  border: 1px solid transparent;
  transition: background-color 140ms var(--ease), border-color 140ms var(--ease), color 140ms var(--ease);
}}

.ledger-item:hover {{
  background: var(--bg-raised);
  color: var(--text-primary);
}}

.ledger-item.is-active {{
  background: var(--bg-raised);
  border-color: var(--border-strong);
  color: var(--text-primary);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08);
}}

.ledger-idx {{
  font-size: 12px;
  color: var(--text-muted);
}}

.ledger-label {{
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}

.status-dot {{
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: rgba(237, 237, 237, 0.16);
}}

.status-dot.pass {{ background: var(--pass); }}
.status-dot.trap {{ background: var(--trap); }}
.status-dot.flag {{ background: var(--warn); }}

.ledger-shortcuts {{
  padding-top: 12px;
  border-top: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 12px;
  color: var(--text-muted);
}}

.shortcut-row {{
  display: flex;
  align-items: center;
  justify-content: space-between;
}}

.keycap {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 24px;
  height: 24px;
  padding: 0 6px;
  border-radius: 6px;
  background: var(--bg-raised);
  border: 1px solid var(--border-strong);
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1;
}}

/* Main Workspace */
.stage {{
  display: flex;
  flex-direction: column;
  gap: 20px;
  min-width: 0;
}}

.card {{
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 24px;
}}

.q-meta {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 16px;
}}

.q-tags {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}}

.meta-chip {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border-radius: 6px;
  background: var(--bg-raised);
  border: 1px solid var(--border);
  font-size: 12px;
  color: var(--text-secondary);
}}

.meta-chip.accent {{
  color: var(--accent);
  border-color: rgba(56, 189, 248, 0.25);
  background: var(--accent-dim);
}}

.q-prompt {{
  margin: 0 0 20px 0;
  font-size: 18px;
  font-weight: 500;
  line-height: 1.48;
  color: var(--text-primary);
}}

.q-code {{
  margin: 0 0 20px 0;
  padding: 16px;
  border-radius: 10px;
  background: var(--bg-void);
  border: 1px solid var(--border);
  font-family: var(--font-mono);
  font-size: 13px;
  line-height: 1.55;
  color: var(--text-primary);
  overflow-x: auto;
  white-space: pre;
}}

.q-diagram {{
  margin: 0 0 20px 0;
  padding: 12px;
  border-radius: 12px;
  background: var(--bg-void);
  border: 1px solid var(--border);
}}

.q-diagram img {{
  display: block;
  max-width: 100%;
  max-height: 320px;
  margin: 0 auto;
  border-radius: 6px;
}}

.q-diagram figcaption {{
  margin-top: 8px;
  font-size: 12px;
  color: var(--text-muted);
  text-align: center;
}}

/* Option Rows (nested radius: 16 - 8 = 8px) */
.options-list {{
  display: flex;
  flex-direction: column;
  gap: 8px;
}}

.option-btn {{
  width: 100%;
  min-height: 52px;
  padding: 12px 16px;
  border-radius: 8px;
  background: var(--bg-raised);
  border: 1px solid var(--border);
  display: grid;
  grid-template-columns: 28px 1fr auto;
  align-items: center;
  gap: 12px;
  text-align: left;
  transition: background-color 140ms var(--ease), border-color 140ms var(--ease), transform 120ms var(--ease);
}}

.option-btn:hover:not(:disabled) {{
  background: var(--bg-hover);
  border-color: var(--border-strong);
}}

.option-btn:active:not(:disabled) {{
  transform: scale(0.99);
}}

.option-btn:disabled {{
  cursor: default;
}}

.option-btn.is-selected {{
  border-color: var(--accent);
  background: rgba(56, 189, 248, 0.08);
}}

.option-btn.is-selected .keycap {{
  border-color: var(--accent);
  color: var(--accent);
}}

.option-btn.is-correct {{
  border-color: var(--pass-border);
  background: var(--pass-bg);
}}

.option-btn.is-correct .keycap {{
  border-color: var(--pass-border);
  color: var(--pass);
}}

.option-btn.is-wrong {{
  border-color: var(--trap-border);
  background: var(--trap-bg);
}}

.option-btn.is-wrong .keycap {{
  border-color: var(--trap-border);
  color: var(--trap);
}}

.option-text {{
  font-size: 15px;
  color: var(--text-primary);
  line-height: 1.45;
}}

.option-badge {{
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--text-muted);
  white-space: nowrap;
}}

.option-badge.pass {{ color: var(--pass); }}
.option-badge.trap {{ color: var(--trap); }}

/* Action Row */
.action-bar {{
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}}

.btn-group {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}}

.btn {{
  height: 40px;
  padding: 0 16px;
  border-radius: 8px;
  font-size: 14px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  transition: background-color 140ms var(--ease), border-color 140ms var(--ease), opacity 140ms var(--ease), transform 120ms var(--ease);
}}

.btn:active:not(:disabled) {{
  transform: scale(0.98);
}}

.btn:disabled {{
  opacity: 0.4;
  cursor: not-allowed;
}}

.btn-sm {{
  height: 36px;
  padding: 0 12px;
  font-size: 13px;
}}

.btn-primary {{
  background: var(--text-primary);
  color: #0e0e10;
}}

.btn-primary:hover:not(:disabled) {{
  background: #ffffff;
}}

.btn-secondary {{
  background: var(--bg-raised);
  color: var(--text-primary);
  border: 1px solid var(--border-strong);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08);
}}

.btn-secondary:hover:not(:disabled) {{
  background: var(--bg-hover);
}}

.btn-ghost {{
  color: var(--text-secondary);
}}

.btn-ghost:hover:not(:disabled) {{
  color: var(--text-primary);
  background: var(--bg-raised);
}}

/* Signature Moment: Rubric Autopsy Split */
.rubric-panel {{
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 24px;
  animation: fadeRise 260ms var(--ease) both;
}}

@keyframes fadeRise {{
  from {{ opacity: 0; transform: translateY(8px); }}
  to {{ opacity: 1; transform: translateY(0); }}
}}

.rubric-verdict {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 16px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--border);
}}

.verdict-title {{
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 16px;
  font-weight: 500;
}}

.verdict-title.pass {{ color: var(--pass); }}
.verdict-title.trap {{ color: var(--trap); }}
.verdict-title.warn {{ color: var(--warn); }}

.rubric-split {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}}

.rubric-col {{
  border-radius: 12px;
  padding: 16px;
  border: 1px solid var(--border);
  background: var(--bg-raised);
  display: flex;
  flex-direction: column;
  gap: 12px;
}}

.rubric-col.wrong {{
  background: var(--trap-bg);
  border-color: var(--trap-border);
}}

.rubric-col.right {{
  background: var(--pass-bg);
  border-color: var(--pass-border);
}}

.rubric-col-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
  font-weight: 500;
}}

.rubric-col.wrong .rubric-col-head {{ color: var(--trap); }}
.rubric-col.right .rubric-col-head {{ color: var(--pass); }}

.rubric-body {{
  margin: 0;
  font-size: 14px;
  color: var(--text-primary);
  line-height: 1.55;
}}

.scheme-list {{
  list-style: none;
  margin: 4px 0 0 0;
  padding: 12px 0 0 0;
  border-top: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 8px;
}}

.scheme-row {{
  display: grid;
  grid-template-columns: 44px 1fr;
  gap: 8px;
  align-items: baseline;
  font-size: 13px;
  color: var(--text-secondary);
}}

.mark-stamp {{
  display: inline-flex;
  justify-content: center;
  padding: 2px 6px;
  border-radius: 4px;
  background: rgba(76, 195, 138, 0.14);
  border: 1px solid var(--pass-border);
  color: var(--pass);
  font-family: var(--font-mono);
  font-size: 12px;
}}

.examiner-note {{
  margin-top: 16px;
  padding: 12px 16px;
  border-radius: 10px;
  background: var(--bg-raised);
  border: 1px solid var(--border);
  font-size: 13px;
  color: var(--text-secondary);
}}

.examiner-note strong {{
  color: var(--text-primary);
  font-weight: 500;
}}

/* Scorecard View */
.score-grid {{
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 20px;
}}

.stat-card {{
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 20px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}}

.stat-label {{
  font-size: 12px;
  color: var(--text-muted);
}}

.stat-figure {{
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
  font-size: 28px;
  font-weight: 500;
  line-height: 1;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}}

.stat-figure.accent {{ color: var(--accent); }}
.stat-figure.pass {{ color: var(--pass); }}
.stat-figure.trap {{ color: var(--trap); }}

.stat-sub {{
  font-size: 12px;
  color: var(--text-secondary);
}}

.score-split {{
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr);
  gap: 20px;
}}

.bar-list {{
  display: flex;
  flex-direction: column;
  gap: 12px;
}}

.bar-row {{
  display: flex;
  flex-direction: column;
  gap: 6px;
}}

.bar-meta {{
  display: flex;
  justify-content: space-between;
  font-size: 13px;
  color: var(--text-secondary);
}}

.bar-track {{
  height: 8px;
  border-radius: 4px;
  background: var(--bg-raised);
  overflow: hidden;
}}

.bar-fill {{
  height: 100%;
  border-radius: 4px;
  background: var(--accent);
}}

.bar-fill.pass {{ background: var(--pass); }}
.bar-fill.trap {{ background: var(--trap); }}

.canvas-preview {{
  width: 100%;
  height: auto;
  border-radius: 10px;
  border: 1px solid var(--border);
  display: block;
}}

.toast {{
  position: fixed;
  bottom: 24px;
  right: 24px;
  padding: 10px 16px;
  border-radius: 8px;
  background: var(--bg-raised);
  border: 1px solid var(--border-strong);
  color: var(--text-primary);
  font-size: 13px;
  opacity: 0;
  transform: translateY(8px);
  pointer-events: none;
  transition: opacity 160ms var(--ease), transform 160ms var(--ease);
}}

.toast.is-visible {{
  opacity: 1;
  transform: translateY(0);
}}

.hidden {{ display: none !important; }}

@media (max-width: 860px) {{
  .topbar-inner {{
    padding: 0 16px;
    gap: 8px;
  }}
  .topbar-controls {{
    gap: 8px;
  }}
  .timer-readout {{
    padding: 0 10px;
    font-size: 13px;
  }}
  .shell {{
    grid-template-columns: minmax(0, 1fr);
    padding: 16px;
    gap: 16px;
  }}
  .card, .rubric-panel {{
    padding: 16px;
    min-width: 0;
  }}
  .ledger {{
    position: static;
    order: 2;
    min-width: 0;
  }}
  .ledger-shortcuts {{ display: none; }}
  .rubric-split, .score-split {{
    grid-template-columns: minmax(0, 1fr);
  }}
  .score-grid {{
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }}
  .brand-deck, .brand-sep {{ display: none; }}
}}

@media (prefers-reduced-motion: reduce) {{
  *, *::before, *::after {{
    animation-duration: 0.01ms !important;
    transition-duration: 0.01ms !important;
  }}
}}
</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      <div class="brand-mark" aria-hidden="true">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2L2 7l10 5 10-5-10-5z"/><path d="M2 17l10 5 10-5"/><path d="M2 12l10 5 10-5"/></svg>
      </div>
      <span class="brand-title">{brand_name}<span class="brand-sep">/</span><span class="brand-deck" id="topDeckTitle"></span></span>
    </div>
    <div class="topbar-controls">
      <button type="button" class="timer-readout mono" id="timerBtn" title="Pause or resume timer" aria-live="off">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>
        <span id="timerText">00:00</span>
      </button>
      <button type="button" class="btn btn-secondary btn-sm" id="finishBtn">Finish session</button>
    </div>
  </div>
  <div class="progress-track"><div class="progress-fill" id="progressFill"></div></div>
</header>

<main class="shell">
  <aside class="ledger" aria-label="Question ledger">
    <div class="ledger-head">
      <span class="ledger-subject" id="ledgerSubject"></span>
      <span class="ledger-name" id="ledgerTitle"></span>
      <div class="ledger-meta-row mono">
        <span id="ledgerProgress">0 / 0 answered</span>
        <span id="ledgerMarks">0 marks</span>
      </div>
    </div>
    <div class="ledger-list" id="ledgerList" role="list"></div>
    <div class="ledger-shortcuts" aria-hidden="true">
      <div class="shortcut-row"><span>Select option</span><span><span class="keycap">A</span> <span class="keycap">D</span></span></div>
      <div class="shortcut-row"><span>Lock or continue</span><span class="keycap">Enter</span></div>
      <div class="shortcut-row"><span>Flag and skip</span><span class="keycap">S</span></div>
    </div>
  </aside>

  <section class="stage" id="quizView" aria-live="polite">
    <article class="card">
      <div class="q-meta">
        <div class="q-tags" id="qTags"></div>
        <span class="mono" style="font-size:12px;color:var(--text-muted);" id="qCounter"></span>
      </div>
      <h1 class="q-prompt" id="qPrompt"></h1>
      <pre class="q-code hidden" id="qCode"></pre>
      <figure class="q-diagram hidden" id="qDiagram">
        <img id="qDiagramImg" alt="Question diagram">
        <figcaption id="qDiagramCap"></figcaption>
      </figure>
      <div class="options-list" id="optionsList" role="radiogroup" aria-label="Answer choices"></div>
      <div class="action-bar">
        <div class="btn-group">
          <button type="button" class="btn btn-ghost btn-sm" id="prevBtn">Previous</button>
          <button type="button" class="btn btn-ghost btn-sm" id="skipBtn">Flag and skip</button>
        </div>
        <div class="btn-group">
          <button type="button" class="btn btn-secondary btn-sm" id="revealBtn">Reveal rubric</button>
          <button type="button" class="btn btn-primary" id="lockBtn">Lock answer</button>
          <button type="button" class="btn btn-primary hidden" id="nextBtn">Next question</button>
        </div>
      </div>
    </article>

    <section class="rubric-panel hidden" id="rubricPanel" aria-label="Rubric comparison">
      <div class="rubric-verdict">
        <div class="verdict-title" id="verdictTitle"></div>
        <span class="mono" style="font-size:12px;color:var(--text-muted);" id="verdictMeta"></span>
      </div>
      <div class="rubric-split">
        <div class="rubric-col wrong">
          <div class="rubric-col-head">
            <span>Trap / wrong rubric</span>
            <span class="mono" id="trapRateMeta"></span>
          </div>
          <p class="rubric-body" id="wrongRubricText"></p>
        </div>
        <div class="rubric-col right">
          <div class="rubric-col-head">
            <span>Model examiner rubric</span>
            <span class="mono" id="fullMarksMeta"></span>
          </div>
          <p class="rubric-body" id="rightRubricText"></p>
          <ul class="scheme-list" id="markSchemeList"></ul>
        </div>
      </div>
      <div class="examiner-note hidden" id="examinerNote"></div>
    </section>
  </section>

  <section class="stage hidden" id="scoreView" aria-label="Session scorecard">
    <div class="card" style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:16px;">
      <div>
        <div style="font-size:12px;color:var(--text-muted);margin-bottom:4px;" id="scoreSubtitle">{brand_sub}</div>
        <h2 style="margin:0;font-size:24px;font-weight:500;letter-spacing:-0.02em;" id="scoreHeading">Session scorecard</h2>
      </div>
      <div class="btn-group">
        <button type="button" class="btn btn-secondary btn-sm hidden" id="retestTrapsBtn">Retest missed traps</button>
        <button type="button" class="btn btn-primary btn-sm" id="restartBtn">Restart full deck</button>
      </div>
    </div>

    <div class="score-grid" id="scoreStats"></div>

    <div class="score-split">
      <div class="card">
        <div style="display:flex;justify-content:space-between;align-items:baseline;margin-bottom:16px;">
          <h3 style="margin:0;font-size:15px;font-weight:500;">Trap category immunity</h3>
          <span class="mono" style="font-size:12px;color:var(--text-muted);">Dodged vs triggered</span>
        </div>
        <div class="bar-list" id="categoryBars"></div>
      </div>

      <div class="card" style="display:flex;flex-direction:column;gap:12px;">
        <div style="display:flex;justify-content:space-between;align-items:baseline;">
          <h3 style="margin:0;font-size:15px;font-weight:500;">Shareable scorecard</h3>
          <span class="mono" style="font-size:12px;color:var(--text-muted);">Local PNG</span>
        </div>
        <canvas id="scoreCanvas" class="canvas-preview" width="960" height="540"></canvas>
        <div class="btn-group" style="flex-wrap:wrap;">
          <button type="button" class="btn btn-primary btn-sm" id="downloadPngBtn">Download PNG</button>
          <button type="button" class="btn btn-secondary btn-sm" id="copySummaryBtn">Copy summary</button>
          <button type="button" class="btn btn-secondary btn-sm" id="copyLinkBtn">Copy result link</button>
        </div>
      </div>
    </div>
  </section>
</main>

<div class="toast" id="toast" role="status" aria-live="polite"></div>

<script id="openedu-payload" type="application/json">{payload_json}</script>
<script>
(() => {{
  "use strict";
  const PAYLOAD = JSON.parse(document.getElementById("openedu-payload").textContent);
  const DECK = PAYLOAD.deck;
  const BRAND = PAYLOAD.brand;
  const KEYS = ["A", "B", "C", "D", "E", "F"];
  const STORAGE_KEY = "openedu_sim_v2_" + DECK.title.toLowerCase().replace(/[^a-z0-9]+/g, "_");

  let activeQuestions = DECK.questions.slice();
  let currentIdx = 0;
  let responses = {{}};
  let selectedChoice = null;
  let timeLeft = 0;
  let timerPaused = false;
  let timerHandle = null;
  let qStartedAt = Date.now();
  let isScoreView = false;

  const $ = (id) => document.getElementById(id);

  function showToast(msg) {{
    const el = $("toast");
    el.textContent = msg;
    el.classList.add("is-visible");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.remove("is-visible"), 2200);
  }}

  function fmtTime(sec) {{
    const s = Math.max(0, Math.floor(sec));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return String(m).padStart(2, "0") + ":" + String(r).padStart(2, "0");
  }}

  function stopTimer() {{
    if (timerHandle) {{
      clearInterval(timerHandle);
      timerHandle = null;
    }}
  }}

  function updateTimerDisplay() {{
    const btn = $("timerBtn");
    $("timerText").textContent = timerPaused ? fmtTime(timeLeft) + " paused" : fmtTime(timeLeft);
    btn.classList.remove("is-warn", "is-expired");
    if (timeLeft <= 0) {{
      btn.classList.add("is-expired");
    }} else if (timeLeft <= 10) {{
      btn.classList.add("is-warn");
    }}
  }}

  function startTimer(seconds) {{
    stopTimer();
    timeLeft = seconds;
    timerPaused = false;
    qStartedAt = Date.now();
    updateTimerDisplay();
    timerHandle = setInterval(() => {{
      if (timerPaused || isScoreView) return;
      timeLeft -= 1;
      updateTimerDisplay();
      if (timeLeft <= 0) {{
        stopTimer();
        lockAnswer(true);
      }}
    }}, 1000);
  }}

  function renderLedger() {{
    const list = $("ledgerList");
    list.textContent = "";
    let answered = 0;
    let totalMarks = 0;
    activeQuestions.forEach((q, idx) => {{
      totalMarks += q.marks;
      const resp = responses[q.id];
      if (resp && resp.locked) answered += 1;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "ledger-item" + (idx === currentIdx && !isScoreView ? " is-active" : "");
      btn.setAttribute("role", "listitem");

      const num = document.createElement("span");
      num.className = "ledger-idx mono";
      num.textContent = String(idx + 1).padStart(2, "0");

      const lbl = document.createElement("span");
      lbl.className = "ledger-label";
      lbl.textContent = q.trap_type;

      const dot = document.createElement("span");
      dot.className = "status-dot";
      if (resp && resp.locked) {{
        dot.classList.add(resp.correct ? "pass" : "trap");
      }} else if (resp && resp.flagged) {{
        dot.classList.add("flag");
      }}

      btn.append(num, lbl, dot);
      btn.addEventListener("click", () => {{
        if (isScoreView) {{
          isScoreView = false;
          $("scoreView").classList.add("hidden");
          $("quizView").classList.remove("hidden");
        }}
        goToQuestion(idx);
      }});
      list.appendChild(btn);
    }});

    $("ledgerProgress").textContent = answered + " / " + activeQuestions.length + " answered";
    $("ledgerMarks").textContent = totalMarks + " marks";
    const ratio = activeQuestions.length ? answered / activeQuestions.length : 0;
    $("progressFill").style.transform = "scaleX(" + ratio.toFixed(4) + ")";
  }}

  function renderQuestion() {{
    const q = activeQuestions[currentIdx];
    const resp = responses[q.id];
    selectedChoice = resp && resp.choice !== undefined ? resp.choice : null;

    $("qCounter").textContent = "Question " + (currentIdx + 1) + " of " + activeQuestions.length;

    const tagsEl = $("qTags");
    tagsEl.textContent = "";
    const addChip = (text, cls) => {{
      const span = document.createElement("span");
      span.className = "meta-chip" + (cls ? " " + cls : "");
      span.textContent = text;
      tagsEl.appendChild(span);
    }};
    addChip(q.trap_type, "accent");
    addChip(q.marks + (q.marks === 1 ? " mark" : " marks"), "mono");
    if (q.year) addChip(q.year + " paper", "mono");

    $("qPrompt").textContent = q.prompt;

    if (q.code_snippet) {{
      $("qCode").textContent = q.code_snippet;
      $("qCode").classList.remove("hidden");
    }} else {{
      $("qCode").classList.add("hidden");
    }}

    if (q.diagram_src) {{
      $("qDiagramImg").src = q.diagram_src;
      $("qDiagramCap").textContent = q.diagram_caption || "Reference diagram";
      $("qDiagram").classList.remove("hidden");
    }} else {{
      $("qDiagram").classList.add("hidden");
    }}

    const optList = $("optionsList");
    optList.textContent = "";
    q.options.forEach((optText, i) => {{
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "option-btn";
      btn.setAttribute("role", "radio");
      btn.setAttribute("aria-checked", String(selectedChoice === i));

      const kcap = document.createElement("span");
      kcap.className = "keycap";
      kcap.textContent = KEYS[i] || String(i + 1);

      const txt = document.createElement("span");
      txt.className = "option-text";
      txt.textContent = optText;

      const badge = document.createElement("span");
      badge.className = "option-badge";

      if (resp && resp.locked) {{
        btn.disabled = true;
        if (i === q.correct_index) {{
          btn.classList.add("is-correct");
          badge.classList.add("pass");
          badge.textContent = "Full marks";
        }} else if (i === resp.choice) {{
          btn.classList.add("is-wrong");
          badge.classList.add("trap");
          badge.textContent = i === q.trap_option_index ? "Exam trap hit" : "Selected";
        }} else if (i === q.trap_option_index) {{
          badge.classList.add("trap");
          badge.textContent = "Common trap";
        }}
      }} else if (selectedChoice === i) {{
        btn.classList.add("is-selected");
      }}

      btn.append(kcap, txt, badge);
      btn.addEventListener("click", () => {{
        if (resp && resp.locked) return;
        selectedChoice = i;
        renderQuestionOptionsOnly();
      }});
      optList.appendChild(btn);
    }});

    $("prevBtn").disabled = currentIdx === 0;
    const isLocked = Boolean(resp && resp.locked);
    $("lockBtn").classList.toggle("hidden", isLocked);
    $("revealBtn").classList.toggle("hidden", isLocked);
    $("skipBtn").classList.toggle("hidden", isLocked);
    $("nextBtn").classList.toggle("hidden", !isLocked);
    $("nextBtn").textContent = currentIdx === activeQuestions.length - 1 ? "View scorecard" : "Next question";

    if (isLocked) {{
      stopTimer();
      timeLeft = resp.remainingSec ?? 0;
      updateTimerDisplay();
      renderRubric(q, resp);
    }} else {{
      $("rubricPanel").classList.add("hidden");
      startTimer(q.time_sec);
    }}

    renderLedger();
  }}

  function renderQuestionOptionsOnly() {{
    const buttons = $("optionsList").querySelectorAll(".option-btn");
    buttons.forEach((btn, i) => {{
      const sel = i === selectedChoice;
      btn.classList.toggle("is-selected", sel);
      btn.setAttribute("aria-checked", String(sel));
    }});
  }}

  function renderRubric(q, resp) {{
    const panel = $("rubricPanel");
    panel.classList.remove("hidden");

    const vTitle = $("verdictTitle");
    vTitle.className = "verdict-title";
    if (resp.correct) {{
      vTitle.classList.add("pass");
      vTitle.textContent = "Trap dodged — full marks earned";
    }} else if (resp.timedOut) {{
      vTitle.classList.add("warn");
      vTitle.textContent = "Timer expired before answer lock";
    }} else if (resp.revealedOnly) {{
      vTitle.classList.add("warn");
      vTitle.textContent = "Rubric revealed for study review";
    }} else if (resp.hitTrap) {{
      vTitle.classList.add("trap");
      vTitle.textContent = "Exam trap triggered";
    }} else {{
      vTitle.classList.add("trap");
      vTitle.textContent = "Incorrect choice — compare rubric steps";
    }}

    $("verdictMeta").textContent = (resp.correct ? q.marks : 0) + " / " + q.marks + " marks  ·  " + resp.elapsedSec + "s";
    $("trapRateMeta").textContent = q.trap_rate_pct != null ? q.trap_rate_pct + "% fall here" : "Common error";
    $("fullMarksMeta").textContent = q.marks + (q.marks === 1 ? " mark" : " marks");
    $("wrongRubricText").textContent = q.wrong_rubric;
    $("rightRubricText").textContent = q.right_rubric;

    const schemeEl = $("markSchemeList");
    schemeEl.textContent = "";
    if (q.mark_scheme && q.mark_scheme.length) {{
      schemeEl.classList.remove("hidden");
      q.mark_scheme.forEach((step) => {{
        const li = document.createElement("li");
        li.className = "scheme-row";
        const code = document.createElement("span");
        code.className = "mark-stamp";
        code.textContent = step.code;
        const text = document.createElement("span");
        text.textContent = step.step;
        li.append(code, text);
        schemeEl.appendChild(li);
      }});
    }} else {{
      schemeEl.classList.add("hidden");
    }}

    const noteEl = $("examinerNote");
    if (q.examiner_note) {{
      noteEl.textContent = "";
      const strong = document.createElement("strong");
      strong.textContent = "Examiner note: ";
      noteEl.append(strong, document.createTextNode(q.examiner_note));
      noteEl.classList.remove("hidden");
    }} else {{
      noteEl.classList.add("hidden");
    }}
  }}

  function lockAnswer(timedOut = false, revealedOnly = false) {{
    const q = activeQuestions[currentIdx];
    if (responses[q.id] && responses[q.id].locked) return;
    if (!timedOut && !revealedOnly && selectedChoice === null) {{
      showToast("Select an option before locking your answer");
      return;
    }}
    stopTimer();
    const elapsedSec = Math.max(1, Math.min(q.time_sec, Math.round((Date.now() - qStartedAt) / 1000)));
    const correct = !timedOut && !revealedOnly && selectedChoice === q.correct_index;
    const hitTrap = !correct && selectedChoice !== null && selectedChoice === q.trap_option_index;
    responses[q.id] = {{
      locked: true,
      choice: selectedChoice,
      correct,
      hitTrap,
      timedOut,
      revealedOnly,
      elapsedSec,
      remainingSec: timeLeft,
    }};
    renderQuestion();
  }}

  function goToQuestion(idx) {{
    currentIdx = Math.max(0, Math.min(activeQuestions.length - 1, idx));
    renderQuestion();
  }}

  function computeMetrics() {{
    let correctCount = 0;
    let trapsHit = 0;
    let trapsDodged = 0;
    let earnedMarks = 0;
    let totalMarks = 0;
    let totalTime = 0;
    let answeredCount = 0;
    const categories = {{}};
    const missedIds = [];

    activeQuestions.forEach((q) => {{
      totalMarks += q.marks;
      const resp = responses[q.id];
      const cat = q.trap_type;
      if (!categories[cat]) categories[cat] = {{ total: 0, passed: 0, trapped: 0 }};
      categories[cat].total += 1;

      if (resp && resp.locked) {{
        answeredCount += 1;
        totalTime += resp.elapsedSec;
        if (resp.correct) {{
          correctCount += 1;
          trapsDodged += 1;
          earnedMarks += q.marks;
          categories[cat].passed += 1;
        }} else {{
          missedIds.push(q.id);
          if (resp.hitTrap) {{
            trapsHit += 1;
            categories[cat].trapped += 1;
          }}
        }}
      }} else {{
        missedIds.push(q.id);
      }}
    }});

    const total = activeQuestions.length || 1;
    const accuracyPct = Math.round((correctCount / total) * 100);
    const immunityPct = Math.round(((total - trapsHit) / total) * 100);
    const avgSec = answeredCount ? Math.round(totalTime / answeredCount) : 0;
    return {{
      correctCount,
      total: activeQuestions.length,
      trapsHit,
      trapsDodged,
      earnedMarks,
      totalMarks,
      accuracyPct,
      immunityPct,
      avgSec,
      categories,
      missedIds,
    }};
  }}

  function saveHistory(metrics) {{
    try {{
      const prev = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null") || {{ attempts: 0, bestPct: 0 }};
      prev.attempts += 1;
      prev.bestPct = Math.max(prev.bestPct, metrics.accuracyPct);
      prev.lastAt = new Date().toISOString();
      localStorage.setItem(STORAGE_KEY, JSON.stringify(prev));
      return prev;
    }} catch (_) {{
      return null;
    }}
  }}

  function drawScoreCanvas(metrics) {{
    const canvas = $("scoreCanvas");
    const ctx = canvas.getContext("2d");
    const W = canvas.width;
    const H = canvas.height;

    ctx.fillStyle = "#000000";
    ctx.fillRect(0, 0, W, H);

    ctx.fillStyle = "#0e0e10";
    ctx.strokeStyle = "rgba(237,237,237,0.14)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.roundRect(28, 28, W - 56, H - 56, 20);
    ctx.fill();
    ctx.stroke();

    ctx.fillStyle = "#38bdf8";
    ctx.fillRect(60, 64, 48, 4);

    ctx.fillStyle = "#a1a1a6";
    ctx.font = "500 18px -apple-system, BlinkMacSystemFont, sans-serif";
    ctx.fillText(BRAND.name + "  ·  " + DECK.subject, 60, 102);

    ctx.fillStyle = "#ededed";
    ctx.font = "500 28px -apple-system, BlinkMacSystemFont, sans-serif";
    const safeTitle = DECK.title.length > 52 ? DECK.title.slice(0, 51).replace(/\\s+\\S*$/, "") + "…" : DECK.title;
    ctx.fillText(safeTitle, 60, 148);

    const tiles = [
      {{ label: "Accuracy", value: metrics.accuracyPct + "%", color: "#ededed" }},
      {{ label: "Trap immunity", value: metrics.immunityPct + "%", color: "#4cc38a" }},
      {{ label: "Marks", value: metrics.earnedMarks + "/" + metrics.totalMarks, color: "#38bdf8" }},
      {{ label: "Avg pace", value: metrics.avgSec + "s", color: "#ededed" }},
    ];

    tiles.forEach((t, i) => {{
      const x = 60 + i * 212;
      const y = 196;
      ctx.fillStyle = "#17171a";
      ctx.strokeStyle = "rgba(237,237,237,0.09)";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.roundRect(x, y, 196, 128, 12);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = "#85858b";
      ctx.font = "400 16px -apple-system, BlinkMacSystemFont, sans-serif";
      ctx.fillText(t.label, x + 20, y + 36);

      ctx.fillStyle = t.color;
      ctx.font = "500 42px ui-monospace, SFMono-Regular, Menlo, monospace";
      ctx.fillText(t.value, x + 20, y + 96);
    }});

    ctx.fillStyle = "#85858b";
    ctx.font = "400 16px ui-monospace, SFMono-Regular, Menlo, monospace";
    ctx.fillText(
      "Questions: " + metrics.correctCount + "/" + metrics.total + " correct  ·  Traps triggered: " + metrics.trapsHit,
      60,
      384
    );

    ctx.strokeStyle = "rgba(237,237,237,0.09)";
    ctx.beginPath();
    ctx.moveTo(60, 424);
    ctx.lineTo(W - 60, 424);
    ctx.stroke();

    ctx.fillStyle = "#a1a1a6";
    ctx.font = "400 16px -apple-system, BlinkMacSystemFont, sans-serif";
    ctx.fillText(BRAND.subtitle + "  ·  Zero-OPEX Exam-Trap Simulator", 60, 466);
  }}

  function showScorecard(sharedReceipt = null) {{
    stopTimer();
    isScoreView = true;
    $("quizView").classList.add("hidden");
    $("scoreView").classList.remove("hidden");

    const metrics = sharedReceipt || computeMetrics();
    const hist = sharedReceipt ? null : saveHistory(metrics);

    $("scoreHeading").textContent = sharedReceipt ? "Shared scorecard receipt" : "Session scorecard";
    const statsEl = $("scoreStats");
    statsEl.textContent = "";

    const trapWord = metrics.trapsHit === 1 ? "trap" : "traps";
    const cards = [
      {{ label: "Accuracy", value: metrics.accuracyPct + "%", sub: metrics.correctCount + " of " + metrics.total + " questions", cls: "" }},
      {{ label: "Trap immunity", value: metrics.immunityPct + "%", sub: metrics.trapsHit + " " + trapWord + " triggered", cls: metrics.trapsHit === 0 ? "pass" : "trap" }},
      {{ label: "Marks earned", value: metrics.earnedMarks + "/" + metrics.totalMarks, sub: hist ? "Best " + hist.bestPct + "% across " + hist.attempts + " runs" : "Examiner rubric score", cls: "accent" }},
      {{ label: "Average pace", value: metrics.avgSec + "s", sub: "Target " + DECK.default_time_sec + "s per question", cls: "" }},
    ];

    cards.forEach((c) => {{
      const box = document.createElement("div");
      box.className = "stat-card";
      const lbl = document.createElement("span");
      lbl.className = "stat-label";
      lbl.textContent = c.label;
      const fig = document.createElement("span");
      fig.className = "stat-figure" + (c.cls ? " " + c.cls : "");
      fig.textContent = c.value;
      const sub = document.createElement("span");
      sub.className = "stat-sub";
      sub.textContent = c.sub;
      box.append(lbl, fig, sub);
      statsEl.appendChild(box);
    }});

    const barsEl = $("categoryBars");
    barsEl.textContent = "";
    const entries = Object.entries(metrics.categories || {{}});
    if (!entries.length) {{
      const p = document.createElement("p");
      p.style.cssText = "margin:0;color:var(--text-muted);font-size:13px;";
      p.textContent = "Complete a live run to inspect per-trap category breakdown";
      barsEl.appendChild(p);
    }} else {{
      entries.forEach(([cat, data]) => {{
        const pct = Math.round((data.passed / (data.total || 1)) * 100);
        const row = document.createElement("div");
        row.className = "bar-row";
        const meta = document.createElement("div");
        meta.className = "bar-meta";
        const name = document.createElement("span");
        name.textContent = cat;
        const count = document.createElement("span");
        count.className = "mono";
        count.textContent = data.passed + "/" + data.total + " passed (" + pct + "%)";
        meta.append(name, count);
        const track = document.createElement("div");
        track.className = "bar-track";
        const fill = document.createElement("div");
        fill.className = "bar-fill " + (pct >= 75 ? "pass" : pct <= 40 ? "trap" : "");
        fill.style.width = pct + "%";
        track.appendChild(fill);
        row.append(meta, track);
        barsEl.appendChild(row);
      }});
    }}

    const hasMissed = !sharedReceipt && metrics.missedIds && metrics.missedIds.length > 0;
    $("retestTrapsBtn").classList.toggle("hidden", !hasMissed);
    drawScoreCanvas(metrics);
    renderLedger();
  }}

  function buildShareText(m) {{
    return [
      BRAND.name + " Exam-Trap Simulator — " + DECK.title,
      "Accuracy: " + m.accuracyPct + "% (" + m.correctCount + "/" + m.total + ")",
      "Trap immunity: " + m.immunityPct + "% (" + m.trapsHit + " traps hit)",
      "Marks: " + m.earnedMarks + "/" + m.totalMarks + " | Pace: " + m.avgSec + "s/q",
    ].join("\\n");
  }}

  function buildShareHash(m) {{
    const compact = {{
      a: m.accuracyPct,
      i: m.immunityPct,
      c: m.correctCount,
      t: m.total,
      h: m.trapsHit,
      e: m.earnedMarks,
      m: m.totalMarks,
      s: m.avgSec,
    }};
    return "#score=" + btoa(JSON.stringify(compact));
  }}

  function tryLoadHashReceipt() {{
    if (!location.hash.startsWith("#score=")) return false;
    try {{
      const d = JSON.parse(atob(location.hash.slice(7)));
      showScorecard({{
        accuracyPct: Number(d.a) || 0,
        immunityPct: Number(d.i) || 0,
        correctCount: Number(d.c) || 0,
        total: Number(d.t) || DECK.questions.length,
        trapsHit: Number(d.h) || 0,
        earnedMarks: Number(d.e) || 0,
        totalMarks: Number(d.m) || 0,
        avgSec: Number(d.s) || 0,
        categories: {{}},
        missedIds: [],
      }});
      return true;
    }} catch (_) {{
      return false;
    }}
  }}

  // Wire Controls
  $("topDeckTitle").textContent = DECK.title;
  $("ledgerSubject").textContent = DECK.subject + (DECK.chapter ? " · " + DECK.chapter : "");
  $("ledgerTitle").textContent = DECK.title;

  $("timerBtn").addEventListener("click", () => {{
    if (isScoreView) return;
    const q = activeQuestions[currentIdx];
    if (responses[q.id] && responses[q.id].locked) return;
    timerPaused = !timerPaused;
    updateTimerDisplay();
  }});

  $("lockBtn").addEventListener("click", () => lockAnswer(false, false));
  $("revealBtn").addEventListener("click", () => lockAnswer(false, true));
  $("prevBtn").addEventListener("click", () => goToQuestion(currentIdx - 1));
  $("skipBtn").addEventListener("click", () => {{
    const q = activeQuestions[currentIdx];
    if (!responses[q.id]) responses[q.id] = {{ flagged: true }};
    else responses[q.id].flagged = true;
    if (currentIdx < activeQuestions.length - 1) goToQuestion(currentIdx + 1);
    else renderLedger();
  }});
  $("nextBtn").addEventListener("click", () => {{
    if (currentIdx < activeQuestions.length - 1) goToQuestion(currentIdx + 1);
    else showScorecard();
  }});
  $("finishBtn").addEventListener("click", () => showScorecard());

  $("restartBtn").addEventListener("click", () => {{
    if (location.hash) history.replaceState(null, "", location.pathname + location.search);
    activeQuestions = DECK.questions.slice();
    responses = {{}};
    currentIdx = 0;
    isScoreView = false;
    $("scoreView").classList.add("hidden");
    $("quizView").classList.remove("hidden");
    renderQuestion();
  }});

  $("retestTrapsBtn").addEventListener("click", () => {{
    const m = computeMetrics();
    const missedSet = new Set(m.missedIds);
    activeQuestions = DECK.questions.filter((q) => missedSet.has(q.id));
    responses = {{}};
    currentIdx = 0;
    isScoreView = false;
    $("scoreView").classList.add("hidden");
    $("quizView").classList.remove("hidden");
    renderQuestion();
    showToast("Retesting " + activeQuestions.length + " missed questions");
  }});

  $("downloadPngBtn").addEventListener("click", () => {{
    const link = document.createElement("a");
    link.download = DECK.title.toLowerCase().replace(/[^a-z0-9]+/g, "-") + "-scorecard.png";
    link.href = $("scoreCanvas").toDataURL("image/png");
    link.click();
    showToast("Scorecard PNG saved");
  }});

  $("copySummaryBtn").addEventListener("click", async () => {{
    const txt = buildShareText(computeMetrics());
    try {{
      await navigator.clipboard.writeText(txt);
      showToast("Summary copied to clipboard");
    }} catch (_) {{
      showToast("Clipboard unavailable in this context");
    }}
  }});

  $("copyLinkBtn").addEventListener("click", async () => {{
    const url = location.href.split("#")[0] + buildShareHash(computeMetrics());
    try {{
      await navigator.clipboard.writeText(url);
      showToast("Shareable scorecard link copied");
    }} catch (_) {{
      location.hash = buildShareHash(computeMetrics());
      showToast("Scorecard receipt written to URL hash");
    }}
  }});

  document.addEventListener("keydown", (e) => {{
    if (isScoreView || e.metaKey || e.ctrlKey || e.altKey) return;
    const q = activeQuestions[currentIdx];
    const resp = responses[q.id];
    const locked = Boolean(resp && resp.locked);
    const key = e.key.toUpperCase();

    if (!locked) {{
      const letterIdx = KEYS.indexOf(key);
      const numIdx = /^[1-6]$/.test(key) ? Number(key) - 1 : -1;
      const pick = letterIdx >= 0 ? letterIdx : numIdx;
      if (pick >= 0 && pick < q.options.length) {{
        selectedChoice = pick;
        renderQuestionOptionsOnly();
        return;
      }}
      if (key === "S") {{
        $("skipBtn").click();
        return;
      }}
    }}
    if (e.key === "Enter") {{
      e.preventDefault();
      if (locked) $("nextBtn").click();
      else lockAnswer(false, false);
    }}
  }});

  if (!tryLoadHashReceipt()) {{
    renderQuestion();
  }}
}})();
</script>
</body>
</html>
"""


def compile_exam_simulator(
    deck_or_path: dict[str, Any] | str | os.PathLike[str],
    output_path: str | os.PathLike[str],
    *,
    config_path: str | os.PathLike[str] | None = None,
    inline_diagrams: bool | None = None,
) -> Path:
    """Compile a structured Q&A/trap JSON deck into a standalone OLED HTML simulator."""
    cfg = load_config(config_path)
    sim_cfg = cfg.get("simulator", {})
    use_inline = sim_cfg.get("inline_diagrams", True) if inline_diagrams is None else inline_diagrams

    base_dir: Path | None = None
    if isinstance(deck_or_path, (str, os.PathLike)):
        src_path = Path(deck_or_path).resolve()
        base_dir = src_path.parent
        with src_path.open("r", encoding="utf-8") as fh:
            raw_deck = json.load(fh)
    else:
        raw_deck = deck_or_path

    normalized = validate_simulator_deck(
        raw_deck,
        default_time_sec=int(sim_cfg.get("default_time_sec", 45)),
        inline_diagrams=bool(use_inline),
        base_dir=base_dir,
    )
    html_doc = _build_html_document(
        normalized,
        brand=cfg.get("brand", {}),
        links=cfg.get("links", {}),
    )

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".openedu_sim_", dir=str(out.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(html_doc)
        os.replace(tmp_name, out)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return out
