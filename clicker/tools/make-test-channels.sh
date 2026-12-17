#!/usr/bin/env bash
# Generate a small set of test channels: numbered, labelled clips with a
# running clock burned in, so it's easy to see that each channel resumes
# where it left off.
#
#   tools/make-test-channels.sh [DIR] [CHANNELS] [CLIPS_PER_CHANNEL] [SECONDS]
set -euo pipefail

dir=${1:-channels}
nchan=${2:-4}
nclips=${3:-3}
secs=${4:-60}

command -v ffmpeg >/dev/null || { echo "ffmpeg is required" >&2; exit 1; }

for c in $(seq 1 "$nchan"); do
  mkdir -p "$dir/$c"
  hue=$(( (c * 70) % 360 ))
  for e in $(seq 1 "$nclips"); do
    out="$dir/$c/episode$e.mp4"
    [ -e "$out" ] && continue
    label="Channel $c - episode $e"
    ffmpeg -hide_banner -loglevel error \
      -f lavfi -i "testsrc2=size=1280x720:rate=30:duration=$secs" \
      -f lavfi -i "sine=frequency=$(( 220 + c * 110 )):duration=$secs" \
      -vf "hue=h=$hue,drawtext=text='$label':fontsize=56:fontcolor=white:box=1:boxcolor=black@0.6:x=(w-tw)/2:y=h*0.15,drawtext=text='%{pts\\:hms}':fontsize=96:fontcolor=white:box=1:boxcolor=black@0.6:x=(w-tw)/2:y=h*0.6" \
      -af "volume=0.15" \
      -c:v libx264 -preset veryfast -pix_fmt yuv420p -c:a aac -shortest "$out"
    echo "made $out"
  done
done
# One empty channel, to show the "please stand by" card.
mkdir -p "$dir/$((nchan + 1))"
echo '{"name": "Nothing on"}' > "$dir/$((nchan + 1))/channel.json"
echo '{"name": "Westerns"}' > "$dir/1/channel.json"
