import {useEffect, useRef} from 'react';
import {Link, useNavigate, useParams, useSearchParams} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {AiProviderNotice} from '../components/AiProviderNotice';
import {ActionForm, Feedback, field} from '../components/Feedback';
import {ProgressBar} from '../components/ProgressBar';
import {ObserversPanel} from '../components/Observers';
import {playerStatus, type Pregen, type Seat as View} from '../types';
import {useLang} from '../utils/i18n';
import {prepareText} from '../utils/prepare-text';
const refName = (ref: string | null) => ref ? ref.split('/').pop()?.replace(/-/g, ' ') : null;
const pregenLabel = (p: Pregen) => p.label || [refName(p.class_ref), refName(p.species_ref)].filter(Boolean).join(' · ') || 'fiche en texte';
/** « Rejoindre » (R-1 à R-5) : un seul écran — le personnage (existant, prêt-à-jouer ou à créer) et l'audio privé (COM-5). */
export default function Seat() {
  const {id} = useParams(); const {mutate, user} = useAuth(); const navigate = useNavigate(); const base = '/games/'+id+'/seat';
  const {data, error, reload} = useResource<View>(base, 10000); const lang = useLang(); const t = prepareText(lang); const [params, setParams] = useSearchParams();
  // YVE-544 : le joueur prêt qui attend ici part seul à la table quand l'hôte démarre ; arrivé sur une partie déjà
  // lancée, il a le bouton. Le statut « Absent » (présence de plus de 90 s) ne le cache plus.
  const table = data?.character_ref ? data.table_url : null;
  const waited = useRef(false);
  useEffect(() => {
    if (!data) return;
    if (!table) {waited.current = true; return;}
    if (waited.current) {waited.current = false; window.location.assign(table);}
  }, [data, table]);
  if (!data) return <Feedback error={error} loading={!error}/>;
  // PRS-10 : rpg-characters revient ici avec ?character=<ref> après une création guidée ou en une phrase.
  const created = data.characters.find(c => c.ref === params.get('character'));
  const withLang = (url: string) => url + (url.includes('?') ? '&' : '?') + 'lang=' + lang;
  const current = created ? 'ref:'+created.ref : data.character_ref ? 'ref:'+data.character_ref : data.characters[0] ? 'ref:'+data.characters[0].ref : data.pregens[0] ? 'pregen:'+data.pregens[0].id : '';
  return <><Link to="/dashboard">← Vos campagnes</Link><header className="page-heading"><p className="eyebrow">Rejoindre la partie</p><h1>{data.name}</h1><p>{data.scenario?.name || 'Partie libre'} · {data.gm_type === 'ai' ? 'MJ IA' : 'MJ humain'} · <span className={'badge status-'+data.status}>{playerStatus[data.status]}</span></p></header><Feedback error={error}/>
  {data.ai_provider && <AiProviderNotice provider={data.ai_provider} leave={async () => {await mutate('/campaigns/'+data.campaign_id.split('/')[1]+'/members/'+user!.id.split('/')[1], undefined, 'DELETE'); navigate('/dashboard');}}/>}
  {data.progress && <section className="panel"><h2>{t('yourPart')}</h2><ul className="checks"><li className="ok">{t('yourAccount')}</li><li className={data.character_ref ? 'ok' : ''}>{t(data.character_ref ? 'yourCharacter' : 'yourCharacterTodo')}</li></ul><ProgressBar progress={data.progress}/></section>}
  {!data.character_ref && !created && <section className="panel"><h2>{t('sentenceTitle')}</h2><p><a className="button" href={withLang(data.describe_url)} rel="noreferrer">{t('sentence')}</a></p><small>{t('sentenceHelp')}</small></section>}
  <section className="panel"><ActionForm label={data.character_ref ? 'Mettre à jour' : 'Je suis prêt'} action={async f => {const [kind, value] = field(f, 'character').split(/:(.*)/s); const seated = await mutate<View>(base, {character_ref: kind === 'ref' ? value : null, pregen: kind === 'pregen' ? value : null, private_audio: f.get('audio') === 'on'}, 'PUT'); if (seated.portrait_step_url && /^https?:\/\//.test(seated.portrait_step_url)) { window.location.assign(seated.portrait_step_url); return; } if (created) setParams({}, {replace: true}); reload();}}>
  <fieldset key={current}><legend>Votre personnage</legend>{created && <p className="notice" role="status">{t('created', {name: created.name || created.ref})}</p>}{data.characters_unavailable && <p className="notice">Vos fiches sont momentanément indisponibles ; un prêt-à-jouer reste possible.</p>}{data.characters.map(c => <label className="checkbox" key={c.ref}><input type="radio" name="character" value={'ref:'+c.ref} defaultChecked={current === 'ref:'+c.ref} required/>{c.name || c.ref}{c.in_campaign && <small>déjà dans cette campagne</small>}{c.continuation && <small>continue dans cette campagne</small>}</label>)}{data.pregens.map(p => <label className="checkbox" key={p.id}><input type="radio" name="character" value={'pregen:'+p.id} defaultChecked={current === 'pregen:'+p.id} required/><span>Prêt-à-jouer : {p.name}, {pregenLabel(p)}{p.summary && <small>{p.summary}</small>}</span></label>)}<p><a className="touch-link" href={withLang(data.create_url)} rel="noreferrer">{t('guided')} →</a></p></fieldset>
  <fieldset><legend>Audio</legend><label className="checkbox"><input type="checkbox" name="audio" defaultChecked={data.private_audio} key={String(data.private_audio)}/>Recevoir l'audio privé sur mon téléphone</label></fieldset></ActionForm>
  {data.character_ref && (table ? <p><a className="button" href={table} rel="noreferrer">Ouvrir la table de jeu →</a></p> : <p role="status">Vous êtes prêt. La table s'ouvrira quand l'hôte démarrera la partie.</p>)}</section>
  <ObserversPanel base={'/games/'+id} host={false}/></>;
}
