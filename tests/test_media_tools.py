"""Tests for Pillar 3b: Dead-Silence Cutter & 9:16 Vertical Shorts Slicer (unit + real FFmpeg E2E)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from core.media_tools import (
    Segment,
    build_shorts_filtergraph,
    build_silence_cut_filtergraph,
    compute_keep_segments,
    format_ass_timestamp,
    generate_ass_captions,
    parse_caption_lines,
    parse_silencedetect_log,
    parse_timestamp,
    plan_silence_removal,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
FFMPEG_OK = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def test_timestamp_and_ass_formatting() -> None:
    assert parse_timestamp("01:02:03.5") == pytest.approx(3723.5)
    assert parse_timestamp("02:15") == pytest.approx(135.0)
    assert format_ass_timestamp(65.37) == "0:01:05.37"


def test_silence_parsing_padding_and_merging() -> None:
    log = (
        "[silencedetect @ 0x1] silence_start: 2.0\n"
        "[silencedetect @ 0x1] silence_end: 5.0 | silence_duration: 3.0\n"
        "[silencedetect @ 0x1] silence_start: 8.5\n"
    )
    silences = parse_silencedetect_log(log, total_duration=10.0)
    assert len(silences) == 2
    assert silences[0].start == pytest.approx(2.0)
    assert silences[0].end == pytest.approx(5.0)
    assert silences[1].end == pytest.approx(10.0)

    plan = plan_silence_removal(log, total_duration=10.0, pad_sec=0.1, has_video=True)
    assert plan["needs_cut"] is True
    assert plan["keep_count"] == 2
    assert plan["removed_duration"] > 3.5
    assert "concat=n=2:v=1:a=1[outv][outa]" in plan["filtergraph"]


def test_ass_caption_generation_with_highlight_and_rebasing() -> None:
    caps = parse_caption_lines("10.0|12.5|90% miss this sign|90%\n12.6|15.0|Always mark -E first")
    ass = generate_ass_captions(caps, play_res_x=720, play_res_y=1280, clip_start_sec=10.0, rebase_to_clip=True)
    assert "PlayResX: 720" in ass
    assert "PlayResY: 1280" in ass
    assert "Dialogue: 0,0:00:00.00,0:00:02.50,OpenEduCap" in ass
    assert r"{\c&H0088FF00&}90%{\c&H00FFFFFF&}" in ass


def test_build_shorts_filtergraph_dual_and_single_source(tmp_path: Path) -> None:
    ass_file = tmp_path / "caps.ass"
    ass_file.write_text("[Script Info]\n", encoding="utf-8")

    fg_dual = build_shorts_filtergraph(
        start_sec=5.0,
        end_sec=20.0,
        hook_text="68% Miss This Sign",
        width=720,
        height=1280,
        dual_source=True,
        ass_path=ass_file,
    )
    assert "[banner][slide][cam]vstack=inputs=3[stacked]" in fg_dual
    assert "[stacked]ass=" in fg_dual

    fg_single = build_shorts_filtergraph(
        start_sec=0.0,
        end_sec=10.0,
        hook_text="Single Source PiP",
        dual_source=False,
    )
    assert "split=2[src_slide][src_cam]" in fg_single


def _probe_video(path: Path) -> tuple[int, int, float]:
    res = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height:format=duration",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    data = json.loads(res.stdout)
    stream = data["streams"][0]
    return int(stream["width"]), int(stream["height"]), float(data["format"]["duration"])


@pytest.mark.skipif(not FFMPEG_OK, reason="ffmpeg/ffprobe not installed")
def test_e2e_studio_engine_silence_cutter_real_ffmpeg(tmp_path: Path) -> None:
    """Synthesize a 6s video with 2s tone + 2s dead silence + 2s tone and verify studio_engine.sh trims it."""
    src_video = tmp_path / "lecture_with_silence.mp4"
    out_video = tmp_path / "lecture_trimmed.mp4"

    # 2s 440Hz tone + 2s pure silence + 2s 660Hz tone over a 6s color video
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=#111122:s=640x360:d=6:r=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=mono:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=660:duration=2",
            "-filter_complex",
            "[1:a][2:a][3:a]concat=n=3:v=0:a=1[a]",
            "-map",
            "0:v",
            "-map",
            "[a]",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(src_video),
        ],
        check=True,
    )

    res = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "studio_engine.sh"),
            "silence",
            str(src_video),
            str(out_video),
            "--noise",
            "-35",
            "--min-silence",
            "0.5",
            "--pad",
            "0.1",
        ],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert res.returncode == 0, f"stderr={res.stderr}\nstdout={res.stdout}"
    assert out_video.exists()
    w, h, dur = _probe_video(out_video)
    assert (w, h) == (640, 360)
    # Original 6.0s minus ~1.8s silence -> should be roughly 3.8s - 4.5s
    assert 3.5 <= dur <= 4.7, f"Expected trimmed duration ~4.2s, got {dur}s"


@pytest.mark.skipif(not FFMPEG_OK, reason="ffmpeg/ffprobe not installed")
def test_e2e_studio_engine_9_16_shorts_slicer_real_ffmpeg(tmp_path: Path) -> None:
    """Synthesize slide + facecam videos and slice a real 720x1280 9:16 Short with hook banner & ASS captions."""
    slide_vid = tmp_path / "slide.mp4"
    cam_vid = tmp_path / "facecam.mp4"
    caps_json = tmp_path / "captions.json"
    out_short = tmp_path / "short_9x16.mp4"

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1280x720:rate=30:duration=4",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(slide_vid),
        ],
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "smptebars=size=640x480:rate=30:duration=4",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=520:duration=4",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(cam_vid),
        ],
        check=True,
    )

    caps_json.write_text(
        json.dumps(
            [
                {"start": 0.2, "end": 1.4, "text": "68% flip the KVL cell sign", "highlight": "68%"},
                {"start": 1.5, "end": 2.8, "text": "Plus to minus is always -E", "highlight": "-E"},
            ]
        ),
        encoding="utf-8",
    )

    res = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "studio_engine.sh"),
            "shorts",
            "--slide",
            str(slide_vid),
            "--facecam",
            str(cam_vid),
            "--start",
            "0.5",
            "--end",
            "3.5",
            "--hook",
            "68% Miss This KVL Trap",
            "--captions",
            str(caps_json),
            "--resolution",
            "720x1280",
            "--output",
            str(out_short),
        ],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert res.returncode == 0, f"stderr={res.stderr}\nstdout={res.stdout}"
    assert out_short.exists()
    w, h, dur = _probe_video(out_short)
    assert (w, h) == (720, 1280)
    assert 2.6 <= dur <= 3.4
