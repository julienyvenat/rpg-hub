import {useState} from 'react';
import {useSearchParams} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback, field} from '../components/Feedback';
import {ApiError} from '../utils/api';
import {uuid, type CoCreators, type MyUniverses, type ShareLevel, type ShareLink, type SharePeople, type UniverseInvitation, type UniverseSharing} from '../types';
const slug = (universe: string) => universe.replace(/^universe\//, '');
const date = (value: string) => new Date(value).toLocaleDateString('fr-FR');
const LEVELS: [ShareLevel, string][] = [['private', 'Privé'], ['people', 'Personnes choisies'], ['public', 'Public']];
// Partage d'univers, lot 0 (PU-1, PU-3) : l'univers se partage sans ses scénarios ; un scénario se partage à part.
function Level({label, value, save}: {label: string; value: ShareLevel; save: (level: string) => Promise<void>}) {
  return <ActionForm label="Enregistrer" action={async f => save(field(f, 'level'))}><label>{label}<select name="level" defaultValue={value}>{LEVELS.map(([key, text]) => <option key={key} value={key}>{text}</option>)}</select></label></ActionForm>;
}
function People({people, remove}: {people: SharePeople; remove: (userId: string) => Promise<void>}) {
  return <>{people.map(p => <div className="member" key={p.user_id}><span>{p.username ?? p.user_id}<small>a reçu le lien</small></span><ActionForm label="Retirer" action={async () => remove(p.user_id)}><span className="sr-only">Retirer le partage de {p.username}</span></ActionForm></div>)}</>;
}
function Sharing({universe, name}: {universe: string; name: string}) {
  const {mutate} = useAuth(); const base = '/universes/'+slug(universe);
  const sharing = useResource<UniverseSharing>(base+'/sharing');
  const scenarios = useResource<{items: {id: string; name: string}[]}>('/games/scenarios?universe_ref='+encodeURIComponent('codex:'+universe));
  const [link, setLink] = useState<ShareLink | null>(null);
  if (!sharing.data) return <Feedback error={sharing.error} loading={!sharing.error}/>;
  const data = sharing.data;
  const save = (scenario: string | null) => async (level: string) => {await mutate(base+'/sharing', {level, scenario_id: scenario}, 'PUT'); sharing.reload();};
  const remove = (scenario: string | null) => async (userId: string) => {await mutate(base+'/sharing/recipients/'+uuid(userId)+(scenario ? '?scenario_id='+encodeURIComponent(scenario) : ''), undefined, 'DELETE'); sharing.reload();};
  const items = (scenarios.data?.items ?? []).map(s => ({id: s.id.replace(/^codex:/, ''), name: s.name}));
  return <div className="sharing"><h4>Partage</h4><p>Ceux qui reçoivent l'univers le font jouer à leur groupe : lore, cartes, lieux, peuples, secrets de l'univers. Jamais vos scénarios ni vos quêtes, qui se partagent à part. Retirer un partage ne change pas les campagnes déjà commencées.</p>
    <Level label={'Partage de '+name} value={data.level} save={save(null)}/><People people={data.recipients} remove={remove(null)}/>
    {items.map(s => {const shared = data.scenarios.find(x => x.scenario_id === s.id); return <div key={s.id}><Level label={'Scénario '+s.name} value={shared?.level ?? 'private'} save={save(s.id)}/><People people={shared?.recipients ?? []} remove={remove(s.id)}/></div>;})}
    <ActionForm label="Créer un lien de partage" action={async f => {
      try {setLink(await mutate<ShareLink>(base+'/share-links', {scenario_id: field(f, 'scenario_id') || null}));}
      catch (err) {if (err instanceof ApiError && err.detailCodes.includes('sharing_private')) throw new Error('Choisissez d\'abord « Personnes choisies » ou « Public » pour ce que partage le lien.'); throw err;}
    }}><label>Lien pour<select name="scenario_id" aria-label={'Ce que partage le lien de '+name}><option value="">l'univers {name}</option>{items.map(s => <option key={s.id} value={s.id}>le scénario {s.name}</option>)}</select></label></ActionForm>
    {link && <label>Lien à envoyer (une personne, valable jusqu'au {date(link.expires_at)})<input readOnly value={location.origin+'/profile/universes?partage='+link.token} aria-label={'Lien de partage pour '+name} onFocus={e => e.currentTarget.select()}/></label>}</div>;
}
// Créer un univers par chat (UC-4) : le créateur invite des co-créateurs ; un co-créateur rejoint ou quitte un univers.
function Owned({universe, name}: {universe: string; name: string}) {
  const {mutate} = useAuth(); const list = useResource<CoCreators>('/universes/'+slug(universe)+'/co-creators');
  const [invitation, setInvitation] = useState<UniverseInvitation | null>(null);
  return <div className="panel"><h3>{name}</h3>
    {list.data ? (list.data.items.length ? list.data.items.map(c => <div className="member" key={c.user_id}><span>{c.username}<small>co-créateur depuis le {date(c.since)}</small></span><ActionForm label="Retirer" action={async () => {await mutate('/universes/'+slug(universe)+'/co-creators/'+uuid(c.user_id), undefined, 'DELETE'); list.reload();}}><span className="sr-only">Retirer {c.username}</span></ActionForm></div>) : <p>Aucun co-créateur.</p>) : <Feedback error={list.error} loading={!list.error}/>}
    <ActionForm label="Créer un code d'invitation" action={async () => setInvitation(await mutate<UniverseInvitation>('/universes/'+slug(universe)+'/invitations'))}><span className="sr-only">Inviter un co-créateur dans {name}</span></ActionForm>
    {invitation && <label>Code à transmettre (usage unique, valable jusqu'au {date(invitation.expires_at)})<input readOnly value={invitation.token} aria-label={'Code d\'invitation pour '+name} onFocus={e => e.currentTarget.select()}/></label>}
    <Sharing universe={universe} name={name}/></div>;
}
export default function CoCreation() {
  const {mutate, user} = useAuth(); const mine = useResource<MyUniverses>('/me/universes'); const [params] = useSearchParams();
  const [received, setReceived] = useState('');
  if (!mine.data) return <Feedback error={mine.error} loading={!mine.error}/>;
  return <><header className="page-heading"><p className="eyebrow">Votre profil</p><h1>Co-création d'univers</h1><p>Invitez d'autres membres à créer avec vous. Un co-créateur peut créer et modifier tout le contenu de l'univers, dans le Studio ou en discutant avec son Claude, mais pas ses réglages (droits des MJ, campagnes). Vous pouvez le retirer à tout moment.</p></header>
    <section><h2>Mes univers</h2>{!mine.data.owned.length && <p className="panel">Vous n'avez encore créé aucun univers.</p>}{mine.data.owned.map(u => <Owned key={u.universe_id} universe={u.universe_id} name={u.name}/>)}</section>
    <section className="panel"><h2>Recevoir un univers partagé</h2><p>Avec le lien envoyé par son créateur, l'univers (ou le scénario) rejoint la liste de ceux que vous pouvez faire jouer à votre groupe.</p><ActionForm label="Recevoir" action={async f => {const value = await mutate<{universe_id: string; scenario_id: string | null}>('/share-links/accept', {token: field(f, 'share').replace(/^.*[?&]partage=/, '')}); setReceived(value.scenario_id ?? value.universe_id);}}><label>Lien de partage<input name="share" required minLength={20} maxLength={400} defaultValue={params.get('partage') ?? ''}/></label></ActionForm>{received && <p role="status" className="notice">Reçu : {received}. Choisissez-le en créant une partie.</p>}</section>
    <section className="panel"><h2>Rejoindre un univers</h2><ActionForm label="Rejoindre" action={async f => {await mutate('/universe-invitations/accept', {token: field(f, 'token')}); mine.reload();}}><label>Code d'invitation<input name="token" required minLength={20} maxLength={128}/></label></ActionForm></section>
    <section className="panel"><h2>Univers où je co-crée</h2>{!mine.data.co_created.length && <p>Aucun pour l'instant.</p>}{mine.data.co_created.map(u => <div className="member" key={u.universe_id}><span>{u.universe_id}<small>invité par {u.invited_by} le {date(u.since)}</small></span><ActionForm label="Quitter" action={async () => {await mutate('/universes/'+slug(u.universe_id)+'/co-creators/'+uuid(user!.id), undefined, 'DELETE'); mine.reload();}}><span className="sr-only">Quitter {u.universe_id}</span></ActionForm></div>)}</section></>;
}
