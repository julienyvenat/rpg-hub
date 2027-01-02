import {render, screen, fireEvent, waitFor, within} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
import {taskText, paperclipAddress} from '../utils/healthTask';
// Capteur de bugs (ME-17) : jsdom ne dessine rien, la capture est simulée.
vi.mock('html-to-image', () => ({toJpeg: vi.fn(async () => 'data:image/jpeg;base64,/9j/4AAQ')}));
afterEach(() => {Reflect.deleteProperty(navigator, 'clipboard'); vi.useRealTimers(); vi.unstubAllGlobals(); history.replaceState(null, '', '/'); localStorage.clear();});
const REQUEST = 'b7c1a7e2-5f43-4a43-9a62-4e3a1f0b7c11';
const measure = {ts: '2026-12-06T10:00:00.000Z', ok: true, latency_ms: 12, version: '3f2c1ab', started_at: '2026-12-06T08:00:00.000Z', dependencies: {database: {status: 'ok', latency_ms: 1}},
  metrics: {connections: {active_sessions: 1, connections: 3, latency_ms_p50: 40, latency_ms_max: 90, sessions: [{session_id: 'session/6f1c', connections: 3, latency_ms_p50: 40}]},
    timings: {window_s: 3600, table_open: {target_ms: 3000, count: 3, p50_ms: 2500, max_ms: 4100, over_target: 1}, view_switch: {target_ms: 1000, count: 0, p50_ms: null, max_ms: null, over_target: 0}}}};
const gm = {...measure, version: 'a1b2c3d', metrics: {ai_providers: [{provider: 'claude', kind: 'narration', session_id: null, calls: 12, errors: 1, slow: 0, relays: 0, last_error_at: null}]}};
const overview = {collector: 'ok', status: {level: 'orange', message: {fr: 'La table de jeu est lente en ce moment.', en: 'The game table is slow right now.'}, notice: null, computed_at: '2026-12-06T10:00:00.000Z', services: {}},
  services: [{service: 'rpg-table', level: 'orange', reason: 'temps de réponse lent', last_measure: measure}, {service: 'rpg-gm-agents', level: 'green', reason: 'normal', last_measure: gm}],
  backup: {at: '2026-12-06T03:00:00.000Z', ok: true, size_bytes: 5e6}, notice: null,
  ci: [{repo: 'rpg-hub', level: 'green', sha: 'a0cf8d30a7930000000000000000000000000000', url: 'https://github.com/julienyvenat/rpg-hub/commit/a0cf8d30a793/checks', checked_at: '2026-12-15T09:00:00.000Z', failed: [], running: [], error: null},
    {repo: 'rpg-table', level: 'red', sha: '458fdbf422c50000000000000000000000000000', url: 'https://github.com/julienyvenat/rpg-table/commit/458fdbf422c5/checks', checked_at: '2026-12-15T09:00:00.000Z', running: [], error: 'GitHub : 403',
      failed: [{name: 'pytest (1)', url: 'https://github.com/julienyvenat/rpg-table/actions/runs/9/job/7', message: 'tests/test_x.py:3 : FAILED tests/test_x.py::test_y'}, {name: 'rapides', url: 'javascript:alert(1)', message: null}]},
    {repo: 'rpg-rules', level: 'unknown', sha: null, url: null, checked_at: null, error: 'GitHub injoignable'}]};  // relevé partiel : sans failed ni running
const line = {timestamp: '2026-12-06T10:00:00.000Z', level: 'ERROR', service: 'rpg-table', event: 'ws_failed', request_id: REQUEST, session_id: 'session/6f1c'};
function stub(role: string, status: unknown = {level: 'green', message: {fr: 'Tout fonctionne normalement.', en: 'Everything is working normally.'}, notice: null, computed_at: null}) {
  const calls: {path: string; method?: string; body?: unknown}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({path, method: options?.method, body: options?.body ? JSON.parse(String(options.body)) : undefined});
    if (path.endsWith('/auth/me?optional=true')) return new Response(JSON.stringify({user: {id: 'user/test', username: 'julien', role}, csrf_token: 'csrf'}));
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.endsWith('/health/status')) return status instanceof Response ? status : new Response(JSON.stringify(status));
    if (path.includes('/admin/health/logs')) return new Response(JSON.stringify({items: [line]}));
    if (path.endsWith('/admin/health/overview')) return new Response(JSON.stringify(overview));
    if (path.endsWith('/admin/health/reports')) return new Response(JSON.stringify({groups: [{session_id: 'session/6f1c', minute: '2026-12-06T10:00:00.000Z', count: 2, items: [
      {id: 'report/1', at: '2026-12-06T10:00:12.000Z', username: 'alice', session_id: 'session/6f1c', screen: 'player', request_id: REQUEST, text: 'La carte ne s’affiche plus.', logs: {request_id: REQUEST},
        number: 41, capture: true, state: {viewport: {width: 390, height: 844, ratio: 3}, browser: 'Mozilla/5.0 (iPhone)', version: '3f2c1ab', errors: [{at: '2026-12-06T10:00:10.000Z', text: '503 service_unavailable'}], events: [{at: '2026-12-06T10:00:05.000Z', text: 'roll.result'}]}},
      {id: 'report/2', at: '2026-12-06T10:00:40.000Z', username: 'bob', session_id: 'session/6f1c', screen: 'host', request_id: null, text: '', logs: {session_id: 'session/6f1c', since: '2026-12-06T09:58:40.000Z', until: '2026-12-06T10:02:40.000Z'}, number: 42, capture: false, state: null}]}]}));
    if (path.endsWith('/reports') && options?.method === 'POST') return new Response(JSON.stringify({id: 'report/3', at: '2026-12-06T10:01:00.000Z', number: 43}), {status: 201});
    if (path.endsWith('/admin/health/notice') && options?.method === 'PUT') return new Response(JSON.stringify({notice: {text: 'Maintenance ce soir', ends_at: '2026-12-06T22:00:00.000Z'}}));
    return new Response(JSON.stringify({items: [], total: 0}));
  }));
  return calls;
}
it('hides the admin health page from a member', async () => {
  const calls = stub('user');
  history.replaceState(null, '', '/admin/sante');
  render(<App/>);
  expect(await screen.findByRole('heading', {name: 'Page introuvable'})).toBeVisible();
  expect(screen.queryByRole('link', {name: 'Santé'})).toBeNull();
  expect(calls.some(c => c.path.includes('/admin/'))).toBe(false);
});
it('shows services, AI providers, sessions and backups to the admin, follows a request and publishes a notice', async () => {
  const calls = stub('admin');
  history.replaceState(null, '', '/admin/sante');
  render(<App/>);
  expect(await screen.findByRole('heading', {name: 'Santé de la plateforme'})).toBeVisible();
  expect(screen.getByRole('link', {name: 'Santé'})).toBeVisible();
  expect(screen.getByText('3f2c1ab')).toBeVisible();
  expect(screen.getByText('claude')).toBeVisible();
  expect(screen.getByText(/Parties actives : 1 · connexions : 3/)).toBeVisible();
  expect(screen.getByText(/Dernière sauvegarde : .* · réussie · 5.0 Mo/)).toBeVisible();
  // CI-8 / SA-10c : état de la CI de chaque dépôt, avec le test en échec et son lien vers GitHub.
  const ci = screen.getByRole('region', {name: 'Intégration continue'});
  expect(within(ci).getByRole('row', {name: /rpg-hub Verts a0cf8d30a793/})).toBeVisible();
  const table = within(ci).getByRole('row', {name: /rpg-table Rouges 458fdbf422c5/});
  expect(within(table).getByRole('link', {name: 'pytest (1)'})).toHaveAttribute('href', 'https://github.com/julienyvenat/rpg-table/actions/runs/9/job/7');
  expect(within(table).getByText(/FAILED tests\/test_x.py::test_y/)).toBeVisible();
  expect(within(table).queryByRole('link', {name: 'rapides'})).toBeNull();  // lien hors de GitHub : texte seul
  expect(within(table).getByText(/dernier relevé raté \(GitHub : 403\)/)).toBeVisible();
  expect(within(ci).getByRole('row', {name: /rpg-rules Inconnu/})).toBeVisible();
  fireEvent.click(await screen.findByRole('button', {name: REQUEST.slice(0, 8)}));
  await waitFor(() => expect(calls.some(c => c.path.endsWith('/admin/health/logs?request_id='+REQUEST))).toBe(true));
  fireEvent.change(screen.getByLabelText('Message'), {target: {value: 'Maintenance ce soir'}});
  fireEvent.change(screen.getByLabelText("Fin de l'affichage"), {target: {value: '2026-12-06T23:00'}});
  fireEvent.click(screen.getByRole('button', {name: 'Publier le message'}));
  expect(await screen.findByText('Maintenance ce soir')).toBeVisible();
  const put = calls.find(c => c.method === 'PUT');
  expect(put?.body).toEqual({text: 'Maintenance ce soir', ends_at: new Date('2026-12-06T23:00').toISOString()});
});
it('shows members an orange light with its sentence and the admin notice', async () => {
  localStorage.setItem('hub-lang', 'en');
  stub('user', {level: 'orange', message: {fr: 'La table de jeu est lente en ce moment.', en: 'The game table is slow right now.'}, notice: {text: 'Maintenance tonight', ends_at: '2026-12-06T22:00:00.000Z'}, computed_at: '2026-12-06T10:00:00.000Z'});
  history.replaceState(null, '', '/profile/claude');
  render(<App/>);
  expect(await screen.findByText('The game table is slow right now.')).toBeVisible();
  expect(screen.getByText('Maintenance tonight')).toBeVisible();
});
it('shows « état inconnu » when the status cannot be read, never a green light', async () => {
  localStorage.setItem('hub-lang', 'fr');
  stub('user', new Response('{}', {status: 503}));
  history.replaceState(null, '', '/profile/claude');
  const {container} = render(<App/>);
  expect(await screen.findByText('État de la plateforme inconnu pour le moment.')).toBeVisible();
  expect(container.querySelector('.health-green')).toBeNull();
});
it('turns a green light into « état inconnu » when a later reading fails', async () => {
  localStorage.setItem('hub-lang', 'fr');
  vi.useFakeTimers({shouldAdvanceTime: true});
  let failing = false;
  const green = {level: 'green', message: {fr: 'Tout fonctionne normalement.', en: 'Everything is working normally.'}, notice: null, computed_at: null};
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('/auth/me?optional=true')) return new Response(JSON.stringify({user: {id: 'user/test', username: 'alice', role: 'user'}, csrf_token: 'csrf'}));
    if (path.endsWith('/health/status')) return failing ? new Response('{}', {status: 503}) : new Response(JSON.stringify(green));
    return new Response(JSON.stringify({items: [], total: 0, enabled: false, connections: []}));
  }));
  history.replaceState(null, '', '/profile/claude');
  const {container} = render(<App/>);
  await waitFor(() => expect(container.querySelector('.health-green')).not.toBeNull());
  failing = true;
  await vi.advanceTimersByTimeAsync(61000);
  expect(await screen.findByText('État de la plateforme inconnu pour le moment.')).toBeVisible();
  expect(container.querySelector('.health-green')).toBeNull();
});
it('groups player reports by game and minute and opens the logs of the moment', async () => {
  const calls = stub('admin');
  history.replaceState(null, '', '/admin/sante');
  render(<App/>);
  expect(await screen.findByText(/Partie session\/6f1c · .* · 2 signalements/)).toBeVisible();
  expect(screen.getByText('La carte ne s’affiche plus.')).toBeVisible();
  expect(screen.getByText(/bob · console de l'hôte/)).toBeVisible();
  const buttons = screen.getAllByRole('button', {name: 'Journaux du moment'});
  fireEvent.click(buttons[1]);
  await waitFor(() => expect(calls.some(c => c.path.endsWith('/admin/health/logs?session_id=session%2F6f1c&since=2026-12-06T09%3A58%3A40.000Z&until=2026-12-06T10%3A02%3A40.000Z'))).toBe(true));
  fireEvent.click(buttons[0]);
  await waitFor(() => expect(calls.some(c => c.path.endsWith('/admin/health/logs?request_id='+REQUEST))).toBe(true));
  // v1.1 (ME-17 à ME-20) : numéro, capture (ouverte avec la session de l'admin) et état technique de l'écran.
  expect(screen.getByText(/n° 41 · alice/)).toBeVisible();
  expect(screen.getByRole('link', {name: 'Capture du n° 41'})).toHaveAttribute('href', '/api/v1/admin/health/reports/41/capture');
  expect(screen.queryByRole('link', {name: 'Capture du n° 42'})).toBeNull();
  expect(screen.getByText(/390 × 844 · Mozilla\/5.0 \(iPhone\) · version 3f2c1ab/)).toBeInTheDocument();
  expect(screen.getByText(/503 service_unavailable/)).toBeInTheDocument();
  expect(screen.getByText(/roll.result/)).toBeInTheDocument();
});
it('lets a member report a problem from any hub page with an optional sentence', async () => {
  const calls = stub('user');
  history.replaceState(null, '', '/comment-jouer');
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: 'Signaler un problème'}));
  fireEvent.change(await screen.findByLabelText('Que s’est-il passé ? (facultatif)'.replace('’', "'")), {target: {value: 'Je ne vois pas ma fiche.'}});
  fireEvent.click(screen.getByRole('button', {name: 'Envoyer'}));
  expect(await screen.findByText("Merci, c'est transmis. Signalement n° 43.")).toBeVisible();
  const sent = calls.find(c => c.path.endsWith('/reports'));
  expect(sent?.method).toBe('POST');
  expect(sent?.body).toMatchObject({screen: 'hub', text: 'Je ne vois pas ma fiche.', capture: 'data:image/jpeg;base64,/9j/4AAQ'});
  expect(sent?.body).toMatchObject({state: {viewport: {width: window.innerWidth, height: window.innerHeight}, browser: navigator.userAgent}});
  expect((sent?.body as {state: {events: {text: string}[]}}).state.events.at(-1)).toMatchObject({text: '/comment-jouer'});
  expect(sent?.body).not.toHaveProperty('session_id');
  expect((sent?.body as {state: object}).state).not.toHaveProperty('version');  // le hub donne la sienne
  expect(calls.some(c => c.path.includes('/admin/'))).toBe(false);
});
it('sends the report without the capture once it is unchecked (ME-18)', async () => {
  const calls = stub('user');
  history.replaceState(null, '', '/comment-jouer');
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: 'Signaler un problème'}));
  const box = await screen.findByRole('checkbox', {name: 'Joindre une capture de mon écran'});
  expect(box).toBeChecked();
  expect(screen.getByRole('img', {name: 'Capture qui sera jointe'})).toHaveAttribute('src', 'data:image/jpeg;base64,/9j/4AAQ');
  fireEvent.click(box);
  fireEvent.click(screen.getByRole('button', {name: 'Envoyer'}));
  expect(await screen.findByText("Merci, c'est transmis. Signalement n° 43.")).toBeVisible();
  const sent = calls.find(c => c.path.endsWith('/reports'));
  expect(sent?.body).not.toHaveProperty('capture');
  expect(sent?.body).toHaveProperty('state');
});
it('shows table opening and view switch times against their targets (ART-6, SA-10b)', async () => {
  stub('admin');
  history.replaceState(null, '', '/admin/sante');
  render(<App/>);
  const panel = await screen.findByRole('region', {name: 'Ouverture des tables et changements de vue'});
  expect(within(panel).getByRole('row', {name: 'Ouverture d’une table 3 2,5 s 4,1 s 3 s 1'})).toBeVisible();
  expect(within(panel).getByRole('row', {name: 'Changement de vue 0 — — 1 s 0'})).toBeVisible();
});
it('moderates the public library: the reports are read here, then warned or withdrawn', async () => {
  stub('admin'); const inner = globalThis.fetch as unknown as (path: string, options?: RequestInit) => Promise<Response>;
  const library: {path: string; body?: unknown}[] = [];
  let items = [{id: 'report/6f1c2d3e-0000-4000-8000-000000000001', universe_id: 'universe/aube', scenario_id: null, reporter: 'cora', reason: 'rights', comment: "Monde d'un éditeur", at: '2026-12-29T10:00:00.000Z', status: 'open', handled_by: null, publication: 'published'}];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    if (path.endsWith('/admin/library/reports')) return new Response(JSON.stringify({items}));
    if (path.includes('/admin/library/reports/') && options?.method === 'POST') {library.push({path, body: JSON.parse(String(options.body))}); items = []; return new Response('{"status":"withdrawn","codex_private":true}');}
    return inner(path, options);
  }));
  history.replaceState(null, '', '/admin/sante');
  render(<App/>);
  expect(await screen.findByText(/droits d'auteur · signalé par cora/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Retirer de la bibliothèque'}));
  await waitFor(() => expect(library).toEqual([{path: '/api/v1/admin/library/reports/6f1c2d3e-0000-4000-8000-000000000001/decision', body: {decision: 'withdraw', note: ''}}]));
  expect(await screen.findByText('Aucun signalement à traiter.')).toBeVisible();
});
// SA-12b : « Créer une tâche Paperclip » copie le texte du signalement puis ouvre Paperclip ; rien ne sort sans clic.
function outside() {
  const write = vi.fn(async (_text: string) => undefined), open = vi.fn();
  Object.defineProperty(navigator, 'clipboard', {value: {writeText: write}, configurable: true});
  vi.stubGlobal('open', open);
  return {write, open};
}
it('leaves the clipboard, new tabs and other origins alone until the admin clicks (SA-12b)', async () => {
  const {write, open} = outside(); const calls = stub('admin');
  history.replaceState(null, '', '/admin/sante');
  render(<App/>);
  expect(await screen.findByText(/n° 41 · alice/)).toBeVisible();
  expect(screen.getAllByRole('button', {name: 'Créer une tâche Paperclip'})).toHaveLength(2);
  expect(write).not.toHaveBeenCalled(); expect(open).not.toHaveBeenCalled();
  expect(calls.every(c => c.path.startsWith('/api/'))).toBe(true);
});
it('copies the four elements of the report without the capture nor the account name, then opens Paperclip (SA-12b)', async () => {
  const {write, open} = outside(); stub('admin');
  localStorage.setItem('hub-paperclip-url', 'https://paperclip.test/');
  history.replaceState(null, '', '/admin/sante');
  render(<App/>);
  fireEvent.click((await screen.findAllByRole('button', {name: 'Créer une tâche Paperclip'}))[0]);
  await waitFor(() => expect(write).toHaveBeenCalledTimes(1));
  const text = write.mock.calls[0][0];
  expect(text).toContain('Signalement n° 41');
  expect(text).toContain('Phrase du joueur : La carte ne s’affiche plus.');
  expect(text).toContain('- écran : 390 × 844'); expect(text).toContain('- version : 3f2c1ab');
  expect(text).toContain('503 service_unavailable'); expect(text).toContain('roll.result');
  expect(text).toContain(`Journaux : ${window.location.origin}/admin/sante?request_id=${REQUEST}`);
  expect(text).toContain('Capture : dans le hub (non jointe)');
  expect(text).not.toContain('alice'); expect(text).not.toContain('data:'); expect(text).not.toContain('/capture');
  expect(open).toHaveBeenCalledWith('https://paperclip.test/', '_blank', 'noopener');
  expect(await screen.findByText('Texte du signalement n° 41 copié.')).toBeVisible();
});
it('still opens Paperclip and says so when the browser has no clipboard, as on plain http (SA-12b)', async () => {
  const {open} = outside(); stub('admin');
  Reflect.deleteProperty(navigator, 'clipboard');
  localStorage.setItem('hub-paperclip-url', 'https://paperclip.test/');
  history.replaceState(null, '', '/admin/sante');
  render(<App/>);
  fireEvent.click((await screen.findAllByRole('button', {name: 'Créer une tâche Paperclip'}))[0]);
  expect(await screen.findByText(/Copie impossible/)).toBeVisible();
  expect(open).toHaveBeenCalledWith('https://paperclip.test/', '_blank', 'noopener');
});
it('asks for the Paperclip address once, refuses anything but http(s) and keeps the good one (SA-12b)', async () => {
  const {write, open} = outside(); stub('admin');
  history.replaceState(null, '', '/admin/sante');
  render(<App/>);
  fireEvent.click((await screen.findAllByRole('button', {name: 'Créer une tâche Paperclip'}))[1]);
  await waitFor(() => expect(write).toHaveBeenCalledTimes(1));
  expect(write.mock.calls[0][0]).toContain('Phrase du joueur : Sans phrase');
  expect(write.mock.calls[0][0]).not.toContain('Capture :');
  expect(open).not.toHaveBeenCalled();
  const input = await screen.findByLabelText('Adresse de Paperclip');
  fireEvent.change(input, {target: {value: 'javascript:alert(1)'}});
  fireEvent.click(screen.getByRole('button', {name: 'Enregistrer et ouvrir'}));
  expect(await screen.findByText('Adresse refusée : http ou https seulement.')).toBeVisible();
  expect(open).not.toHaveBeenCalled(); expect(localStorage.getItem('hub-paperclip-url')).toBeNull();
  fireEvent.change(input, {target: {value: 'https://paperclip.test/YVE'}});
  fireEvent.click(screen.getByRole('button', {name: 'Enregistrer et ouvrir'}));
  expect(open).toHaveBeenCalledWith('https://paperclip.test/YVE', '_blank', 'noopener');
  expect(localStorage.getItem('hub-paperclip-url')).toBe('https://paperclip.test/YVE');
});
it('applies the logs filters found in the page address (SA-12b)', async () => {
  const calls = stub('admin');
  history.replaceState(null, '', `/admin/sante?request_id=${REQUEST}&since=2026-12-06T09%3A58%3A40.000Z&autre=1`);
  render(<App/>);
  await waitFor(() => expect(calls.some(c => c.path.endsWith(`/admin/health/logs?request_id=${REQUEST}&since=2026-12-06T09%3A58%3A40.000Z`))).toBe(true));
  expect(calls.some(c => c.path.includes('autre'))).toBe(false);
  expect(await screen.findByRole('button', {name: 'Effacer les filtres'})).toBeVisible();
});
it('builds a task text that only holds the listed fields, even with a key or an account in the report (SA-12b)', () => {
  const text = taskText({number: 7, text: 'clé [redacted]', screen: 'player', at: '2026-12-06T10:00:00.000Z', session_id: 'session/1', request_id: null, capture: true, state: null,
    logs: {user: 'alice', session_id: 'session/1', since: '2026-12-06T09:58:00.000Z'}}, 'https://hub.test', 'écran du joueur');
  expect(text).toContain('Journaux : https://hub.test/admin/sante?session_id=session%2F1&since=2026-12-06T09%3A58%3A00.000Z');
  expect(text).not.toContain('alice'); expect(text).toContain('- non relevé');
  expect(paperclipAddress('javascript:alert(1)')).toBeNull(); expect(paperclipAddress('ftp://x.test')).toBeNull(); expect(paperclipAddress('pas une adresse')).toBeNull();
  expect(paperclipAddress(' http://paperclip.local:3100 ')).toBe('http://paperclip.local:3100/');
});
