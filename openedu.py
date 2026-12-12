#!/usr/bin/env python3
"""
OpenEdu-Studio v2.0 Unified CLI.

Subcommands:
  index        Ingest a directory of PDFs (and optional diagram PNGs) into SQLite FTS5
  query        Run BM25 search, topic frequency analysis, or error-pattern lookup
  bundle       Export a token-optimized Markdown/JSON chapter context bundle
  compile-pdf  Compile Markdown or HTML into an OLED dark-mode PDF (WeasyPrint / ReportLab)
  build-sim    Compile an Exam-Trap JSON deck into a standalone OLED HTML simulator
  scaffold-sim Generate a starter Exam-Trap JSON skeleton from a corpus bundle JSON
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from core.config import load_config
from core.corpus_engine import CorpusEngine
from core.exam_simulator import compile_exam_simulator, scaffold_traps_from_bundle
from core.vault_engine import compile_vault_html, compile_vault_pdf, weasyprint_available


def _cmd_index(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    db_path = args.db or cfg["corpus"]["db_path"]
    diag_dir = args.diagrams_out or cfg["corpus"]["diagrams_dir"]

    with CorpusEngine(db_path, diagrams_dir=diag_dir) as engine:
        src = Path(args.source)
        if src.is_file():
            stats = engine.ingest_pdf(
                src,
                doc_type=args.doc_type,
                subject=args.subject,
                extract_diagrams=not args.no_diagrams,
                force=args.force,
            )
        else:
            stats = engine.ingest_directory(
                src,
                doc_type=args.doc_type,
                subject=args.subject,
                extract_diagrams=not args.no_diagrams,
                force=args.force,
            )

        ext_diagrams = 0
        if args.diagram_dir:
            ext_diagrams = engine.ingest_diagram_directory(args.diagram_dir)

        payload = {
            "db_path": str(Path(db_path).resolve()),
            "scanned": stats.scanned,
            "indexed": stats.indexed,
            "skipped": stats.skipped,
            "failed": stats.failed,
            "pages_processed": stats.pages_processed,
            "chunks_created": stats.chunks_created,
            "diagrams_extracted": stats.diagrams_extracted,
            "external_diagrams_indexed": ext_diagrams,
            "error_patterns_extracted": stats.error_patterns_extracted,
            "corpus_totals": engine.corpus_stats(),
            "errors": stats.errors,
        }
        print(json.dumps(payload, indent=2))
        return 1 if stats.failed and stats.indexed == 0 else 0


def _cmd_query(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    db_path = args.db or cfg["corpus"]["db_path"]

    with CorpusEngine(db_path) as engine:
        if args.mode == "frequency":
            result = engine.topic_frequency(args.topic, subtopics=args.subtopics, subject=args.subject)
        elif args.mode == "errors":
            result = engine.common_error_patterns(args.topic, subject=args.subject, limit=args.limit)
        elif args.mode == "diagrams":
            result = engine.match_diagrams(args.topic, limit=args.limit)
        else:
            result = engine.search(
                args.topic,
                doc_types=args.doc_types,
                subject=args.subject,
                limit=args.limit,
            )
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def _cmd_bundle(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    db_path = args.db or cfg["corpus"]["db_path"]
    budget = args.token_budget or int(cfg["corpus"]["default_token_budget"])

    with CorpusEngine(db_path) as engine:
        bundle = engine.build_context_bundle(
            args.chapter,
            subtopics=args.subtopics,
            subject=args.subject,
            token_budget=budget,
            max_diagrams=args.max_diagrams,
        )
        if args.output:
            out_path = engine.export_bundle(bundle, args.output, fmt=args.format)
            print(
                json.dumps(
                    {
                        "output": str(out_path.resolve()),
                        "format": args.format,
                        "estimated_tokens": bundle["estimated_tokens"],
                        "token_budget": bundle["token_budget"],
                        "past_paper_hits": bundle["question_frequency"]["total_appearances"],
                        "error_patterns": len(bundle["common_error_patterns"]),
                        "matched_diagrams": len(bundle["matched_diagrams"]),
                    },
                    indent=2,
                )
            )
        elif args.format == "json":
            print(json.dumps(bundle, indent=2, ensure_ascii=False))
        else:
            print(engine.render_bundle_markdown(bundle))
    return 0


def _cmd_compile_pdf(args: argparse.Namespace) -> int:
    src = Path(args.input).resolve()
    text = src.read_text(encoding="utf-8")
    if args.html or src.suffix.lower() in (".html", ".htm"):
        out = compile_vault_html(
            text,
            args.output,
            base_dir=src.parent,
            stamp=not args.no_stamp,
            stamp_mode=args.stamp_mode,
            config_path=args.config,
        )
    else:
        out = compile_vault_pdf(
            text,
            args.output,
            engine=args.engine,
            base_dir=src.parent,
            stamp=not args.no_stamp,
            stamp_mode=args.stamp_mode,
            include_cta=not args.no_cta,
            config_path=args.config,
        )
    print(
        json.dumps(
            {
                "output": str(Path(out).resolve()),
                "engine_requested": args.engine,
                "weasyprint_available": weasyprint_available(),
                "stamped": not args.no_stamp,
            },
            indent=2,
        )
    )
    return 0


def _cmd_build_sim(args: argparse.Namespace) -> int:
    out = compile_exam_simulator(
        args.input,
        args.output,
        config_path=args.config,
        inline_diagrams=not args.no_inline_diagrams,
    )
    print(json.dumps({"output": str(out.resolve()), "bytes": out.stat().st_size}, indent=2))
    return 0


def _cmd_scaffold_sim(args: argparse.Namespace) -> int:
    bundle = json.loads(Path(args.bundle).read_text(encoding="utf-8"))
    deck = scaffold_traps_from_bundle(bundle, default_time_sec=args.time_sec)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(deck, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(out.resolve()), "questions": len(deck["questions"])}, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="openedu",
        description="OpenEdu-Studio v2.0 — Offline Corpus Correlator, Exam-Trap Simulator & PDF Compiler",
    )
    parser.add_argument("--config", default=None, help="Path to config.json override")
    sub = parser.add_subparsers(dest="command", required=True)

    p_idx = sub.add_parser("index", help="Index PDFs and diagrams into SQLite FTS5")
    p_idx.add_argument("source", help="PDF file or corpus directory")
    p_idx.add_argument("--db", default=None, help="SQLite DB output path")
    p_idx.add_argument("--diagrams-out", default=None, help="Directory for extracted PDF diagrams")
    p_idx.add_argument("--diagram-dir", default=None, help="Additional folder of standalone PNG diagrams")
    p_idx.add_argument("--doc-type", default=None, choices=["syllabus", "textbook", "past_paper", "examiner_report", "notes"])
    p_idx.add_argument("--subject", default=None)
    p_idx.add_argument("--no-diagrams", action="store_true")
    p_idx.add_argument("--force", action="store_true")
    p_idx.set_defaults(func=_cmd_index)

    p_q = sub.add_parser("query", help="Search corpus or compute topic frequency / error patterns")
    p_q.add_argument("topic", help="Topic, chapter, or search query")
    p_q.add_argument("--db", default=None)
    p_q.add_argument("--mode", default="search", choices=["search", "frequency", "errors", "diagrams"])
    p_q.add_argument("--subtopics", nargs="*", default=None)
    p_q.add_argument("--doc-types", nargs="*", default=None)
    p_q.add_argument("--subject", default=None)
    p_q.add_argument("--limit", type=int, default=10)
    p_q.set_defaults(func=_cmd_query)

    p_b = sub.add_parser("bundle", help="Build token-optimized chapter context bundle")
    p_b.add_argument("chapter", help="Chapter or topic name")
    p_b.add_argument("--db", default=None)
    p_b.add_argument("--subtopics", nargs="*", default=None)
    p_b.add_argument("--subject", default=None)
    p_b.add_argument("--token-budget", type=int, default=None)
    p_b.add_argument("--max-diagrams", type=int, default=5)
    p_b.add_argument("--format", default="markdown", choices=["markdown", "json"])
    p_b.add_argument("-o", "--output", default=None)
    p_b.set_defaults(func=_cmd_bundle)

    p_pdf = sub.add_parser("compile-pdf", help="Compile Markdown or HTML into a dark-mode OLED PDF")
    p_pdf.add_argument("input", help="Input .md or .html file")
    p_pdf.add_argument("-o", "--output", required=True, help="Output .pdf path")
    p_pdf.add_argument("--engine", default="auto", choices=["auto", "weasyprint", "reportlab"])
    p_pdf.add_argument("--html", action="store_true", help="Treat input as raw HTML for WeasyPrint")
    p_pdf.add_argument("--no-stamp", action="store_true")
    p_pdf.add_argument("--stamp-mode", default="overlay", choices=["overlay", "band"])
    p_pdf.add_argument("--no-cta", action="store_true")
    p_pdf.set_defaults(func=_cmd_compile_pdf)

    p_sim = sub.add_parser("build-sim", help="Compile Exam-Trap JSON into standalone HTML simulator")
    p_sim.add_argument("input", help="Input traps .json file")
    p_sim.add_argument("-o", "--output", required=True, help="Output .html file")
    p_sim.add_argument("--no-inline-diagrams", action="store_true")
    p_sim.set_defaults(func=_cmd_build_sim)

    p_sc = sub.add_parser("scaffold-sim", help="Create a starter traps JSON from a corpus bundle JSON")
    p_sc.add_argument("bundle", help="Input bundle .json file")
    p_sc.add_argument("-o", "--output", required=True, help="Output traps .json file")
    p_sc.add_argument("--time-sec", type=int, default=45)
    p_sc.set_defaults(func=_cmd_scaffold_sim)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
