import {useEffect, useState} from 'react';
import {Link} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {makeText, useLang} from '../utils/i18n';

/** Journal souvenir de fin de campagne (CDC Exports PDF, lot 3) : le MJ termine la campagne, le hub écrit une fois le
 * journal en version joueurs (et complète pour le MJ), en français et en anglais ; chacun télécharge celui de la langue
 * de son appareil (PDF-10), autant de fois qu'il veut : c'est le seul PDF conservé. */
type Item = {version: 'players' | 'gm'; lang: 'fr' | 'en'; status: 'pending' | 'ready' | 'failed'; size: number | null};
type Listing = {ended_at: string | null; items: Item[]};

const text = makeText({
  title: 'Journal souvenir', intro: 'Terminer la campagne écrit son journal souvenir, offert à chaque joueur.',
  end: 'Terminer la campagne', confirm: 'Terminer la campagne ? Le journal souvenir sera écrit pour tous les joueurs.',
  pending: 'Le journal souvenir est en préparation…', players: 'Télécharger le journal souvenir',
  gm: 'Version complète (MJ seul)', failed: 'Le journal souvenir n’a pas pu être écrit.', retry: 'Réessayer',
  none: 'La campagne est terminée.',
}, {
  title: 'Souvenir journal', intro: 'Ending the campaign writes its souvenir journal, offered to every player.',
  end: 'End the campaign', confirm: 'End the campaign? The souvenir journal will be written for all players.',
  pending: 'The souvenir journal is being prepared…', players: 'Download the souvenir journal',
  gm: 'Full version (GM only)', failed: 'The souvenir journal could not be written.', retry: 'Try again',
  none: 'The campaign has ended.',
});

export function Souvenir({base, gm}: {base: string; gm: boolean}) {
  const lang = useLang(); const t = text(lang); const {mutate} = useAuth();
  const [polling, setPolling] = useState(false); const [error, setError] = useState('');
  const listing = useResource<Listing>(base + '/souvenirs', polling ? 3000 : 0);
  const items = (listing.data?.items ?? []).filter(item => item.lang === lang);
  const pending = items.some(item => item.status === 'pending');
  if (listing.data && pending !== polling) setPolling(pending); // relu toutes les 3 s tant qu'un livre s'écrit
  const end = async (ask: boolean) => {
    if (ask && !window.confirm(t('confirm'))) return;
    setError('');
    try { await mutate(base + '/end'); setPolling(true); listing.reload(); } catch (err) { setError((err as Error).message); }
  };
  if (!listing.data) return null;
  // L'avis s'efface quand le serveur a servi le fichier : relu un peu après le clic.
  const seen = () => window.setTimeout(() => window.dispatchEvent(new Event('souvenirs-seen')), 2000);
  const link = (item: Item) => <a key={item.version} className={item.version === 'gm' ? 'button secondary' : 'button'} download
    href={'/api/v1' + base + '/souvenirs/' + item.version + '/' + item.lang} onClick={seen}>{t(item.version)}</a>;
  const ready = items.filter(item => item.status === 'ready');
  const failed = items.some(item => item.status === 'failed');
  if (!listing.data.ended_at) return gm ? <section className="panel"><h2>{t('title')}</h2><p>{t('intro')}</p>
    <button type="button" className="secondary" onClick={() => {void end(true);}}>{t('end')}</button>
    {error && <p role="alert">{error}</p>}</section> : null;
  return <section className="panel"><h2>{t('title')}</h2>
    {ready.length > 0 ? <div className="inline">{ready.map(link)}</div> : !pending && !failed && <p>{t('none')}</p>}
    {pending && <p role="status">{t('pending')}</p>}
    {failed && <p role="status" className="notice">{t('failed')}</p>}
    {failed && gm && <button type="button" className="secondary" onClick={() => {void end(false);}}>{t('retry')}</button>}
    {error && <p role="alert">{error}</p>}</section>;
}

const notice = makeText({ready: 'Le journal souvenir de « {name} » est prêt.', open: 'Le télécharger'},
  {ready: 'The souvenir journal of “{name}” is ready.', open: 'Download it'});

/** Avis de chaque membre (PDF-9) : souvenirs prêts qu'il n'a pas encore téléchargés. */
export function SouvenirNotices() {
  const t = notice(useLang()); const {data, reload} = useResource<{items: {campaign_ref: string; name: string | null}[]}>('/me/souvenirs');
  useEffect(() => {window.addEventListener('souvenirs-seen', reload); return () => window.removeEventListener('souvenirs-seen', reload);}, [reload]);
  if (!data?.items.length) return null;
  return <section className="panel">{data.items.map(item => <p key={item.campaign_ref} role="status">
    {t('ready', {name: item.name || '…'})} <Link to={'/campaigns/' + item.campaign_ref.split('/')[1]}>{t('open')} →</Link></p>)}</section>;
}
