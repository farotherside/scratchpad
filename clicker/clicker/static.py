"""The burst of static shown between channels, made with ffmpeg at startup.

An eighth of a second of black-and-white snow, with a "tsschk!": a hiss that dies
away, ended by a short click like an old tuner dropping into place. It's made
fresh rather than shipped, so the repository stays text, and it's tiny and
quick to make (well under a second on a Pi).

The sound is set a little below the level that volume levelling brings
programmes to, so it's noticeable without being a jolt.
"""

import logging
import subprocess
from typing import List

log = logging.getLogger(__name__)

SECONDS = 0.125
WIDTH, HEIGHT = 640, 360   # mpv scales it up; snow doesn't need detail

VIDEO = ("nullsrc=s=%dx%d:r=30:d=%s,geq=lum='random(1)*255':cb=128:cr=128,format=yuv420p"
         % (WIDTH, HEIGHT, SECONDS))
SOUND = (
    # "tss": white noise above 1.8 kHz, sharp start, fading out.
    "anoisesrc=d={d}:c=white:r=48000:a=0.5,highpass=f=1800,"
    "afade=t=in:d=0.004,afade=t=out:st={fade_at}:d={fade}[hiss];"
    # "chk": 30 ms of mid-band noise, just before the end.
    "anoisesrc=d=0.03:c=pink:r=48000:a=0.9,bandpass=f=1500:w=1800,"
    "afade=t=out:st=0.003:d=0.027,adelay={chk_at}:all=1,apad=whole_dur={d}[chk];"
    "[hiss][chk]amix=inputs=2:normalize=0,atrim=0:{d},volume=-13dB,"
    "aformat=channel_layouts=stereo[a]"
).format(d=SECONDS, fade_at=round(SECONDS * 0.24, 3), fade=round(SECONDS * 0.64, 3),
         chk_at=int(SECONDS * 1000 * 0.74))
SILENCE = "anullsrc=r=48000:cl=stereo:d=%s[a]" % SECONDS


def ffmpeg_command(ffmpeg: str, out_path: str, sound: bool = True) -> List[str]:
    return [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", VIDEO,
        "-filter_complex", SOUND if sound else SILENCE,
        "-map", "0:v", "-map", "[a]",
        # Every frame a keyframe, and PCM audio: nothing to wait for at start.
        "-c:v", "libx264", "-preset", "ultrafast", "-g", "1", "-crf", "28",
        "-c:a", "pcm_s16le",
        out_path,
    ]


def make_static(out_path: str, ffmpeg: str = "ffmpeg", sound: bool = True) -> bool:
    """Write the static clip (Matroska) to out_path. False if it couldn't be made."""
    try:
        r = subprocess.run(ffmpeg_command(ffmpeg, out_path, sound),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("Can't make the channel-change static (%s); switching without it", e)
        return False
    if r.returncode != 0:
        log.warning("Can't make the channel-change static: %s", r.stderr.strip() or r.returncode)
        return False
    return True
