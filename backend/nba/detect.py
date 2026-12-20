"""Repérage des actions dans un montage de highlights NBA.

Trois signaux, tous calculés localement et sans clé :
- le bruit de la foule (pic de niveau sonore au-dessus du niveau ambiant) ;
- les changements de plan (début / fin d'une action dans le montage) ;
- la présence du bandeau score en bas de l'image : il disparaît pendant les rediffusions,
  ce qui permet d'ajouter la vraie rediff de la télé juste après l'action.
"""
from __future__ import annotations

import bisect
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

from backend.nba import media

# Zone du bandeau score dans une image 16:9 de diffusion (fractions largeur / hauteur).
BUG_BOX = (0.30, 0.80, 0.70, 0.95)  # x0, y0, x1, y1
# Tout ce qui est sous cette ligne (fraction de la hauteur) est retiré du cadre : bandeau score.
BOTTOM_CUT = 0.81


@dataclass
class Candidate:
    id: int
    start: float
    end: float
    peak: float
    excitement: float
    replay: tuple[float, float] | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return self.end - self.start

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "start": round(self.start, 2),
            "end": round(self.end, 2),
            "peak": round(self.peak, 2),
            "excitement": round(self.excitement, 2),
            "replay": [round(x, 2) for x in self.replay] if self.replay else None,
        }


def rolling_median(values: Sequence[float], radius: int) -> list[float]:
    out = []
    for i in range(len(values)):
        lo, hi = max(0, i - radius), min(len(values), i + radius + 1)
        out.append(median(values[lo:hi]))
    return out


def excitement_peaks(
    db: Sequence[float], step: float, min_gap: float = 10.0, baseline_s: float = 30.0
) -> list[tuple[float, float]]:
    """Pics de bruit (temps, hauteur en dB au-dessus de l'ambiance), du plus fort au plus faible.

    On lisse sur 1,5 s pour ne pas réagir à un coup de sifflet, puis on garde les maxima locaux
    séparés d'au moins `min_gap` secondes.
    """
    if not db:
        return []
    base = rolling_median(db, max(1, int(baseline_s / step / 2)))
    k = max(1, int(round(1.5 / step)))
    rel = [d - b for d, b in zip(db, base)]
    smooth = [sum(rel[max(0, i - k + 1) : i + 1]) / len(rel[max(0, i - k + 1) : i + 1]) for i in range(len(rel))]
    order = sorted(range(len(smooth)), key=lambda i: smooth[i], reverse=True)
    picked: list[int] = []
    gap = int(min_gap / step)
    for i in order:
        if smooth[i] <= 0.5:
            break
        if all(abs(i - j) >= gap for j in picked):
            picked.append(i)
    return [((i + 0.5) * step, smooth[i]) for i in picked]


def scorebug_presence(path: str | Path, info: media.VideoInfo, fps: float = 2.0) -> list[bool]:
    """Pour chaque image (à `fps`), True si le bandeau score est visible."""
    x0, y0, x1, y1 = BUG_BOX
    w = int(info.width * (x1 - x0)) // 2 * 2
    h = int(info.height * (y1 - y0)) // 2 * 2
    crop = f"{w}:{h}:{int(info.width * x0)}:{int(info.height * y0)}"
    frames = list(media.gray_frames(path, 64, 12, fps, crop=crop))
    if not frames:
        return []
    return bug_flags(frames)


def bug_flags(frames: Sequence[bytes]) -> list[bool]:
    """Le bandeau est fixe : l'image médiane le représente, les images qui s'en écartent ne l'ont pas."""
    n = len(frames[0])
    sample = frames[:: max(1, len(frames) // 400)]
    med = bytes(int(median(f[i] for f in sample)) for i in range(n))
    diffs = [sum(abs(a - b) for a, b in zip(f, med)) / n for f in frames]
    ranked = sorted(diffs)
    typical = ranked[int(len(ranked) * 0.3)]
    thr = typical * 2.0 + 8.0
    return [d < thr for d in diffs]


def bug_runs(flags: Sequence[bool], fps: float) -> list[tuple[float, float]]:
    """Intervalles (s) SANS bandeau (rediffs, gros plans)."""
    runs, start = [], None
    for i, present in enumerate(list(flags) + [True]):
        if not present and start is None:
            start = i
        elif present and start is not None:
            runs.append((start / fps, i / fps))
            start = None
    return runs


def build_candidates(
    peaks: Sequence[tuple[float, float]],
    cuts: Sequence[float],
    no_bug: Sequence[tuple[float, float]],
    duration: float,
    max_candidates: int = 12,
    min_len: float = 5.0,
    max_len: float = 20.0,
) -> list[Candidate]:
    cuts = sorted(cuts)
    out: list[Candidate] = []
    for peak, exc in peaks:
        if peak < 4.0 or peak > duration - 1.0:
            continue  # pic collé au début / à la fin du fichier : action coupée
        # Début : dernier changement de plan 2,5 à 9 s avant le cri de la foule.
        lo = bisect.bisect_left(cuts, peak - 9.0)
        hi = bisect.bisect_right(cuts, peak - 2.5)
        start = cuts[hi - 1] if hi > lo else peak - 6.0
        # Fin : premier changement de plan après la réaction.
        j = bisect.bisect_left(cuts, peak + 1.0)
        end = cuts[j] if j < len(cuts) and cuts[j] <= peak + 6.0 else peak + 3.0
        cand = Candidate(id=0, start=max(0.0, start), end=min(duration, end), peak=peak, excitement=exc)
        # Vraie rediff de la télé : passage sans bandeau qui commence juste après.
        for a, b in no_bug:
            if cand.end - 0.5 <= a <= cand.end + 1.5 and b - a >= 1.5:
                cand.replay = (a, min(b, a + 8.0))
                cand.end = min(duration, cand.replay[1])
                break
        if cand.duration < min_len:
            cand.end = min(duration, cand.start + min_len)
        if cand.duration > max_len:
            cand.end = cand.start + max_len
        if any(c.start < cand.end and cand.start < c.end for c in out):
            continue
        out.append(cand)
        if len(out) >= max_candidates:
            break
    for i, c in enumerate(out, 1):
        c.id = i
    return out


@dataclass
class Analysis:
    info: media.VideoInfo
    candidates: list[Candidate]
    no_bug: list[tuple[float, float]]
    cuts: list[float]


def analyse(path: str | Path, max_candidates: int = 12, log=print) -> Analysis:
    info = media.probe(path)
    log(f"Vidéo : {info.width}x{info.height}, {info.duration:.0f} s")
    step = 0.5
    peaks: list[tuple[float, float]] = []
    if info.has_audio:
        log("Écoute de la foule…")
        peaks = excitement_peaks(media.audio_db(path, step=step), step)
    log("Repérage des changements de plan…")
    cuts = media.scene_cuts(path)
    log("Repérage des rediffusions (bandeau score absent)…")
    no_bug = bug_runs(scorebug_presence(path, info), 2.0)
    if not peaks:
        # Pas de son exploitable : une action par plan long.
        peaks = [((a + b) / 2, 0.0) for a, b in zip([0.0] + cuts, cuts + [info.duration]) if b - a > 4]
    cands = build_candidates(peaks, cuts, no_bug, info.duration, max_candidates=max_candidates)
    return Analysis(info=info, candidates=cands, no_bug=no_bug, cuts=cuts)
