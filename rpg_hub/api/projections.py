"""Public response projections shared by all hub facades."""
from rpg_hub.core.accounts import utc


def campaign_view(campaign, lang):
    return {'id': campaign.id, 'owner_id': campaign.owner_id, 'names': campaign.names,
            'name': campaign.names.get(lang) or campaign.names.get('en'),
            'content_lang': lang if campaign.names.get(lang) else 'en' if campaign.names.get('en') else None,
            'lang': lang, 'universe_ref': campaign.universe_ref, 'edition_id': campaign.edition_id,
            'gm_type': campaign.gm_type, 'version': campaign.version,
            'universe_version': campaign.universe_version}


def session_view(game, lang, origin):
    return {'id': game.id, 'campaign_ref': game.campaign_id, 'names': game.names,
            'name': game.names.get(lang) or game.names.get('en'),
            'content_lang': lang if game.names.get(lang) else 'en' if game.names.get('en') else None,
            'lang': lang, 'scheduled_at': utc(game.scheduled_at), 'state': game.state,
            'voice_enabled': game.voice_enabled, 'version': game.version,
            'table_url': origin+'/sessions/'+game.id.removeprefix('session/') if game.state == 'running' else None}


def context_view(result, lang, origin, limit, offset):
    game, campaign, role, rows, total = result
    return {'session': session_view(game, lang, origin), 'campaign_ref': campaign.id,
            'universe_ref': campaign.universe_ref, 'edition_id': campaign.edition_id,
            'gm_type': campaign.gm_type, 'viewer_role': role,
            'participants': [{'user_id': p.user_id, 'role': r, 'character_ref': p.character_ref,
                              'last_seen': utc(p.last_seen)} for p, r in rows],
            'total': total, 'limit': limit, 'offset': offset}


def log_view(row):
    return row.model_dump() | {'created_at': utc(row.created_at)}
