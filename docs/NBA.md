# Mode NBA : `autoclip nba`

Transforme un montage de highlights NBA (1920x1080) en clips verticaux prêts à poster pour la
campagne « NBA sur Prime Video » : 1080x1920, 30 fps, son d'origine, bulle en haut, écran de fin
Prime Video et légende avec les mentions obligatoires.

```bash
# Avec une clé Claude : Claude regarde les actions repérées et choisit les meilleures
export ANTHROPIC_API_KEY=sk-ant-...            # ou : ant auth login
export AUTOCLIP_NBA_ENDCARD=/chemin/ecran-fin-nba-prime.png
autoclip nba Highlights1.mp4 --clips 3 --contexte "Celtics-Hawks, demi-finale NBA Cup" \
  --kit "Kit montage Messager/kit/bibliotheque"

# Sans clé : choix par le bruit de la foule, texte de bulle fourni à la main
autoclip nba Highlights1.mp4 --clips 2 --bulle "Il monte au dunk|sur la tête de 2 défenseurs" --hashtag Celtics

# Plan écrit à la main (ou par Claude dans le chat) : on saute le repérage
autoclip nba Highlights1.mp4 --plan plan.json

# Voir seulement les actions repérées
autoclip nba Highlights1.mp4 --analyse-seule

# Sans clé, Claude dans le chat choisit : planches d'images par action, puis plan.json
autoclip nba Highlights1.mp4 --planches planches/   # écrit candidat-01.jpg…, candidats.json, plan-modele.json
autoclip nba Highlights1.mp4 --plan planches/plan.json
```

`--zoom` (défaut 1.5) grossit l'action sans jamais déformer l'image ; `--zoom 1` garde le plan large.

## Ce que fait la commande

1. **Repérage local, sans clé** : pics de bruit de la foule, changements de plan, et passages sans
   bandeau score (ce sont les rediffusions de la télé, ajoutées juste après l'action).
2. **Choix par Claude (si `ANTHROPIC_API_KEY` est définie)** : une planche de 8 images par action
   candidate est envoyée à Claude (`claude-opus-5-5` par défaut, `--modele` ou `AUTOCLIP_NBA_MODEL`
   pour changer). Il renvoie en JSON strict les actions retenues, les bornes, la bulle, le joueur
   (seulement s'il est identifiable à l'image), un hashtag et la phrase de légende. Coût indicatif :
   quelques centimes par vidéo. `--sans-ia` force le mode local.
3. **Recadrage qui suit le jeu** : le panoramique de la caméra est compensé, puis le cadre vertical
   suit le mouvement restant (joueurs et ballon), lissé, remis à zéro à chaque changement de plan.
   Le bas de l'image (bandeau score) est retiré : aucun score à l'écran.
   `--cadre accroche` garde une image plus large sur fond flou.
4. **Finition** : bulle blanche en haut (police TikTok Sans et emojis du kit si `--kit` est donné),
   pas de sous-titres en bas, pas de ralenti ajouté, pas de musique, écran de fin de 3 s
   (`--ecran-fin` ou `AUTOCLIP_NBA_ENDCARD` ; sinon un écran texte « RETROUVEZ LA NBA SUR PRIME VIDEO »),
   volume normalisé, export H.264 1080x1920 30 fps.
5. **Légende** : un fichier `-legende.txt` par clip, avec la phrase CTA, `@primevideosportfr
   @PrimeVideoSportFR #NBA #PrimeVideo #PrimeVideoSport #ad` et un seul hashtag libre
   (5 hashtags au maximum, pour Instagram).

Format du plan JSON :

```json
{"clips": [{"start": 233.8, "end": 241.5, "bulle": ["Pritchard dégaine", "de très loin"],
            "emoji": "cible", "joueur": "Payton Pritchard", "hashtag": "#Celtics",
            "legende": "Payton Pritchard punit les Hawks de loin"}]}
```

L'écran de fin officiel n'est pas inclus dans le dépôt : fournissez votre propre fichier.
