"""Thème de l'univers d'une partie (CDC « Direction artistique par univers », lot 6, DAU-17).

rpg-codex rend l'accent (déjà vérifié, avec ses variantes) et la police des titres ; les pages d'une campagne ou d'une
séance les posent sur les variables de la charte. Tout le reste de la charte ne change pas. Sans univers, sans fiche, valeur
invalide ou codex injoignable : la charte (`None`).
"""
import re

COLORS = {'accent': r'#[0-9a-f]{6}', 'accent_strong': r'#[0-9a-f]{6}', 'accent_soft': r'#[0-9a-f]{8}',
          'on_accent': r'#[0-9a-f]{6}'}
FONT = re.compile(r'[A-Za-z0-9]+(?: [A-Za-z0-9]+){0,5}')
UNIVERSE = re.compile(r'codex:universe/[a-z0-9]+(?:[-_][a-z0-9]+)*')


def clean_theme(value):
    """Ce que les pages posent ; None s'il ne change rien à la charte. Un accent va avec ses variantes, jamais à moitié."""
    if not isinstance(value, dict):
        return None
    theme = {key: value[key] if isinstance(value.get(key), str) and re.fullmatch(pattern, value[key]) else None
             for key, pattern in COLORS.items()}
    if None in theme.values():
        theme = dict.fromkeys(COLORS)
    font = value.get('title_font')
    theme['title_font'] = font if isinstance(font, str) and len(font) <= 60 and FONT.fullmatch(font) else None
    return theme if any(theme.values()) else None
