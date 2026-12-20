"""Petits utilitaires ffmpeg pour le mode NBA (sans dépendance lourde : ni numpy ni OpenCV)."""
from __future__ import annotations

import array
import json
import math
import re
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path


def _ffmpeg() -> str:
    try:
        from backend.utils.ffmpeg_utils import get_ffmpeg_path

        return get_ffmpeg_path() or "ffmpeg"
    except Exception:  # noqa: BLE001 - module optionnel hors application
        return "ffmpeg"


def _ffprobe() -> str:
    try:
        from backend.utils.ffmpeg_utils import get_ffprobe_path

        return get_ffprobe_path() or "ffprobe"
    except Exception:  # noqa: BLE001
        return "ffprobe"


FFMPEG = _ffmpeg()
FFPROBE = _ffprobe()


@dataclass
class VideoInfo:
    width: int
    height: int
    duration: float
    fps: float
    has_audio: bool


def probe(path: str | Path) -> VideoInfo:
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries",
         "format=duration:stream=codec_type,width,height,r_frame_rate", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout
    data = json.loads(out)
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        raise ValueError(f"pas de piste vidéo dans {path}")
    num, _, den = str(v.get("r_frame_rate", "30/1")).partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 30.0
    return VideoInfo(
        width=int(v["width"]),
        height=int(v["height"]),
        duration=float(data.get("format", {}).get("duration") or 0.0),
        fps=fps,
        has_audio=any(s.get("codec_type") == "audio" for s in data.get("streams", [])),
    )


def audio_db(path: str | Path, step: float = 0.5, rate: int = 8000) -> list[float]:
    """Niveau sonore (dBFS) par tranche de `step` secondes : sert à repérer les cris de la foule."""
    proc = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(rate),
         "-f", "s16le", "-"],
        check=True, capture_output=True,
    )
    samples = array.array("h")
    samples.frombytes(proc.stdout[: len(proc.stdout) // 2 * 2])
    n = max(1, int(rate * step))
    out: list[float] = []
    for i in range(0, len(samples) - n + 1, n):
        chunk = samples[i : i + n]
        ms = sum(x * x for x in chunk) / n
        out.append(10 * math.log10(ms / (32768.0 ** 2)) if ms > 0 else -100.0)
    return out


_PTS_RE = re.compile(r"pts_time:([0-9.]+)")


def scene_cuts(path: str | Path, threshold: float = 0.35) -> list[float]:
    """Instants (s) des changements de plan détectés par ffmpeg."""
    proc = subprocess.run(
        [FFMPEG, "-v", "info", "-i", str(path), "-an", "-vf",
         f"scale=320:-2,select='gt(scene,{threshold})',showinfo", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    return [float(m.group(1)) for m in _PTS_RE.finditer(proc.stderr)]


def gray_frames(
    path: str | Path,
    width: int,
    height: int,
    fps: float,
    start: float | None = None,
    duration: float | None = None,
    crop: str | None = None,
) -> Iterator[bytes]:
    """Images en niveaux de gris, petites, lues en flux (une `bytes` de width*height par image)."""
    vf = []
    if crop:
        vf.append(f"crop={crop}")
    vf += [f"fps={fps}", f"scale={width}:{height}:flags=area", "format=gray"]
    cmd = [FFMPEG, "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-i", str(path), "-an", "-vf", ",".join(vf), "-f", "rawvideo", "-"]
    size = width * height
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        assert proc.stdout is not None
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield buf


def grab_frame(path: str | Path, t: float, out: str | Path, width: int = 480) -> None:
    subprocess.run(
        [FFMPEG, "-v", "error", "-y", "-ss", f"{max(0.0, t):.3f}", "-i", str(path), "-frames:v", "1",
         "-vf", f"scale={width}:-2", str(out)],
        check=True,
    )


def run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg a échoué ({proc.returncode}) : {proc.stderr[-1500:]}")
