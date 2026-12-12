#!/usr/bin/env python3
"""
Local Offline PDF Corpus Indexer & Correlator (SQLite FTS5 + BM25 + PyMuPDF).

Designed for zero-OPEX, low-RAM (<4GB Linux / Android Termux) ingestion of
multi-gigabyte educational PDF corpora (syllabi, textbooks, past papers,
examiner error reports) and diagram PNG repositories.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

try:
    import pymupdf
except ImportError:  # pragma: no cover - legacy PyMuPDF compatibility
    import fitz as pymupdf  # type: ignore[no-redef]


DOC_TYPES = ("syllabus", "textbook", "past_paper", "examiner_report", "notes")

_YEAR_RE = re.compile(r"(?<!\d)(19[89]\d|20[0-3]\d)(?!\d)")
_QUESTION_RE = re.compile(
    r"^\s*(?:Q(?:uestion)?\.?\s*(\d+(?:\s*\([a-zivx]+\))?)|(\d{1,2})\s*[\.\)]\s*(?:\([a-z]\))?)",
    re.IGNORECASE,
)
_MARKS_RE = re.compile(
    r"(?:\[(\d{1,2})\s*(?:marks?|m|pts?)?\]|\((\d{1,2})\s*(?:marks?|m)\))",
    re.IGNORECASE,
)
_CAPTION_RE = re.compile(
    r"(?:fig(?:ure)?\.?\s*\d+(?:\.\d+)*|diagram\s*\d*|schematic|graph\s*\d*)[:\-\s][^\n]{4,180}",
    re.IGNORECASE,
)
_HEADING_RE = re.compile(
    r"^(?:chapter\s+\d+|unit\s+\d+|section\s+\d+(?:\.\d+)*|\d+(?:\.\d+)+\s+[A-Z]|[A-Z][A-Z0-9\s\-:&]{4,72})$"
)

_ERROR_CUE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "sign_or_unit_error",
        re.compile(
            r"\b(sign\s+convention|wrong\s+sign|minus\s+sign|positive\s+instead\s+of\s+negative|"
            r"unit\s+conversion|missing\s+units?|wrong\s+units?|si\s+unit|radians?\s+instead\s+of\s+degrees?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "concept_confusion",
        re.compile(
            r"\b(confus(?:ed|ing|ion)\s+(?:with|between)|instead\s+of|mistook|misconception|"
            r"interchang(?:ed|ing)|mixed\s+up|conflat(?:ed|ing))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "omitted_step",
        re.compile(
            r"\b(forgot\s+to|failed\s+to|omitt(?:ed|ing)|did\s+not\s+(?:state|include|check|convert|mention)|"
            r"skipped\s+(?:the|showing)|marks?\s+were\s+lost)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "formula_misapplication",
        re.compile(
            r"\b(wrong\s+formula|misapplied|incorrect(?:ly)?\s+(?:used|applied|substituted)|"
            r"invalid\s+assumption|ignored\s+(?:the\s+)?condition|boundary\s+condition)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "diagram_labeling",
        re.compile(
            r"\b(arrow(?:s)?\s+(?:missing|reversed|wrong)|unlabel(?:ed|led)|diagram\s+(?:error|missing|incorrect)|"
            r"axis\s+(?:not\s+labeled|swapped)|wrong\s+direction)\b",
            re.IGNORECASE,
        ),
    ),
]

_GENERAL_ERROR_RE = re.compile(
    r"\b(common\s+(?:error|mistake|pitfall)|examiner(?:'s)?\s+(?:comment|note|report)|"
    r"candidates?\s+(?:often|frequently|commonly|rarely|failed|lost|tended)|"
    r"students?\s+(?:often|frequently|commonly|tend\s+to|make\s+the\s+mistake)|"
    r"critical\s+trap|exam\s+trap|watch\s+out|pitfall|do\s+not\s+confuse|warning)\b",
    re.IGNORECASE,
)

_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "into", "your", "have",
        "are", "was", "were", "will", "would", "could", "should", "about", "which",
        "when", "where", "what", "why", "how", "not", "but", "all", "any", "can",
        "has", "had", "its", "their", "they", "them", "then", "than", "also", "been",
        "being", "more", "most", "some", "such", "only", "very", "just", "each",
        "other", "over", "under", "between", "through", "during", "before", "after",
        "above", "below", "chapter", "page", "figure", "fig", "png", "jpg", "pdf",
    }
)


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    sha256 TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    doc_type TEXT NOT NULL DEFAULT 'notes',
    subject TEXT NOT NULL DEFAULT '',
    year INTEGER,
    page_count INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL DEFAULT '',
    indexed_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_documents_type_year ON documents(doc_type, year);
CREATE INDEX IF NOT EXISTS idx_documents_subject ON documents(subject);

CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_no INTEGER NOT NULL,
    chunk_idx INTEGER NOT NULL,
    heading TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'body',
    question_ref TEXT NOT NULL DEFAULT '',
    marks INTEGER,
    text TEXT NOT NULL,
    token_est INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_chunks_doc_page ON chunks(doc_id, page_no);
CREATE INDEX IF NOT EXISTS idx_chunks_kind ON chunks(kind);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    heading,
    text,
    content='chunks',
    content_rowid='id',
    tokenize='porter unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, heading, text) VALUES (new.id, new.heading, new.text);
END;

CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, heading, text) VALUES ('delete', old.id, old.heading, old.text);
END;

CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, heading, text) VALUES ('delete', old.id, old.heading, old.text);
    INSERT INTO chunks_fts(rowid, heading, text) VALUES (new.id, new.heading, new.text);
END;

CREATE TABLE IF NOT EXISTS error_patterns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_no INTEGER NOT NULL,
    chunk_id INTEGER REFERENCES chunks(id) ON DELETE CASCADE,
    pattern_type TEXT NOT NULL,
    summary TEXT NOT NULL,
    raw_excerpt TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_error_patterns_doc ON error_patterns(doc_id);
CREATE INDEX IF NOT EXISTS idx_error_patterns_type ON error_patterns(pattern_type);

CREATE TABLE IF NOT EXISTS diagrams (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER REFERENCES documents(id) ON DELETE CASCADE,
    page_no INTEGER NOT NULL DEFAULT 0,
    image_path TEXT NOT NULL UNIQUE,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    caption TEXT NOT NULL DEFAULT '',
    nearby_text TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_diagrams_sha ON diagrams(sha256);

CREATE VIRTUAL TABLE IF NOT EXISTS diagrams_fts USING fts5(
    caption,
    nearby_text,
    content='diagrams',
    content_rowid='id',
    tokenize='porter unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS diagrams_ai AFTER INSERT ON diagrams BEGIN
    INSERT INTO diagrams_fts(rowid, caption, nearby_text) VALUES (new.id, new.caption, new.nearby_text);
END;

CREATE TRIGGER IF NOT EXISTS diagrams_ad AFTER DELETE ON diagrams BEGIN
    INSERT INTO diagrams_fts(diagrams_fts, rowid, caption, nearby_text)
    VALUES ('delete', old.id, old.caption, old.nearby_text);
END;

CREATE TRIGGER IF NOT EXISTS diagrams_au AFTER UPDATE ON diagrams BEGIN
    INSERT INTO diagrams_fts(diagrams_fts, rowid, caption, nearby_text)
    VALUES ('delete', old.id, old.caption, old.nearby_text);
    INSERT INTO diagrams_fts(rowid, caption, nearby_text) VALUES (new.id, new.caption, new.nearby_text);
END;
"""


def estimate_tokens(text: str) -> int:
    """Fast, deterministic token count approximation (~4 chars/token, bounded by words)."""
    if not text:
        return 0
    words = len(text.split())
    chars = len(text)
    return max(1, int(math.ceil(max(chars / 4.0, words * 1.25))))


def _normalize_tokens(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]{3,}", text.lower())
    return {tok for tok in tokens if tok not in _STOPWORDS}


def _jaccard_similarity(tokens_a: set[str], tokens_b: set[str]) -> float:
    if not tokens_a or not tokens_b:
        return 0.0
    union = len(tokens_a | tokens_b)
    return len(tokens_a & tokens_b) / union if union else 0.0


def build_fts_query(raw_query: str, mode: str = "or") -> str:
    """Sanitize arbitrary natural-language queries into safe SQLite FTS5 match expressions."""
    cleaned = raw_query.strip()
    if not cleaned:
        return ""

    phrases = re.findall(r'"([^"]+)"', cleaned)
    remainder = re.sub(r'"[^"]+"', " ", cleaned)
    words = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", remainder) if len(w) >= 2]
    meaningful = [w for w in words if w not in _STOPWORDS] or words

    terms: list[str] = []
    for phrase in phrases:
        safe_phrase = " ".join(re.findall(r"[A-Za-z0-9]+", phrase))
        if safe_phrase:
            terms.append(f'"{safe_phrase}"')
    for word in dict.fromkeys(meaningful):
        terms.append(f'"{word}"*')

    if not terms:
        return ""
    joiner = " AND " if mode.lower() == "and" else " OR "
    return joiner.join(terms)


def infer_doc_type(path: Path) -> str:
    """Infer document role from directory hierarchy and filename."""
    lowered = str(path).lower()
    if any(k in lowered for k in ("examiner", "error_report", "error-report", "chief_examiner", "pitfall", "mistake")):
        return "examiner_report"
    if any(k in lowered for k in ("past_paper", "past-paper", "pyq", "question_paper", "exam_paper", "paper_", "qp_")):
        return "past_paper"
    if any(k in lowered for k in ("syllabus", "curriculum", "blueprint", "specification")):
        return "syllabus"
    if any(k in lowered for k in ("textbook", "ncert", "chapter", "book", "reference")):
        return "textbook"
    return "notes"


def infer_year(path: Path, first_page_text: str = "") -> int | None:
    """Extract likely exam/publication year from filename first, then first-page text."""
    for candidate in (path.name, str(path.parent), first_page_text[:600]):
        match = _YEAR_RE.search(candidate)
        if match:
            return int(match.group(1))
    return None


def infer_subject(path: Path) -> str:
    """Infer subject label from parent folder name if descriptive."""
    parent = path.parent.name.strip()
    generic = {"pdfs", "corpus", "docs", "data", "past_papers", "textbooks", "examiner_reports", "syllabus", "notes"}
    if parent and parent.lower() not in generic:
        return parent.replace("_", " ").replace("-", " ").title()
    return ""


def _sha256_file(path: Path, chunk_size: int = 65536) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            buf = fh.read(chunk_size)
            if not buf:
                break
            digest.update(buf)
    return digest.hexdigest()


def _atomic_write_text(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".openedu_tmp_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return path


def _classify_error_pattern(text: str) -> str | None:
    for pattern_type, regex in _ERROR_CUE_PATTERNS:
        if regex.search(text):
            return pattern_type
    if _GENERAL_ERROR_RE.search(text):
        return "general_pitfall"
    return None


def _clean_whitespace(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _chunk_page_text(
    raw_text: str,
    doc_type: str,
    max_chars: int = 1200,
) -> list[dict[str, Any]]:
    """Split a PDF page into semantically coherent, BM25-friendly chunks."""
    cleaned = _clean_whitespace(raw_text)
    if not cleaned:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", cleaned) if p.strip()]
    chunks: list[dict[str, Any]] = []
    current_heading = ""
    buf_lines: list[str] = []
    buf_kind = "body"
    buf_qref = ""
    buf_marks: int | None = None

    def flush() -> None:
        nonlocal buf_lines, buf_kind, buf_qref, buf_marks
        body = "\n".join(buf_lines).strip()
        if not body:
            return
        # Hard-cap unusually dense single paragraphs on sentence boundaries
        while len(body) > max_chars:
            split_at = body.rfind(". ", 0, max_chars)
            if split_at < max_chars // 2:
                split_at = body.rfind(" ", 0, max_chars)
            if split_at <= 0:
                split_at = max_chars
            piece = body[: split_at + 1].strip()
            chunks.append(
                {
                    "heading": current_heading,
                    "kind": buf_kind,
                    "question_ref": buf_qref,
                    "marks": buf_marks,
                    "text": piece,
                    "token_est": estimate_tokens(piece),
                }
            )
            body = body[split_at + 1 :].strip()
        if body:
            chunks.append(
                {
                    "heading": current_heading,
                    "kind": buf_kind,
                    "question_ref": buf_qref,
                    "marks": buf_marks,
                    "text": body,
                    "token_est": estimate_tokens(body),
                }
            )
        buf_lines = []
        buf_kind = "body"
        buf_qref = ""
        buf_marks = None

    for para in paragraphs:
        first_line = para.split("\n", 1)[0].strip()

        if len(para) <= 110 and _HEADING_RE.match(first_line) and not _QUESTION_RE.match(first_line):
            flush()
            current_heading = first_line
            continue

        q_match = _QUESTION_RE.match(first_line)
        marks_match = _MARKS_RE.search(para)
        parsed_marks = int(marks_match.group(1) or marks_match.group(2)) if marks_match else None

        is_error_para = doc_type == "examiner_report" or bool(_GENERAL_ERROR_RE.search(para))
        if q_match and (doc_type in ("past_paper", "examiner_report") or parsed_marks is not None or first_line.lower().startswith("q")):
            flush()
            q_num = (q_match.group(1) or q_match.group(2) or "").strip()
            buf_qref = f"Q{q_num}" if q_num and not q_num.lower().startswith("q") else q_num
            buf_kind = "examiner_error" if doc_type == "examiner_report" else "question"
            buf_marks = parsed_marks
            buf_lines.append(para)
            continue

        if is_error_para and buf_kind != "examiner_error":
            flush()
            buf_kind = "examiner_error"

        projected = sum(len(x) for x in buf_lines) + len(para) + 1
        if buf_lines and projected > max_chars:
            flush()
            if is_error_para:
                buf_kind = "examiner_error"

        if parsed_marks is not None and buf_marks is None:
            buf_marks = parsed_marks
        buf_lines.append(para)

    flush()
    return chunks


@dataclass
class IngestStats:
    scanned: int = 0
    indexed: int = 0
    skipped: int = 0
    failed: int = 0
    pages_processed: int = 0
    chunks_created: int = 0
    diagrams_extracted: int = 0
    error_patterns_extracted: int = 0
    errors: list[str] = field(default_factory=list)


class CorpusEngine:
    """Offline SQLite FTS5 + BM25 + PyMuPDF corpus indexing and correlation engine."""

    def __init__(
        self,
        db_path: str | os.PathLike[str],
        diagrams_dir: str | os.PathLike[str] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.diagrams_dir = Path(diagrams_dir) if diagrams_dir else self.db_path.parent / "diagrams"
        self.diagrams_dir.mkdir(parents=True, exist_ok=True)
        self.conn = self._connect()
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA cache_size=-16384;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        conn.execute("PRAGMA mmap_size=67108864;")
        return conn

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "CorpusEngine":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Ingestion (Streaming, Bounded Memory, Incremental)
    # ------------------------------------------------------------------

    def ingest_pdf(
        self,
        pdf_path: str | os.PathLike[str],
        *,
        doc_type: str | None = None,
        subject: str | None = None,
        year: int | None = None,
        extract_diagrams: bool = True,
        min_diagram_dim: int = 120,
        commit_every: int = 25,
        force: bool = False,
    ) -> IngestStats:
        stats = IngestStats(scanned=1)
        path = Path(pdf_path).resolve()
        if not path.exists() or not path.is_file():
            stats.failed = 1
            stats.errors.append(f"File not found: {path}")
            return stats

        stat = path.stat()
        existing = self.conn.execute(
            "SELECT id, sha256, file_size, mtime_ns FROM documents WHERE path = ?",
            (str(path),),
        ).fetchone()

        if (
            existing
            and not force
            and existing["file_size"] == stat.st_size
            and existing["mtime_ns"] == stat.st_mtime_ns
        ):
            stats.skipped = 1
            return stats

        sha256 = _sha256_file(path)
        if existing and not force and existing["sha256"] == sha256:
            self.conn.execute(
                "UPDATE documents SET mtime_ns = ?, file_size = ? WHERE id = ?",
                (stat.st_mtime_ns, stat.st_size, existing["id"]),
            )
            self.conn.commit()
            stats.skipped = 1
            return stats

        resolved_type = (doc_type or infer_doc_type(path)).lower()
        if resolved_type not in DOC_TYPES:
            resolved_type = "notes"
        resolved_subject = subject if subject is not None else infer_subject(path)

        try:
            with pymupdf.open(str(path)) as doc:
                page_count = len(doc)
                first_page_text = doc[0].get_text("text") if page_count > 0 else ""
                resolved_year = year if year is not None else infer_year(path, first_page_text)
                meta_title = (doc.metadata or {}).get("title") or path.stem.replace("_", " ").strip()

                if existing:
                    self.conn.execute("DELETE FROM documents WHERE id = ?", (existing["id"],))

                cur = self.conn.execute(
                    """
                    INSERT INTO documents
                        (path, sha256, file_size, mtime_ns, doc_type, subject, year, page_count, title, indexed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(path),
                        sha256,
                        stat.st_size,
                        stat.st_mtime_ns,
                        resolved_type,
                        resolved_subject,
                        resolved_year,
                        page_count,
                        meta_title,
                        time.time(),
                    ),
                )
                doc_id = int(cur.lastrowid)

                # Track repeated image xrefs across pages to skip boilerplate logos/watermarks
                xref_hits: dict[int, int] = {}
                if extract_diagrams:
                    for page_idx in range(page_count):
                        for img in doc[page_idx].get_images(full=False):
                            xref = img[0]
                            xref_hits[xref] = xref_hits.get(xref, 0) + 1

                for page_idx in range(page_count):
                    page = doc[page_idx]
                    page_no = page_idx + 1
                    raw_text = page.get_text("text") or ""
                    stats.pages_processed += 1

                    page_chunks = _chunk_page_text(raw_text, resolved_type)
                    for c_idx, chunk in enumerate(page_chunks):
                        c_cur = self.conn.execute(
                            """
                            INSERT INTO chunks
                                (doc_id, page_no, chunk_idx, heading, kind, question_ref, marks, text, token_est)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                doc_id,
                                page_no,
                                c_idx,
                                chunk["heading"],
                                chunk["kind"],
                                chunk["question_ref"],
                                chunk["marks"],
                                chunk["text"],
                                chunk["token_est"],
                            ),
                        )
                        chunk_id = int(c_cur.lastrowid)
                        stats.chunks_created += 1

                        if resolved_type == "examiner_report" or chunk["kind"] == "examiner_error":
                            stats.error_patterns_extracted += self._extract_error_patterns_from_chunk(
                                doc_id=doc_id,
                                page_no=page_no,
                                chunk_id=chunk_id,
                                text=chunk["text"],
                                force_extract=(resolved_type == "examiner_report"),
                            )

                    if extract_diagrams:
                        stats.diagrams_extracted += self._extract_page_diagrams(
                            doc=doc,
                            page=page,
                            doc_id=doc_id,
                            page_no=page_no,
                            page_text=raw_text,
                            xref_hits=xref_hits,
                            min_dim=min_diagram_dim,
                        )

                    if page_no % commit_every == 0:
                        self.conn.commit()

                self.conn.commit()
                stats.indexed = 1
        except Exception as exc:
            self.conn.rollback()
            stats.failed = 1
            stats.errors.append(f"{path}: {exc}")

        return stats

    def _extract_error_patterns_from_chunk(
        self,
        *,
        doc_id: int,
        page_no: int,
        chunk_id: int,
        text: str,
        force_extract: bool = False,
    ) -> int:
        sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
        inserted = 0
        for sent in sentences:
            s = sent.strip()
            if len(s) < 25:
                continue
            pattern_type = _classify_error_pattern(s)
            if pattern_type is None and force_extract and len(s) >= 40:
                pattern_type = "general_pitfall"
            if pattern_type is None:
                continue
            summary = s[:240].rstrip(" ,;:")
            self.conn.execute(
                """
                INSERT INTO error_patterns (doc_id, page_no, chunk_id, pattern_type, summary, raw_excerpt)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (doc_id, page_no, chunk_id, pattern_type, summary, s[:500]),
            )
            inserted += 1
        return inserted

    def _extract_page_diagrams(
        self,
        *,
        doc: Any,
        page: Any,
        doc_id: int,
        page_no: int,
        page_text: str,
        xref_hits: dict[int, int],
        min_dim: int,
    ) -> int:
        captions = _CAPTION_RE.findall(page_text)
        default_caption = captions[0].strip() if captions else ""
        nearby_snippet = _clean_whitespace(page_text)[:600]
        extracted = 0
        seen_xrefs: set[int] = set()

        for img_idx, img_info in enumerate(page.get_images(full=True)):
            xref = img_info[0]
            if xref in seen_xrefs:
                continue
            seen_xrefs.add(xref)
            # Skip repeated header/footer logos appearing on >3 pages
            if xref_hits.get(xref, 1) > 3:
                continue

            try:
                base = doc.extract_image(xref)
                width = int(base.get("width", 0))
                height = int(base.get("height", 0))
                if width < min_dim or height < min_dim:
                    continue
                aspect = max(width, height) / max(1, min(width, height))
                if aspect > 8.0:
                    continue

                raw_bytes = base.get("image", b"")
                ext = (base.get("ext") or "png").lower()
                if ext != "png":
                    pix = pymupdf.Pixmap(doc, xref)
                    if pix.n - pix.alpha > 3:
                        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                    png_bytes = pix.tobytes("png")
                    pix = None
                else:
                    png_bytes = raw_bytes

                if not png_bytes:
                    continue

                img_sha = hashlib.sha256(png_bytes).hexdigest()
                out_name = f"doc{doc_id}_p{page_no}_{img_idx}_{img_sha[:10]}.png"
                out_path = (self.diagrams_dir / out_name).resolve()

                if not out_path.exists():
                    fd, tmp_name = tempfile.mkstemp(prefix=".diag_", dir=str(self.diagrams_dir))
                    try:
                        with os.fdopen(fd, "wb") as fh:
                            fh.write(png_bytes)
                        os.replace(tmp_name, out_path)
                    except Exception:
                        if os.path.exists(tmp_name):
                            os.unlink(tmp_name)
                        raise

                caption = captions[img_idx].strip() if img_idx < len(captions) else default_caption
                if not caption:
                    first_line = nearby_snippet.split("\n", 1)[0][:120]
                    caption = f"Page {page_no} Diagram - {first_line}".strip(" -")

                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO diagrams
                        (doc_id, page_no, image_path, width, height, sha256, caption, nearby_text)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (doc_id, page_no, str(out_path), width, height, img_sha, caption, nearby_snippet),
                )
                extracted += 1
            except Exception:
                continue

        return extracted

    def ingest_directory(
        self,
        root_dir: str | os.PathLike[str],
        *,
        doc_type: str | None = None,
        subject: str | None = None,
        extract_diagrams: bool = True,
        force: bool = False,
    ) -> IngestStats:
        root = Path(root_dir)
        totals = IngestStats()
        if not root.exists():
            totals.failed += 1
            totals.errors.append(f"Directory not found: {root}")
            return totals

        for pdf_path in sorted(root.rglob("*.pdf")):
            if any(part.startswith(".") for part in pdf_path.relative_to(root).parts):
                continue
            st = self.ingest_pdf(
                pdf_path,
                doc_type=doc_type,
                subject=subject,
                extract_diagrams=extract_diagrams,
                force=force,
            )
            totals.scanned += st.scanned
            totals.indexed += st.indexed
            totals.skipped += st.skipped
            totals.failed += st.failed
            totals.pages_processed += st.pages_processed
            totals.chunks_created += st.chunks_created
            totals.diagrams_extracted += st.diagrams_extracted
            totals.error_patterns_extracted += st.error_patterns_extracted
            totals.errors.extend(st.errors)
        return totals

    def ingest_diagram_directory(
        self,
        diagram_dir: str | os.PathLike[str],
        captions_map: dict[str, str] | None = None,
    ) -> int:
        """Index standalone PNG/JPG diagrams on disk so they auto-match chapter queries."""
        root = Path(diagram_dir)
        if not root.exists():
            return 0

        loaded_map: dict[str, str] = {}
        manifest = root / "captions.json"
        if manifest.exists():
            with manifest.open("r", encoding="utf-8") as fh:
                loaded_map = json.load(fh)
        if captions_map:
            loaded_map.update(captions_map)

        count = 0
        for img_path in sorted(root.rglob("*")):
            if img_path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
                continue
            resolved = img_path.resolve()
            rel_key = str(img_path.relative_to(root))
            caption = loaded_map.get(img_path.name) or loaded_map.get(rel_key)
            sidecar = img_path.with_suffix(".txt")
            nearby = sidecar.read_text(encoding="utf-8").strip() if sidecar.exists() else ""
            if not caption:
                tokens = re.sub(r"[_\-\.]+", " ", img_path.stem).strip()
                caption = tokens.title()
            if not nearby:
                nearby = caption

            sha = _sha256_file(resolved)
            width, height = 0, 0
            try:
                pix = pymupdf.Pixmap(str(resolved))
                width, height = pix.width, pix.height
                pix = None
            except Exception:
                pass

            self.conn.execute(
                """
                INSERT INTO diagrams (doc_id, page_no, image_path, width, height, sha256, caption, nearby_text)
                VALUES (NULL, 0, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(image_path) DO UPDATE SET
                    width=excluded.width,
                    height=excluded.height,
                    sha256=excluded.sha256,
                    caption=excluded.caption,
                    nearby_text=excluded.nearby_text
                """,
                (str(resolved), width, height, sha, caption, nearby),
            )
            count += 1
        self.conn.commit()
        return count

    # ------------------------------------------------------------------
    # Search, Correlation, Frequency, Error Mining & Diagram Matching
    # ------------------------------------------------------------------

    def corpus_stats(self) -> dict[str, Any]:
        docs = self.conn.execute(
            "SELECT doc_type, COUNT(*) AS cnt, COALESCE(SUM(page_count), 0) AS pages FROM documents GROUP BY doc_type"
        ).fetchall()
        chunks_cnt = self.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        diagrams_cnt = self.conn.execute("SELECT COUNT(*) FROM diagrams").fetchone()[0]
        errors_cnt = self.conn.execute("SELECT COUNT(*) FROM error_patterns").fetchone()[0]
        return {
            "documents_by_type": {row["doc_type"]: {"count": row["cnt"], "pages": row["pages"]} for row in docs},
            "total_documents": sum(row["cnt"] for row in docs),
            "total_pages": sum(row["pages"] for row in docs),
            "total_chunks": chunks_cnt,
            "total_diagrams": diagrams_cnt,
            "total_error_patterns": errors_cnt,
        }

    def search(
        self,
        query: str,
        *,
        doc_types: Sequence[str] | None = None,
        subject: str | None = None,
        limit: int = 20,
        mode: str = "or",
    ) -> list[dict[str, Any]]:
        fts_expr = build_fts_query(query, mode=mode)
        if not fts_expr:
            return []

        where_clauses = ["chunks_fts MATCH ?"]
        params: list[Any] = [fts_expr]

        if doc_types:
            placeholders = ",".join("?" for _ in doc_types)
            where_clauses.append(f"d.doc_type IN ({placeholders})")
            params.extend(doc_types)
        if subject:
            where_clauses.append("LOWER(d.subject) = LOWER(?)")
            params.append(subject)

        params.append(limit)
        sql = f"""
            SELECT
                c.id, c.doc_id, c.page_no, c.heading, c.kind, c.question_ref,
                c.marks, c.text, c.token_est,
                d.path, d.title, d.doc_type, d.subject, d.year,
                bm25(chunks_fts, 3.0, 1.0) AS bm25_score
            FROM chunks_fts
            JOIN chunks c ON c.id = chunks_fts.rowid
            JOIN documents d ON d.id = c.doc_id
            WHERE {' AND '.join(where_clauses)}
            ORDER BY bm25_score ASC
            LIMIT ?
        """
        rows = self.conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def topic_frequency(
        self,
        topic: str,
        *,
        subtopics: Sequence[str] | None = None,
        subject: str | None = None,
        reference_year: int = 2026,
    ) -> dict[str, Any]:
        """Compute topic-level question frequency, year spread, marks, and high-yield score."""
        hits = self.search(topic, doc_types=("past_paper",), subject=subject, limit=200)
        if not hits:
            # Fallback to chunks explicitly parsed as questions in any doc type
            all_hits = self.search(topic, subject=subject, limit=200)
            hits = [h for h in all_hits if h["kind"] == "question"]

        # Deduplicate multi-chunk questions by (doc_id, question_ref or page_no)
        unique_questions: dict[tuple[int, str], dict[str, Any]] = {}
        for hit in hits:
            key = (hit["doc_id"], hit["question_ref"] or f"p{hit['page_no']}")
            if key not in unique_questions or hit["bm25_score"] < unique_questions[key]["bm25_score"]:
                unique_questions[key] = hit

        year_dist: dict[str, int] = {}
        marks_list: list[int] = []
        recency_weight = 0.0
        for q in unique_questions.values():
            yr = q.get("year")
            yr_key = str(yr) if yr else "unknown"
            year_dist[yr_key] = year_dist.get(yr_key, 0) + 1
            if q.get("marks"):
                marks_list.append(int(q["marks"]))
            age = max(0, reference_year - yr) if yr else 5
            recency_weight += 1.0 / (1.0 + 0.15 * age)

        total = len(unique_questions)
        unique_years = len([k for k in year_dist if k != "unknown"])
        avg_marks = round(sum(marks_list) / len(marks_list), 2) if marks_list else None
        yield_score = round(recency_weight * (1.0 + 0.2 * unique_years) * (1.0 + (avg_marks or 2.0) / 10.0), 2)

        subtopic_stats: list[dict[str, Any]] = []
        if subtopics:
            for sub in subtopics:
                sub_res = self.topic_frequency(f"{topic} {sub}", subject=subject, reference_year=reference_year)
                subtopic_stats.append(
                    {
                        "subtopic": sub,
                        "appearances": sub_res["total_appearances"],
                        "years": sub_res["year_distribution"],
                        "yield_score": sub_res["yield_score"],
                    }
                )
            subtopic_stats.sort(key=lambda item: item["yield_score"], reverse=True)

        ranked_questions = sorted(unique_questions.values(), key=lambda x: x["bm25_score"])
        return {
            "topic": topic,
            "total_appearances": total,
            "unique_years": unique_years,
            "year_distribution": dict(sorted(year_dist.items())),
            "avg_marks": avg_marks,
            "yield_score": yield_score,
            "subtopics": subtopic_stats,
            "sample_questions": [
                {
                    "year": q["year"],
                    "question_ref": q["question_ref"] or f"p.{q['page_no']}",
                    "marks": q["marks"],
                    "source": Path(q["path"]).name,
                    "page": q["page_no"],
                    "excerpt": q["text"][:320],
                    "bm25": round(float(q["bm25_score"]), 3),
                }
                for q in ranked_questions[:8]
            ],
        }

    def common_error_patterns(
        self,
        topic: str,
        *,
        subject: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Mine and deduplicate examiner error patterns relevant to a topic/chapter."""
        fts_expr = build_fts_query(topic, mode="or")
        if not fts_expr:
            return []

        where_clauses = ["chunks_fts MATCH ?"]
        params: list[Any] = [fts_expr]
        if subject:
            where_clauses.append("LOWER(d.subject) = LOWER(?)")
            params.append(subject)
        params.append(limit * 8)

        sql = f"""
            SELECT
                ep.id, ep.pattern_type, ep.summary, ep.raw_excerpt, ep.page_no,
                d.path, d.year, d.doc_type,
                bm25(chunks_fts, 3.0, 1.0) AS bm25_score
            FROM error_patterns ep
            JOIN chunks_fts ON chunks_fts.rowid = ep.chunk_id
            JOIN documents d ON d.id = ep.doc_id
            WHERE {' AND '.join(where_clauses)}
            ORDER BY
                CASE WHEN d.doc_type = 'examiner_report' THEN 0 ELSE 1 END,
                bm25_score ASC
            LIMIT ?
        """
        rows = self.conn.execute(sql, params).fetchall()

        clusters: list[dict[str, Any]] = []
        for row in rows:
            toks = _normalize_tokens(row["summary"])
            merged = False
            for cluster in clusters:
                if _jaccard_similarity(toks, cluster["_tokens"]) >= 0.55:
                    cluster["occurrences"] += 1
                    if row["year"] and row["year"] not in cluster["years"]:
                        cluster["years"].append(row["year"])
                    merged = True
                    break
            if not merged:
                clusters.append(
                    {
                        "pattern_type": row["pattern_type"],
                        "summary": row["summary"],
                        "excerpt": row["raw_excerpt"],
                        "occurrences": 1,
                        "years": [row["year"]] if row["year"] else [],
                        "source": Path(row["path"]).name,
                        "page": row["page_no"],
                        "bm25": round(float(row["bm25_score"]), 3),
                        "_tokens": toks,
                    }
                )

        clusters.sort(key=lambda c: (-c["occurrences"], c["bm25"]))
        for c in clusters:
            c.pop("_tokens", None)
            c["years"].sort()
        return clusters[:limit]

    def match_diagrams(
        self,
        query: str,
        *,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Auto-match relevant diagram PNGs via FTS5 BM25 + filename token overlap."""
        query_tokens = _normalize_tokens(query)
        fts_expr = build_fts_query(query, mode="or")
        candidates: dict[int, dict[str, Any]] = {}

        if fts_expr:
            rows = self.conn.execute(
                """
                SELECT
                    g.id, g.doc_id, g.page_no, g.image_path, g.width, g.height,
                    g.caption, g.nearby_text,
                    d.title AS source_title, d.year AS source_year,
                    bm25(diagrams_fts, 2.5, 1.0) AS bm25_score
                FROM diagrams_fts
                JOIN diagrams g ON g.id = diagrams_fts.rowid
                LEFT JOIN documents d ON d.id = g.doc_id
                WHERE diagrams_fts MATCH ?
                ORDER BY bm25_score ASC
                LIMIT ?
                """,
                (fts_expr, limit * 4),
            ).fetchall()
            for r in rows:
                item = dict(r)
                stem_tokens = _normalize_tokens(Path(item["image_path"]).stem + " " + item["caption"])
                overlap = _jaccard_similarity(query_tokens, stem_tokens)
                # Lower bm25 is better in SQLite FTS5 (negative values for strong hits)
                score = round((-float(item["bm25_score"])) + (overlap * 5.0), 3)
                item["relevance_score"] = score
                candidates[item["id"]] = item

        # Also check filename overlap for diagrams that had sparse captions
        if len(candidates) < limit and query_tokens:
            all_diags = self.conn.execute(
                """
                SELECT g.id, g.doc_id, g.page_no, g.image_path, g.width, g.height,
                       g.caption, g.nearby_text, d.title AS source_title, d.year AS source_year
                FROM diagrams g
                LEFT JOIN documents d ON d.id = g.doc_id
                """
            ).fetchall()
            for r in all_diags:
                if r["id"] in candidates:
                    continue
                stem_tokens = _normalize_tokens(Path(r["image_path"]).stem + " " + r["caption"])
                overlap = _jaccard_similarity(query_tokens, stem_tokens)
                if overlap >= 0.15:
                    item = dict(r)
                    item["bm25_score"] = 0.0
                    item["relevance_score"] = round(overlap * 5.0, 3)
                    candidates[item["id"]] = item

        ranked = sorted(candidates.values(), key=lambda x: x["relevance_score"], reverse=True)
        return [
            {
                "image_path": item["image_path"],
                "caption": item["caption"],
                "page": item["page_no"],
                "dimensions": f"{item['width']}x{item['height']}" if item["width"] else "unknown",
                "source": item.get("source_title") or Path(item["image_path"]).name,
                "year": item.get("source_year"),
                "relevance_score": item["relevance_score"],
            }
            for item in ranked[:limit]
        ]

    # ------------------------------------------------------------------
    # Token-Optimized Context Bundler (Markdown & JSON)
    # ------------------------------------------------------------------

    def build_context_bundle(
        self,
        chapter: str,
        *,
        subtopics: Sequence[str] | None = None,
        subject: str | None = None,
        token_budget: int = 3500,
        max_diagrams: int = 5,
    ) -> dict[str, Any]:
        """Compile a deduplicated, token-budgeted chapter context bundle from the indexed corpus."""
        query = chapter if not subtopics else f"{chapter} " + " ".join(subtopics)
        freq = self.topic_frequency(chapter, subtopics=subtopics, subject=subject)
        errors = self.common_error_patterns(query, subject=subject, limit=12)
        diagrams = self.match_diagrams(query, limit=max_diagrams)
        raw_hits = self.search(query, subject=subject, limit=60)

        # Reserve modest header + telemetry tokens; fill remaining budget by priority tier
        used_tokens = 120
        selected_errors: list[dict[str, Any]] = []
        selected_syllabus: list[dict[str, Any]] = []
        selected_questions: list[dict[str, Any]] = []
        selected_concepts: list[dict[str, Any]] = []
        selected_diagrams: list[dict[str, Any]] = []
        seen_token_sets: list[set[str]] = []

        def is_redundant(text: str) -> bool:
            toks = _normalize_tokens(text)
            for prev in seen_token_sets:
                if _jaccard_similarity(toks, prev) >= 0.65:
                    return True
            seen_token_sets.append(toks)
            return False

        # Tier 1: Common examiner errors (up to 30% of budget)
        err_cap = max(250, int(token_budget * 0.30))
        err_used = 0
        for err in errors:
            cost = estimate_tokens(err["summary"]) + 12
            if err_used + cost > err_cap or used_tokens + cost > token_budget:
                break
            selected_errors.append(err)
            err_used += cost
            used_tokens += cost

        # Tier 2: Matched diagrams metadata (up to 12% of budget)
        diag_cap = max(120, int(token_budget * 0.12))
        diag_used = 0
        for diag in diagrams:
            cost = estimate_tokens(f"{diag['caption']} {diag['image_path']}") + 10
            if diag_used + cost > diag_cap or used_tokens + cost > token_budget:
                break
            selected_diagrams.append(diag)
            diag_used += cost
            used_tokens += cost

        # Tier 3: Deduplicated syllabus, past-paper questions, and textbook excerpts
        prioritized = sorted(
            raw_hits,
            key=lambda h: (
                0 if h["doc_type"] == "syllabus" else (1 if h["doc_type"] == "past_paper" else 2),
                h["bm25_score"],
            ),
        )
        for hit in prioritized:
            if used_tokens >= token_budget - 40:
                break
            excerpt = _clean_whitespace(hit["text"])
            if len(excerpt) > 650:
                excerpt = excerpt[:647].rsplit(" ", 1)[0] + "..."
            if is_redundant(excerpt):
                continue
            cost = estimate_tokens(excerpt) + 18
            if used_tokens + cost > token_budget:
                # Try trimming excerpt to fit remaining space if meaningful
                avail_chars = max(0, (token_budget - used_tokens - 18) * 4)
                if avail_chars < 140:
                    continue
                excerpt = excerpt[:avail_chars].rsplit(" ", 1)[0] + "..."
                cost = estimate_tokens(excerpt) + 18
                if used_tokens + cost > token_budget:
                    continue

            record = {
                "doc_type": hit["doc_type"],
                "source": Path(hit["path"]).name,
                "year": hit["year"],
                "page": hit["page_no"],
                "heading": hit["heading"],
                "question_ref": hit["question_ref"],
                "marks": hit["marks"],
                "bm25": round(float(hit["bm25_score"]), 3),
                "excerpt": excerpt,
            }
            if hit["doc_type"] == "syllabus":
                selected_syllabus.append(record)
            elif hit["doc_type"] == "past_paper" or hit["kind"] == "question":
                selected_questions.append(record)
            else:
                selected_concepts.append(record)
            used_tokens += cost

        bundle: dict[str, Any] = {
            "chapter": chapter,
            "subject": subject or "",
            "subtopics": list(subtopics or []),
            "token_budget": token_budget,
            "estimated_tokens": used_tokens,
            "question_frequency": {
                "total_appearances": freq["total_appearances"],
                "unique_years": freq["unique_years"],
                "year_distribution": freq["year_distribution"],
                "avg_marks": freq["avg_marks"],
                "yield_score": freq["yield_score"],
                "subtopics": freq["subtopics"],
            },
            "common_error_patterns": selected_errors,
            "syllabus_anchors": selected_syllabus,
            "past_paper_excerpts": selected_questions,
            "concept_excerpts": selected_concepts,
            "matched_diagrams": selected_diagrams,
        }
        return bundle

    def render_bundle_markdown(self, bundle: dict[str, Any]) -> str:
        """Render a context bundle into clean, LLM-ready and PDF-ready Markdown."""
        lines: list[str] = []
        lines.append(f"# {bundle['chapter']}")
        freq = bundle["question_frequency"]
        year_str = ", ".join(f"{yr} ({cnt})" for yr, cnt in freq["year_distribution"].items()) or "None indexed"
        lines.append(
            f"**Corpus Yield:** {freq['total_appearances']} past-paper hits across "
            f"{freq['unique_years']} years | **Yield Score:** {freq['yield_score']} | "
            f"**Avg Marks:** {freq['avg_marks'] if freq['avg_marks'] is not None else 'N/A'} | "
            f"**Tokens:** ~{bundle['estimated_tokens']}/{bundle['token_budget']}"
        )
        lines.append(f"**Year Spread:** {year_str}")
        lines.append("")

        if freq.get("subtopics"):
            lines.append("## Topic-Level Question Frequency")
            lines.append("| Subtopic | Appearances | Yield Score | Years |")
            lines.append("| --- | ---: | ---: | --- |")
            for st in freq["subtopics"]:
                yrs = ", ".join(f"{y}:{c}" for y, c in st["years"].items()) or "-"
                lines.append(f"| {st['subtopic']} | {st['appearances']} | {st['yield_score']} | {yrs} |")
            lines.append("")

        if bundle["common_error_patterns"]:
            lines.append("## Examiner Error Patterns & Critical Traps")
            for err in bundle["common_error_patterns"]:
                yrs = f" ({', '.join(map(str, err['years']))})" if err["years"] else ""
                lines.append(
                    f"> **[CRITICAL TRAP — {err['pattern_type'].replace('_', ' ').title()}]** "
                    f"(x{err['occurrences']}{yrs}): {err['summary']}"
                )
            lines.append("")

        if bundle["syllabus_anchors"]:
            lines.append("## Syllabus Scope")
            for item in bundle["syllabus_anchors"]:
                lines.append(f"- **[{item['source']} p.{item['page']}]** {item['excerpt']}")
            lines.append("")

        if bundle["past_paper_excerpts"]:
            lines.append("## Past-Paper Questions (BM25 Ranked)")
            for item in bundle["past_paper_excerpts"]:
                meta_bits = [item["source"], f"p.{item['page']}"]
                if item["year"]:
                    meta_bits.append(str(item["year"]))
                if item["question_ref"]:
                    meta_bits.append(item["question_ref"])
                if item["marks"]:
                    meta_bits.append(f"{item['marks']}M")
                lines.append(f"- **({' | '.join(meta_bits)})** {item['excerpt']}")
            lines.append("")

        if bundle["concept_excerpts"]:
            lines.append("## Core Textbook & Reference Excerpts")
            for item in bundle["concept_excerpts"]:
                heading = f" — {item['heading']}" if item["heading"] else ""
                lines.append(f"- **[{item['source']} p.{item['page']}{heading}]** {item['excerpt']}")
            lines.append("")

        if bundle["matched_diagrams"]:
            lines.append("## Auto-Matched Diagrams")
            for diag in bundle["matched_diagrams"]:
                lines.append(
                    f"- **{diag['caption']}** (`{diag['image_path']}`, {diag['dimensions']}, "
                    f"score={diag['relevance_score']})"
                )
            lines.append("")

        return "\n".join(lines).strip() + "\n"

    def export_bundle(
        self,
        bundle: dict[str, Any],
        output_path: str | os.PathLike[str],
        *,
        fmt: str = "markdown",
    ) -> Path:
        out = Path(output_path)
        if fmt.lower() == "json":
            return _atomic_write_text(out, json.dumps(bundle, indent=2, ensure_ascii=False) + "\n")
        return _atomic_write_text(out, self.render_bundle_markdown(bundle))
