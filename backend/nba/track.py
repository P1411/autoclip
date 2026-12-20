"""Recadrage vertical qui suit l'action (ballon + joueurs), pas les visages.

Principe : la caméra de diffusion suit déjà le jeu ; on retire son panoramique (décalage global
estimé image par image) et on regarde où il reste du mouvement : ce sont les joueurs qui courent
et le ballon. Le centre du cadre vertical vise ce mouvement, avec un lissage pour éviter les
à-coups, et repart à zéro à chaque changement de plan.
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from backend.nba import media

TRACK_W, TRACK_H, TRACK_FPS = 160, 90, 10.0
NOISE = 18          # écart de luminance ignoré (bruit, compression)
CUT_DIFF = 38.0     # écart moyen au-delà duquel on considère un changement de plan
MAX_SHIFT = 6       # panoramique maximum recherché entre deux images (en pixels de la miniature)


def _global_shift(prev: bytes, cur: bytes, w: int, rows: int) -> tuple[int, float]:
    """Décalage horizontal (panoramique caméra) qui aligne le mieux `prev` sur `cur`."""
    best, best_err = 0, float("inf")
    for dx in range(-MAX_SHIFT, MAX_SHIFT + 1):
        err, n = 0, 0
        for y in range(2, rows, 3):
            row = y * w
            for x in range(MAX_SHIFT, w - MAX_SHIFT, 3):
                err += abs(cur[row + x] - prev[row + x - dx])
                n += 1
        e = err / max(1, n)
        if e < best_err:
            best, best_err = dx, e
    return best, best_err


def motion_columns(prev: bytes, cur: bytes, w: int, rows: int, dx: int) -> list[float]:
    cols = [0.0] * w
    for y in range(rows):
        row = y * w
        for x in range(MAX_SHIFT, w - MAX_SHIFT):
            d = abs(cur[row + x] - prev[row + x - dx])
            if d > NOISE:
                cols[x] += d
    return cols


def raw_targets(frames: Sequence[bytes], w: int, h: int, bottom_cut: float) -> list[tuple[float | None, bool]]:
    """Pour chaque image : (centre de l'action en fraction de largeur ou None, changement de plan ?)."""
    rows = max(1, int(h * bottom_cut))
    out: list[tuple[float | None, bool]] = [(None, True)]
    prev_center = 0.5
    for prev, cur in zip(frames, frames[1:]):
        dx, err = _global_shift(prev, cur, w, rows)
        if err > CUT_DIFF:
            out.append((None, True))
            prev_center = 0.5
            continue
        cols = motion_columns(prev, cur, w, rows, dx)
        total = sum(cols)
        if total < w * 40:  # quasi immobile : on garde la position
            out.append((None, False))
            continue
        # Pondération : on privilégie la zone la plus active, avec un léger rappel vers la position
        # précédente pour ne pas sauter d'un joueur isolé à l'autre.
        weights = []
        for x, c in enumerate(cols):
            pos = x / w
            prior = 1.0 / (1.0 + ((pos - prev_center) / 0.35) ** 2)
            weights.append((c ** 1.5) * prior)
        s = sum(weights)
        center = sum((x / w) * wt for x, wt in enumerate(weights)) / s if s else prev_center
        prev_center = center
        out.append((center, False))
    return out


def smooth_path(targets: Sequence[tuple[float | None, bool]], fps: float, half_width: float,
                tau: float = 0.45, max_speed: float = 0.55) -> list[float]:
    """Trajectoire lissée du centre du cadre (fraction de largeur), bornée pour rester dans l'image.

    `half_width` : demi-largeur du cadre vertical en fraction de la largeur source.
    `max_speed` : déplacement maximum par seconde (fraction de largeur).
    """
    lo, hi = half_width, 1.0 - half_width
    segments: list[list[float | None]] = []
    for value, cut in targets:
        if cut or not segments:
            segments.append([])
        segments[-1].append(value)
    alpha = 1.0 / (1.0 + tau * fps)
    step_max = max_speed / fps
    path: list[float] = []
    for seg in segments:
        known = [v for v in seg if v is not None]
        start = known[0] if known else 0.5
        filled, last = [], start
        for v in seg:
            last = v if v is not None else last
            filled.append(last)
        # Lissage aller-retour (pas de retard), puis limite de vitesse.
        fwd, cur = [], filled[0]
        for v in filled:
            cur += alpha * (v - cur)
            fwd.append(cur)
        back, cur = [], fwd[-1]
        for v in reversed(fwd):
            cur += alpha * (v - cur)
            back.append(cur)
        back.reverse()
        cur = back[0]
        for v in back:
            cur += max(-step_max, min(step_max, v - cur))
            path.append(min(hi, max(lo, cur)))
    return path


def track(path: str | Path, start: float, duration: float, src_w: int, src_h: int,
          crop_w: int, bottom_cut: float) -> list[float]:
    """Centre du cadre (fraction de largeur) échantillonné à TRACK_FPS sur [start, start+duration]."""
    th = int(round(TRACK_W * src_h / src_w))
    frames = list(media.gray_frames(path, TRACK_W, th, TRACK_FPS, start=start, duration=duration))
    if len(frames) < 2:
        return [0.5]
    targets = raw_targets(frames, TRACK_W, th, bottom_cut)
    return smooth_path(targets, TRACK_FPS, half_width=crop_w / src_w / 2)


def sendcmd_script(centers: Sequence[float], src_w: int, crop_w: int, out_fps: float = 30.0,
                   track_fps: float = TRACK_FPS, target: str = "crop") -> str:
    """Script `sendcmd` ffmpeg : position x du filtre crop à chaque image de sortie (interpolée)."""
    if not centers:
        centers = [0.5]
    n_out = int(len(centers) / track_fps * out_fps) + 1
    lines = []
    last_x = None
    for i in range(n_out):
        t = i / out_fps
        pos = t * track_fps
        k = min(int(pos), len(centers) - 1)
        k2 = min(k + 1, len(centers) - 1)
        frac = pos - int(pos)
        c = centers[k] * (1 - frac) + centers[k2] * frac
        x = int(round(c * src_w - crop_w / 2))
        x = max(0, min(src_w - crop_w, x))
        if x != last_x:
            lines.append(f"{t:.4f} {target} x {x};")
            last_x = x
    return "\n".join(lines) + "\n"
