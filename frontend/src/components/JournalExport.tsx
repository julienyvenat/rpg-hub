import {useEffect, useRef, useState} from 'react';
import {useAuth} from '../context/AuthContext';
import {api, ApiError} from '../utils/api';
import {makeText, useLang} from '../utils/i18n';

/** Journal de campagne en PDF (CDC Exports PDF, lot 2) : génération en arrière-plan, barre de progression, téléchargement
 * direct et notification quand c'est prêt. Version joueurs pour tous, version complète pour le MJ seul (le serveur
 * refuse aussi). Le PDF est dans la langue choisie sur l'appareil (PDF-10). */
type Job = {id: string; status: 'queued' | 'running' | 'ready' | 'failed'; progress: number; error: string | null};

const text = makeText({
  title: 'Journal de campagne', intro: 'Un petit livre illustré des séances jouées, à garder ou à imprimer.',
  players: 'Exporter en PDF', gm: 'Version complète (MJ seul)', light: 'Encre légère (pour imprimer)',
  progress: 'Préparation du journal', ready: 'Votre journal est prêt : le téléchargement démarre.',
  again: 'Télécharger à nouveau ? Relancez l’export : le fichier n’est pas conservé.',
  failed: 'Le journal n’a pas pu être préparé. Réessayez plus tard.', busy: 'Un export est déjà en cours.',
}, {
  title: 'Campaign journal', intro: 'A small illustrated book of the sessions played, to keep or to print.',
  players: 'Export to PDF', gm: 'Full version (GM only)', light: 'Light ink (for printing)',
  progress: 'Preparing the journal', ready: 'Your journal is ready: the download is starting.',
  again: 'Download again? Start a new export: the file is not kept.',
  failed: 'The journal could not be prepared. Try again later.', busy: 'An export is already running.',
});

export function JournalExport({base, gm}: {base: string; gm: boolean}) {
  const lang = useLang(); const t = text(lang); const {mutate} = useAuth();
  const [job, setJob] = useState<Job | null>(null); const [message, setMessage] = useState('');
  const [light, setLight] = useState(false); const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const running = job !== null && (job.status === 'queued' || job.status === 'running');
  const follow = (current: Job) => {
    setJob(current);
    if (current.status === 'ready') {
      const link = document.createElement('a');
      link.href = '/api/v1/journal-exports/' + current.id.split('/')[1] + '/file'; link.download = '';
      document.body.appendChild(link); link.click(); link.remove();
      setMessage(t('ready'));
      if (document.hidden && 'Notification' in window && Notification.permission === 'granted') new Notification(t('title'), {body: t('ready')});
    } else if (current.status === 'failed') setMessage(t('failed'));
    else timer.current = window.setTimeout(() => {
      api<Job>('/journal-exports/' + current.id.split('/')[1]).then(follow, () => {setJob(null); setMessage(t('failed'));});
    }, 700);
  };
  const start = async (version: 'players' | 'gm') => {
    setMessage('');
    if ('Notification' in window && Notification.permission === 'default') void Notification.requestPermission().catch(() => undefined);
    try { follow(await mutate<Job>(base + '/journal-exports', {version, ink: light ? 'light' : 'normal', lang})); }
    catch (error) { setMessage(error instanceof ApiError && error.status === 409 ? t('busy') : (error as Error).message); }
  };
  return <section className="panel"><h2>{t('title')}</h2><p>{t('intro')}</p>
    <label className="check"><input type="checkbox" checked={light} onChange={event => setLight(event.target.checked)} disabled={running}/>{t('light')}</label>
    <div className="inline"><button type="button" disabled={running} onClick={() => {void start('players');}}>{t('players')}</button>
      {gm && <button type="button" className="secondary" disabled={running} onClick={() => {void start('gm');}}>{t('gm')}</button>}</div>
    {running && <label>{t('progress')}<progress max={100} value={job.progress} aria-label={t('progress')}/></label>}
    {message && <p role="status" className="notice">{message}</p>}
    {job?.status === 'ready' && <small>{t('again')}</small>}
  </section>;
}
