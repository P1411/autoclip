"""Choix des meilleures actions par Claude (clé d'API facultative).

La clé est lue dans la variable d'environnement ANTHROPIC_API_KEY (ou un profil `ant auth login`).
Sans clé, on garde le classement local (bruit de la foule) et on n'invente aucun texte.

Pour chaque action candidate, on envoie une planche de 8 images (avec l'heure de chaque image)
et Claude renvoie, en JSON strict : les actions retenues, les bornes affinées, le texte de la bulle,
le joueur (seulement s'il est identifiable à l'image) et la légende.
"""
from __future__ import annotations

import base64
import io
import json
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path

from PIL import Image, ImageDraw

from backend.nba import media
from backend.nba.detect import Candidate
from backend.nba.finish import ClipSpec

DEFAULT_MODEL = "claude-opus-5-5"
TILE_W, TILE_H, COLS, ROWS = 320, 180, 4, 2

SYSTEM = """Tu es monteur pour un compte TikTok / Reels / Shorts francophone qui poste des moments forts NBA \
pour la campagne officielle « NBA sur Prime Video » (France).

On te montre des actions candidates tirées d'un montage de highlights. Chaque candidate est une planche de \
8 images avec l'heure (en secondes dans la vidéo source) écrite sur chaque image.

Ta mission : garder les meilleures actions pour des clips courts et percutants, et écrire leurs textes.

Règles impératives :
- Textes en FRANÇAIS, ton naturel des réseaux sociaux, sans anglicismes inutiles.
- Aucun score, aucun résultat chiffré, aucune cote ni pari, aucune insulte.
- Ne mets pas en avant une bagarre ou une blessure ; écarte ces actions.
- Ne nomme un joueur QUE si son nom est lisible à l'image (maillot, incrustation) ou si le contexte fourni \
le rend certain. Sinon laisse "joueur" vide et écris un texte sans nom. N'invente jamais.
- Une action vaut le coup si elle est spectaculaire et lisible : dunk, contre, panier au buzzer, tir de loin \
décisif, passe incroyable, action collective. Écarte les plans de banc, de foule ou de publicité seuls, et \
les plans qui montrent des publicités de paris sportifs.
- start doit tomber juste avant le début de l'action (l'action doit arriver dans les 1 à 3 premières \
secondes), end juste après la réaction ou la fin de la rediffusion télé. Reste dans les bornes de la candidate.
- bulle : 1 ou 2 lignes courtes (28 caractères max par ligne) qui donnent envie de regarder, ex. \
« Il monte au dunk » / « sur la tête de 2 défenseurs ». Pour un contre : « (joueur) met un contre \
monstrueux à (joueur) ».
- legende : une phrase d'accroche courte (sans hashtag ni mention, on les ajoute nous-mêmes).
- hashtag : UN hashtag libre pertinent (équipe, joueur ou type d'action, ex. #Celtics, #dunk, #defense).
- emoji : un nom parmi la liste fournie, ou "" si aucun ne colle.
Classe les actions retenues de la meilleure à la moins bonne."""

SCHEMA = {
    "type": "object",
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "candidate_id": {"type": "integer"},
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "type_action": {"type": "string"},
                    "joueur": {"type": "string"},
                    "bulle": {"type": "array", "items": {"type": "string"}},
                    "emoji": {"type": "string"},
                    "hashtag": {"type": "string"},
                    "legende": {"type": "string"},
                },
                "required": ["candidate_id", "start", "end", "type_action", "joueur", "bulle", "emoji",
                             "hashtag", "legende"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["clips"],
    "additionalProperties": False,
}


def api_available() -> bool:
    """Vrai si une clé est configurée (variable d'environnement)."""
    return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


def contact_sheet(src: Path, cand: Candidate, work: Path) -> bytes:
    sheet = Image.new("RGB", (TILE_W * COLS, TILE_H * ROWS), "black")
    n = COLS * ROWS
    for i in range(n):
        t = cand.start + (cand.end - cand.start) * (i + 0.5) / n
        p = work / f"c{cand.id}_{i}.jpg"
        media.grab_frame(src, t, p, width=TILE_W)
        tile = Image.open(p).convert("RGB").resize((TILE_W, TILE_H))
        d = ImageDraw.Draw(tile)
        d.rectangle([0, 0, 74, 22], fill="black")
        d.text((4, 4), f"{t:6.1f}s", fill="white")
        sheet.paste(tile, ((i % COLS) * TILE_W, (i // COLS) * TILE_H))
    buf = io.BytesIO()
    sheet.save(buf, "JPEG", quality=80)
    return buf.getvalue()


def build_messages(src: Path, cands: Sequence[Candidate], n_clips: int, context: str,
                   emojis: Sequence[str], work: Path) -> list:
    content: list = []
    for c in cands:
        replay = f", rediffusion télé détectée {c.replay[0]:.1f}-{c.replay[1]:.1f} s" if c.replay else ""
        content.append({"type": "text",
                        "text": f"Candidate {c.id} : {c.start:.1f}-{c.end:.1f} s, pic de bruit de la foule "
                                f"à {c.peak:.1f} s (+{c.excitement:.1f} dB){replay}."})
        data = base64.standard_b64encode(contact_sheet(src, c, work)).decode()
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
    content.append({"type": "text", "text": (
        f"Contexte fourni par l'utilisateur : {context or 'aucun'}.\n"
        f"Emojis disponibles : {', '.join(emojis) if emojis else 'aucun'}.\n"
        f"Retiens au maximum {n_clips} action(s), seulement celles qui méritent vraiment un clip.")})
    return [{"role": "user", "content": content}]


def parse_response(payload: str, cands: Sequence[Candidate]) -> list[ClipSpec]:
    data = json.loads(payload)
    by_id = {c.id: c for c in cands}
    specs: list[ClipSpec] = []
    for item in data.get("clips", []):
        c = by_id.get(int(item.get("candidate_id", -1)))
        if not c:
            continue
        start = max(c.start - 1.0, min(float(item.get("start", c.start)), c.end - 3.0))
        end = min(c.end + 1.0, max(float(item.get("end", c.end)), start + 3.0))
        bubble = [str(x).strip() for x in item.get("bulle", []) if str(x).strip()][:2]
        specs.append(ClipSpec(
            start=start, end=end, bubble=bubble, emoji=str(item.get("emoji", "")).strip(),
            player=str(item.get("joueur", "")).strip(), hashtag=str(item.get("hashtag", "")).strip(),
            caption=str(item.get("legende", "")).strip(),
            slug=str(item.get("joueur") or item.get("type_action") or ""),
        ))
    return specs


def choose_with_claude(src: Path, cands: Sequence[Candidate], n_clips: int, context: str = "",
                       emojis: Sequence[str] = (), model: str | None = None, log=print) -> list[ClipSpec]:
    try:
        import anthropic
    except ImportError as exc:  # pragma: no cover - dépend de l'installation
        raise RuntimeError("Le paquet `anthropic` n'est pas installé : pip install anthropic") from exc

    model = model or os.getenv("AUTOCLIP_NBA_MODEL") or DEFAULT_MODEL
    client = anthropic.Anthropic()
    with tempfile.TemporaryDirectory(prefix="autoclip-nba-ai-") as tmp:
        messages = build_messages(src, cands, n_clips, context, emojis, Path(tmp))
    log(f"Claude ({model}) choisit parmi {len(cands)} actions…")
    response = client.beta.messages.create(
        model=model,
        max_tokens=16000,
        system=SYSTEM,
        messages=messages,
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("Claude a refusé la demande ; relancez sans clé ou avec un plan JSON.")
    text = next((b.text for b in response.content if b.type == "text"), "")
    specs = parse_response(text, cands)
    return specs[:n_clips]


def fallback_specs(cands: Sequence[Candidate], n_clips: int, bubble: Sequence[str] = (),
                   hashtag: str = "") -> list[ClipSpec]:
    """Sans clé : les actions où la foule réagit le plus, sans texte inventé."""
    ranked = sorted(cands, key=lambda c: c.excitement, reverse=True)[:n_clips]
    return [ClipSpec(start=c.start, end=c.end, bubble=list(bubble), hashtag=hashtag,
                     slug=f"action-{c.peak:.0f}s") for c in ranked]
