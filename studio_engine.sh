#!/bin/bash
# ==============================================================================
# OpenEdu Studio: CLI Master Rendering & Ingestion Engine v15.1
# Platform: Headless Linux / Termux (GPL-3.0 License)
# ==============================================================================

WORKSPACE_DIR="${WORKSPACE_DIR:-./media_workspace}"
OUTPUT_DIR="${OUTPUT_DIR:-./rendered_lectures}"
TABLET_HTTP_URL="${TABLET_HTTP_URL:-http://192.168.1.100:8080}"
CREATOR_NAME="${CREATOR_NAME:-Creator}"
FONT_PATH="${FONT_PATH:-/system/fonts/Roboto-Regular.ttf}"

mkdir -p "$WORKSPACE_DIR"
mkdir -p "$OUTPUT_DIR"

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
        if [ ${#parts[@]} -eq 3 ]; then echo $(( 10#${parts[0]} * 3600 + 10#${parts[1]} * 60 + 10#${parts[2]} ))
        elif [ ${#parts[@]} -eq 2 ]; then echo $(( 10#${parts[0]} * 60 + 10#${parts[1]} ))
        else echo $(( 10#${parts[0]} )); fi
        return
    fi
    while [ ${#input} -lt 6 ]; do input="0${input}"; done
    local H=${input:0:2}; local M=${input:2:2}; local S=${input:4:2}
    echo $(( 10#$H * 3600 + 10#$M * 60 + 10#$S ))
}

get_file_duration() {
    ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 "$1" | cut -d. -f1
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

    BG_FILTER="[0:v]fps=30,trim=start=$bg_s_sec:duration=$render_duration,setpts=PTS-STARTPTS,scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,tpad=stop_mode=clone:stop_duration=3600[bg]"
    PIP_FILTER="[1:v]fps=30,trim=start=$pip_s_sec:duration=$render_duration,setpts=PTS-STARTPTS,scale=135:240,pad=139:244:2:2:color=white@0.9,drawtext=fontfile=$FONT_PATH:text='$CREATOR_NAME':fontcolor=white:fontsize=10:box=1:boxcolor=black@0.5:boxborderw=3:x=(w-text_w)/2:y=h-th-4[pip]"
    AUDIO_FILTER="[1:a]atrim=start=$pip_s_sec:duration=$render_duration,asetpts=PTS-STARTPTS,highpass=f=120,afftdn=nr=12:nf=-25,dynaudnorm=p=0.9:m=100[outa]"

    echo -e "${CYAN}======================================================${NC}"
    echo -e "${YELLOW}  INITIALIZING ATOMIC SAFE-WRITE 720p RENDER          ${NC}"
    echo -e "${GREEN}  Master Duration: ${render_duration}s${NC}"
    echo -e "${CYAN}======================================================${NC}"
    
    TEMP_OUT="$WORKSPACE_DIR/temp_render_$$.mp4"
    
    if ffmpeg -y -nostdin -i "$WORKSPACE_DIR/$bg_vid" -i "$WORKSPACE_DIR/$pip_vid" \
              -filter_complex "$BG_FILTER;$PIP_FILTER;$AUDIO_FILTER;[bg][pip]overlay=W-w-20:20[outv]" \
              -map "[outv]" -map "[outa]" \
              -c:v libx264 -preset ultrafast -crf 26 -threads 8 \
              -c:a aac -b:a 128k -t "$render_duration" "$TEMP_OUT"; then
        mv "$TEMP_OUT" "$OUTPUT_DIR/$out_vid"
        echo -e "${GREEN}[✓] RENDER COMPLETE! Atomically saved to $OUTPUT_DIR/$out_vid${NC}"
    else
        echo -e "${RED}[X] FFMPEG RENDER ENCOUNTERED A CRITICAL ERROR.${NC}"
        rm -f "$TEMP_OUT"
    fi
}

echo -e "${GREEN}OpenEdu Studio Bash Engine Loaded Successfully.${NC}"
