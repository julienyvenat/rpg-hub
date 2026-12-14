import {useState} from 'react';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback, field} from '../components/Feedback';
import {uuid, type CoCreators, type MyUniverses, type UniverseInvitation} from '../types';
const slug = (universe: string) => universe.replace(/^universe\//, '');
const date = (value: string) => new Date(value).toLocaleDateString('fr-FR');
// Créer un univers par chat (UC-4) : le créateur invite des co-créateurs ; un co-créateur rejoint ou quitte un univers.
function Owned({universe, name}: {universe: string; name: string}) {
  const {mutate} = useAuth(); const list = useResource<CoCreators>('/universes/'+slug(universe)+'/co-creators');
  const [invitation, setInvitation] = useState<UniverseInvitation | null>(null);
  return <div className="panel"><h3>{name}</h3>
    {list.data ? (list.data.items.length ? list.data.items.map(c => <div className="member" key={c.user_id}><span>{c.username}<small>co-créateur depuis le {date(c.since)}</small></span><ActionForm label="Retirer" action={async () => {await mutate('/universes/'+slug(universe)+'/co-creators/'+uuid(c.user_id), undefined, 'DELETE'); list.reload();}}><span className="sr-only">Retirer {c.username}</span></ActionForm></div>) : <p>Aucun co-créateur.</p>) : <Feedback error={list.error} loading={!list.error}/>}
    <ActionForm label="Créer un code d'invitation" action={async () => setInvitation(await mutate<UniverseInvitation>('/universes/'+slug(universe)+'/invitations'))}><span className="sr-only">Inviter un co-créateur dans {name}</span></ActionForm>
    {invitation && <label>Code à transmettre (usage unique, valable jusqu'au {date(invitation.expires_at)})<input readOnly value={invitation.token} aria-label={'Code d\'invitation pour '+name} onFocus={e => e.currentTarget.select()}/></label>}</div>;
}
export default function CoCreation() {
  const {mutate, user} = useAuth(); const mine = useResource<MyUniverses>('/me/universes');
  if (!mine.data) return <Feedback error={mine.error} loading={!mine.error}/>;
  return <><header className="page-heading"><p className="eyebrow">Votre profil</p><h1>Co-création d'univers</h1><p>Invitez d'autres membres à créer avec vous. Un co-créateur peut créer et modifier tout le contenu de l'univers, dans le Studio ou en discutant avec son Claude, mais pas ses réglages (droits des MJ, campagnes). Vous pouvez le retirer à tout moment.</p></header>
    <section><h2>Mes univers</h2>{!mine.data.owned.length && <p className="panel">Vous n'avez encore créé aucun univers.</p>}{mine.data.owned.map(u => <Owned key={u.universe_id} universe={u.universe_id} name={u.name}/>)}</section>
    <section className="panel"><h2>Rejoindre un univers</h2><ActionForm label="Rejoindre" action={async f => {await mutate('/universe-invitations/accept', {token: field(f, 'token')}); mine.reload();}}><label>Code d'invitation<input name="token" required minLength={20} maxLength={128}/></label></ActionForm></section>
    <section className="panel"><h2>Univers où je co-crée</h2>{!mine.data.co_created.length && <p>Aucun pour l'instant.</p>}{mine.data.co_created.map(u => <div className="member" key={u.universe_id}><span>{u.universe_id}<small>invité par {u.invited_by} le {date(u.since)}</small></span><ActionForm label="Quitter" action={async () => {await mutate('/universes/'+slug(u.universe_id)+'/co-creators/'+uuid(user!.id), undefined, 'DELETE'); mine.reload();}}><span className="sr-only">Quitter {u.universe_id}</span></ActionForm></div>)}</section></>;
}
