import {Link, useParams, useSearchParams} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback, field} from '../components/Feedback';
import {playerStatus, type Pregen, type Seat as View} from '../types';
const refName = (ref: string | null) => ref ? ref.split('/').pop()?.replace(/-/g, ' ') : null;
const pregenLabel = (p: Pregen) => p.label || [refName(p.class_ref), refName(p.species_ref)].filter(Boolean).join(' · ') || 'fiche en texte';
/** « Rejoindre » (R-1 à R-5) : un seul écran — le personnage (existant, prêt-à-jouer ou à créer) et l'audio privé (COM-5).
 * Au retour de rpg-characters, `?character=` présélectionne la fiche créée si elle est compatible. */
export default function Seat() {
  const {id} = useParams(); const {mutate} = useAuth(); const base = '/games/'+id+'/seat';
  const {data, error, reload} = useResource<View>(base, 10000); const [search, setSearch] = useSearchParams();
  if (!data) return <Feedback error={error} loading={!error}/>;
  const returned = search.get('character'); const back = data.characters.find(c => c.ref === returned);
  const current = back ? 'ref:'+back.ref : data.character_ref ? 'ref:'+data.character_ref : data.characters[0] ? 'ref:'+data.characters[0].ref : data.pregens[0] ? 'pregen:'+data.pregens[0].id : '';
  return <><Link to="/dashboard">← Vos campagnes</Link><header className="page-heading"><p className="eyebrow">Rejoindre la partie</p><h1>{data.name}</h1><p>{data.scenario?.name || 'Partie libre'} · {data.gm_type === 'ai' ? 'MJ IA' : 'MJ humain'} · <span className={'badge status-'+data.status}>{playerStatus[data.status]}</span></p></header><Feedback error={error}/>
  <section className="panel"><ActionForm label={data.character_ref ? 'Mettre à jour' : 'Je suis prêt'} action={async f => {const [kind, value] = field(f, 'character').split(/:(.*)/s); const seated = await mutate<View>(base, {character_ref: kind === 'ref' ? value : null, pregen: kind === 'pregen' ? value : null, private_audio: f.get('audio') === 'on'}, 'PUT'); if (seated.portrait_step_url && /^https?:\/\//.test(seated.portrait_step_url)) { window.location.assign(seated.portrait_step_url); return; } if (returned) setSearch({}, {replace: true}); reload();}}>
  <fieldset key={current}><legend>Votre personnage</legend>{data.characters_unavailable && <p className="notice">Vos fiches sont momentanément indisponibles ; un prêt-à-jouer reste possible.</p>}{data.characters.map(c => <label className="checkbox" key={c.ref}><input type="radio" name="character" value={'ref:'+c.ref} defaultChecked={current === 'ref:'+c.ref} required/>{c.name || c.ref}{c.in_campaign && <small>déjà dans cette campagne</small>}{c.continuation && <small>continue dans cette campagne</small>}</label>)}{data.pregens.map(p => <label className="checkbox" key={p.id}><input type="radio" name="character" value={'pregen:'+p.id} defaultChecked={current === 'pregen:'+p.id} required/><span>Prêt-à-jouer : {p.name}, {pregenLabel(p)}{p.summary && <small>{p.summary}</small>}</span></label>)}<p>Ou créez un nouveau personnage, puis revenez ici :</p><div className="inline"><a className="button secondary" href={data.create.step_by_step_url} rel="noreferrer">Pas à pas</a><a className="button secondary" href={data.create.describe_url} rel="noreferrer">Décris ton personnage</a></div></fieldset>
  <fieldset><legend>Audio</legend><label className="checkbox"><input type="checkbox" name="audio" defaultChecked={data.private_audio} key={String(data.private_audio)}/>Recevoir l'audio privé sur mon téléphone</label></fieldset></ActionForm>
  {data.status === 'ready' && (data.table_url ? <p><a className="button" href={data.table_url} rel="noreferrer">Ouvrir la table de jeu →</a></p> : <p role="status">Vous êtes prêt. La table s'ouvrira quand l'hôte démarrera la partie.</p>)}</section></>;
}
