import {useEffect, useState} from 'react';
import {Link, useParams} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {CatalogSelect} from '../components/CatalogSelect';
import {useResource} from '../hooks/useResource';
import {useUniverseTheme} from '../hooks/useUniverseTheme';
import {ActionForm, Feedback} from '../components/Feedback';
import {uuid, stateName, type Context} from '../types';
export default function Lobby() {
  const {id} = useParams(); const {user, mutate} = useAuth(); const base = '/sessions/'+id; useUniverseTheme(base+'/theme');
  const {data, error, reload} = useResource<Context>(base+'/context?lang=fr&limit=200', 15000);
  const [presence, setPresence] = useState<{character_ref: string | null} | null>(null);
  const [character, setCharacter] = useState('');
  const [presenceError, setPresenceError] = useState('');
  const state = data?.session.state;
  useEffect(() => {
    if (!presence || state !== 'open' && state !== 'running') return;
    let active = true;
    const timer = setInterval(() => {void mutate(base+'/presence', presence, 'PUT').catch(err => {if (active) {setPresenceError((err as Error).message); setPresence(null);}});}, 30000);
    return () => {active = false; clearInterval(timer);};
  }, [presence, state, base]);
  if (!data) return <Feedback error={error} loading={!error}/>;
  const game = data.session; const gm = data.viewer_role === 'gm';
  const next = {planned: 'open', open: 'running', running: 'closed', closed: null}[game.state];
  return <><Link to={'/campaigns/'+uuid(game.campaign_ref)}>← La campagne</Link><header className="page-heading"><p className="eyebrow">La table vous attend</p><h1>{game.name || 'Lobby'}</h1><p>{new Date(game.scheduled_at).toLocaleString('fr-FR')} · <span className="badge">{stateName[game.state]}</span></p></header><Feedback error={error || presenceError}/><div className="grid forms"><section className="panel"><h2>Autour de la table</h2>{!data.total && <p>Personne dans le lobby pour le moment.</p>}{data.participants.map(p => <div className="member" key={p.user_id}><span>{p.user_id === user?.id ? 'Vous' : p.character_ref || p.user_id}<small>{p.role === 'gm' ? 'Maître de jeu' : 'Joueur'}</small></span><span className="badge">Présent</span></div>)}{(game.state === 'open' || game.state === 'running') && <ActionForm label="Signaler ma présence" action={async f => {if (!gm && !character) throw new Error('Choisissez votre personnage.'); const payload = {character_ref: character || null}; await mutate(base+'/presence', payload, 'PUT'); setPresence(payload); setPresenceError(''); reload();}}><CatalogSelect key={data.campaign_ref} path={'/ui/characters?campaign_ref='+encodeURIComponent(data.campaign_ref)} label="Votre personnage" name="character" value={character} change={setCharacter} optional={gm}/></ActionForm>}{presence && game.state !== 'closed' && <p role="status">Votre présence est actualisée automatiquement.</p>}</section><section className="panel"><h2>La prochaine scène</h2><p>Le journal conserve les événements de votre aventure.</p><Link className="button secondary" to={'/sessions/'+id+'/journal'}>Consulter le journal</Link>{game.table_url && <p><a className="button" href={game.table_url} rel="noreferrer">Ouvrir la table de jeu →</a></p>}{gm && next && <ActionForm label={next === 'open' ? 'Ouvrir le lobby' : next === 'running' ? 'Démarrer la session' : 'Terminer la session'} action={async () => {await mutate(base, {expected_version: game.version, state: next}, 'PATCH'); reload();}}><p>{next === 'closed' ? 'La fermeture est définitive. Le journal reste consultable.' : 'Vous contrôlez le rythme de cette session.'}</p></ActionForm>}{gm && game.state !== 'closed' && <ActionForm label="Enregistrer la voix" action={async f => {await mutate(base, {expected_version: game.version, voice_enabled: f.get('voice') === 'on'}, 'PATCH'); reload();}}><label className="checkbox"><input type="checkbox" name="voice" defaultChecked={game.voice_enabled} key={String(game.voice_enabled)}/>Activer la voix pour cette session</label></ActionForm>}</section></div></>;
}
