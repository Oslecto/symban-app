#!/usr/bin/env bash
# Re-encode the public home's tour video (K187) from a source file.
#
#   scripts/encode-home-video.sh path/to/source.mp4 [poster-second]
#
# Writes core/static/core/home/symban-tour.{mp4,webm} and the poster
# symban-tour-poster.webp. Two-pass at a fixed bitrate so each file stays
# under the 500 KB limit of the check-added-large-files pre-commit hook.
# ffmpeg comes from the imageio-ffmpeg wheel, run through uv on the fly, so
# it is neither a project dependency nor a system install.
set -euo pipefail

src=${1:?usage: $0 source.mp4 [poster-second]}
poster_at=${2:-17.5}
out=core/static/core/home
ffmpeg=$(uv run --quiet --with imageio-ffmpeg python -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

mkdir -p "$out"
run() { "$ffmpeg" -hide_banner -loglevel error -y "$@"; }

# H.264 + AAC for Safari; +faststart so playback starts before the download ends.
run -i "$src" -an -vf fps=30 -c:v libx264 -preset veryslow -b:v 70k \
    -pass 1 -passlogfile "$work/x264" -f mp4 /dev/null
run -i "$src" -vf fps=30 -c:v libx264 -preset veryslow -b:v 70k \
    -pass 2 -passlogfile "$work/x264" -pix_fmt yuv420p -c:a aac -b:a 48k \
    -movflags +faststart "$out/symban-tour.mp4"

# VP9 + Opus: listed first in the template, smaller for Chrome and Firefox.
run -i "$src" -an -vf fps=30 -c:v libvpx-vp9 -b:v 70k -row-mt 1 -deadline good -cpu-used 1 \
    -pass 1 -passlogfile "$work/vp9" -f webm /dev/null
run -i "$src" -vf fps=30 -c:v libvpx-vp9 -b:v 70k -row-mt 1 -deadline good -cpu-used 1 \
    -pass 2 -passlogfile "$work/vp9" -c:a libopus -b:a 40k "$out/symban-tour.webm"

run -ss "$poster_at" -i "$src" -frames:v 1 -c:v libwebp -quality 80 "$out/symban-tour-poster.webp"

ls -l "$out"
