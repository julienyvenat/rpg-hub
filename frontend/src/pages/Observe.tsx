import {useEffect, useState} from 'react';
import {Link, Navigate, useParams} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {Feedback} from '../components/Feedback';
import {ApiError} from '../utils/api';
import {makeText, useLang} from '../utils/i18n';
import type {ObserverSummary, Observing} from '../types';

const text = makeText({
  eyebrow: 'Observer la partie', invited: 'Invitation acceptée. Les joueurs peuvent encore s’opposer à votre présence avant la séance ; vous serez admis quand elle commencera.',
  admitted: 'Vous êtes admis. Vous verrez la partie comme sur la télé, sans y jouer.', waiting: 'La table s’ouvrira quand la séance commencera.',
  refused: 'Un joueur s’est opposé à votre présence : vous ne pourrez pas observer cette partie.', open: 'Ouvrir la table →',
  invalid: 'Ce lien d’observateur n’est plus valable (déjà utilisé ou retiré).', member: 'Vous jouez déjà dans cette partie : ouvrez-la depuis vos campagnes.',
  already: 'Vous observez déjà cette partie.', back: 'Retour à vos campagnes', removed: 'L’hôte a retiré votre place d’observateur.',
  summary: 'Résumé de la campagne', noSummary: 'Pas encore de résumé : il s’écrit à la fin d’une séance.',
}, {
  eyebrow: 'Watch the game', invited: 'Invitation accepted. Players can still object to your presence before the session; you will be admitted when it starts.',
  admitted: 'You are admitted. You will see the game as on the TV, without playing.', waiting: 'The table opens when the session starts.',
  refused: 'A player objected to your presence: you cannot watch this game.', open: 'Open the table →',
  invalid: 'This observer link is no longer valid (already used or removed).', member: 'You already play in this game: open it from your campaigns.',
  already: 'You are already watching this game.', back: 'Back to your campaigns', removed: 'The host removed your observer place.',
  summary: 'Campaign summary', noSummary: 'No summary yet: it is written at the end of a session.',
});

/** Lien d'observateur (OB-3, OB-7) : compte du hub obligatoire, puis le statut de sa place (en attente, admis, refusé). */
export default function Observe() {
  const {code = ''} = useParams(); const {user, mutate} = useAuth(); const lang = useLang(); const t = text(lang);
  const [accepted, setAccepted] = useState<Observing | null>(null); const [error, setError] = useState('');
  useEffect(() => {
    if (!user) return;
    let active = true;
    mutate<Observing>('/observe', {code}).then(r => {if (active) setAccepted(r);}).catch(err => {
      if (!active) return;
      const codes = err instanceof ApiError ? err.detailCodes : [];
      setError(t(codes.includes('already_member') ? 'member' : codes.includes('already_observer') ? 'already' : 'invalid'));
    });
    return () => {active = false;};
  }, [user, code]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!user) return <Navigate to={'/login?next='+encodeURIComponent('/observe/'+code)} replace/>;
  if (error) return <section className="panel"><Feedback error={error}/><Link to="/dashboard">{t('back')}</Link></section>;
  if (!accepted) return <Feedback loading/>;
  return <Place first={accepted}/>;
}

function Place({first}: {first: Observing}) {
  const lang = useLang(); const t = text(lang);
  const mine = useResource<{items: Observing[]}>('/observing', 10000);
  // Absente de la liste : place retirée par l'hôte (les retraits n'y figurent pas).
  const place = mine.data ? mine.data.items.find(o => o.id === first.id) ?? {...first, status: 'removed' as const, table_url: null} : first;
  const table = place.table_url && /^https?:\/\//i.test(place.table_url) ? place.table_url : null; // jamais un autre schéma
  return <><header className="page-heading"><p className="eyebrow">{t('eyebrow')}</p><h1>{place.name}</h1></header>
    <section className="panel" role="status">
      {place.status === 'invited' && <p>{t('invited')}</p>}
      {place.status === 'admitted' && <><p>{t('admitted')}</p>{table ? <p><a className="button" href={table} rel="noreferrer">{t('open')}</a></p> : <p>{t('waiting')}</p>}</>}
      {place.status === 'refused' && <p>{t('refused')}</p>}
      {place.status === 'removed' && <p>{t('removed')}</p>}
      <Link to="/dashboard">{t('back')}</Link></section>
    {place.status === 'admitted' && place.summary_access && <Summary id={place.id}/>}</>;
}

/** OB-11 : le résumé joueurs, seulement quand l'hôte l'a ouvert (le serveur refuse sinon) ; jamais la mémoire du MJ. */
function Summary({id}: {id: string}) {
  const t = text(useLang());
  const {data, error} = useResource<ObserverSummary>('/observing/'+id.split('/')[1]+'/summary', 60000);
  return <section className="panel"><h2>{t('summary')}</h2>{data ? <p className="observer-summary">{data.text ?? t('noSummary')}</p> : <Feedback error={error} loading={!error}/>}</section>;
}
