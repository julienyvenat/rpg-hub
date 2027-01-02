import {useEffect, useState, type FormEvent} from 'react';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback, field} from '../components/Feedback';
import {api} from '../utils/api';
import type {LibraryReport} from '../types';
import type {HealthStatus} from '../components/HealthLight';
import {filtersFromSearch, paperclipAddress, taskText} from '../utils/healthTask';
// Page santé, lot 2 (SA-4 à SA-12) : page réservée à l'admin, en français. Le hub ne fait que relayer le collecteur
// rpg-sante, qui ne garde ni clé ni montant. Un compte non admin reçoit « Page introuvable » et l'API répond 403.
type Measure = {ts: string; ok: boolean; latency_ms: number | null; version: string | null; started_at: string | null; dependencies: Record<string, {status: string; latency_ms: number | null}>; metrics: Metrics};
type Metrics = {storage?: {free_bytes: number | null; total_bytes: number | null}; jobs?: Record<'queued' | 'running' | 'failed_last_hour', Record<string, number | null>>; gpu?: {configured: boolean | null; reachable: boolean | null; busy: boolean | null; memory_used_bytes: number | null; memory_total_bytes: number | null}; ai_providers?: {provider: string; kind: string; session_id: string | null; calls: number; errors: number; slow: number; relays: number; last_error_at: string | null}[]; connections?: {active_sessions: number | null; connections: number | null; latency_ms_p50: number | null; latency_ms_max: number | null; sessions: {session_id: string; connections: number | null; latency_ms_p50: number | null}[]}; timings?: Record<'table_open' | 'view_switch', Timing>};
// Accès rapide aux tables, lot 1 (ART-6, SA-10b) : mesuré par les navigateurs, relevé par la table sur la dernière heure.
type Timing = {target_ms: number | null; count: number | null; p50_ms: number | null; max_ms: number | null; over_target: number | null};
const TIMINGS = [['table_open', 'Ouverture d’une table'], ['view_switch', 'Changement de vue']] as const;
const seconds = (ms: number | null | undefined) => ms == null ? '—' : (ms / 1000).toLocaleString('fr-FR', {maximumFractionDigits: 1})+' s';
type Service = {service: string; level: string; reason: string; last_measure: Measure | null};
type Ci = {repo: string; level: string; sha: string | null; url: string | null; checked_at: string | null; failed: {name: string; url: string | null; message: string | null}[]; running: string[]; error: string | null};
type Overview = {collector: 'ok' | 'unavailable'; status: HealthStatus & {services: Record<string, {level: string; reason: string}>}; services: Service[]; backup: {at: string; ok: boolean; size_bytes: number | null} | null; ci: Ci[] | null; notice: HealthStatus['notice']};
type LogLine = Record<string, unknown> & {timestamp?: string; level?: string; service?: string; event?: string; request_id?: string; session_id?: string; user_id?: string};
const LEVELS: Record<string, string> = {green: 'Vert', orange: 'Orange', red: 'Rouge', unknown: 'Inconnu'};
// État de la CI de main (CDC Intégration continue, CI-8 ; SA-10c) : libellé et couleur du voyant.
const CI_LEVELS: Record<string, [string, string]> = {green: ['Verts', 'green'], red: ['Rouges', 'red'], pending: ['En cours', 'orange'], missing: ['Absents', 'orange'], unknown: ['Inconnu', 'unknown']};
const github = (url: string | null, text: string) => url?.startsWith('https://github.com/') ? <a href={url} target="_blank" rel="noreferrer">{text}</a> : text;
const FILTERS = ['service', 'level', 'session_id', 'user', 'request_id', 'since', 'until'] as const;
type Filters = Partial<Record<typeof FILTERS[number], string>>;
const date = (value?: string | null) => value ? new Date(value).toLocaleString('fr-FR') : '—';
const bytes = (value?: number | null) => value == null ? '—' : value >= 1e9 ? (value / 1e9).toFixed(1)+' Go' : value >= 1e6 ? (value / 1e6).toFixed(1)+' Mo' : Math.round(value / 1e3)+' ko';
const yes = (value?: boolean | null) => value == null ? '—' : value ? 'oui' : 'non';
const sum = (values?: Record<string, number | null>) => Object.values(values ?? {}).reduce<number>((total, n) => total + (n ?? 0), 0);
const local = (value: string) => value ? new Date(value).toISOString() : '';
const localInput = (value?: string) => { if (!value) return ''; const d = new Date(value); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16); };
function Level({level, reason}: {level: string; reason?: string}) { return <span className={'health health-'+level}><span className="health-dot" aria-hidden="true"/><span className="health-text">{LEVELS[level] ?? level}{reason && reason !== 'normal' ? ' · '+reason : ''}</span></span>; }
type Entry = {at: string; text: string};
type TechState = {viewport?: {width: number; height: number; ratio: number} | null; browser?: string; version?: string | null; errors?: Entry[]; events?: Entry[]};
type Report = {id: string; at: string; username: string; session_id: string | null; screen: string; request_id: string | null; text: string; logs: Filters; number?: number | null; capture?: boolean; state?: TechState | null};
type ReportGroup = {session_id: string | null; minute: string; count: number; items: Report[]};
const SCREENS: Record<string, string> = {player: 'écran du joueur', host: "console de l'hôte", gm: 'écran du MJ', hub: 'hub'};
/** « Signaler un problème » (messages d'erreur guidés, lot 4) : regroupés par partie et par minute, chacun ouvre les
 * journaux du moment (sa requête, sinon la partie ou le joueur, deux minutes avant et après). */
function Reports({follow}: {follow: (next: Filters) => void}) {
  const reports = useResource<{groups: ReportGroup[]}>('/admin/health/reports', 30000);
  const groups = reports.data?.groups ?? [];
  // SA-12b : l'adresse de Paperclip reste dans le navigateur de l'admin ; rien n'est copié ni ouvert sans clic.
  const [address, setAddress] = useState(() => paperclipAddress(localStorage.getItem('hub-paperclip-url') ?? ''));
  const [asking, setAsking] = useState<Report | null>(null); const [message, setMessage] = useState(''); const [addressError, setAddressError] = useState('');
  const openPaperclip = (url: string) => window.open(url, '_blank', 'noopener');
  const prepare = (r: Report) => {
    const text = taskText(r, window.location.origin, SCREENS[r.screen] ?? r.screen);
    // Sans contexte sécurisé (http sur le réseau local), navigator.clipboard n'existe pas.
    const done = navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject(new Error('clipboard'));
    if (address) openPaperclip(address); else setAsking(r);
    done.then(() => setMessage(`Texte du signalement n° ${r.number} copié.${address ? '' : ' Indiquez l’adresse de Paperclip pour l’ouvrir.'}`), () => setMessage('Copie impossible : le navigateur refuse l’accès au presse-papiers.'));
  };
  const saveAddress = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); const url = paperclipAddress(field(new FormData(event.currentTarget), 'address'));
    if (!url) return setAddressError('Adresse refusée : http ou https seulement.');
    localStorage.setItem('hub-paperclip-url', url); setAddress(url); setAsking(null); setAddressError(''); openPaperclip(url);
  };
  return <section className="panel" aria-labelledby="sante-signalements"><h2 id="sante-signalements">Signalements des joueurs</h2><Feedback error={reports.error}/>
    {message && <p role="status">{message}</p>}
    {asking && <form className="filters" onSubmit={saveAddress}><label>Adresse de Paperclip<input name="address" type="url" defaultValue={address ?? ''} placeholder="https://…" required/></label><button type="submit">Enregistrer et ouvrir</button><button type="button" className="secondary" onClick={() => {setAsking(null); setAddressError('');}}>Annuler</button>{addressError && <p className="notice error" role="alert">{addressError}</p>}</form>}
    {address && !asking && <p><small>Paperclip : {address} · <button type="button" className="link" onClick={() => setAsking({} as Report)}>Changer l’adresse</button></small></p>}
    {reports.data && !groups.length && <p>Aucun signalement.</p>}
    {groups.map(g => <div className="report-group" key={(g.session_id ?? '')+g.minute}><h3>{g.session_id ? 'Partie '+g.session_id : 'Hors partie'} · {date(g.minute)} · {g.count} signalement{g.count > 1 ? 's' : ''}</h3>
      {g.items.map(r => <div className="member" key={r.id}><span>{r.text || <em>Sans phrase</em>}<small>{r.number ? `n° ${r.number} · ` : ''}{r.username} · {SCREENS[r.screen] ?? r.screen} · {date(r.at)}</small>{r.state && <TechDetails state={r.state}/>}</span>
        <span>{r.capture && r.number && <a href={`/api/v1/admin/health/reports/${r.number}/capture`} target="_blank" rel="noreferrer" aria-label={`Capture du n° ${r.number}`}>Capture</a>} <button className="secondary" onClick={() => follow(r.logs)}>Journaux du moment</button> <button className="secondary" onClick={() => prepare(r)}>Créer une tâche Paperclip</button></span></div>)}</div>)}</section>;
}
const REASON_TEXT: Record<string, string> = {rights: "droits d'auteur", content: 'contenu inapproprié', other: 'autre'};
/** Modération de la bibliothèque publique (partage d'univers, PU-24) : les signalements ne se lisent qu'ici. */
function LibraryModeration() {
  const {mutate} = useAuth(); const reports = useResource<{items: LibraryReport[]}>('/admin/library/reports', 30000);
  const decide = (r: LibraryReport, decision: string) => async (f: FormData) => {await mutate('/admin/library/reports/'+r.id.replace(/^report\//, '')+'/decision', {decision, note: field(f, 'note')}); reports.reload();};
  return <section className="panel" aria-labelledby="sante-bibliotheque"><h2 id="sante-bibliotheque">Bibliothèque publique : signalements</h2><Feedback error={reports.error}/>
    {reports.data && !reports.data.items.length && <p>Aucun signalement à traiter.</p>}
    {reports.data?.items.map(r => <div className="report-group" key={r.id}><h3>{r.universe_id}{r.scenario_id ? ' · '+r.scenario_id : ''}</h3>
      <p>{REASON_TEXT[r.reason] ?? r.reason} · signalé par {r.reporter ?? 'un membre'} le {date(r.at)}{r.comment && <><br/>{r.comment}</>}</p>
      <ActionForm label="Avertir le créateur" action={decide(r, 'warn')}><label>Message pour le créateur<input name="note" maxLength={500}/></label></ActionForm>
      <ActionForm label="Retirer de la bibliothèque" action={decide(r, 'withdraw')}><span className="sr-only">Retirer {r.universe_id}</span></ActionForm>
      <ActionForm label="Classer sans suite" action={decide(r, 'dismiss')}><span className="sr-only">Classer le signalement de {r.universe_id}</span></ActionForm></div>)}</section>;
}
/** État technique de l'écran au moment du signalement (ME-17) : taille, navigateur, version, erreurs et événements. */
function TechDetails({state}: {state: TechState}) {
  const view = state.viewport ? `${state.viewport.width} × ${state.viewport.height}` : 'écran inconnu';
  return <details><summary>État technique</summary><p>{view} · {state.browser || 'navigateur inconnu'} · version {state.version || 'inconnue'}</p>
    {!!state.errors?.length && <><h4>Dernières erreurs</h4><ul>{state.errors.map((e, i) => <li key={i}>{date(e.at)} · {e.text}</li>)}</ul></>}
    {!!state.events?.length && <><h4>Derniers événements</h4><ul>{state.events.map((e, i) => <li key={i}>{date(e.at)} · {e.text}</li>)}</ul></>}</details>;
}
export default function AdminHealth() {
  const {user} = useAuth();
  if (user?.role !== 'admin') return <section className="panel"><h1>Page introuvable</h1><a href="/">Retour à l'accueil</a></section>;
  return <AdminHealthPage/>;
}
function AdminHealthPage() {
  const {mutate} = useAuth(); const overview = useResource<Overview>('/admin/health/overview', 30000);
  const [notice, setNotice] = useState<Overview['notice'] | undefined>(undefined);
  const [filters, setFilters] = useState<Filters>(() => filtersFromSearch(window.location.search)); const [logs, setLogs] = useState<LogLine[] | null>(null); const [logError, setLogError] = useState('');
  useEffect(() => {
    const controller = new AbortController(); const query = new URLSearchParams(Object.entries(filters).filter(([, v]) => v) as [string, string][]);
    setLogError('');
    api<{items: LogLine[]}>('/admin/health/logs'+(query.size ? '?'+query : ''), {signal: controller.signal}).then(r => setLogs(r.items), err => {if (!controller.signal.aborted) {setLogs([]); setLogError((err as Error).message);}});
    return () => controller.abort();
  }, [filters]);
  const data = overview.data;
  if (!data) return <Feedback error={overview.error} loading={!overview.error}/>;
  const current = notice === undefined ? data.notice : notice;
  const measures = data.services.flatMap(s => s.last_measure ? [{service: s.service, measure: s.last_measure}] : []);
  const media = measures.find(m => m.measure.metrics.gpu || m.measure.metrics.jobs)?.measure.metrics;
  const table = measures.find(m => m.measure.metrics.connections)?.measure.metrics.connections;
  const timings = measures.find(m => m.measure.metrics.timings)?.measure.metrics.timings;
  const providers = measures.flatMap(m => (m.measure.metrics.ai_providers ?? []).map(p => ({...p, service: m.service})));
  const follow = (next: Filters) => setFilters(next);
  const search = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); const form = new FormData(event.currentTarget); const next: Filters = {};
    for (const key of FILTERS) { const value = field(form, key); if (value) next[key] = key === 'since' || key === 'until' ? local(value) : value; }
    setFilters(next);
  };
  return <><header className="page-heading"><p className="eyebrow">Administration</p><h1>Santé de la plateforme</h1><p>Relevé toutes les 30 secondes par le collecteur ; page actualisée toutes les 30 secondes.</p></header>
    <section className="panel" aria-labelledby="sante-voyant"><h2 id="sante-voyant">Voyant des membres</h2><p><Level level={data.status.level}/> {data.status.message.fr}</p><p><small>Calculé le {date(data.status.computed_at)}</small></p>{data.collector === 'unavailable' && <p className="notice error" role="alert">Le collecteur ne répond pas : les membres voient « état inconnu ». Les services continuent de fonctionner.</p>}</section>
    <section className="panel" aria-labelledby="sante-message"><h2 id="sante-message">Message aux membres</h2><p>Affiché à côté du voyant, dans le hub et à la table, jusqu'à la date de fin.</p>
      {current ? <div className="member"><span>{current.text}<small>jusqu'au {date(current.ends_at)}</small></span><ActionForm label="Retirer le message" action={async () => setNotice((await mutate<{notice: null}>('/admin/health/notice', undefined, 'DELETE')).notice)}><span className="sr-only">Retirer le message</span></ActionForm></div> : <p>Aucun message en cours.</p>}
      <ActionForm label="Publier le message" action={async f => setNotice((await mutate<{notice: Overview['notice']}>('/admin/health/notice', {text: field(f, 'text'), ends_at: local(field(f, 'ends_at'))}, 'PUT')).notice)}><label>Message<textarea name="text" required maxLength={500} rows={2}/></label><label>Fin de l'affichage<input name="ends_at" type="datetime-local" required/></label></ActionForm></section>
    <section className="panel" aria-labelledby="sante-services"><h2 id="sante-services">Services</h2><div className="table-scroll"><table><thead><tr><th>Service</th><th>État</th><th>En ligne</th><th>Temps de réponse</th><th>Version</th><th>Dernier redémarrage</th><th>Base</th></tr></thead><tbody>
      {data.services.map(s => <tr key={s.service}><td>{s.service}</td><td><Level level={s.level} reason={s.reason}/></td><td>{yes(s.last_measure?.ok)}</td><td>{s.last_measure?.latency_ms != null ? s.last_measure.latency_ms+' ms' : '—'}</td><td>{s.last_measure?.version ?? '—'}</td><td>{date(s.last_measure?.started_at)}</td><td>{s.last_measure?.dependencies.database?.status ?? '—'}</td></tr>)}
    </tbody></table></div>{!data.services.length && <p>Aucune mesure.</p>}{media?.storage && <p>Stockage des médias : {bytes(media.storage.free_bytes)} libres sur {bytes(media.storage.total_bytes)}.</p>}</section>
    <section className="panel" aria-labelledby="sante-ia"><h2 id="sante-ia">Fournisseurs d'IA</h2><p><small>Appels comptés depuis le dernier redémarrage du service ; ni clé ni montant.</small></p>{providers.length ? <div className="table-scroll"><table><thead><tr><th>Service</th><th>Fournisseur</th><th>Usage</th><th>Appels</th><th>Échecs</th><th>Lents</th><th>Relèves</th><th>Dernier échec</th></tr></thead><tbody>
      {providers.map((p, i) => <tr key={i}><td>{p.service}</td><td>{p.provider}</td><td>{p.kind}</td><td>{p.calls}</td><td>{p.errors}</td><td>{p.slow}</td><td>{p.relays}</td><td>{date(p.last_error_at)}</td></tr>)}
    </tbody></table></div> : <p>Aucun appel relevé.</p>}</section>
    <section className="panel" aria-labelledby="sante-gpu"><h2 id="sante-gpu">Carte graphique et files</h2>{media?.gpu ? <p>Configurée : {yes(media.gpu.configured)} · joignable : {yes(media.gpu.reachable)} · occupée : {yes(media.gpu.busy)} · mémoire : {bytes(media.gpu.memory_used_bytes)} / {bytes(media.gpu.memory_total_bytes)}</p> : <p>Aucune mesure.</p>}{media?.jobs && <p>Jobs en file : {sum(media.jobs.queued)} · en cours : {sum(media.jobs.running)} · échecs (1 h) : {sum(media.jobs.failed_last_hour)}</p>}</section>
    <section className="panel" aria-labelledby="sante-parties"><h2 id="sante-parties">Parties en cours et connexions</h2>{table ? <><p>Parties actives : {table.active_sessions ?? 0} · connexions : {table.connections ?? 0} · latence des joueurs : {table.latency_ms_p50 ?? '—'} ms (médiane), {table.latency_ms_max ?? '—'} ms (max)</p>
      {table.sessions.map(s => <div className="member" key={s.session_id}><span>{s.session_id}<small>{s.connections ?? 0} connexion(s) · {s.latency_ms_p50 ?? '—'} ms</small></span><button className="secondary" onClick={() => follow({session_id: s.session_id})}>Journaux de la partie</button></div>)}</> : <p>Aucune mesure.</p>}</section>
    <section className="panel" aria-labelledby="sante-acces"><h2 id="sante-acces">Ouverture des tables et changements de vue</h2><p><small>Mesurés par les navigateurs des joueurs sur la dernière heure : de « Reprendre » (ou du lien direct) à la table utilisable, et du changement de mode à la nouvelle vue affichée.</small></p>{timings ? <div className="table-scroll"><table><thead><tr><th>Mesure</th><th>Nombre</th><th>Médiane</th><th>Maximum</th><th>Objectif</th><th>Au-delà de l'objectif</th></tr></thead><tbody>
      {TIMINGS.map(([kind, label]) => { const t = timings[kind]; return <tr key={kind}><td>{label}</td><td>{t?.count ?? 0}</td><td>{seconds(t?.p50_ms)}</td><td>{seconds(t?.max_ms)}</td><td>{seconds(t?.target_ms)}</td><td>{t?.over_target ?? 0}</td></tr>; })}
    </tbody></table></div> : <p>Aucune mesure.</p>}</section>
    <section className="panel" aria-labelledby="sante-sauvegardes"><h2 id="sante-sauvegardes">Sauvegardes</h2>{data.backup ? <p>Dernière sauvegarde : {date(data.backup.at)} · {data.backup.ok ? 'réussie' : 'en échec'} · {bytes(data.backup.size_bytes)}</p> : <p>Aucune sauvegarde notée.</p>}</section>
    <section className="panel" aria-labelledby="sante-ci"><h2 id="sante-ci">Intégration continue</h2><p><small>Tests de la branche main de chaque dépôt, relevés sur GitHub toutes les 30 minutes par le collecteur.</small></p>{data.ci?.length ? <div className="table-scroll"><table><thead><tr><th>Dépôt</th><th>Tests</th><th>Commit</th><th>Détail</th><th>Relevé</th></tr></thead><tbody>
      {data.ci.map(c => { const [label, color] = CI_LEVELS[c.level] ?? [c.level, 'unknown']; return <tr key={c.repo}><td>{c.repo}</td><td><span className={'health health-'+color}><span className="health-dot" aria-hidden="true"/><span className="health-text">{label}</span></span></td><td>{c.sha ? github(c.url, c.sha.slice(0, 12)) : '—'}</td>
        <td>{(c.failed ?? []).map(f => <div key={f.name}>{github(f.url, f.name)}{f.message ? ' : '+f.message : ''}</div>)}{(c.running ?? []).length > 0 && <div>en cours : {c.running.join(', ')}</div>}{c.error && <div><small>dernier relevé raté ({c.error})</small></div>}</td><td>{date(c.checked_at)}</td></tr>; })}
    </tbody></table></div> : <p>Aucun relevé.</p>}</section>
    <Reports follow={follow}/>
    <LibraryModeration/>
    <section className="panel" aria-labelledby="sante-journaux"><h2 id="sante-journaux">Journaux</h2>
      <form className="filters" onSubmit={search} key={JSON.stringify(filters)}><label>Service<select name="service" defaultValue={filters.service ?? ''}><option value="">Tous</option>{data.services.map(s => <option key={s.service}>{s.service}</option>)}</select></label><label>Gravité minimale<select name="level" defaultValue={filters.level ?? ''}><option value="">Toutes</option><option value="info">Info</option><option value="warning">Avertissement</option><option value="error">Erreur</option><option value="critical">Critique</option></select></label><label>Partie<input name="session_id" defaultValue={filters.session_id ?? ''}/></label><label>Joueur<input name="user" defaultValue={filters.user ?? ''} placeholder="nom du compte"/></label><label>Identifiant de requête<input name="request_id" defaultValue={filters.request_id ?? ''}/></label><label>Depuis<input name="since" type="datetime-local" defaultValue={localInput(filters.since)}/></label><label>Jusqu'à<input name="until" type="datetime-local" defaultValue={localInput(filters.until)}/></label><button type="submit">Filtrer</button>{Object.keys(filters).length > 0 && <button type="button" className="secondary" onClick={() => setFilters({})}>Effacer les filtres</button>}</form>
      <Feedback error={logError} loading={logs === null}/>
      {logs && !logs.length && !logError && <p>Aucune ligne.</p>}
      {logs && logs.length > 0 && <div className="table-scroll"><table className="logs"><thead><tr><th>Heure</th><th>Service</th><th>Gravité</th><th>Événement</th><th>Requête</th><th>Partie</th></tr></thead><tbody>
        {logs.map((line, i) => <tr key={i}><td>{date(line.timestamp)}</td><td>{line.service}</td><td>{line.level}</td><td>{line.event}</td><td>{line.request_id ? <button className="link" title="Suivre cette requête dans tous les services" onClick={() => follow({request_id: line.request_id})}>{line.request_id.slice(0, 8)}</button> : '—'}</td><td>{line.session_id ? <button className="link" onClick={() => follow({session_id: line.session_id})}>{line.session_id}</button> : '—'}</td></tr>)}
      </tbody></table></div>}</section></>;
}
