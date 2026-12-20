"""Finition « maison » pour la campagne NBA : bulle en haut, recadrage qui suit l'action,
écran de fin Prime Video, export 1080x1920 30 fps et légende avec les mentions obligatoires.

Règles appliquées (cahier des charges de la campagne) :
- aucun score à l'écran : le bandeau du bas est retiré du cadre ;
- pas de sous-titres en bas, pas de ralenti ajouté (seule la vraie rediff de la télé) ;
- son d'origine, pas de musique ;
- écran de fin 3 s « RETROUVEZ LA NBA SUR PRIME VIDEO » (visuel officiel fourni par l'utilisateur) ;
- légende : @primevideosportfr @PrimeVideoSportFR #NBA #PrimeVideo #PrimeVideoSport #ad,
  5 hashtags maximum sur Instagram.
"""
from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from backend.nba import media, track
from backend.nba.detect import BOTTOM_CUT

W, H, FPS = 1080, 1920, 30
MENTIONS = "@primevideosportfr @PrimeVideoSportFR"
HASHTAGS = ["#NBA", "#PrimeVideo", "#PrimeVideoSport", "#ad"]
CTA_PHRASES = [
    "Retrouvez la NBA sur Prime Video.",
    "Vivez la NBA sur Prime Video.",
    "Ne ratez pas le prochain match NBA sur Prime Video.",
]
ENDCARD_SECONDS = 3.0
REPO_FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"


@dataclass
class ClipSpec:
    start: float
    end: float
    bubble: list[str] = field(default_factory=list)   # 1 ou 2 lignes, vide = pas de bulle
    emoji: str = ""                                     # nom d'un PNG du dossier emojis du kit
    player: str = ""
    hashtag: str = ""                                   # hashtag libre (#Celtics, #defense…)
    caption: str = ""                                   # phrase d'accroche de la légende
    slug: str = ""


@dataclass
class FinishOptions:
    kit_dir: Path | None = None      # dossier « bibliotheque » du kit Messager (polices, emojis)
    endcard: Path | None = None      # image 1080x1920 officielle « NBA | prime »
    layout: str = "plein"               # plein = 9:16 plein cadre qui suit l'action ; accroche = fond flou
    bottom_cut: float = BOTTOM_CUT
    zoom: float = 1.5                   # grossissement de l'action (1 = toute la hauteur utile), jamais déformé
    y_focus: float = 0.6                # position verticale du cadre zoomé (0 = haut, 1 = bas de la zone utile)
    cta_index: int = 0


# ---------------------------------------------------------------- polices / images

def _font(opts: FinishOptions, names: list[str], size: int) -> ImageFont.FreeTypeFont:
    dirs = []
    if opts.kit_dir:
        dirs += [opts.kit_dir / "polices", opts.kit_dir]
    dirs.append(REPO_FONTS)
    for d in dirs:
        for n in names:
            p = d / n
            if p.is_file():
                return ImageFont.truetype(str(p), size)
    return ImageFont.truetype(str(REPO_FONTS / "Montserrat.ttf"), size)


def _emoji(opts: FinishOptions, name: str, size: int) -> Image.Image | None:
    if not name or not opts.kit_dir:
        return None
    p = opts.kit_dir / "emojis" / f"{name}.png"
    if not p.is_file():
        return None
    return Image.open(p).convert("RGBA").resize((size, size), Image.LANCZOS)


def bubble_png(lines: list[str], out: Path, opts: FinishOptions, emoji: str = "") -> Path:
    """Bulle blanche arrondie, texte noir, en haut (style « accroche » du kit)."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    size = 64
    f = _font(opts, ["TikTokSans-SemiBold.ttf", "Montserrat-SemiBold.ttf"], size)
    if "Montserrat.ttf" in str(getattr(f, "path", "")):
        try:
            f.set_variation_by_name("SemiBold")
        except Exception:  # noqa: BLE001 - police non variable
            pass
    em = _emoji(opts, emoji, 60)
    # La ligne la plus longue doit tenir dans 1080 - 2x60 px.
    while size > 40 and max(d.textlength(line, font=f) for line in lines) + (70 if em else 0) > W - 180:
        size -= 4
        f = f.font_variant(size=size)
    lh = int(size * 1.2)
    y0 = int(H * 0.07)
    boxes = []
    for i, line in enumerate(lines):
        tw = d.textlength(line, font=f)
        ew = 70 if (em is not None and i == len(lines) - 1) else 0
        bw = tw + ew + 60
        x = (W - bw) / 2
        y = y0 + i * lh
        boxes.append((x, y, tw, ew))
        d.rounded_rectangle([x, y, x + bw, y + lh + 6], radius=22, fill="white")
    for (x, y, tw, ew), line in zip(boxes, lines):
        d.text((x + 30, y + 6), line, font=f, fill="black")
        if ew and em is not None:
            img.alpha_composite(em, (int(x + 30 + tw + 8), int(y + 12)))
    img.save(out)
    return out


def endcard_png(out: Path, opts: FinishOptions) -> Path:
    """Écran de fin : le visuel officiel fourni s'il existe, sinon un écran texte sobre."""
    if opts.endcard and Path(opts.endcard).is_file():
        im = Image.open(opts.endcard).convert("RGB")
        if im.size != (W, H):
            scale = max(W / im.width, H / im.height)
            im = im.resize((int(im.width * scale + 0.5), int(im.height * scale + 0.5)), Image.LANCZOS)
            x, y = (im.width - W) // 2, (im.height - H) // 2
            im = im.crop((x, y, x + W, y + H))
        im.save(out)
        return out
    im = Image.new("RGB", (W, H), (12, 16, 24))
    d = ImageDraw.Draw(im)
    f = _font(opts, ["Montserrat-ExtraBold.ttf"], 80)
    try:
        f.set_variation_by_name("ExtraBold")
    except Exception:  # noqa: BLE001
        pass
    for i, line in enumerate(["RETROUVEZ LA NBA", "SUR PRIME VIDEO"]):
        tw = d.textlength(line, font=f)
        d.text(((W - tw) / 2, 860 + i * 96), line, font=f, fill="white")
    im.save(out)
    return out


# ---------------------------------------------------------------- vidéo

def _encode_args() -> list[str]:
    return ["-r", str(FPS), "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k"]


def render_action(src: Path, spec: ClipSpec, info: media.VideoInfo, opts: FinishOptions,
                  work: Path, bubble: Path | None) -> Path:
    """Action recadrée en 1080x1920 30 fps, son d'origine, bulle éventuelle."""
    dur = spec.end - spec.start
    usable_h = int(info.height * opts.bottom_cut)
    crop_h = int(usable_h / max(1.0, opts.zoom)) // 2 * 2
    crop_y = int((usable_h - crop_h) * min(1.0, max(0.0, opts.y_focus)))
    if opts.layout == "accroche":
        # Image 4:5 (1080x1350) : nettement plus grande à l'écran qu'un 16:9, sans déformation.
        crop_w = min(info.width, int(crop_h * 4 / 5) // 2 * 2)
    else:
        crop_w = int(crop_h * 9 / 16) // 2 * 2
    centers = track.track(src, spec.start, dur, info.width, info.height, crop_w, opts.bottom_cut)
    cmds = work / "crop_cmds.txt"
    cmds.write_text(track.sendcmd_script(centers, info.width, crop_w, out_fps=FPS, target="crop"))
    x0 = max(0, min(info.width - crop_w, int(centers[0] * info.width - crop_w / 2)))
    cmd_path = str(cmds).replace("\\", "/").replace(":", "\\:")
    fg = (f"fps={FPS},sendcmd=f='{cmd_path}',crop=w={crop_w}:h={crop_h}:x={x0}:y={crop_y}")
    if opts.layout == "accroche":
        fg_h = int(W * crop_h / crop_w) // 2 * 2
        chain = (f"[0:v]split[a][b];[a]fps={FPS},crop=iw:{usable_h}:0:0,scale=-2:{H},crop={W}:{H},"
                 f"gblur=sigma=30,eq=brightness=-0.12[bg];[b]{fg},scale={W}:{fg_h}:flags=lanczos[fg];"
                 f"[bg][fg]overlay=(W-w)/2:(H-h)/2[v0]")
    else:
        chain = f"[0:v]{fg},scale={W}:{H}:flags=lanczos,setsar=1[v0]"
    inputs = ["-ss", f"{spec.start:.3f}", "-t", f"{dur:.3f}", "-i", str(src)]
    last = "v0"
    if bubble:
        inputs += ["-i", str(bubble)]
        chain += f";[{last}][1:v]overlay=0:0[v1]"
        last = "v1"
    out = work / "action.mp4"
    cmd = [media.FFMPEG, "-v", "error", "-y", *inputs]
    if not info.has_audio:
        cmd += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        amap = ["-map", f"{2 if bubble else 1}:a"]
    else:
        amap = ["-map", "0:a"]
    cmd += ["-filter_complex", chain, "-map", f"[{last}]", *amap, *_encode_args(), "-t", f"{dur:.3f}", str(out)]
    media.run(cmd)
    return out


def render_endcard(card_png: Path, work: Path) -> Path:
    out = work / "endcard.mp4"
    media.run([
        media.FFMPEG, "-v", "error", "-y", "-loop", "1", "-t", f"{ENDCARD_SECONDS}", "-i", str(card_png),
        "-f", "lavfi", "-t", f"{ENDCARD_SECONDS}", "-i", "anullsrc=r=48000:cl=stereo",
        "-vf", f"scale={W}:{H},setsar=1,fade=t=in:d=0.25", *_encode_args(), "-t", f"{ENDCARD_SECONDS}", str(out),
    ])
    return out


def concat(parts: list[Path], out: Path, work: Path) -> Path:
    lst = work / "list.txt"
    lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts))
    media.run([
        media.FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c:v", "copy",
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-ar", "48000", "-b:a", "192k",
        "-movflags", "+faststart", str(out),
    ])
    return out


# ---------------------------------------------------------------- légende

_HASHTAG_RE = re.compile(r"[^0-9A-Za-zÀ-ÖØ-öø-ÿ_]")


def clean_hashtag(tag: str) -> str:
    tag = _HASHTAG_RE.sub("", (tag or "").lstrip("#"))
    if not tag or ("#" + tag).lower() in {h.lower() for h in HASHTAGS}:
        return ""
    return "#" + tag


def build_caption(spec: ClipSpec, cta_index: int = 0) -> dict:
    """Légendes prêtes à coller. Instagram : 5 hashtags maximum (les 4 obligatoires + 1)."""
    hook = (spec.caption or " ".join(spec.bubble) or "Quelle action en NBA").strip()
    cta = CTA_PHRASES[cta_index % len(CTA_PHRASES)]
    extra = clean_hashtag(spec.hashtag)
    tags = " ".join(HASHTAGS + ([extra] if extra else []))
    text = f"{hook} {cta} {MENTIONS} {tags}"
    return {"tiktok": text, "youtube_shorts": text, "instagram": text}


def caption_text(spec: ClipSpec, cta_index: int = 0) -> str:
    c = build_caption(spec, cta_index)
    return (f"TikTok / YouTube Shorts :\n{c['tiktok']}\n\n"
            f"Instagram (5 hashtags max) :\n{c['instagram']}\n")


def slugify(text: str) -> str:
    text = text.lower()
    for a, b in (("àâä", "a"), ("éèêë", "e"), ("îï", "i"), ("ôö", "o"), ("ùûü", "u"), ("ç", "c")):
        for ch in a:
            text = text.replace(ch, b)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60] or "clip"


def finish_clip(src: Path, spec: ClipSpec, info: media.VideoInfo, opts: FinishOptions, out_dir: Path,
                index: int) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f"nba-{index:02d}-{slugify(spec.slug or spec.player or ' '.join(spec.bubble) or 'action')}"
    with tempfile.TemporaryDirectory(prefix="autoclip-nba-") as tmp:
        work = Path(tmp)
        bubble = bubble_png(spec.bubble, work / "bubble.png", opts, spec.emoji) if spec.bubble else None
        action = render_action(src, spec, info, opts, work, bubble)
        card = render_endcard(endcard_png(work / "endcard.png", opts), work)
        video = concat([action, card], out_dir / f"{name}.mp4", work)
    legend = out_dir / f"{name}-legende.txt"
    legend.write_text(caption_text(spec, opts.cta_index), encoding="utf-8")
    return {"video": str(video), "legende": str(legend), "start": spec.start, "end": spec.end,
            "bulle": spec.bubble, "joueur": spec.player, "legendes": build_caption(spec, opts.cta_index)}


def default_endcard() -> Path | None:
    p = os.getenv("AUTOCLIP_NBA_ENDCARD")
    return Path(p) if p else None
