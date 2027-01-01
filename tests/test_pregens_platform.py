"""YVE-537 : les prêts-à-jouer d'une partie sont ceux de la démo. Le hub ne recalcule plus leurs choix de création (il
prenait l'or au lieu de l'équipement de départ) : rpg-characters les calcule (`POST /api/v1/characters/pregen`), puis le hub
initialise l'état de jeu."""
from types import SimpleNamespace

from rpg_hub.core.platform import Platform
from rpg_hub.core.pregens import fallback

CAMPAIGN = SimpleNamespace(id='campaign/phare', universe_ref='codex:universe/phare', edition_id='dnd5e-srd-5.2.1')


class Recorder(Platform):
    def __init__(self):  # aucun service réel : on enregistre les appels
        self.calls = []

    def call(self, service, method, path, user_id, request_id, *, body=None, **kw):
        self.calls.append((service, method, path, body))
        return {'id': 'character/0b8f7a52-6f4e-4b58-9d43-9a3e2d0c1f10', 'version': 1}


def test_rules_pregen_is_built_by_characters_like_the_demo():
    platform = Recorder()
    ref = platform.create_pregen('user/alice', CAMPAIGN, fallback()['guerriere-naine'], 'rid', 'rules')
    assert ref == 'characters:character/0b8f7a52-6f4e-4b58-9d43-9a3e2d0c1f10'
    (service, method, path, body), (_, _, state_path, state) = platform.calls
    assert (service, method, path) == ('characters', 'POST', '/api/v1/characters/pregen')
    assert body['build'] == {'class_ref': 'class/fighter', 'species_ref': 'species/dwarf', 'background_ref': 'background/soldier'}
    assert 'choices' not in body and body['name'] == 'Brunhild' and body['campaign_ref'] == 'campaign/phare'
    assert state_path.endswith('/0b8f7a52-6f4e-4b58-9d43-9a3e2d0c1f10/state') and state['kind'] == 'initialize'
    assert state['expected_version'] == 1 and state['wear_armor'] is True  # armure de départ portée (YVE-537)
    # Plus de catalogue des règles lu par le hub pour ces fiches.
    assert not any(call[0] == 'rules' for call in platform.calls)


def test_demo_pregen_wears_its_starting_armour():
    platform = Recorder()
    platform.create_demo_pregen('user/alice', CAMPAIGN, {'name': 'Pippa', 'build': {
        'class_ref': 'class/rogue', 'species_ref': 'species/halfling', 'background_ref': 'background/criminal'}}, 'rid')
    (_, _, path, _), (_, _, _, state) = platform.calls
    assert path == '/api/v1/characters/pregen' and state['kind'] == 'initialize' and state['wear_armor'] is True
