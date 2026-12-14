import {render, screen, fireEvent, within} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); history.replaceState(null, '', '/');});
const KEY = 'sk-ant-api03-very-secret-XyZ9';
const USAGE = {currency: 'USD', limits: {session_usd: 5, month_usd: 20, default: true}, defaults: {session_usd: 5, month_usd: 20}, month: {period: '2026-12', spent_usd: 0, percent: 0}, games: [], alerts: [], unseen: 0};
it('saves a key, shows only its last 4 characters, tests, deletes it and accepts a request', async () => {
  let items: unknown[] = []; let status = 'requested';
  const calls: {path: string; method?: string; body?: unknown}[] = [];
  const request = () => ({items: [{id: 'provider-consent/11111111-1111-4111-8111-111111111111', status, scope: 'game', session_id: 'session/x', campaign_id: 'campaign/x', host: 'hote', name: 'Les Brumes', terms: [{mode: 'claude_api', model: 'claude-haiku-5-5'}], modes: ['claude_api'], missing: [], closed: false, requested_at: '2026-12-03T10:00:00Z', responded_at: null}], pending: status === 'requested' ? 1 : 0});
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({path, method: options?.method, body: options?.body ? JSON.parse(String(options.body)) : undefined});
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":{"id":"user/test","username":"alice","role":"user"},"csrf_token":"csrf"}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.includes('/me/ai-requests/')) {status = 'accepted'; return new Response(JSON.stringify(request()));}
    if (path.endsWith('/me/ai-requests')) return new Response(JSON.stringify(request()));
    if (path.endsWith('/me/ai-usage')) return new Response(JSON.stringify(USAGE));
    const row = {kind: 'claude_api', last4: 'XyZ9', media: false, updated_at: '2026-12-03T10:00:00Z', tested_at: null, test_result: null};
    if (path.endsWith('/me/ai-providers/claude_api') && options?.method === 'PUT') {items = [row]; return new Response(JSON.stringify(row));}
    if (path.endsWith('/test')) return new Response(JSON.stringify({...row, tested_at: '2026-12-03T10:01:00Z', test_result: 'no_credit'}));
    if (options?.method === 'DELETE') items = [];
    return new Response(JSON.stringify({items, keys_enabled: true, models: {claude_api: [], openrouter: [], claude_subscription: []}}));
  }));
  history.replaceState(null, '', '/profile/ai');
  render(<App/>);
  expect(await screen.findByRole('heading', {name: "Mes fournisseurs d'IA"})).toBeVisible();
  expect(await screen.findByLabelText("1 demande d'accord")).toBeVisible();
  const claude = screen.getByRole('heading', {name: 'Clé Claude API'}).closest('section')!;
  fireEvent.change(within(claude).getByLabelText('Nouvelle clé'), {target: {value: KEY}});
  fireEvent.click(within(claude).getByRole('button', {name: 'Enregistrer la clé'}));
  expect(await within(claude).findByLabelText('Fin de la clé Clé Claude API')).toHaveTextContent('••••XyZ9');
  expect(calls.find(c => c.method === 'PUT')?.body).toEqual({api_key: KEY});
  expect(document.body.innerHTML).not.toContain(KEY);
  fireEvent.click(within(claude).getByRole('button', {name: 'Tester'}));
  expect(await within(claude).findAllByText('Crédit épuisé')).not.toHaveLength(0);
  fireEvent.click(within(claude).getByRole('button', {name: 'Supprimer'}));
  expect(await within(claude).findByText('Aucune clé enregistrée.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Accepter pour toute la campagne'}));
  expect(await screen.findByRole('button', {name: 'Retirer mon accord'})).toBeVisible();
  expect(calls.find(c => c.path.includes('/me/ai-requests/'))?.body).toEqual({decision: 'accept', scope: 'campaign'});
});

it('shows the payer his caps, costs per game and session, and his 80 % alert', async () => {
  const calls: {path: string; method?: string; body?: unknown}[] = []; let unseen = 1;
  const usage = () => ({...USAGE, month: {period: '2026-12', spent_usd: 4.2, percent: 21}, unseen,
    games: [{campaign_id: 'campaign/x', name: 'Les Brumes', spent_usd: 4.2, input_tokens: 120000, output_tokens: 9000, cache_read_tokens: 0, cache_write_tokens: 0,
      sessions: [{session_id: 'session/x', name: 'Les Brumes', state: 'running', first_call_at: '2026-12-03T20:00:00Z', calls: 40, spent_usd: 4.2, percent: 84, input_tokens: 120000, output_tokens: 9000, cache_read_tokens: 0, cache_write_tokens: 0}]}],
    alerts: [{id: 'provider-alert/1', scope: 'session', period: 'session/x', threshold: 80, name: 'Les Brumes', spent_usd: 4.2, cap_usd: 5, created_at: '2026-12-03T21:00:00Z', seen: unseen === 0}]});
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({path, method: options?.method, body: options?.body ? JSON.parse(String(options.body)) : undefined});
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":{"id":"user/test","username":"alice","role":"user"},"csrf_token":"csrf"}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.endsWith('/me/ai-requests')) return new Response(JSON.stringify({items: [], pending: 0, alerts: unseen}));
    if (path.endsWith('/me/ai-alerts/seen')) {unseen = 0; return new Response(JSON.stringify(usage()));}
    if (path.endsWith('/me/ai-limits')) return new Response(JSON.stringify({...usage(), limits: {session_usd: 2.5, month_usd: 12, default: false}}));
    if (path.endsWith('/me/ai-usage')) return new Response(JSON.stringify(usage()));
    return new Response(JSON.stringify({items: [], keys_enabled: true, models: {claude_api: [], openrouter: [], claude_subscription: []}}));
  }));
  history.replaceState(null, '', '/profile/ai');
  render(<App/>);
  expect(await screen.findByLabelText('1 alerte de plafond')).toBeVisible();
  const costs = (await screen.findByRole('heading', {name: 'Mes plafonds et mes coûts'})).closest('section')!;
  expect(await within(costs).findByRole('alert')).toHaveTextContent('80 % de votre plafond de séance (« Les Brumes ») atteint : 4,20 $ sur 5,00 $');
  expect(within(costs).getByRole('cell', {name: '4,20 $ (84 % du plafond)'})).toBeVisible();
  expect(within(costs).getByRole('cell', {name: /^120.000 \/ 9.000$/})).toBeVisible();
  expect(calls.some(c => c.path.endsWith('/me/ai-alerts/seen') && c.method === 'POST')).toBe(true);
  await vi.waitFor(() => expect(screen.queryByLabelText('1 alerte de plafond')).toBeNull());  // badge relu aussitôt
  fireEvent.change(within(costs).getByLabelText('Plafond par séance ($)'), {target: {value: '2,5'}});
  fireEvent.change(within(costs).getByLabelText('Plafond par mois ($)'), {target: {value: '12'}});
  fireEvent.click(within(costs).getByRole('button', {name: 'Enregistrer mes plafonds'}));
  await vi.waitFor(() => expect(calls.some(c => c.path.endsWith('/me/ai-limits'))).toBe(true));
  expect(calls.find(c => c.path.endsWith('/me/ai-limits'))?.body).toEqual({session_usd: 2.5, month_usd: 12});
});
