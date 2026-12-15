import {useState} from 'react';
import {Link} from 'react-router-dom';
import {useResource} from '../hooks/useResource';
import type {CurrentGame} from '../types';
import {makeText, useLang} from '../utils/i18n';
const text = makeText({
  title: 'Parties en cours', resume: 'Reprendre', paused: 'En pause', running: 'En cours', open: 'Avant le départ', gm: 'MJ', host: 'Hôte', player: 'Joueur',
  aiGm: 'MJ IA', humanGm: 'MJ humain', link: 'Lien direct de la partie', copy: 'Copier le lien direct', copied: 'Lien copié', selected: 'Lien sélectionné : copie-le',
  linkHelp: "Garde ce lien en favori ou ajoute-le à l'écran d'accueil de ton téléphone : il ouvre la partie sans passer par le hub.",
}, {
  title: 'Games in progress', resume: 'Resume', paused: 'Paused', running: 'In progress', open: 'Before the start', gm: 'GM', host: 'Host', player: 'Player',
  aiGm: 'AI GM', humanGm: 'Human GM', link: 'Direct link to the game', copy: 'Copy the direct link', copied: 'Link copied', selected: 'Link selected: copy it',
  linkHelp: 'Bookmark this link or add it to your phone home screen: it opens the game without going through the hub.',
});
/** Accès rapide (ART-2, ART-3) : en tête de l'accueil, « Reprendre » mène à sa place ; le lien direct ouvre la table.
 * ART-4 : tant qu'une partie lancée peut être reprise, le navigateur précharge le bundle public de sa table (rien d'autre, ART-17). */
export function CurrentGames() {
  const {data} = useResource<{items: CurrentGame[]}>('/games/current'); const t = text(useLang());
  const [copied, setCopied] = useState('');
  if (!data?.items.length) return null;
  const tables = [...new Set(data.items.flatMap(g => g.table_url ? [new URL(g.table_url).origin] : []))];
  return <section className="panel" aria-labelledby="current-games">{tables.flatMap(o => [
    <link key={o+'.js'} rel="prefetch" as="script" href={o+'/static/play/app.js'}/>, <link key={o+'.css'} rel="prefetch" as="style" href={o+'/static/play/app.css'}/>])}
    <h2 id="current-games">{t('title')}</h2><div className="grid">{data.items.map(g => <article className="card" key={g.session_id}>
    <span className={'badge status-'+g.state}>{t(g.state)}</span>{g.paused && <span className="badge status-paused">{t('paused')}</span>}<h3>{g.name || g.session_id}</h3>
    <p>{t(g.host ? 'host' : g.role === 'gm' ? 'gm' : 'player')} · {t(g.gm_type === 'ai' ? 'aiGm' : 'humanGm')}</p>
    {/^https?:\/\//.test(g.resume_url) ? <a className="button" href={g.resume_url}>{t('resume')} →</a> : <Link className="button" to={g.resume_url}>{t('resume')} →</Link>}
    {g.table_url && <><label>{t('link')}<input id={'link-'+g.session_id} readOnly value={g.table_url} onFocus={e => e.currentTarget.select()}/></label>
      <button type="button" className="secondary" onClick={() => {
        // Sans presse-papiers (HTTP simple, vieux navigateur intégré) ou copie refusée : le lien est sélectionné, à copier à la main.
        const select = () => {document.getElementById('link-'+g.session_id)?.focus(); setCopied('select:'+g.session_id);};
        if (!navigator.clipboard) select(); else navigator.clipboard.writeText(g.table_url!).then(() => setCopied(g.session_id), select);
      }}>{copied === g.session_id ? t('copied') : copied === 'select:'+g.session_id ? t('selected') : t('copy')}</button>
      <small>{t('linkHelp')}</small></>}
  </article>)}</div></section>;
}
