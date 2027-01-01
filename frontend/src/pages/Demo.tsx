import {useEffect, useState} from 'react';
import {Link} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {Feedback} from '../components/Feedback';
import {ApiError} from '../utils/api';
// PRS-6, PRS-7 : la démo en deux clics. « Essayer une démo » (accueil), puis un personnage prêt : la table s'ouvre, le MJ IA
// joue sans clé. En français (/demo) et en anglais (/demo/en).
type DemoPage = {scenario: {id: string; name: string}; characters: {id: string; name: string; label: string; pitch: string}[]};
type Started = {session_id: string; table_url: string | null};
/** Une seule requête lance la démo : les étapes nommées sont une estimation au temps écoulé, pas un état rendu par le serveur. */
const STEP_SECONDS = [4, 10];
function Waiting({t}: {t: (typeof TEXT)['fr']}) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => { const started = Date.now(); const timer = setInterval(() => setSeconds(Math.floor((Date.now() - started) / 1000)), 500); return () => clearInterval(timer); }, []);
  const current = STEP_SECONDS.filter(limit => seconds >= limit).length;
  return <section className="card" role="status" aria-live="polite"><h2>{t.wait}…</h2><ol>{t.steps.map((step, i) => <li key={step} aria-current={i === current ? 'step' : undefined}>{i < current ? '✓ ' : i === current ? '… ' : ''}{step}</li>)}</ol><p>{t.elapsed(seconds)}</p></section>;
}
const TEXT = {
  fr: {eyebrow: 'Démo · environ 30 minutes', lead: 'Une courte aventure avec le MJ IA, jouable sans clé ni réglage. Choisissez votre personnage : la partie commence aussitôt.', play: 'Jouer', open: 'Ouvrir la table de jeu →', help: 'Première fois ? Lisez « Comment jouer ».', helpPath: '/comment-jouer', other: ['English', '/demo/en'], steps: ['Univers', 'Personnage', 'MJ'], wait: 'Préparation de votre partie', elapsed: (n: number) => `${n} s écoulées`, failed: 'La démo n’a pas pu démarrer : le service ne répond pas pour le moment. Votre personnage est conservé.', retry: 'Réessayer', expired: 'Session expirée, reconnectez-vous'},
  en: {eyebrow: 'Demo · about 30 minutes', lead: 'A short adventure with the AI GM, playable without any key or setup. Pick your character: the game starts right away.', play: 'Play', open: 'Open the game table →', help: 'First time? Read “How to play”.', helpPath: '/how-to-play', other: ['Français', '/demo'], steps: ['Universe', 'Character', 'GM'], wait: 'Preparing your game', elapsed: (n: number) => `${n} s elapsed`, failed: 'The demo could not start: the service is not answering right now. Your character is kept.', retry: 'Try again', expired: 'Session expired, please sign in again'},
};
export default function Demo({lang}: {lang: 'fr' | 'en'}) {
  const t = TEXT[lang]; const {mutate} = useAuth();
  const {data, error} = useResource<DemoPage>('/demo?lang='+lang);
  const [busy, setBusy] = useState(''); const [failed, setFailed] = useState(''); const [table, setTable] = useState(''); const [last, setLast] = useState('');
  async function play(character: string) {
    setBusy(character); setLast(character); setFailed('');
    try {
      const started = await mutate<Started>('/demo', {character, lang});
      if (started.table_url) { setTable(started.table_url); window.location.assign(started.table_url); }
    } catch (err) { setFailed(err instanceof ApiError && err.status === 401 ? t.expired : t.failed); } finally { setBusy(''); }
  }
  return <><header className="page-heading"><p className="eyebrow">{t.eyebrow}</p><h1>{data?.scenario.name ?? '…'}</h1><p>{t.lead}</p><p><Link to={t.helpPath}>{t.help}</Link> · <Link to={t.other[1]}>{t.other[0]}</Link></p></header>
    <Feedback error={error} loading={!data && !error}/>
    {busy ? <Waiting t={t}/> : failed ? <><p className="notice error" role="alert">{failed}</p><p><button onClick={() => void play(last)}>{t.retry}</button></p></> : null}
    {table ? <p><a className="button" href={table} rel="noreferrer">{t.open}</a></p> : data && !busy && !failed && <div className="grid">{data.characters.map(c => <section className="card" key={c.id}><span className="badge">{c.label}</span><h3>{c.name}</h3><p>{c.pitch}</p><button onClick={() => void play(c.id)}>{t.play+' '+c.name}</button></section>)}</div>}</>;
}
