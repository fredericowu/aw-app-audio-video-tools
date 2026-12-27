#!/usr/bin/env bash
# Installs the pinned static ffmpeg + ffprobe (ffmpeg.lock.json) and links them as
# aw-ffmpeg / aw-ffprobe in the workspace bin dir. Idempotent: exits 0 at once when
# the pinned version is already installed and runs. Stdlib-only Python does the work.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 -I "$HERE/install_ffmpeg.py" "$@"
