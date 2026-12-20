"""`autoclip nba` : d'un montage de highlights NBA à des clips verticaux prêts à poster."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from backend.nba import detect, finish, media, select_ai
from backend.nba.finish import ClipSpec, FinishOptions


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def load_plan(path: Path) -> list[ClipSpec]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    specs = []
    for item in data.get("clips", data if isinstance(data, list) else []):
        bubble = item.get("bulle") or item.get("bubble") or []
        if isinstance(bubble, str):
            bubble = [x.strip() for x in bubble.split("|") if x.strip()]
        specs.append(ClipSpec(
            start=float(item["start"]), end=float(item["end"]), bubble=list(bubble)[:2],
            emoji=item.get("emoji", ""), player=item.get("joueur", item.get("player", "")),
            hashtag=item.get("hashtag", ""), caption=item.get("legende", item.get("caption", "")),
            slug=item.get("slug", item.get("joueur", "")),
        ))
    return specs


def _emoji_names(kit: Path | None) -> list[str]:
    if not kit or not (kit / "emojis").is_dir():
        return []
    return sorted(p.stem for p in (kit / "emojis").glob("*.png"))


def write_sheets(src: Path, candidates, out_dir: Path, emojis: list[str]) -> dict:
    """Mode « Claude dans le chat » (sans clé) : une planche JPEG par action candidate, plus
    candidats.json et un modèle de plan à remplir, puis `autoclip nba SOURCE --plan plan.json`."""
    import tempfile

    out_dir.mkdir(parents=True, exist_ok=True)
    sheets = []
    with tempfile.TemporaryDirectory(prefix="autoclip-nba-sheets-") as tmp:
        for c in candidates:
            p = out_dir / f"candidat-{c.id:02d}.jpg"
            p.write_bytes(select_ai.contact_sheet(src, c, Path(tmp)))
            sheets.append(str(p))
    (out_dir / "candidats.json").write_text(json.dumps(
        {"source": str(src), "candidates": [c.to_dict() for c in candidates], "emojis": emojis,
         "consignes": select_ai.SYSTEM}, ensure_ascii=False, indent=2), encoding="utf-8")
    template = {"clips": [{"start": c.start, "end": c.end, "bulle": [], "emoji": "", "joueur": "",
                           "hashtag": "", "legende": ""} for c in candidates[:3]]}
    (out_dir / "plan-modele.json").write_text(json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"planches": sheets, "dossier": str(out_dir)}


def _check_spec(spec: ClipSpec, duration: float) -> ClipSpec:
    spec.start = max(0.0, spec.start)
    spec.end = min(duration, spec.end)
    if spec.end - spec.start < 2.0:
        raise ValueError(f"clip trop court : {spec.start:.1f}-{spec.end:.1f} s")
    return spec


def cmd_nba(args: argparse.Namespace) -> int:
    src = Path(args.source).expanduser()
    if not src.is_file():
        _log(f"erreur : fichier introuvable : {src}")
        return 2
    kit = Path(args.kit).expanduser() if args.kit else None
    endcard = Path(args.ecran_fin).expanduser() if args.ecran_fin else finish.default_endcard()
    if endcard is None or not endcard.is_file():
        _log("Attention : pas d'écran de fin officiel (--ecran-fin ou AUTOCLIP_NBA_ENDCARD) ; "
             "un écran texte « RETROUVEZ LA NBA SUR PRIME VIDEO » sera utilisé.")
    opts = FinishOptions(kit_dir=kit, endcard=endcard, layout=args.cadre, cta_index=args.cta,
                         zoom=args.zoom)
    info = media.probe(src)
    bubble = [x.strip() for x in (args.bulle or "").split("|") if x.strip()][:2]

    mode = "plan"
    candidates = []
    if args.plan:
        specs = load_plan(Path(args.plan))
    else:
        analysis = detect.analyse(src, max_candidates=max(args.clips * 3, 8), log=_log)
        candidates = analysis.candidates
        if args.analyse_seule or args.planches:
            report = {"source": str(src), "duration": info.duration,
                      "candidates": [c.to_dict() for c in candidates], "rediffs": analysis.no_bug}
            if args.planches:
                report.update(write_sheets(src, candidates, Path(args.planches).expanduser(), _emoji_names(kit)))
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if not candidates:
            _log("Aucune action repérée.")
            return 1
        if not args.sans_ia and select_ai.api_available():
            mode = "claude"
            specs = select_ai.choose_with_claude(src, candidates, args.clips, context=args.contexte or "",
                                                 emojis=_emoji_names(kit), model=args.modele, log=_log)
            if bubble:
                for s in specs:
                    s.bubble = bubble
        else:
            mode = "local"
            if not args.sans_ia:
                _log("Pas de clé ANTHROPIC_API_KEY : choix par le bruit de la foule, sans texte inventé "
                     "(ajoutez --bulle \"ligne 1|ligne 2\" ou un --plan).")
            specs = select_ai.fallback_specs(candidates, args.clips, bubble=bubble, hashtag=args.hashtag or "")
    if args.hashtag:
        for s in specs:
            s.hashtag = args.hashtag

    out_dir = Path(args.out).expanduser()
    results = []
    for i, spec in enumerate(specs, 1):
        spec = _check_spec(spec, info.duration)
        _log(f"Clip {i}/{len(specs)} : {spec.start:.1f}-{spec.end:.1f} s "
             f"{('« ' + ' / '.join(spec.bubble) + ' »') if spec.bubble else '(sans bulle)'}")
        results.append(finish.finish_clip(src, spec, info, opts, out_dir, i))
    summary = {"source": str(src), "mode": mode, "clips": results,
               "candidates": [c.to_dict() for c in candidates]}
    (out_dir / "nba-resume.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        for r in results:
            print(r["video"])
    return 0


def add_parser(sub) -> None:
    n = sub.add_parser(
        "nba",
        help="Highlights NBA -> clips verticaux 1080x1920 30 fps prêts à poster (campagne Prime Video)",
        description=(
            "Repère les actions (bruit de la foule, changements de plan, rediffusions), les fait choisir "
            "par Claude si ANTHROPIC_API_KEY est définie, recadre en vertical en suivant le jeu, retire le "
            "bandeau score, ajoute la bulle, l'écran de fin Prime Video et écrit la légende."),
    )
    n.add_argument("source", help="vidéo de highlights (1920x1080 de préférence)")
    n.add_argument("--out", default="clips-nba", help="dossier de sortie (défaut : ./clips-nba)")
    n.add_argument("--clips", type=int, default=3, help="nombre de clips à produire (défaut 3)")
    n.add_argument("--plan", help="plan JSON {clips:[{start,end,bulle,emoji,joueur,hashtag,legende}]} : "
                                  "saute le repérage et le choix")
    n.add_argument("--contexte", help="match et infos sûres pour Claude, ex. « Celtics-Hawks, NBA Cup »")
    n.add_argument("--bulle", help="texte de la bulle, 2 lignes séparées par |")
    n.add_argument("--hashtag", help="hashtag libre ajouté aux 4 obligatoires (ex. #Celtics)")
    n.add_argument("--ecran-fin", help="image de l'écran de fin officiel (défaut : AUTOCLIP_NBA_ENDCARD)")
    n.add_argument("--kit", help="dossier « bibliotheque » du kit Messager (polices TikTok Sans, emojis)")
    n.add_argument("--cadre", choices=["plein", "accroche"], default="plein",
                   help="plein : 9:16 qui suit l'action ; accroche : image large sur fond flou")
    n.add_argument("--zoom", type=float, default=1.5,
                   help="grossissement de l'action, sans déformation (1 = plan large ; défaut 1.5)")
    n.add_argument("--cta", type=int, default=0, help="phrase CTA de la légende : 0, 1 ou 2")
    n.add_argument("--modele", help=f"modèle Claude (défaut {select_ai.DEFAULT_MODEL} ou AUTOCLIP_NBA_MODEL)")
    n.add_argument("--sans-ia", action="store_true", help="ne pas appeler Claude même si une clé existe")
    n.add_argument("--planches", help="sans clé : écrit une planche d'images par action candidate dans ce "
                                      "dossier (+ candidats.json, plan-modele.json) pour que Claude choisisse "
                                      "dans le chat, puis relancer avec --plan")
    n.add_argument("--analyse-seule", action="store_true", help="lister les actions repérées (JSON) sans rendu")
    n.add_argument("--json", action="store_true", help="résumé JSON sur la sortie standard")
    n.set_defaults(func=cmd_nba)
