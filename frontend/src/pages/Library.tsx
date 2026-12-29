import {useState} from 'react';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback, field} from '../components/Feedback';
import type {LibraryCard, LibraryPage, LibraryReview, LibraryScenario} from '../types';
const slug = (universe: string) => universe.replace(/^universe\//, '');
const date = (value: string) => new Date(value).toLocaleDateString('fr-FR');
const REASONS: [string, string][] = [['rights', "Droits d'auteur (monde d'un éditeur…)"], ['content', 'Contenu inapproprié'], ['other', 'Autre']];
const stars = (rating: number | null) => rating === null ? 'Pas encore d\'avis' : rating.toLocaleString('fr-FR')+' / 5';
// Bibliothèque publique (PU-22 à PU-25) : parcours par genre, fiche d'aperçu, avis et signalement.
function Scenario({scenario}: {scenario: LibraryScenario}) {
  const {mutate} = useAuth();
  return <li><strong>{scenario.name}</strong>{scenario.summary && <> — {scenario.summary}</>}
    <br/><small>{scenario.sensitive_themes.length ? 'Thèmes sensibles déclarés : '+scenario.sensitive_themes.join(', ') : 'Aucun thème sensible déclaré'}</small>
    <ActionForm label="Signaler ce scénario" action={async f => {await mutate('/library/'+slug(scenario.universe_id)+'/reports', {reason: field(f, 'reason'), comment: field(f, 'comment'), scenario_id: scenario.scenario_id});}}><Reason name={scenario.name}/></ActionForm></li>;
}
function Reason({name}: {name: string}) {
  return <><label>Motif du signalement de {name}<select name="reason">{REASONS.map(([key, text]) => <option key={key} value={key}>{text}</option>)}</select></label><label>Précisions<input name="comment" maxLength={500}/></label></>;
}
function Reviews({card}: {card: LibraryCard}) {
  const {mutate, user} = useAuth(); const reviews = useResource<{items: LibraryReview[]}>('/library/'+slug(card.universe_id)+'/reviews');
  return <div><h4>Avis</h4>{reviews.data ? (reviews.data.items.length ? reviews.data.items.map(r => <p key={r.user_id}><strong>{r.username}</strong> · {r.rating} / 5 · {date(r.at)}{r.comment && <><br/>{r.comment}</>}</p>) : <p>Aucun avis.</p>) : <Feedback error={reviews.error} loading={!reviews.error}/>}
    {card.creator.user_id !== user?.id && <ActionForm label="Publier mon avis" action={async f => {await mutate('/library/'+slug(card.universe_id)+'/review', {rating: Number(field(f, 'rating')), comment: field(f, 'comment')}, 'PUT'); reviews.reload();}}>
      <label>Note de {card.name}<select name="rating" defaultValue="5">{[5, 4, 3, 2, 1].map(n => <option key={n} value={n}>{n} / 5</option>)}</select></label><label>Commentaire<input name="comment" maxLength={1000}/></label></ActionForm>}</div>;
}
function Card({card}: {card: LibraryCard}) {
  const {mutate, user} = useAuth(); const [open, setOpen] = useState(false);
  return <article className="panel" aria-label={card.name}><h3>{card.name}</h3>
    {card.cover && <p><small>Illustration : {card.cover}</small></p>}
    <p>{card.summary || 'Pas de résumé.'}</p>
    <p><small>Par {card.creator.username ?? 'un membre'} · {card.genre.length ? card.genre.join(', ') : 'sans genre'} · niveau conseillé {card.recommended_level ?? 'non précisé'} · systèmes : {card.systems.join(', ') || 'non précisés'}</small></p>
    <p><small>{card.sensitive_themes.length ? 'Thèmes sensibles déclarés : '+card.sensitive_themes.join(', ') : 'Aucun thème sensible déclaré'}</small></p>
    <p><small>{stars(card.rating)} ({card.reviews} avis) · {card.campaigns} campagne{card.campaigns > 1 ? 's' : ''} jouée{card.campaigns > 1 ? 's' : ''}</small></p>
    {card.scenarios.length > 0 && <><h4>Scénarios publics</h4><ul>{card.scenarios.map(s => <Scenario key={s.scenario_id} scenario={s}/>)}</ul></>}
    <button className="secondary" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Masquer les avis' : 'Voir les avis'}</button>{open && <Reviews card={card}/>}
    {card.creator.user_id !== user?.id && <ActionForm label="Signaler cet univers" action={async f => {await mutate('/library/'+slug(card.universe_id)+'/reports', {reason: field(f, 'reason'), comment: field(f, 'comment')});}}><Reason name={card.name}/></ActionForm>}</article>;
}
export default function Library() {
  const [genre, setGenre] = useState('');
  const page = useResource<LibraryPage>('/library'+(genre ? '?genre='+encodeURIComponent(genre) : ''));
  const genres = [...new Set((page.data?.items ?? []).flatMap(c => c.genre))].sort();
  return <><header className="page-heading"><p className="eyebrow">Univers partagés</p><h1>Bibliothèque publique</h1><p>Univers et scénarios que leurs créateurs ont rendus publics, avec leur fiche d'aperçu. Signalez ce qui ne devrait pas s'y trouver : seule l'administration voit les signalements.</p></header>
    <section className="panel"><label>Genre<select value={genre} onChange={e => setGenre(e.target.value)}><option value="">Tous les genres</option>{genres.map(g => <option key={g} value={g}>{g}</option>)}{genre && !genres.includes(genre) && <option value={genre}>{genre}</option>}</select></label></section>
    {!page.data ? <Feedback error={page.error} loading={!page.error}/> : <>
      {!page.data.items.length && !page.data.orphan_scenarios.length && <p className="panel">Aucun univers public pour l'instant.</p>}
      {page.data.items.map(card => <Card key={card.universe_id} card={card}/>)}
      {page.data.orphan_scenarios.length > 0 && <section className="panel"><h2>Scénarios publics</h2><ul>{page.data.orphan_scenarios.map(s => <Scenario key={s.scenario_id} scenario={s}/>)}</ul></section>}</>}</>;
}
