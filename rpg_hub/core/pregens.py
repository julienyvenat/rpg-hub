"""Personnages prêts à jouer (R-5) : une fiche niveau 1 complète en un geste, créée par rpg-characters au nom du joueur.

La liste vient du scénario de la partie (`data.pregens` dans le codex, posé par l'architecte d'univers) : nom, pitch,
classe/espèce/historique du catalogue des règles, ou fiche en texte seul pour un univers sans système de règles (R-4),
et consigne de portrait. Pour une édition dont le module de règles fournit la création (Starfinder 2e, YVE-505), le
profil donne l'ascendance (`ancestry_ref`, et `heritage_ref` au besoin) au lieu de l'espèce : rpg-characters calcule
les choix (`POST /api/v1/characters/pregen`). Sans scénario, ou pour un scénario qui n'en propose pas, on retombe sur la courte liste fixe
`ARCHETYPES`. Les choix de création ne sont pas réinventés ici : rpg-characters les calcule depuis le profil
(`POST /api/v1/characters/pregen`, équipement de départ compris, YVE-537), comme pour la démo. La fiche appartient
au joueur (owner_sub) et lui reste quand la campagne s'en détache.
"""
import re

ARCHETYPES = {
    'guerriere-naine': {'name': 'Brunhild', 'label': 'Guerrière naine', 'summary': 'Solide, protège le groupe au contact.',
                        'build': {'cls': 'fighter', 'species': 'dwarf', 'background': 'soldier'}},
    'magicien-humain': {'name': 'Elarion', 'label': 'Magicien humain', 'summary': 'Érudit, sorts à distance.',
                        'build': {'cls': 'wizard', 'species': 'human', 'background': 'sage'}},
}
for _value in ARCHETYPES.values():
    _value['text_sheet'] = _value['label'] + '. ' + _value['summary']

SLUG = r'[a-z0-9]+(?:[_-][a-z0-9]+)*'


def text(value):
    if isinstance(value, dict):
        value = value.get('text')
    return value.strip() if isinstance(value, str) and value.strip() else None


def from_scenario(entity):
    """`data.pregens` d'un scénario du codex -> prêts-à-jouer utilisables ; une entrée mal formée est ignorée."""
    values = {}
    for item in ((entity or {}).get('data') or {}).get('pregens') or []:
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not re.fullmatch(SLUG, item['id']) \
                or not text(item.get('name')) or item['id'] in values:
            continue
        refs = [item.get(key) for key in ('class_ref', 'species_ref', 'background_ref')]
        build = module_build = None
        if all(isinstance(ref, str) and re.fullmatch(kind + '/' + SLUG, ref)
               for ref, kind in zip(refs, ('class', 'species', 'background'))):
            build = dict(zip(('cls', 'species', 'background'), (ref.split('/', 1)[1] for ref in refs)))
        profile = {key: item.get(key) for key in ('class_ref', 'ancestry_ref', 'background_ref', 'heritage_ref')}
        if build is None and all(isinstance(profile[key], str) and re.fullmatch(key[:-4] + '/' + SLUG, profile[key])
                                 for key in profile if profile[key] is not None or key != 'heritage_ref'):
            module_build = {key: value for key, value in profile.items() if value is not None}
            refs = [profile['class_ref'], profile['ancestry_ref'], profile['background_ref']]
        prompt = item.get('portrait_prompt')
        values[item['id']] = {'name': text(item['name']), 'label': None, 'summary': text(item.get('summary')),
                              'build': build, 'module_build': module_build,
                              'refs': refs if build or module_build else [None, None, None],
                              'text_sheet': text(item.get('text_sheet')),
                              'portrait_prompt': prompt.strip()[:600] if isinstance(prompt, str) and prompt.strip() else None,
                              'has_portrait': isinstance(item.get('portrait_asset'), str)}
    return values


def usable(pregens, mode):
    """Variante règles : il faut les trois références (classe, espèce, historique ; classe, ascendance, historique pour une
    édition à module, `module`) ; texte seul (R-4) : il faut la fiche texte."""
    need = {'rules': 'build', 'module': 'module_build'}.get(mode, 'text_sheet')
    return {key: value for key, value in pregens.items() if value.get(need)}


def fallback():
    return {key: {**value, 'refs': ['class/' + value['build']['cls'], 'species/' + value['build']['species'],
                                    'background/' + value['build']['background']], 'portrait_prompt': None,
                  'has_portrait': False} for key, value in ARCHETYPES.items()}


def catalogue(pregens):
    return [{'id': key, 'name': value['name'], 'label': value.get('label'), 'summary': value.get('summary'),
             'class_ref': value['refs'][0], 'species_ref': value['refs'][1], 'background_ref': value['refs'][2],
             'has_portrait': value['has_portrait']} for key, value in pregens.items()]

