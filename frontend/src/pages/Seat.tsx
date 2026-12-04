import {Link, useParams} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback, field} from '../components/Feedback';
import {ProgressBar} from '../components/ProgressBar';
import {playerStatus, type Seat as View} from '../types';
import {useLang} from '../utils/i18n';
import {prepareText} from '../utils/prepare-text';
/** « Rejoindre » (R-1) : un seul écran — le personnage et l'audio privé (COM-5). */
export default function Seat() {
  const {id} = useParams(); const {mutate} = useAuth(); const base = '/games/'+id+'/seat';
  const {data, error, reload} = useResource<View>(base, 10000); const t = prepareText(useLang());
  if (!data) return <Feedback error={error} loading={!error}/>;
  const current = data.character_ref ? 'ref:'+data.character_ref : data.characters[0] ? 'ref:'+data.characters[0].ref : data.pregens[0] ? 'pregen:'+data.pregens[0].id : '';
  return <><Link to="/dashboard">← Vos campagnes</Link><header className="page-heading"><p className="eyebrow">Rejoindre la partie</p><h1>{data.name}</h1><p>{data.scenario?.name || 'Partie libre'} · {data.gm_type === 'ai' ? 'MJ IA' : 'MJ humain'} · <span className={'badge status-'+data.status}>{playerStatus[data.status]}</span></p></header><Feedback error={error}/>
  {data.progress && <section className="panel"><h2>{t('yourPart')}</h2><ul className="checks"><li className="ok">{t('yourAccount')}</li><li className={data.character_ref ? 'ok' : ''}>{t(data.character_ref ? 'yourCharacter' : 'yourCharacterTodo')}</li></ul><ProgressBar progress={data.progress}/></section>}
  {/* Emplacement réservé : création de personnage en une phrase (lot 6, PRS-10). */}
  <section className="panel"><ActionForm label={data.character_ref ? 'Mettre à jour' : 'Je suis prêt'} action={async f => {const [kind, value] = field(f, 'character').split(/:(.*)/s); await mutate(base, {character_ref: kind === 'ref' ? value : null, pregen: kind === 'pregen' ? value : null, private_audio: f.get('audio') === 'on'}, 'PUT'); reload();}}>
  <fieldset key={current}><legend>Votre personnage</legend>{data.characters_unavailable && <p className="notice">Vos fiches sont momentanément indisponibles ; un prêt-à-jouer reste possible.</p>}{data.characters.map(c => <label className="checkbox" key={c.ref}><input type="radio" name="character" value={'ref:'+c.ref} defaultChecked={current === 'ref:'+c.ref} required/>{c.name || c.ref}{c.in_campaign && <small>déjà dans cette campagne</small>}</label>)}{data.pregens.map(p => <label className="checkbox" key={p.id}><input type="radio" name="character" value={'pregen:'+p.id} defaultChecked={current === 'pregen:'+p.id} required/><span>Prêt-à-jouer : {p.name}, {p.label}<small>{p.pitch}</small></span></label>)}<p><a className="touch-link" href={data.create_url} rel="noreferrer">Créer un nouveau personnage →</a> puis revenez sur cette page.</p></fieldset>
  <fieldset><legend>Audio</legend><label className="checkbox"><input type="checkbox" name="audio" defaultChecked={data.private_audio} key={String(data.private_audio)}/>Recevoir l'audio privé sur mon téléphone</label></fieldset></ActionForm>
  {data.status === 'ready' && (data.table_url ? <p><a className="button" href={data.table_url} rel="noreferrer">Ouvrir la table de jeu →</a></p> : <p role="status">Vous êtes prêt. La table s'ouvrira quand l'hôte démarrera la partie.</p>)}</section></>;
}
