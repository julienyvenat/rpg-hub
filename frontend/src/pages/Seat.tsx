import {useEffect, useRef, useState} from 'react';
import {Link, useNavigate, useParams, useSearchParams} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {useUniverseTheme} from '../hooks/useUniverseTheme';
import {AiProviderNotice} from '../components/AiProviderNotice';
import {Feedback} from '../components/Feedback';
import {ObserversPanel} from '../components/Observers';
import {playerStatus, type Pregen, type Seat as View} from '../types';
import {useLang} from '../utils/i18n';
import {prepareText} from '../utils/prepare-text';
const refName = (ref: string | null) => ref ? ref.split('/').pop()?.replace(/-/g, ' ') : null;
const pregenLabel = (p: Pregen) => p.label || [refName(p.class_ref), refName(p.species_ref)].filter(Boolean).join(' · ') || 'fiche en texte';
/** « Rejoindre » (R-1 à R-5) : un seul écran — le personnage (existant, prêt-à-jouer ou à créer) et l'audio privé (COM-5). */
export default function Seat() {
  const {id} = useParams(); const {mutate, user} = useAuth(); const navigate = useNavigate(); const base = '/games/'+id+'/seat'; useUniverseTheme('/sessions/'+id+'/theme');
  const {data, error, reload} = useResource<View>(base, 10000); const lang = useLang(); const t = prepareText(lang); const [params, setParams] = useSearchParams();
  // YVE-544 : le joueur prêt qui attend ici part seul à la table quand l'hôte démarre ; arrivé sur une partie déjà
  // lancée, il a le bouton. Le statut « Absent » (présence de plus de 90 s) ne le cache plus.
  const table = data?.character_ref ? data.table_url : null;
  const waited = useRef(false); const [busy, setBusy] = useState(false); const [failure, setFailure] = useState(''); const [audio, setAudio] = useState<boolean | null>(null);
  useEffect(() => {
    if (!data) return;
    if (!table) {waited.current = true; return;}
    if (waited.current) {waited.current = false; window.location.assign(table);}
  }, [data, table]);
  if (!data) return <Feedback error={error} loading={!error}/>;
  // PRS-10 : rpg-characters revient ici avec ?character=<ref> après une création guidée ou en une phrase.
  const created = data.characters.find(c => c.ref === params.get('character'));
  const withLang = (url: string) => url + (url.includes('?') ? '&' : '?') + 'lang=' + lang;
  const invent = <a className="touch-link" href={withLang(data.describe_url)} rel="noreferrer">{t('seatInvent')} {t('seatDescribe')} →</a>;
  const none = !data.pregens.length && !data.characters.length;
  // Un toucher sur « Jouer <nom> » = choisi et prêt ; l'oreillette (COM-5) part avec. Un joueur déjà prêt la change seule (même PUT, même personnage).
  async function play(kind: 'ref' | 'pregen', value: string, private_audio = audio ?? data!.private_audio) {
    setBusy(true); setFailure('');
    try {
      const seated = await mutate<View>(base, {character_ref: kind === 'ref' ? value : null, pregen: kind === 'pregen' ? value : null, private_audio}, 'PUT');
      if (seated.portrait_step_url && /^https?:\/\//.test(seated.portrait_step_url)) { window.location.assign(seated.portrait_step_url); return; }
      if (created) setParams({}, {replace: true});
      reload();
    } catch (err) {setFailure((err as Error).message);}
    finally {setBusy(false);}
  }
  const card = (key: string, name: string, portrait: boolean, description: string | null, notes: string[], kind: 'ref' | 'pregen', value: string, mine: boolean) =>
    <li className={'choice-card' + (mine ? ' mine' : '')} key={key}><span className={'portrait' + (portrait ? ' has' : '')} aria-hidden="true">{name.slice(0, 1).toUpperCase()}</span><span className="choice-text"><strong>{name}</strong>{description && <small>{description}</small>}{notes.map(n => <small key={n}>{n}</small>)}</span><button type="button" disabled={busy} onClick={() => play(kind, value)}>Jouer {name}</button></li>;
  return <><Link to="/dashboard">← Vos campagnes</Link><header className="page-heading"><p className="eyebrow">Rejoindre la partie</p><h1>{data.name}</h1><p>{data.scenario?.name || 'Partie libre'} · {data.gm_type === 'ai' ? 'MJ IA' : 'MJ humain'} · rejoindre · <span className={'badge status-'+data.status}>{playerStatus[data.status]}</span></p></header><Feedback error={error}/>
  {data.ai_provider && <AiProviderNotice provider={data.ai_provider} leave={async () => {await mutate('/campaigns/'+data.campaign_id.split('/')[1]+'/members/'+user!.id.split('/')[1], undefined, 'DELETE'); navigate('/dashboard');}}/>}
  <section className="panel">{none && <p>{invent}</p>}{created && <p className="notice" role="status">{t('created', {name: created.name || created.ref})}</p>}{data.characters_unavailable && <p className="notice">Vos fiches sont momentanément indisponibles ; un prêt-à-jouer reste possible.</p>}<Feedback error={failure}/>
  {!none && <ul className="choices">{data.pregens.map(p => card('pregen:'+p.id, p.name, p.has_portrait, p.summary || pregenLabel(p), [], 'pregen', p.id, false))}{data.characters.map(c => card('ref:'+c.ref, c.name || c.ref, false, null, [c.in_campaign && 'déjà dans cette campagne', c.continuation && 'continue dans cette campagne'].filter((n): n is string => !!n), 'ref', c.ref, c.ref === data.character_ref))}</ul>}
  <label className="checkbox"><input type="checkbox" checked={audio ?? data.private_audio} disabled={busy} onChange={e => {setAudio(e.target.checked); if (data.character_ref) play('ref', data.character_ref, e.target.checked);}}/>J'ai une oreillette (messages privés lus à l'oreille)</label>
  {!none && !data.character_ref && !created && <p>{invent}</p>}
  <p><a className="touch-link" href={withLang(data.create_url)} rel="noreferrer">{t('guided')} →</a></p>
  {data.character_ref && (table ? <p><a className="button" href={table} rel="noreferrer">Ouvrir la table de jeu →</a></p> : <p role="status">Vous êtes prêt. La table s'ouvrira quand l'hôte démarrera la partie.</p>)}</section>
  <ObserversPanel base={'/games/'+id} host={false}/></>;
}
