# Polices des exports PDF du hub

Mêmes fichiers que `rpg-characters/rpg_characters/core/pdf/fonts/` (exports PDF, lot 0), tirés des WOFF2 de la charte
par `rpg-characters/scripts/pdf-fonts.py` : un PDF embarque du TrueType, pas du WOFF2. Recopier les deux ensemble.

| Fichier | Usage |
|---|---|
| `cinzel-600.ttf` | titres (police de titres de l'univers par défaut) |
| `spectral-400.ttf`, `spectral-400-italic.ttf` | textes d'histoire |
| `geist-400.ttf`, `geist-600.ttf` | interface, valeurs |

Licence : SIL Open Font License 1.1 (`OFL-*.txt`, installés dans le même paquet), qui autorise l'intégration dans un
document et la redistribution avec la licence.
