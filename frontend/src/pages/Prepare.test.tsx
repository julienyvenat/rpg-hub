import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import App from '../App';
beforeEach(() => localStorage.setItem('hub-lang', 'fr'));
afterEach(() => {vi.unstubAllGlobals(); localStorage.clear(); sessionStorage.clear(); history.replaceState(null, '', '/');});
const me = '{"user":{"id":"user/alice","username":"alice","role":"user"},"csrf_token":"csrf"}';
const SESSION = 'session/11111111-1111-1111-1111-111111111111';
const progress = (over: Record<string, unknown> = {}) => ({accounts: {done: 0, expected: 2}, characters: {done: 0, expected: 2}, present: 0, provider: {required: false, accepted: true}, all_ready: false, can_launch: false, ...over});
const game = (over: Record<string, unknown> = {}) => ({session_id: SESSION, name: 'La crypte', state: 'open', gm_type: 'human', players: [], progress: progress(), join_url: 'https://hub.test/join/tok', qr_url: '/api/v1/games/x/qr.svg', table_url: null, ...over});
const initial = (over: Record<string, unknown> = {}) => ({status: 'active', step: 'universe', universe_source: null, universe_ref: null, edition_id: null, scenario: null, gm_type: null, ai: null, expected_players: 4, session_id: null, demo: null, game: null, ...over});
/** Un hub simulé qui garde la progression de l'assistant, comme le vrai : les étapes s'enchaînent d'une requête à l'autre. */
function hub(start: Record<string, unknown>, providers = '{"items":[],"keys_enabled":true,"models":{}}', gameOver: () => Record<string, unknown> = () => ({})) {
  let state = start; const calls: {path: string; options?: RequestInit}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({path, options}); const body = options?.body ? JSON.parse(String(options.body)) : {};
    if (path.endsWith('/auth/me?optional=true')) return new Response(me);
    if (path.endsWith('/ui/config')) return new Response('{"characters":"https://c.test","codex":"https://x.test","rules":"https://r.test"}');
    if (path.includes('/campaigns?')) return new Response('{"items":[],"total":0,"limit":20,"offset":0}');
    if (path.endsWith('/games/universes')) return new Response('{"items":[{"id":"codex:universe/phare","name":"Le Phare","edition_id":"dnd5e-srd-5.2.1"}]}');
    if (path.includes('/games/scenarios')) return new Response('{"items":[{"id":"codex:scenario/brumes","name":"Les Brumes","summary":"Une nuit"}]}');
    if (path.endsWith('/games/ai-models')) return new Response('{"items":{"claude_api":[{"id":"claude-haiku-5-5","name":"Claude Haiku 5.5","session_usd":"0.25"}],"openrouter":[],"claude_subscription":[]}}');
    if (path.endsWith('/me/ai-providers')) return new Response(providers);
    if (path.endsWith('/onboarding/game')) state = {...state, step: 'invites', session_id: SESSION, game: game({gm_type: state.gm_type, ...gameOver()})};
    else if (path.endsWith('/onboarding/launch')) state = {...state, status: 'done', game: {...(state.game as object), state: 'running'}};
    else if (path.endsWith('/onboarding') && options?.method === 'PUT') {
      const {universe_source, ...rest} = body; state = {...state, ...rest, ...(universe_source === 'demo' ? {universe_ref: 'codex:universe/demo', edition_id: 'dnd5e-srd-5.2.1', scenario: (state.demo as {scenario: object}).scenario} : {})};
    } else if (path.endsWith('/onboarding')) return new Response(JSON.stringify(state));
    else return new Response('{"items":[],"total":0,"limit":200,"offset":0}');
    return new Response(JSON.stringify(state));
  }));
  return {calls, set: (next: Record<string, unknown>) => {state = next;}};
}
const sent = (calls: {path: string; options?: RequestInit}[], suffix: string, method = 'PUT') => calls.filter(c => c.path.endsWith(suffix) && c.options?.method === method).map(c => JSON.parse(String(c.options?.body)));
it('walks the four steps for a human GM: universe, scenario, GM, invitations', async () => {
  history.replaceState(null, '', '/prepare');
  const {calls} = hub(initial());
  render(<App/>);
  expect(await screen.findByText('Étape 2 sur 4 · Univers et scénario')).toBeVisible();
  expect(screen.getByText(/Ton compte est créé : tu es connecté en tant que alice/)).toBeVisible();
  expect(screen.queryByRole('button', {name: /Démo prête à jouer/})).toBeNull();  // PRS-2 : pas de scénario de démo, pas d'option
  expect(screen.getByRole('link', {name: /Créer un univers par chat/})).toHaveAttribute('href', '/profile/universes');
  fireEvent.click(await screen.findByRole('button', {name: /Le Phare/}));
  fireEvent.click(await screen.findByRole('button', {name: /Les Brumes/}));
  expect(await screen.findByText('Étape 3 sur 4 · Maître de jeu')).toBeVisible();
  expect(sent(calls, '/onboarding')[0]).toMatchObject({step: 'gm', universe_source: 'existing', universe_ref: 'codex:universe/phare', edition_id: 'dnd5e-srd-5.2.1', scenario: {id: 'codex:scenario/brumes', name: 'Les Brumes'}});
  fireEvent.click(screen.getByRole('button', {name: /MJ humain/}));
  fireEvent.change(screen.getByLabelText('Nombre de joueurs attendus'), {target: {value: '2'}});
  fireEvent.click(screen.getByRole('button', {name: 'Créer la partie et les invitations'}));
  expect(await screen.findByText('Étape 4 sur 4 · Invitations et personnages')).toBeVisible();
  expect(sent(calls, '/onboarding')[1]).toEqual({gm_type: 'human', expected_players: 2});
  expect(screen.getByDisplayValue('https://hub.test/join/tok')).toBeVisible();
  expect(screen.getByAltText("QR code du lien d'invitation")).toBeVisible();
});
it('offers the demo only when the server says it exists, and picks it in one click', async () => {
  history.replaceState(null, '', '/prepare');
  const demo = {universe_ref: 'codex:universe/demo', edition_id: 'dnd5e-srd-5.2.1', scenario: {id: 'codex:scenario/demo', name: 'La démo de 30 minutes'}};
  const {calls} = hub(initial({demo}));
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: /Démo prête à jouer/}));
  expect(await screen.findByText('Étape 3 sur 4 · Maître de jeu')).toBeVisible();
  expect(sent(calls, '/onboarding')[0]).toEqual({step: 'gm', universe_source: 'demo'});
});
it('links to "Mes fournisseurs d\'IA" when the AI GM has no provider, then picks a registered one', async () => {
  history.replaceState(null, '', '/prepare');
  const state = initial({step: 'gm', universe_ref: 'codex:universe/phare', edition_id: 'dnd5e-srd-5.2.1'});
  hub(state);
  const first = render(<App/>);
  expect(await screen.findByRole('link', {name: "Ouvrir « Mes fournisseurs d'IA »"})).toHaveAttribute('href', '/profile/ai');
  first.unmount();
  const {calls} = hub(state, '{"items":[{"kind":"claude_api","last4":"abcd","media":false,"updated_at":"2026-12-01T10:00:00Z","tested_at":null,"test_result":null}],"keys_enabled":true,"models":{}}', () => ({gm_type: 'ai', progress: progress({provider: {required: true, accepted: false}})}));
  render(<App/>);
  expect(await screen.findByLabelText('Le MJ IA tourne avec')).toHaveValue('claude_api');
  expect(await screen.findByRole('option', {name: /Claude Haiku 5.5 · environ 0.25 \$ par séance/})).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: 'Créer la partie et les invitations'}));
  await screen.findByText('Étape 4 sur 4 · Invitations et personnages');
  expect(sent(calls, '/onboarding')[0]).toEqual({gm_type: 'ai', expected_players: 4, ai: {mode: 'claude_api', model: 'claude-haiku-5-5'}});
  expect(screen.getByText("Fournisseur du MJ IA : en attente de l'accord")).toBeVisible();
});
it('shows the progress bar and lights « Lancer la partie » only when everything is ready', async () => {
  history.replaceState(null, '', '/prepare');
  const players = [{user_id: 'user/bob', username: 'bob', status: 'ready', character_ref: 'characters:character/b'}, {user_id: 'user/eve', username: 'eve', status: 'joining', character_ref: null}];
  const partial = game({players, progress: progress({accounts: {done: 2, expected: 2}, characters: {done: 1, expected: 2}, present: 1, can_launch: true})});
  const {calls, set} = hub(initial({step: 'invites', session_id: SESSION, gm_type: 'human', game: partial}));
  render(<App/>);
  expect(await screen.findByText('1 joueur sur 2 a son personnage')).toBeVisible();
  expect(screen.getByText('2 joueurs sur 2 ont leur compte')).toBeVisible();
  expect(screen.getByRole('button', {name: 'Lancer la partie'})).toBeDisabled();
  // L'hôte peut lancer quand même avec les présents.
  const anyway = screen.getByRole('button', {name: 'Lancer quand même avec les présents (1)'}); expect(anyway).toBeEnabled();
  // Tout le monde a son personnage : le bouton principal s'allume au prochain relevé du hub (toutes les 5 s).
  set(initial({step: 'invites', session_id: SESSION, gm_type: 'human', game: game({players: players.map(p => ({...p, status: 'ready', character_ref: 'characters:character/x'})), progress: progress({accounts: {done: 2, expected: 2}, characters: {done: 2, expected: 2}, present: 2, all_ready: true, can_launch: true})})}));
  await waitFor(() => expect(screen.getByRole('button', {name: 'Lancer la partie'})).toBeEnabled(), {timeout: 8000});
  expect(screen.queryByRole('button', {name: /Lancer quand même/})).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: 'Lancer la partie'}));
  await waitFor(() => expect(sent(calls, '/onboarding/launch', 'POST')[0]).toEqual({anyway: false}));
}, 15000);
it('launches anyway with those present', async () => {
  history.replaceState(null, '', '/prepare');
  const partial = game({players: [{user_id: 'user/bob', username: 'bob', status: 'ready', character_ref: 'c'}], progress: progress({accounts: {done: 1, expected: 2}, characters: {done: 1, expected: 2}, present: 1, can_launch: true})});
  const {calls} = hub(initial({step: 'invites', session_id: SESSION, gm_type: 'human', game: partial}));
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: 'Lancer quand même avec les présents (1)'}));
  await waitFor(() => expect(sent(calls, '/onboarding/launch', 'POST')[0]).toEqual({anyway: true}));
});
it('speaks English when asked, and the dashboard resumes an unfinished assistant once per session', async () => {
  localStorage.setItem('hub-lang', 'en'); history.replaceState(null, '', '/dashboard');
  hub(initial({step: 'gm'}));
  render(<App/>);
  expect(await screen.findByText('Step 3 of 4 · Game master')).toBeVisible();  // PRS-1 : l'assistant s'ouvre depuis le tableau de bord
  expect(sessionStorage.getItem('prepare-offered')).toBe('1');
  fireEvent.click(screen.getByRole('button', {name: 'Français'}));
  expect(await screen.findByText('Étape 3 sur 4 · Maître de jeu')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'English'}));
  fireEvent.click(screen.getByRole('link', {name: 'Leave for later'}));
  expect(await screen.findByRole('heading', {name: 'Bonjour, alice.'})).toBeVisible();  // pas de nouvelle redirection
  expect(screen.getByRole('link', {name: 'Resume "Prepare your first game"'})).toHaveAttribute('href', '/prepare');
});
it('offers to pause the game the human GM already runs, then launches (ART-10)', async () => {
  history.replaceState(null, '', '/prepare');
  const partial = game({players: [{user_id: 'user/bob', username: 'bob', status: 'ready', character_ref: 'c'}], progress: progress({accounts: {done: 1, expected: 2}, characters: {done: 1, expected: 2}, present: 1, can_launch: true})});
  hub(initial({step: 'invites', session_id: SESSION, gm_type: 'human', game: partial}));
  let paused = false; const calls: string[] = [];
  const base = globalThis.fetch as unknown as (path: string, options?: RequestInit) => Promise<Response>;
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    if (options?.method === 'POST') calls.push(path);
    if (path.endsWith('/onboarding/launch') && !paused) return new Response(JSON.stringify({error: {code: 'conflict', details: [{code: 'gm_game_active', session_id: 'session/99999999-9999-9999-9999-999999999999', name: 'Les Brumes'}]}}), {status: 409});
    if (path.endsWith('/99999999-9999-9999-9999-999999999999/pause')) {paused = true; return new Response('{"paused":true}');}
    return base(path, options);
  }));
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: 'Lancer quand même avec les présents (1)'}));
  expect(await screen.findByText(/Tu mènes déjà « Les Brumes »/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Mettre « Les Brumes » en pause et lancer celle-ci'}));
  await waitFor(() => expect(calls.map(p => p.replace(/^.*\/v1/, ''))).toEqual(['/onboarding/launch', '/games/99999999-9999-9999-9999-999999999999/pause', '/onboarding/launch']));
});
