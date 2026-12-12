#!/bin/bash
# ==============================================================================
# OpenEdu Studio: CLI Master Rendering, Silence-Cutter & 9:16 Shorts Engine v2.0
# Platform: Headless Linux / Termux / macOS (GPL-3.0 License)
# ==============================================================================

STUDIO_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="${WORKSPACE_DIR:-./media_workspace}"
OUTPUT_DIR="${OUTPUT_DIR:-./rendered_lectures}"
SHORTS_TMP_DIR="${SHORTS_TMP_DIR:-./.shorts_tmp}"
TABLET_HTTP_URL="${TABLET_HTTP_URL:-http://192.168.1.100:8080}"
CREATOR_NAME="${CREATOR_NAME:-Creator}"

FFMPEG_THREADS="${FFMPEG_THREADS:-4}"
FFMPEG_PRESET="${FFMPEG_PRESET:-ultrafast}"
FFMPEG_CRF="${FFMPEG_CRF:-26}"
SILENCE_NOISE_DB="${SILENCE_NOISE_DB:--32}"
SILENCE_MIN_DUR="${SILENCE_MIN_DUR:-0.6}"
SILENCE_PAD_SEC="${SILENCE_PAD_SEC:-0.12}"
SHORTS_RESOLUTION="${SHORTS_RESOLUTION:-720x1280}"

if [ -z "${PYTHON_BIN:-}" ]; then
    if [ -x "$STUDIO_SCRIPT_DIR/.venv/bin/python" ]; then
        PYTHON_BIN="$STUDIO_SCRIPT_DIR/.venv/bin/python"
    else
        PYTHON_BIN="$(command -v python3 || command -v python || echo python3)"
    fi
fi

_detect_default_font() {
    local candidates=(
        "${FONT_PATH:-}"
        "/system/fonts/Roboto-Regular.ttf"
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
        "/System/Library/Fonts/Helvetica.ttc"
    )
    local f
    for f in "${candidates[@]}"; do
        if [ -n "$f" ] && [ -f "$f" ]; then
            echo "$f"
            return 0
        fi
    done
    echo ""
}

FONT_PATH="$(_detect_default_font)"

mkdir -p "$WORKSPACE_DIR" "$OUTPUT_DIR" "$SHORTS_TMP_DIR"

CYAN='\033[1;36m'
GREEN='\033[1;32m'
YELLOW='\033[1;33m'
RED='\033[1;31m'
WHITE='\033[1;37m'
NC='\033[0m'

check_workspace() {
    if [ ! -d "$WORKSPACE_DIR" ]; then
        echo -e "${RED}[X] ERROR: Workspace directory not found at $WORKSPACE_DIR!${NC}"
        return 1
    fi
    return 0
}

parse_seconds() {
    local input=$1
    input=$(echo "$input" | tr -d ' ')
    if [ -z "$input" ]; then echo "0"; return; fi
    if [[ "$input" == *":"* ]]; then
        IFS=':' read -r -a parts <<< "$input"
        if [ ${#parts[@]} -eq 3 ]; then echo $(( 10#${parts[0]} * 3600 + 10#${parts[1]} * 60 + 10#${parts[2]%%.*} ))
        elif [ ${#parts[@]} -eq 2 ]; then echo $(( 10#${parts[0]} * 60 + 10#${parts[1]%%.*} ))
        else echo $(( 10#${parts[0]%%.*} )); fi
        return
    fi
    if [[ "$input" == *"."* ]]; then
        echo "${input%%.*}"
        return
    fi
    while [ ${#input} -lt 6 ]; do input="0${input}"; done
    local H=${input:0:2}; local M=${input:2:2}; local S=${input:4:2}
    echo $(( 10#$H * 3600 + 10#$M * 60 + 10#$S ))
}

get_file_duration() {
    ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 "$1" | cut -d. -f1
}

get_file_duration_float() {
    ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 "$1"
}

has_video_stream() {
    local vcodec
    vcodec=$(ffprobe -v error -select_streams v:0 -show_entries stream=codec_type -of default=noprint_wrappers=1:nokey=1 "$1" 2>/dev/null)
    [ "$vcodec" = "video" ]
}

_resolve_input_path() {
    local p="$1"
    if [ -f "$p" ]; then
        echo "$p"
    elif [ -f "$WORKSPACE_DIR/$p" ]; then
        echo "$WORKSPACE_DIR/$p"
    else
        echo "$p"
    fi
}

wireless_ingest() {
    clear
    echo -e "${CYAN}=== WIRELESS TABLET-TO-LINUX INGESTION ===${NC}"

    today=$(date +%d%m%Y)
    read -p "$(echo -e ${YELLOW}"Enter ingestion date filter (DDMMYYYY) [ENTER for $today]: "${NC})" target_date
    target_date=${target_date:-$today}

    echo -e "${YELLOW}Polling remote daemon at $TABLET_HTTP_URL/list?date=$target_date...${NC}"
    files=$(curl -s --connect-timeout 5 "$TABLET_HTTP_URL/list?date=$target_date")

    if [ -z "$files" ]; then
        echo -e "${RED}[X] No payloads located or target daemon unreachable.${NC}"
        return 1
    fi

    while IFS= read -r file; do
        [ -z "$file" ] && continue
        web_file="${file// /%20}"
        echo -e "${CYAN}--> Pulling asset: $file${NC}"
        if wget -q --show-progress "$TABLET_HTTP_URL/$web_file" -O "$WORKSPACE_DIR/$file"; then
            curl -s "$TABLET_HTTP_URL/delete/$web_file" > /dev/null
            echo -e "${GREEN}[✓] Successfully synced and cleared remote buffer.${NC}"
        fi
    done <<< "$files"
    echo -e "${GREEN}[✓] INGESTION COMPLETE. Assets staged to $WORKSPACE_DIR${NC}"
}

render_pip_lecture() {
    clear
    check_workspace || return 1

    echo -e "${WHITE}--- ENTER RENDER PARAMETERS ---${NC}"
    read -p "$(echo -e ${YELLOW}"Enter background video filename (in workspace): "${NC})" bg_vid
    read -p "$(echo -e ${YELLOW}"Background START time (e.g. 17 or 00:00:17): "${NC})" raw_bg_start
    bg_s_sec=$(parse_seconds "$raw_bg_start")

    read -p "$(echo -e ${YELLOW}"Enter PiP overlay video filename (in workspace): "${NC})" pip_vid
    read -p "$(echo -e ${YELLOW}"PiP START time (e.g. 7 or 00:00:07): "${NC})" raw_pip_start
    pip_s_sec=$(parse_seconds "$raw_pip_start")

    total_pip_sec=$(get_file_duration "$WORKSPACE_DIR/$pip_vid")
    read -p "$(echo -e ${YELLOW}"PiP END time [ENTER for end of file]: "${NC})" raw_pip_end
    if [ -z "$raw_pip_end" ]; then pip_e_sec=$total_pip_sec; else pip_e_sec=$(parse_seconds "$raw_pip_end"); fi

    read -p "$(echo -e ${CYAN}"Enter OUTPUT filename (e.g. lecture_01.mp4): "${NC})" out_vid
    if [[ "$out_vid" != *.mp4 ]]; then out_vid="${out_vid}.mp4"; fi

    render_duration=$(( pip_e_sec - pip_s_sec ))
    if [ "$render_duration" -le 0 ]; then render_duration=30; fi

    local font_arg=""
    if [ -n "$FONT_PATH" ]; then
        font_arg="fontfile=${FONT_PATH}:"
    fi

    BG_FILTER="[0:v]fps=30,trim=start=$bg_s_sec:duration=$render_duration,setpts=PTS-STARTPTS,scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,tpad=stop_mode=clone:stop_duration=3600[bg]"
    PIP_FILTER="[1:v]fps=30,trim=start=$pip_s_sec:duration=$render_duration,setpts=PTS-STARTPTS,scale=135:240,pad=139:244:2:2:color=white@0.9,drawtext=${font_arg}text='$CREATOR_NAME':fontcolor=white:fontsize=10:box=1:boxcolor=black@0.5:boxborderw=3:x=(w-text_w)/2:y=h-th-4[pip]"
    AUDIO_FILTER="[1:a]atrim=start=$pip_s_sec:duration=$render_duration,asetpts=PTS-STARTPTS,highpass=f=120,afftdn=nr=12:nf=-25,dynaudnorm=p=0.9:m=100[outa]"

    echo -e "${CYAN}======================================================${NC}"
    echo -e "${YELLOW}  INITIALIZING ATOMIC SAFE-WRITE 720p RENDER          ${NC}"
    echo -e "${GREEN}  Master Duration: ${render_duration}s${NC}"
    echo -e "${CYAN}======================================================${NC}"

    TEMP_OUT="$WORKSPACE_DIR/temp_render_$$.mp4"

    if ffmpeg -y -nostdin -i "$WORKSPACE_DIR/$bg_vid" -i "$WORKSPACE_DIR/$pip_vid" \
              -filter_complex "$BG_FILTER;$PIP_FILTER;$AUDIO_FILTER;[bg][pip]overlay=W-w-20:20[outv]" \
              -map "[outv]" -map "[outa]" \
              -c:v libx264 -preset "$FFMPEG_PRESET" -crf "$FFMPEG_CRF" -threads "$FFMPEG_THREADS" \
              -c:a aac -b:a 128k -t "$render_duration" "$TEMP_OUT"; then
        mv "$TEMP_OUT" "$OUTPUT_DIR/$out_vid"
        echo -e "${GREEN}[✓] RENDER COMPLETE! Atomically saved to $OUTPUT_DIR/$out_vid${NC}"
    else
        echo -e "${RED}[X] FFMPEG RENDER ENCOUNTERED A CRITICAL ERROR.${NC}"
        rm -f "$TEMP_OUT"
        return 1
    fi
}

# ==============================================================================
# v2.0: Automated Two-Pass Dead-Silence Removal (A/V Sync Safe + Atomic Write)
# Usage:
#   cut_dead_silence <input_file> <output_file> [noise_db] [min_silence_sec] [pad_sec] [--denoise]
#   cut_dead_silence   (interactive mode when called without arguments)
# ==============================================================================
cut_dead_silence() {
    local in_arg="" out_arg="" noise_db="$SILENCE_NOISE_DB" min_sil="$SILENCE_MIN_DUR" pad_sec="$SILENCE_PAD_SEC" denoise_flag=""

    if [ $# -eq 0 ]; then
        check_workspace || return 1
        echo -e "${CYAN}=== AUTOMATED DEAD-SILENCE CUTTER ===${NC}"
        read -p "$(echo -e ${YELLOW}"Input media file (path or filename in workspace): "${NC})" in_arg
        read -p "$(echo -e ${YELLOW}"Output filename (e.g. lecture_trimmed.mp4): "${NC})" out_arg
        read -p "$(echo -e ${YELLOW}"Noise floor dB [ENTER for ${noise_db}]: "${NC})" inp_db
        read -p "$(echo -e ${YELLOW}"Minimum silence seconds [ENTER for ${min_sil}]: "${NC})" inp_min
        read -p "$(echo -e ${YELLOW}"Speech padding seconds [ENTER for ${pad_sec}]: "${NC})" inp_pad
        noise_db="${inp_db:-$noise_db}"
        min_sil="${inp_min:-$min_sil}"
        pad_sec="${inp_pad:-$pad_sec}"
    else
        in_arg="$1"
        out_arg="$2"
        shift 2
        while [ $# -gt 0 ]; do
            case "$1" in
                --noise) noise_db="$2"; shift 2 ;;
                --min-silence) min_sil="$2"; shift 2 ;;
                --pad) pad_sec="$2"; shift 2 ;;
                --denoise) denoise_flag="--denoise"; shift ;;
                *)
                    if [ -z "${_pos1:-}" ]; then noise_db="$1"; _pos1=1
                    elif [ -z "${_pos2:-}" ]; then min_sil="$1"; _pos2=1
                    else pad_sec="$1"; fi
                    shift ;;
            esac
        done
    fi

    local in_path
    in_path="$(_resolve_input_path "$in_arg")"
    if [ ! -f "$in_path" ]; then
        echo -e "${RED}[X] Input file not found: $in_path${NC}"
        return 1
    fi

    local out_path="$out_arg"
    if [[ "$out_path" != */* ]]; then
        out_path="$OUTPUT_DIR/$out_path"
    fi
    mkdir -p "$(dirname "$out_path")" "$SHORTS_TMP_DIR"

    local duration
    duration="$(get_file_duration_float "$in_path")"
    if [ -z "$duration" ]; then
        echo -e "${RED}[X] Unable to probe duration for: $in_path${NC}"
        return 1
    fi

    local audio_only_flag=""
    local is_video=1
    if ! has_video_stream "$in_path"; then
        is_video=0
        audio_only_flag="--audio-only"
    fi

    local run_id="sil_$$_$(date +%s)"
    local sil_log="$SHORTS_TMP_DIR/${run_id}.log"
    local filter_script="$SHORTS_TMP_DIR/${run_id}.fg"
    local ext="${out_path##*.}"
    local temp_out="$(dirname "$out_path")/.tmp_${run_id}.${ext}"

    echo -e "${CYAN}[1/2] Scanning dead silence (threshold=${noise_db}dB, min=${min_sil}s)...${NC}"
    if ! ffmpeg -hide_banner -nostdin -i "$in_path" \
            -af "silencedetect=noise=${noise_db}dB:d=${min_sil}" \
            -f null - 2> "$sil_log"; then
        echo -e "${RED}[X] FFmpeg silencedetect pass failed.${NC}"
        rm -f "$sil_log"
        return 1
    fi

    local plan_json
    plan_json="$(PYTHONPATH="$STUDIO_SCRIPT_DIR" "$PYTHON_BIN" -m core.media_tools silence-plan \
        --log "$sil_log" \
        --duration "$duration" \
        --pad "$pad_sec" \
        $audio_only_flag \
        $denoise_flag \
        --filter-out "$filter_script")"

    local needs_cut removed_sec reduction_pct keep_count
    needs_cut="$(echo "$plan_json" | "$PYTHON_BIN" -c 'import sys,json; print("1" if json.load(sys.stdin)["needs_cut"] else "0")')"
    removed_sec="$(echo "$plan_json" | "$PYTHON_BIN" -c 'import sys,json; print(json.load(sys.stdin)["removed_duration"])')"
    reduction_pct="$(echo "$plan_json" | "$PYTHON_BIN" -c 'import sys,json; print(json.load(sys.stdin)["reduction_pct"])')"
    keep_count="$(echo "$plan_json" | "$PYTHON_BIN" -c 'import sys,json; print(json.load(sys.stdin)["keep_count"])')"

    if [ "$needs_cut" = "0" ]; then
        echo -e "${YELLOW}[i] No significant dead silence detected (0 cuts needed). Copying stream atomically.${NC}"
        if ffmpeg -y -nostdin -loglevel error -i "$in_path" -c copy "$temp_out"; then
            mv "$temp_out" "$out_path"
            rm -f "$sil_log" "$filter_script"
            echo -e "${GREEN}[✓] Saved unchanged stream to $out_path${NC}"
            return 0
        else
            rm -f "$sil_log" "$filter_script" "$temp_out"
            return 1
        fi
    fi

    echo -e "${CYAN}[2/2] Cutting dead silence: keeping ${keep_count} segments (-${removed_sec}s / -${reduction_pct}%)...${NC}"

    local rc=0
    if [ "$is_video" -eq 1 ]; then
        ffmpeg -y -nostdin -loglevel error -i "$in_path" \
            -filter_complex_script "$filter_script" \
            -map "[outv]" -map "[outa]" \
            -c:v libx264 -preset "$FFMPEG_PRESET" -crf "$FFMPEG_CRF" -threads "$FFMPEG_THREADS" \
            -c:a aac -b:a 128k -movflags +faststart "$temp_out" || rc=$?
    else
        ffmpeg -y -nostdin -loglevel error -i "$in_path" \
            -filter_complex_script "$filter_script" \
            -map "[outa]" \
            -c:a aac -b:a 128k "$temp_out" || rc=$?
    fi

    rm -f "$sil_log" "$filter_script"
    if [ "$rc" -eq 0 ]; then
        mv "$temp_out" "$out_path"
        echo -e "${GREEN}[✓] SILENCE CUT COMPLETE (-${removed_sec}s / -${reduction_pct}%) -> $out_path${NC}"
        return 0
    else
        rm -f "$temp_out"
        echo -e "${RED}[X] Silence-cut FFmpeg render failed.${NC}"
        return 1
    fi
}

# ==============================================================================
# v2.0: 9:16 Vertical Shorts/Reels Slicer
# Stacks Top Hook Banner + Upper Slide + Bottom Facecam + Burned-in ASS Captions
#
# Usage (CLI):
#   slice_vertical_shorts --slide slide.mp4 [--facecam cam.mp4] \
#       --start 00:00:05 --end 00:00:35 --hook "90% Miss This Sign" \
#       [--captions caps.json] [--rebase-captions] [--resolution 720x1280] \
#       [--slide-crop "crop=..."] [--cam-crop "crop=..."] [--no-denoise] \
#       --output short_01.mp4
# ==============================================================================
slice_vertical_shorts() {
    local slide_arg="" cam_arg="" start_ts="" end_ts="" hook_text="Exam Trap Breakdown"
    local captions_file="" rebase_flag="" resolution="$SHORTS_RESOLUTION"
    local slide_crop="" cam_crop="" no_denoise="" out_arg=""

    if [ $# -eq 0 ]; then
        check_workspace || return 1
        echo -e "${CYAN}=== 9:16 VERTICAL SHORTS / REELS SLICER ===${NC}"
        read -p "$(echo -e ${YELLOW}"Slide / main lecture video: "${NC})" slide_arg
        read -p "$(echo -e ${YELLOW}"Separate facecam video [ENTER for single-source PiP crop]: "${NC})" cam_arg
        read -p "$(echo -e ${YELLOW}"Clip START time (e.g. 00:01:10 or 70): "${NC})" start_ts
        read -p "$(echo -e ${YELLOW}"Clip END time (e.g. 00:01:45 or 105): "${NC})" end_ts
        read -p "$(echo -e ${YELLOW}"Top hook banner text: "${NC})" hook_text
        read -p "$(echo -e ${YELLOW}"Captions JSON/pipe file [ENTER to skip]: "${NC})" captions_file
        read -p "$(echo -e ${CYAN}"Output Short filename (e.g. short_01.mp4): "${NC})" out_arg
    else
        while [ $# -gt 0 ]; do
            case "$1" in
                --slide|--input|-i) slide_arg="$2"; shift 2 ;;
                --facecam|--cam) cam_arg="$2"; shift 2 ;;
                --start|-s) start_ts="$2"; shift 2 ;;
                --end|-e) end_ts="$2"; shift 2 ;;
                --hook) hook_text="$2"; shift 2 ;;
                --captions|-c) captions_file="$2"; shift 2 ;;
                --rebase-captions) rebase_flag="--rebase-captions"; shift ;;
                --resolution|-r) resolution="$2"; shift 2 ;;
                --slide-crop) slide_crop="$2"; shift 2 ;;
                --cam-crop) cam_crop="$2"; shift 2 ;;
                --no-denoise) no_denoise="--no-denoise"; shift ;;
                --output|-o) out_arg="$2"; shift 2 ;;
                *) echo -e "${RED}[X] Unknown flag: $1${NC}"; return 1 ;;
            esac
        done
    fi

    local slide_path
    slide_path="$(_resolve_input_path "$slide_arg")"
    if [ ! -f "$slide_path" ]; then
        echo -e "${RED}[X] Slide/source video not found: $slide_path${NC}"
        return 1
    fi

    local dual_mode=0
    local cam_path=""
    if [ -n "$cam_arg" ]; then
        cam_path="$(_resolve_input_path "$cam_arg")"
        if [ ! -f "$cam_path" ]; then
            echo -e "${RED}[X] Facecam video not found: $cam_path${NC}"
            return 1
        fi
        dual_mode=1
    fi

    if [ -z "$out_arg" ]; then
        out_arg="short_$(date +%Y%m%d_%H%M%S).mp4"
    fi
    if [[ "$out_arg" != *.mp4 ]]; then out_arg="${out_arg}.mp4"; fi
    local out_path="$out_arg"
    if [[ "$out_path" != */* ]]; then
        out_path="$OUTPUT_DIR/$out_path"
    fi
    mkdir -p "$(dirname "$out_path")" "$SHORTS_TMP_DIR"

    local run_id="short_$$_$(date +%s)"
    local ass_out="$SHORTS_TMP_DIR/${run_id}.ass"
    local filter_script="$SHORTS_TMP_DIR/${run_id}.fg"
    local temp_out="$(dirname "$out_path")/.tmp_${run_id}.mp4"

    local py_args=(
        -m core.media_tools shorts-plan
        --start "${start_ts:-0}"
        --end "${end_ts:-15}"
        --hook "$hook_text"
        --resolution "$resolution"
        --filter-out "$filter_script"
    )
    if [ "$dual_mode" -eq 0 ]; then
        py_args+=(--single-source)
    fi
    if [ -n "$slide_crop" ]; then py_args+=(--slide-crop "$slide_crop"); fi
    if [ -n "$cam_crop" ]; then py_args+=(--cam-crop "$cam_crop"); fi
    if [ -n "$captions_file" ] && [ -f "$captions_file" ]; then
        py_args+=(--captions-file "$captions_file" --ass-out "$ass_out")
    fi
    if [ -n "$rebase_flag" ]; then py_args+=("$rebase_flag"); fi
    if [ -n "$FONT_PATH" ]; then py_args+=(--font "$FONT_PATH"); fi
    if [ -n "$no_denoise" ]; then py_args+=("$no_denoise"); fi

    local meta_json
    meta_json="$(PYTHONPATH="$STUDIO_SCRIPT_DIR" "$PYTHON_BIN" "${py_args[@]}")" || {
        echo -e "${RED}[X] Failed to build 9:16 Shorts filtergraph.${NC}"
        return 1
    }

    local dur_sec
    dur_sec="$(echo "$meta_json" | "$PYTHON_BIN" -c 'import sys,json; print(json.load(sys.stdin)["duration_sec"])')"

    echo -e "${CYAN}======================================================${NC}"
    echo -e "${YELLOW}  SLICING 9:16 VERTICAL SHORT (${resolution}, ${dur_sec}s)${NC}"
    echo -e "${GREEN}  Hook: ${hook_text}${NC}"
    echo -e "${CYAN}======================================================${NC}"

    local rc=0
    if [ "$dual_mode" -eq 1 ]; then
        ffmpeg -y -nostdin -loglevel error \
            -i "$slide_path" -i "$cam_path" \
            -filter_complex_script "$filter_script" \
            -map "[outv]" -map "[outa]" \
            -c:v libx264 -preset "$FFMPEG_PRESET" -crf "$FFMPEG_CRF" -threads "$FFMPEG_THREADS" \
            -pix_fmt yuv420p -c:a aac -b:a 128k -t "$dur_sec" -movflags +faststart \
            "$temp_out" || rc=$?
    else
        ffmpeg -y -nostdin -loglevel error \
            -i "$slide_path" \
            -filter_complex_script "$filter_script" \
            -map "[outv]" -map "[outa]" \
            -c:v libx264 -preset "$FFMPEG_PRESET" -crf "$FFMPEG_CRF" -threads "$FFMPEG_THREADS" \
            -pix_fmt yuv420p -c:a aac -b:a 128k -t "$dur_sec" -movflags +faststart \
            "$temp_out" || rc=$?
    fi

    rm -f "$filter_script" "$ass_out"
    if [ "$rc" -eq 0 ]; then
        mv "$temp_out" "$out_path"
        echo -e "${GREEN}[✓] VERTICAL SHORT SAVED ATOMICALLY -> $out_path${NC}"
        return 0
    else
        rm -f "$temp_out"
        echo -e "${RED}[X] FFmpeg 9:16 vertical short render failed.${NC}"
        return 1
    fi
}

# ==============================================================================
# v2.0: Batch 9:16 Shorts Slicer from JSON manifest
# Usage: batch_slice_shorts <clips_manifest.json>
# ==============================================================================
batch_slice_shorts() {
    local manifest="$1"
    if [ -z "$manifest" ] || [ ! -f "$manifest" ]; then
        echo -e "${RED}[X] Manifest file not found: $manifest${NC}"
        return 1
    fi

    local count
    count="$("$PYTHON_BIN" -c 'import sys,json; d=json.load(open(sys.argv[1])); print(len(d.get("clips", [])))' "$manifest")"
    echo -e "${CYAN}Batch slicing ${count} vertical Shorts from ${manifest}...${NC}"

    local idx=0
    while [ "$idx" -lt "$count" ]; do
        local tmp_cap="$SHORTS_TMP_DIR/batch_cap_$$_${idx}.json"
        eval "$("$PYTHON_BIN" - "$manifest" "$idx" "$tmp_cap" <<'PY'
import json, shlex, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
clip = data["clips"][int(sys.argv[2])]
caps = clip.get("captions") or []
if caps:
    with open(sys.argv[3], "w", encoding="utf-8") as fh:
        json.dump(caps, fh)
fields = {
    "C_SLIDE": clip.get("slide") or data.get("slide", ""),
    "C_CAM": clip.get("facecam") or data.get("facecam", ""),
    "C_START": str(clip["start"]),
    "C_END": str(clip["end"]),
    "C_HOOK": clip.get("hook", "Exam Trap Breakdown"),
    "C_OUT": clip.get("output", f"short_{int(sys.argv[2])+1:02d}.mp4"),
    "C_RES": clip.get("resolution") or data.get("resolution", "720x1280"),
    "C_HAS_CAPS": "1" if caps else "0",
}
for k, v in fields.items():
    print(f"{k}={shlex.quote(v)}")
PY
)"
        local args=(--slide "$C_SLIDE" --start "$C_START" --end "$C_END" --hook "$C_HOOK" --resolution "$C_RES" --output "$C_OUT")
        if [ -n "$C_CAM" ]; then args+=(--facecam "$C_CAM"); fi
        if [ "$C_HAS_CAPS" = "1" ]; then args+=(--captions "$tmp_cap"); fi
        slice_vertical_shorts "${args[@]}"
        rm -f "$tmp_cap"
        idx=$(( idx + 1 ))
    done
}

studio_help() {
    cat <<EOF
OpenEdu Studio Bash/FFmpeg Engine v2.0

Interactive mode (source into shell):
  source studio_engine.sh
  wireless_ingest
  render_pip_lecture
  cut_dead_silence
  slice_vertical_shorts
  batch_slice_shorts examples/sample_shorts_clips.json

Direct CLI mode:
  ./studio_engine.sh silence <input.mp4> <output.mp4> [--noise -32] [--min-silence 0.6] [--pad 0.12] [--denoise]
  ./studio_engine.sh shorts --slide <slide.mp4> [--facecam <cam.mp4>] --start 0 --end 25 --hook "Hook" [--captions caps.json] --output out.mp4
  ./studio_engine.sh batch-shorts <manifest.json>
EOF
}

# Run CLI dispatcher only when executed directly (not when sourced)
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    cmd="${1:-help}"
    shift || true
    case "$cmd" in
        silence) cut_dead_silence "$@" ;;
        shorts) slice_vertical_shorts "$@" ;;
        batch-shorts) batch_slice_shorts "$@" ;;
        ingest) wireless_ingest "$@" ;;
        pip) render_pip_lecture "$@" ;;
        help|-h|--help) studio_help ;;
        *) echo -e "${RED}[X] Unknown command: $cmd${NC}"; studio_help; exit 1 ;;
    esac
else
    echo -e "${GREEN}OpenEdu Studio Bash Engine v2.0 Loaded Successfully.${NC}"
fi
