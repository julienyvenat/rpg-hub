import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.useRealTimers(); vi.unstubAllGlobals(); history.replaceState(null, '', '/'); localStorage.clear();});
const REQUEST = 'b7c1a7e2-5f43-4a43-9a62-4e3a1f0b7c11';
const measure = {ts: '2026-12-06T10:00:00.000Z', ok: true, latency_ms: 12, version: '3f2c1ab', started_at: '2026-12-06T08:00:00.000Z', dependencies: {database: {status: 'ok', latency_ms: 1}},
  metrics: {connections: {active_sessions: 1, connections: 3, latency_ms_p50: 40, latency_ms_max: 90, sessions: [{session_id: 'session/6f1c', connections: 3, latency_ms_p50: 40}]}}};
const gm = {...measure, version: 'a1b2c3d', metrics: {ai_providers: [{provider: 'claude', kind: 'narration', session_id: null, calls: 12, errors: 1, slow: 0, relays: 0, last_error_at: null}]}};
const overview = {collector: 'ok', status: {level: 'orange', message: {fr: 'La table de jeu est lente en ce moment.', en: 'The game table is slow right now.'}, notice: null, computed_at: '2026-12-06T10:00:00.000Z', services: {}},
  services: [{service: 'rpg-table', level: 'orange', reason: 'temps de réponse lent', last_measure: measure}, {service: 'rpg-gm-agents', level: 'green', reason: 'normal', last_measure: gm}],
  backup: {at: '2026-12-06T03:00:00.000Z', ok: true, size_bytes: 5e6}, notice: null};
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
