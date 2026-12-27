#!/usr/bin/env bash
# Removes the aw-ffmpeg / aw-ffprobe links and the bundled binaries. Jobs and config stay.
set -euo pipefail
HOME_DIR="${AW_WORKSPACE_HOME:-$HOME/.aw-workspace}"
rm -f "$HOME_DIR/bin/aw-ffmpeg" "$HOME_DIR/bin/aw-ffprobe"
rm -rf "$HOME_DIR/data/audio-video-tools/ffmpeg"
