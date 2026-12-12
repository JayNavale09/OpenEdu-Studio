#!/usr/bin/env python3
"""
FFmpeg media pipeline helpers for OpenEdu-Studio v2.0.

Handles precision floating-point tasks that are fragile in pure Bash:
1. Parsing FFmpeg `silencedetect` logs into padded, merged keep-segments and
   `-filter_complex_script` files (avoids OS ARG_MAX limits on long lectures).
2. Generating styled ASS (Advanced SubStation Alpha) subtitle files from
   timestamp pairs for 9:16 vertical Shorts/Reels.
3. Building atomic 9:16 vertical Shorts filtergraphs (top hook banner +
   upper slide + bottom facecam + burned-in ASS captions).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import textwrap
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence


_SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)")


@dataclass
class Segment:
    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


def parse_timestamp(value: str | int | float) -> float:
    """Parse seconds, MM:SS(.ms), HH:MM:SS(.ms), or compact HHMMSS into float seconds."""
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    text = str(value).strip()
    if not text:
        return 0.0
    if ":" in text:
        parts = text.split(":")
        if len(parts) == 3:
            return max(0.0, int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2]))
        if len(parts) == 2:
            return max(0.0, int(parts[0]) * 60 + float(parts[1]))
        return max(0.0, float(parts[0]))
    try:
        return max(0.0, float(text))
    except ValueError as exc:
        raise ValueError(f"Invalid timestamp: '{value}'") from exc


def format_ass_timestamp(seconds: float) -> str:
    """Format seconds into ASS H:MM:SS.cc (centiseconds)."""
    total_cs = max(0, int(round(seconds * 100)))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def detect_system_font(preferred: str | None = None) -> str | None:
    """Find a readable TrueType/OpenType sans-serif font across Termux, Linux, and macOS."""
    candidates = [
        preferred,
        "/system/fonts/Roboto-Bold.ttf",
        "/system/fonts/Roboto-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/Library/Fonts/Arial.ttf",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def escape_drawtext(text: str) -> str:
    """Escape text safely for FFmpeg `drawtext=text='...'`."""
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


def escape_ffmpeg_filter_path(path: str | os.PathLike[str]) -> str:
    """Escape a filesystem path for FFmpeg filter options like `ass='...'` or `fontfile='...'`."""
    raw = str(Path(path).resolve())
    return (
        raw.replace("\\", "/")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


# ----------------------------------------------------------------------
# 1. Automated Dead-Silence Removal Planning
# ----------------------------------------------------------------------

def parse_silencedetect_log(log_text: str, total_duration: float) -> list[Segment]:
    """Extract silenced intervals from FFmpeg `silencedetect` stderr output."""
    silences: list[Segment] = []
    open_start: float | None = None

    for line in log_text.splitlines():
        m_start = _SILENCE_START_RE.search(line)
        if m_start:
            open_start = float(m_start.group(1))
            continue
        m_end = _SILENCE_END_RE.search(line)
        if m_end:
            end_t = float(m_end.group(1))
            start_t = open_start if open_start is not None else 0.0
            if end_t > start_t:
                silences.append(Segment(start=max(0.0, start_t), end=min(total_duration, end_t)))
            open_start = None

    if open_start is not None and total_duration > open_start:
        silences.append(Segment(start=max(0.0, open_start), end=total_duration))

    return silences


def compute_keep_segments(
    silences: Sequence[Segment],
    total_duration: float,
    *,
    pad_sec: float = 0.12,
    merge_gap_sec: float = 0.15,
    min_keep_sec: float = 0.15,
) -> list[Segment]:
    """Invert silence intervals into padded, merged non-silent speech segments."""
    if total_duration <= 0:
        return []
    if not silences:
        return [Segment(0.0, total_duration)]

    sorted_silences = sorted(silences, key=lambda s: s.start)
    raw_keeps: list[Segment] = []
    cursor = 0.0

    for sil in sorted_silences:
        seg_start = max(0.0, cursor - pad_sec) if cursor > 0 else 0.0
        seg_end = min(total_duration, sil.start + pad_sec)
        if seg_end - seg_start >= min_keep_sec and sil.start > cursor:
            raw_keeps.append(Segment(seg_start, seg_end))
        cursor = max(cursor, sil.end)

    if cursor < total_duration:
        seg_start = max(0.0, cursor - pad_sec)
        if total_duration - seg_start >= min_keep_sec:
            raw_keeps.append(Segment(seg_start, total_duration))

    if not raw_keeps:
        return []

    merged: list[Segment] = [raw_keeps[0]]
    for seg in raw_keeps[1:]:
        prev = merged[-1]
        if seg.start <= prev.end + merge_gap_sec:
            merged[-1] = Segment(prev.start, max(prev.end, seg.end))
        else:
            merged.append(seg)
    return merged


def build_silence_cut_filtergraph(
    keep_segments: Sequence[Segment],
    *,
    has_video: bool = True,
    denoise_audio: bool = False,
) -> str:
    """Build an FFmpeg filter_complex graph that concatenates kept segments with tight A/V sync."""
    if not keep_segments:
        raise ValueError("No non-silent segments to keep.")

    lines: list[str] = []
    concat_inputs: list[str] = []
    for idx, seg in enumerate(keep_segments):
        s = f"{seg.start:.3f}"
        e = f"{seg.end:.3f}"
        if has_video:
            lines.append(f"[0:v]trim=start={s}:end={e},setpts=PTS-STARTPTS[v{idx}]")
            concat_inputs.append(f"[v{idx}]")
        lines.append(f"[0:a]atrim=start={s}:end={e},asetpts=PTS-STARTPTS[a{idx}]")
        concat_inputs.append(f"[a{idx}]")

    n = len(keep_segments)
    if has_video:
        audio_label = "[acut]" if denoise_audio else "[outa]"
        lines.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=1[outv]{audio_label}")
    else:
        audio_label = "[acut]" if denoise_audio else "[outa]"
        lines.append(f"{''.join(concat_inputs)}concat=n={n}:v=0:a=1{audio_label}")

    if denoise_audio:
        lines.append("[acut]highpass=f=120,afftdn=nr=12:nf=-25,dynaudnorm=p=0.9:m=100[outa]")

    return ";\n".join(lines) + "\n"


def plan_silence_removal(
    log_text: str,
    total_duration: float,
    *,
    pad_sec: float = 0.12,
    merge_gap_sec: float = 0.15,
    min_keep_sec: float = 0.15,
    has_video: bool = True,
    denoise_audio: bool = False,
) -> dict[str, Any]:
    """Compute silence removal statistics and filtergraph script."""
    silences = parse_silencedetect_log(log_text, total_duration)
    keeps = compute_keep_segments(
        silences,
        total_duration,
        pad_sec=pad_sec,
        merge_gap_sec=merge_gap_sec,
        min_keep_sec=min_keep_sec,
    )
    kept_sec = sum(seg.duration for seg in keeps)
    removed_sec = max(0.0, total_duration - kept_sec)
    reduction_pct = round((removed_sec / total_duration) * 100.0, 2) if total_duration > 0 else 0.0
    needs_cut = len(silences) > 0 and len(keeps) > 0 and removed_sec >= 0.25

    filtergraph = ""
    if needs_cut:
        filtergraph = build_silence_cut_filtergraph(
            keeps,
            has_video=has_video,
            denoise_audio=denoise_audio,
        )

    return {
        "total_duration": round(total_duration, 3),
        "kept_duration": round(kept_sec, 3),
        "removed_duration": round(removed_sec, 3),
        "reduction_pct": reduction_pct,
        "silence_count": len(silences),
        "keep_count": len(keeps),
        "needs_cut": needs_cut,
        "keep_segments": [asdict(s) for s in keeps],
        "filtergraph": filtergraph,
    }


# ----------------------------------------------------------------------
# 2. Styled ASS Captions Generator for 9:16 Vertical Shorts/Reels
# ----------------------------------------------------------------------

def _escape_ass_text(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def _wrap_caption_ass(text: str, max_chars_per_line: int = 26) -> str:
    lines = textwrap.wrap(text.strip(), width=max_chars_per_line, break_long_words=False)
    return r"\N".join(lines[:3]) if lines else ""


def parse_caption_lines(raw_text: str) -> list[dict[str, Any]]:
    """Parse pipe-delimited `start|end|text[|highlight]` caption lines."""
    captions: list[dict[str, Any]] = []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = [p.strip() for p in stripped.split("|")]
        if len(parts) < 3:
            continue
        entry: dict[str, Any] = {
            "start": parse_timestamp(parts[0]),
            "end": parse_timestamp(parts[1]),
            "text": parts[2],
        }
        if len(parts) >= 4 and parts[3]:
            entry["highlight"] = parts[3]
        captions.append(entry)
    return captions


def generate_ass_captions(
    captions: Sequence[dict[str, Any]],
    *,
    play_res_x: int = 720,
    play_res_y: int = 1280,
    clip_start_sec: float = 0.0,
    rebase_to_clip: bool = False,
    font_name: str = "DejaVu Sans",
    highlight_bgr: str = "&H0088FF00&",
) -> str:
    """Generate a styled ASS subtitle script positioned in the safe visual center seam."""
    scale = play_res_y / 1280.0
    font_size = max(24, int(round(44 * scale)))
    outline = max(2, int(round(4 * scale)))
    shadow = max(1, int(round(2 * scale)))
    margin_lr = int(round(44 * scale))
    # Position around the seam between top slide and bottom facecam (~44% from bottom)
    margin_v = int(round(play_res_y * 0.43))

    header = f"""[Script Info]
Title: OpenEdu Studio Vertical Shorts Captions
ScriptType: v4.00+
WrapStyle: 2
ScaledBorderAndShadow: yes
PlayResX: {play_res_x}
PlayResY: {play_res_y}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: OpenEduCap,{font_name},{font_size},&H00FFFFFF,&H0000E5FF,&H000A0A0C,&H96000000,-1,0,0,0,100,100,0,0,1,{outline},{shadow},2,{margin_lr},{margin_lr},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []
    for item in captions:
        start_s = parse_timestamp(item["start"])
        end_s = parse_timestamp(item["end"])
        if rebase_to_clip:
            start_s = max(0.0, start_s - clip_start_sec)
            end_s = max(0.0, end_s - clip_start_sec)
        if end_s <= start_s:
            continue

        raw_txt = str(item.get("text") or "").strip()
        if not raw_txt:
            continue

        wrapped = _wrap_caption_ass(_escape_ass_text(raw_txt))
        highlight = str(item.get("highlight") or "").strip()
        if highlight:
            esc_hl = _escape_ass_text(highlight)
            wrapped = re.sub(
                re.escape(esc_hl),
                lambda m: f"{{\\c{highlight_bgr}}}{m.group(0)}{{\\c&H00FFFFFF&}}",
                wrapped,
                count=1,
                flags=re.IGNORECASE,
            )

        events.append(
            f"Dialogue: 0,{format_ass_timestamp(start_s)},{format_ass_timestamp(end_s)},"
            f"OpenEduCap,,0,0,0,,{wrapped}"
        )

    return header + "\n".join(events) + "\n"


# ----------------------------------------------------------------------
# 3. 9:16 Vertical Shorts/Reels Filtergraph Builder
# ----------------------------------------------------------------------

def build_shorts_filtergraph(
    *,
    start_sec: float,
    end_sec: float,
    hook_text: str,
    width: int = 720,
    height: int = 1280,
    dual_source: bool = True,
    slide_crop: str | None = None,
    cam_crop: str | None = None,
    ass_path: str | os.PathLike[str] | None = None,
    font_path: str | None = None,
    denoise_audio: bool = True,
) -> str:
    """
    Build a 9:16 vertical Shorts filter_complex graph:
      - Top Hook Banner (16% height) with cyan accent rule and wrapped headline
      - Upper Slide Frame (42% height, aspect-preserved + black padded)
      - Bottom Facecam Frame (42% height, aspect-filled + center-cropped)
      - Burned-in ASS captions (if provided)
    """
    duration = max(0.5, end_sec - start_sec)
    banner_h = int(round(height * 0.16))
    banner_h -= banner_h % 2
    slide_h = int(round(height * 0.42))
    slide_h -= slide_h % 2
    cam_h = height - banner_h - slide_h

    scale = height / 1280.0
    hook_font_size = max(24, int(round(34 * scale)))
    wrapped_hook = "\n".join(textwrap.wrap(hook_text.strip() or "Exam Trap Alert", width=26)[:2])
    hook_lines = wrapped_hook.splitlines()

    resolved_font = detect_system_font(font_path)
    font_opt = f"fontfile='{escape_ffmpeg_filter_path(resolved_font)}':" if resolved_font else ""

    # Top hook banner drawn on a black canvas with a crisp cyan bottom divider line
    banner_chain = [
        f"color=c=#050507:s={width}x{banner_h}:d={duration:.3f}:r=30",
        f"drawbox=x=0:y={banner_h - 4}:w={width}:h=4:color=#00E5FF@0.95:t=fill",
    ]
    if len(hook_lines) == 1:
        esc_line = escape_drawtext(hook_lines[0])
        banner_chain.append(
            f"drawtext={font_opt}text='{esc_line}':fontcolor=#00FF88:fontsize={hook_font_size}:"
            f"x=(w-text_w)/2:y=(h-text_h)/2"
        )
    else:
        line_gap = int(round(10 * scale))
        y1 = f"(h/2)-text_h-{line_gap // 2}"
        y2 = f"(h/2)+{line_gap // 2}"
        banner_chain.append(
            f"drawtext={font_opt}text='{escape_drawtext(hook_lines[0])}':fontcolor=#00FF88:"
            f"fontsize={hook_font_size}:x=(w-text_w)/2:y={y1}"
        )
        banner_chain.append(
            f"drawtext={font_opt}text='{escape_drawtext(hook_lines[1])}':fontcolor=#FFFFFF:"
            f"fontsize={hook_font_size}:x=(w-text_w)/2:y={y2}"
        )
    banner_filter = ",".join(banner_chain) + "[banner]"

    parts: list[str] = [banner_filter]
    trim_spec = f"fps=30,trim=start={start_sec:.3f}:duration={duration:.3f},setpts=PTS-STARTPTS"

    if dual_source:
        slide_pre = f"{slide_crop}," if slide_crop else ""
        cam_pre = f"{cam_crop}," if cam_crop else ""
        parts.append(
            f"[0:v]{trim_spec},{slide_pre}"
            f"scale={width}:{slide_h}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{slide_h}:(ow-iw)/2:(oh-ih)/2:color=#000000,"
            f"drawbox=x=0:y={slide_h - 2}:w={width}:h=2:color=#1F262E:t=fill[slide]"
        )
        parts.append(
            f"[1:v]{trim_spec},{cam_pre}"
            f"scale={width}:{cam_h}:force_original_aspect_ratio=increase,"
            f"crop={width}:{cam_h}[cam]"
        )
        audio_in = "[1:a]"
    else:
        # Single-source lecture (e.g. 16:9 PiP recording): split into slide & facecam crops
        s_crop = slide_crop or "crop=iw:ih:0:0"
        c_crop = cam_crop or "crop=iw*0.28:ih*0.45:iw*0.70:ih*0.04"
        parts.append(f"[0:v]{trim_spec},split=2[src_slide][src_cam]")
        parts.append(
            f"[src_slide]{s_crop},"
            f"scale={width}:{slide_h}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{slide_h}:(ow-iw)/2:(oh-ih)/2:color=#000000,"
            f"drawbox=x=0:y={slide_h - 2}:w={width}:h=2:color=#1F262E:t=fill[slide]"
        )
        parts.append(
            f"[src_cam]{c_crop},"
            f"scale={width}:{cam_h}:force_original_aspect_ratio=increase,"
            f"crop={width}:{cam_h}[cam]"
        )
        audio_in = "[0:a]"

    if ass_path:
        esc_ass = escape_ffmpeg_filter_path(ass_path)
        parts.append("[banner][slide][cam]vstack=inputs=3[stacked]")
        parts.append(f"[stacked]ass='{esc_ass}'[outv]")
    else:
        parts.append("[banner][slide][cam]vstack=inputs=3[outv]")

    if denoise_audio:
        parts.append(
            f"{audio_in}atrim=start={start_sec:.3f}:duration={duration:.3f},"
            f"asetpts=PTS-STARTPTS,highpass=f=120,afftdn=nr=12:nf=-25,dynaudnorm=p=0.9:m=100[outa]"
        )
    else:
        parts.append(
            f"{audio_in}atrim=start={start_sec:.3f}:duration={duration:.3f},asetpts=PTS-STARTPTS[outa]"
        )

    return ";\n".join(parts) + "\n"


# ----------------------------------------------------------------------
# CLI Bridge for studio_engine.sh
# ----------------------------------------------------------------------

def _cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OpenEdu Studio FFmpeg media planning utilities")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sil = sub.add_parser("silence-plan", help="Parse silencedetect log and write FFmpeg filtergraph script")
    p_sil.add_argument("--log", required=True, help="Path to silencedetect stderr log")
    p_sil.add_argument("--duration", type=float, required=True, help="Total input duration in seconds")
    p_sil.add_argument("--pad", type=float, default=0.12)
    p_sil.add_argument("--merge-gap", type=float, default=0.15)
    p_sil.add_argument("--min-keep", type=float, default=0.15)
    p_sil.add_argument("--audio-only", action="store_true")
    p_sil.add_argument("--denoise", action="store_true")
    p_sil.add_argument("--filter-out", required=True, help="Destination path for -filter_complex_script")

    p_sh = sub.add_parser("shorts-plan", help="Generate ASS captions and 9:16 vertical Shorts filtergraph")
    p_sh.add_argument("--start", required=True)
    p_sh.add_argument("--end", required=True)
    p_sh.add_argument("--hook", default="Exam Trap Breakdown")
    p_sh.add_argument("--resolution", default="720x1280")
    p_sh.add_argument("--single-source", action="store_true")
    p_sh.add_argument("--slide-crop", default=None)
    p_sh.add_argument("--cam-crop", default=None)
    p_sh.add_argument("--captions-file", default=None, help="JSON array or pipe-delimited captions file")
    p_sh.add_argument("--rebase-captions", action="store_true")
    p_sh.add_argument("--font", default=None)
    p_sh.add_argument("--no-denoise", action="store_true")
    p_sh.add_argument("--ass-out", default=None)
    p_sh.add_argument("--filter-out", required=True)

    args = parser.parse_args(argv)

    if args.cmd == "silence-plan":
        log_text = Path(args.log).read_text(encoding="utf-8", errors="replace")
        plan = plan_silence_removal(
            log_text,
            args.duration,
            pad_sec=args.pad,
            merge_gap_sec=args.merge_gap,
            min_keep_sec=args.min_keep,
            has_video=not args.audio_only,
            denoise_audio=args.denoise,
        )
        if plan["needs_cut"]:
            Path(args.filter_out).write_text(plan["filtergraph"], encoding="utf-8")
        summary = {k: v for k, v in plan.items() if k != "filtergraph"}
        print(json.dumps(summary))
        return 0

    if args.cmd == "shorts-plan":
        start_s = parse_timestamp(args.start)
        end_s = parse_timestamp(args.end)
        w_str, h_str = args.resolution.lower().split("x", 1)
        width, height = int(w_str), int(h_str)

        ass_used: Path | None = None
        if args.captions_file and args.ass_out:
            cap_path = Path(args.captions_file)
            raw = cap_path.read_text(encoding="utf-8")
            if cap_path.suffix.lower() == ".json":
                cap_items = json.loads(raw)
            else:
                cap_items = parse_caption_lines(raw)
            if cap_items:
                ass_text = generate_ass_captions(
                    cap_items,
                    play_res_x=width,
                    play_res_y=height,
                    clip_start_sec=start_s,
                    rebase_to_clip=args.rebase_captions,
                )
                ass_used = Path(args.ass_out)
                ass_used.parent.mkdir(parents=True, exist_ok=True)
                ass_used.write_text(ass_text, encoding="utf-8")

        fg = build_shorts_filtergraph(
            start_sec=start_s,
            end_sec=end_s,
            hook_text=args.hook,
            width=width,
            height=height,
            dual_source=not args.single_source,
            slide_crop=args.slide_crop,
            cam_crop=args.cam_crop,
            ass_path=ass_used,
            font_path=args.font,
            denoise_audio=not args.no_denoise,
        )
        Path(args.filter_out).write_text(fg, encoding="utf-8")
        print(
            json.dumps(
                {
                    "start_sec": start_s,
                    "end_sec": end_s,
                    "duration_sec": round(max(0.5, end_s - start_s), 3),
                    "resolution": f"{width}x{height}",
                    "ass_path": str(ass_used) if ass_used else None,
                    "filter_path": args.filter_out,
                }
            )
        )
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(_cli())
