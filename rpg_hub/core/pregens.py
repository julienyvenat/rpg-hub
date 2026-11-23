"""Personnages prêts à jouer (R-1) : une fiche niveau 1 complète en un geste, créée par rpg-characters.

Version simple et signalée : le schéma « scénario » du codex ne décrit pas encore de personnages, la liste est donc
fixe et commune à tous les scénarios. Les choix de création ne sont pas réinventés : ils sont pris dans le catalogue
REEL de rpg-rules (premières options valides, tableau standard), comme `valid_choices` des tests de rpg-characters.
"""

ARCHETYPES = {
    'guerriere-naine': {'name': 'Brunhild', 'label': 'Guerrière naine', 'pitch': 'Solide, protège le groupe au contact.',
                        'build': {'cls': 'fighter', 'species': 'dwarf', 'background': 'soldier'}},
    'magicien-humain': {'name': 'Elarion', 'label': 'Magicien humain', 'pitch': 'Érudit, sorts à distance.',
                        'build': {'cls': 'wizard', 'species': 'human', 'background': 'sage'}},
}


def catalogue():
    return [{'id': key, 'name': value['name'], 'label': value['label'], 'pitch': value['pitch']}
            for key, value in ARCHETYPES.items()]


def choices(snapshot, cls, species, background):
    rules = snapshot['data']['mechanics']['rules']
    creation = rules['creation']
    entry = creation['classes']['class/' + cls]
    bg = creation['backgrounds']['background/' + background]
    origin = creation['species']['species/' + species]
    species_choices = {key: rule['options'][:rule['count']] for key, rule in origin['choices'].items()}
    if 'origin_feat' in species_choices:
        species_choices['origin_feat'] = ['feat/skilled']
    feats = []
    for ref in [bg['feat']['ref'], *species_choices.get('origin_feat', [])]:
        feat = creation['feats'][ref]
        chosen = {key: rule['options'][:rule['count']] for key, rule in feat['choices'].items()}
        if ref == 'feat/magic-initiate' and bg['feat'].get('spell_list'):
            chosen['spell_list'] = [bg['feat']['spell_list']]
        groups = feat.get('spells_by_list', {}).get(chosen.get('spell_list', [None])[0], {})
        feats.append({'ref': ref, 'choices': chosen,
                      'spells': {key: rule['options'][:rule['count']] for key, rule in groups.items()}})
    skills = entry['skills']['options'][:entry['skills']['count']]
    all_skills = set(skills + bg['skills'] + species_choices.get('skill', []) + species_choices.get('keen_senses', []))
    for feat in feats:
        all_skills.update(ref for ref in feat['choices'].get('proficiencies', []) if ref in creation['skills'])
    class_choices = {}
    for key, rule in entry['choices'].items():
        if rule.get('requires'):
            continue
        options = rule['options']
        if rule.get('subset_of') == 'skill_proficiencies':
            options = [ref for ref in options if ref in all_skills]
        if rule.get('exclude_granted'):
            granted = ['common', *creation['languages']['choose']['options'][:2], *entry.get('granted_languages', [])]
            options = [ref for ref in options if ref not in granted]
        class_choices[key] = options[:rule['count']]
    spells = {}
    if 'spellbook' in entry['spells']:
        rule = entry['spells']['spellbook']
        spells['spellbook'] = rule['options'][:rule['count']]
    for key, rule in entry['spells'].items():
        if key == 'always_prepared':
            continue
        count = rule['count']
        for choice, counts in rule.get('count_by_choice', {}).items():
            count = counts[class_choices[choice][0]]
        options = spells['spellbook'] if rule.get('subset_of') == 'spellbook' else rule['options']
        spells[key] = options[:count]
    abilities = dict(zip(rules['abilities'], rules['standard_array']))
    return {
        'class_ref': 'class/' + cls, 'species_ref': 'species/' + species,
        'background_ref': 'background/' + background, 'size': origin['sizes'][0],
        'class_skills': skills, 'ability_method': 'standard_array', 'base_abilities': abilities,
        'background_increases': dict(zip(bg['ability_options'][:2], [2, 1])),
        'languages': creation['languages']['choose']['options'][:2],
        'species_choices': species_choices,
        'background_choices': {key: rule['options'][:rule['count']] for key, rule in bg['choices'].items()},
        'class_choices': class_choices, 'feats': feats, 'spells': spells,
        'equipment_alternatives': {'class': list(entry['equipment'])[-1], 'background': 'B'},
    }
