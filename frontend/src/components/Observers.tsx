import {useState, type FormEvent} from 'react';
import {useNavigate} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ApiError} from '../utils/api';
import {makeText, useLang} from '../utils/i18n';
import {Feedback} from './Feedback';
import type {Observers} from '../types';

export const observerText = makeText({
  title: 'Observateurs', invite: 'Inviter un observateur', remove: 'Retirer', oppose: 'Je m’y oppose',
  hostHelp: 'Un observateur suit la partie comme sur la télé, sans rien jouer ni rien voir de secret. Les joueurs le voient ici et peuvent s’y opposer avant la séance, sans que personne ne sache qui. {limit} au plus. Le passé de la campagne lui reste fermé, sauf si vous lui ouvrez le résumé que lisent les joueurs (jamais vos notes de MJ).',
  playerHelp: 'Ces personnes ont été invitées par l’hôte à regarder la partie, comme sur la télé, sans rien voir de secret. Si l’une d’elles vous gêne, opposez-vous avant la séance : elle ne sera pas admise et personne ne saura que c’est vous.',
  none: 'Aucun observateur.', pending: 'Lien à envoyer : {url}', code: 'Code : {code}', waitingAccount: 'Invitation pas encore acceptée',
  invited: 'En attente', admitted: 'Admis', refused: 'Refusé par un joueur', removed: 'Retiré',
  limit: 'Déjà {limit} observateurs : retirez-en un pour en inviter un autre.',
  codeTitle: 'Observer une partie', codeHelp: 'L’hôte vous a donné un code d’observateur ? Saisissez-le ici.', codeLabel: 'Code d’observateur', codeGo: 'Continuer',
  confirm: 'Vous opposer à la présence de {name} ? Personne ne saura que c’est vous.', openSummary: 'Ouvrir le résumé', closeSummary: 'Fermer le résumé', summaryOpen: 'Résumé de la campagne ouvert', closed: 'La séance a commencé : il est trop tard pour s’y opposer. Parlez-en à l’hôte.',
}, {
  title: 'Observers', invite: 'Invite an observer', remove: 'Remove', oppose: 'I object',
  hostHelp: 'An observer follows the game as on the TV, without playing or seeing anything secret. Players see them here and can object before the session, without anyone knowing who. {limit} at most. The campaign’s past stays closed to them unless you open the summary the players read (never your GM notes).',
  playerHelp: 'The host invited these people to watch the game, as on the TV, without seeing anything secret. If one of them bothers you, object before the session: they will not be admitted and nobody will know it was you.',
  none: 'No observers.', pending: 'Link to send: {url}', code: 'Code: {code}', waitingAccount: 'Invitation not accepted yet',
  invited: 'Waiting', admitted: 'Admitted', refused: 'Refused by a player', removed: 'Removed',
  limit: 'Already {limit} observers: remove one to invite another.',
  codeTitle: 'Watch a game', codeHelp: 'Did the host give you an observer code? Enter it here.', codeLabel: 'Observer code', codeGo: 'Continue',
  confirm: 'Object to {name} watching? Nobody will know it was you.', openSummary: 'Open the summary', closeSummary: 'Close the summary', summaryOpen: 'Campaign summary open', closed: 'The session has started: it is too late to object. Talk to the host.',
});

/** Rôle observateur (OB-3 à OB-6, OB-11) : l'hôte invite, retire et ouvre le résumé ; un joueur voit la liste et s'oppose, anonymement. */
export function ObserversPanel({base, host}: {base: string; host: boolean}) {
  const {mutate} = useAuth(); const lang = useLang(); const t = observerText(lang);
  const {data, error, reload} = useResource<Observers>(base+'/observers', 10000);
  const [busy, setBusy] = useState(false); const [actionError, setActionError] = useState('');
  async function act(run: () => Promise<unknown>) {
    setBusy(true); setActionError('');
    try {await run(); reload();} catch (err) {
      const codes = err instanceof ApiError ? err.detailCodes : [];
      setActionError(codes.includes('observer_limit') ? t('limit', {limit: data?.limit ?? 5}) : codes.includes('opposition_closed') ? t('closed') : (err as Error).message);
    } finally {setBusy(false);}
  }
  if (!data) return <section className="panel"><h2>{t('title')}</h2><Feedback error={error} loading={!error}/></section>;
  const id = (ref: string) => ref.split('/')[1]; const items = Array.isArray(data.items) ? data.items : [];
  return <section className="panel observers"><h2>{t('title')}</h2><p>{t(host ? 'hostHelp' : 'playerHelp', {limit: data.limit})}</p><Feedback error={error || actionError}/>
    {!items.length && <p>{t('none')}</p>}
    <ul className="observer-list">{items.map(o => <li className="member" key={o.id}><span>{o.username ?? t('waitingAccount')}
      {host && o.code && o.invite_url && <small>{t('pending', {url: o.invite_url})} · {t('code', {code: o.code})}</small>}</span>
      <span className={'badge observer-'+o.status}>{t(o.status)}</span>
      {host && o.summary_access && <span className="badge">{t('summaryOpen')}</span>}
      {host && o.status !== 'refused' && <button className="secondary" disabled={busy} onClick={() => void act(() => mutate(base+'/observers/'+id(o.id)+'/summary', {open: !o.summary_access}, 'PUT'))}>{t(o.summary_access ? 'closeSummary' : 'openSummary')}</button>}
      {host ? o.status !== 'refused' && <button className="secondary" disabled={busy} onClick={() => void act(() => mutate(base+'/observers/'+id(o.id), undefined, 'DELETE'))}>{t('remove')}</button>
        : o.can_oppose && <button className="secondary" disabled={busy} onClick={() => {if (window.confirm(t('confirm', {name: o.username ?? ''}))) void act(() => mutate(base+'/observers/'+id(o.id)+'/opposition'));}}>{t('oppose')}</button>}</li>)}</ul>
    {host && <button disabled={busy || items.filter(o => o.status === 'invited' || o.status === 'admitted').length >= data.limit} onClick={() => void act(() => mutate(base+'/observers'))}>{t('invite')}</button>}</section>;
}

/** OB-3 : invitation « par code » — le code donné de vive voix mène à la même page que le lien. */
export function ObserveCode() {
  const navigate = useNavigate(); const t = observerText(useLang()); const [code, setCode] = useState('');
  function go(event: FormEvent) {event.preventDefault(); const value = code.replace(/[^A-Za-z0-9]/g, '').toUpperCase(); if (value) navigate('/observe/'+value);}
  return <section className="panel"><h2>{t('codeTitle')}</h2><p>{t('codeHelp')}</p><form onSubmit={go}><label>{t('codeLabel')}<input value={code} onChange={e => setCode(e.target.value)} required minLength={12} maxLength={32} autoComplete="off" autoCapitalize="characters" spellCheck={false} placeholder="XXXX-XXXX-XXXX"/></label><button type="submit">{t('codeGo')}</button></form></section>;
}
