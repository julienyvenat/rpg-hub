import {useState} from 'react';
import {Link} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {Feedback} from '../components/Feedback';
// PRS-6, PRS-7 : la démo en deux clics. « Essayer une démo » (accueil), puis un personnage prêt : la table s'ouvre, le MJ IA
// joue sans clé. En français (/demo) et en anglais (/demo/en).
type DemoPage = {scenario: {id: string; name: string}; characters: {id: string; name: string; label: string; pitch: string}[]};
type Started = {session_id: string; table_url: string | null};
const TEXT = {
  fr: {eyebrow: 'Démo · environ 30 minutes', lead: 'Une courte aventure avec le MJ IA, jouable sans clé ni réglage. Choisissez votre personnage : la partie commence aussitôt.', play: 'Jouer', busy: 'Préparation de la table…', open: 'Ouvrir la table de jeu →', help: 'Première fois ? Lisez « Comment jouer ».', helpPath: '/comment-jouer', other: ['English', '/demo/en']},
  en: {eyebrow: 'Demo · about 30 minutes', lead: 'A short adventure with the AI GM, playable without any key or setup. Pick your character: the game starts right away.', play: 'Play', busy: 'Preparing the table…', open: 'Open the game table →', help: 'First time? Read “How to play”.', helpPath: '/how-to-play', other: ['Français', '/demo']},
};
export default function Demo({lang}: {lang: 'fr' | 'en'}) {
  const t = TEXT[lang]; const {mutate} = useAuth();
  const {data, error} = useResource<DemoPage>('/demo?lang='+lang);
  const [busy, setBusy] = useState(''); const [failed, setFailed] = useState(''); const [table, setTable] = useState('');
  async function play(character: string) {
    setBusy(character); setFailed('');
    try {
      const started = await mutate<Started>('/demo', {character, lang});
      if (started.table_url) { setTable(started.table_url); window.location.assign(started.table_url); }
    } catch (err) { setFailed((err as Error).message); } finally { setBusy(''); }
  }
  return <><header className="page-heading"><p className="eyebrow">{t.eyebrow}</p><h1>{data?.scenario.name ?? '…'}</h1><p>{t.lead}</p><p><Link to={t.helpPath}>{t.help}</Link> · <Link to={t.other[1]}>{t.other[0]}</Link></p></header>
    <Feedback error={error || failed} loading={!data && !error}/>
    {table ? <p><a className="button" href={table} rel="noreferrer">{t.open}</a></p> : data && <div className="grid">{data.characters.map(c => <section className="card" key={c.id}><span className="badge">{c.label}</span><h3>{c.name}</h3><p>{c.pitch}</p><button disabled={!!busy} onClick={() => void play(c.id)}>{busy === c.id ? t.busy : t.play+' '+c.name}</button></section>)}</div>}</>;
}
