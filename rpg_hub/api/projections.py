"""Public response projections shared by all hub facades."""
from rpg_hub.core.accounts import utc


def campaign_view(campaign, lang):
    return {'id': campaign.id, 'owner_id': campaign.owner_id, 'names': campaign.names,
            'name': campaign.names.get(lang) or campaign.names.get('en'),
            'content_lang': lang if campaign.names.get(lang) else 'en' if campaign.names.get('en') else None,
            'lang': lang, 'universe_ref': campaign.universe_ref, 'edition_id': campaign.edition_id,
            'gm_type': campaign.gm_type, 'version': campaign.version,
            'universe_version': campaign.universe_version,
            'ended_at': utc(campaign.ended_at) if campaign.ended_at else None,
            'progression': {'mode': campaign.progression_mode, 'absents_included': campaign.absents_included,
                            'hit_points': campaign.hit_points_mode}}


def session_view(game, lang, origin):
    return {'id': game.id, 'campaign_ref': game.campaign_id, 'names': game.names,
            'name': game.names.get(lang) or game.names.get('en'),
            'content_lang': lang if game.names.get(lang) else 'en' if game.names.get('en') else None,
            'lang': lang, 'scheduled_at': utc(game.scheduled_at), 'state': game.state,
            'voice_enabled': game.voice_enabled, 'version': game.version,
            'table_url': origin+'/sessions/'+game.id.removeprefix('session/') if game.state == 'running' else None}


def context_view(result, lang, origin, limit, offset):
    game, campaign, role, scenario_ref, demo, provider, host, rows, total = result
    return {'session': session_view(game, lang, origin), 'campaign_ref': campaign.id,
            'universe_ref': campaign.universe_ref, 'edition_id': campaign.edition_id,
            'gm_type': campaign.gm_type, 'viewer_role': role, 'scenario_ref': scenario_ref, 'demo': demo,
            'participants': [{'user_id': p.user_id, 'role': r, 'character_ref': p.character_ref,
                              'last_seen': utc(p.last_seen)} for p, r in rows],
            'total': total, 'limit': limit, 'offset': offset, 'ai_provider': provider, 'host': host}


def log_view(row):
    return row.model_dump() | {'created_at': utc(row.created_at)}


def memory_view(row):
    return {'id': row.id, 'campaign_ref': row.campaign_id, 'session_ref': row.session_id, 'scene_ref': row.scene_ref,
            'kind': row.kind, 'title': row.title, 'text': row.text, 'attitude': row.attitude,
            'subject_ref': row.subject_ref, 'status': row.status, 'lang': row.lang, 'key': row.key,
            'source': row.source, 'gm_corrected': row.gm_corrected, 'removed': row.removed,
            'ai_pending': row.ai_pending, 'created_by': row.created_by, 'updated_by': row.updated_by,
            'created_at': utc(row.created_at), 'updated_at': utc(row.updated_at), 'version': row.version}


def memory_overview_view(data):
    return data | {key: [memory_view(row) for row in data[key]]
                   for key in ('open_leads', 'open_promises', 'missed_places', 'npcs')} | {
           'latest_summary': memory_view(data['latest_summary']) if data['latest_summary'] is not None else None}
