import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); history.replaceState(null, '', '/');});
const me = '{"user":{"id":"user/alice","username":"alice","role":"user"},"csrf_token":"csrf"}';
const lobby = (over: Record<string, unknown> = {}) => JSON.stringify({session_id: 'session/11111111-1111-1111-1111-111111111111', campaign_id: 'campaign/c', name: 'La crypte', state: 'open', gm_type: 'ai', universe_ref: 'codex:universe/demo', scenario: {id: 'codex:scenario/crypte', name: 'La crypte'}, expected_players: 2, players: [{user_id: 'user/bob', username: 'bob', status: 'ready', character_ref: 'characters:character/b', private_audio: true}, {user_id: 'user/eve', username: 'eve', status: 'joining', character_ref: null, private_audio: false}], table: {status: 'failed', table_ready: true, ai_gm: 'failed', error_code: 'gm_unavailable', tv_code: 'K7P2QX', tv_url: 'https://table.test/tv'}, can_start: true, join_url: 'https://hub.test/join/tok', qr_url: '/api/v1/games/x/qr.svg', table_url: null, ...over});
function stub(routes: (path: string, options?: RequestInit) => string | undefined) {
  const calls: {path: string; options?: RequestInit}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({path, options});
    if (path.endsWith('/auth/me?optional=true')) return new Response(me);
    if (path.endsWith('/ui/config')) return new Response('{"characters":"https://characters.test","codex":"https://codex.test","rules":"https://rules.test"}');
    return new Response(routes(path, options) ?? '{}');
  }));
  return calls;
}
it('launches a game in 4 steps and lands in the host lobby', async () => {
  history.replaceState(null, '', '/play/new');
  const calls = stub((path, options) => {
    if (path.endsWith('/games/universes')) return '{"items":[{"id":"codex:universe/demo","name":"Démo","edition_id":"dnd5e-srd-5.2.1"}]}';
    if (path.includes('/games/scenarios')) return '{"items":[{"id":"codex:scenario/crypte","name":"La crypte","summary":"Une nuit"}]}';
    if (path.endsWith('/games') && options?.method === 'POST') return lobby();
    if (path.includes('/games/1111')) return lobby();
  });
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: /Démo/}));
  fireEvent.click(await screen.findByRole('button', {name: /La crypte/}));
  fireEvent.click(await screen.findByRole('button', {name: /MJ IA/}));
  fireEvent.change(screen.getByLabelText('Nombre de joueurs attendus'), {target: {value: '2'}});
  // H-7 : réglages de la partie dès le lancement.
  fireEvent.change(screen.getByLabelText('Délai de retour au scénario (minutes de jeu)'), {target: {value: '20'}});
  fireEvent.click(screen.getByLabelText('Aide du joueur (Claude) activée pour tous'));
  fireEvent.click(screen.getByRole('button', {name: 'Démarrer la partie'}));
  await screen.findByText("Salon de l'hôte");
  const body = JSON.parse(String(calls.find(c => c.path.endsWith('/games') && c.options?.method === 'POST')?.options?.body));
  expect(body).toMatchObject({universe_ref: 'codex:universe/demo', edition_id: 'dnd5e-srd-5.2.1', scenario: {id: 'codex:scenario/crypte'}, gm_type: 'ai', expected_players: 2, universe_version: 'base', return_delay_minutes: 20, player_assistance: false});
  expect(screen.queryByLabelText('Univers de la campagne')).toBeNull();
});
it('continues the universe version of a previous campaign (MC-13)', async () => {
  history.replaceState(null, '', '/play/new');
  const calls = stub((path, options) => {
    if (path.endsWith('/games/universes')) return '{"items":[{"id":"codex:universe/demo","name":"Démo","edition_id":"dnd5e-srd-5.2.1"}]}';
    if (path.includes('/games/scenarios')) return '{"items":[]}';
    if (path.includes('/games/universe-versions')) return '{"items":[{"id":"base","name":null,"kind":"base"},{"id":"campaign/22222222-2222-2222-2222-222222222222","name":"Les Brumes","kind":"campaign"}]}';
    if (path.endsWith('/games') && options?.method === 'POST') return lobby();
    if (path.includes('/games/1111')) return lobby();
  });
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: /Démo/}));
  fireEvent.click(await screen.findByRole('button', {name: /Partie libre/}));
  fireEvent.click(await screen.findByRole('button', {name: /MJ humain/}));
  const select = await screen.findByLabelText('Univers de la campagne');
  expect(calls.some(c => c.path.includes('/games/universe-versions?universe_ref=codex%3Auniverse%2Fdemo&edition_id=dnd5e-srd-5.2.1'))).toBe(true);
  fireEvent.change(select, {target: {value: 'campaign/22222222-2222-2222-2222-222222222222'}});
  fireEvent.click(screen.getByRole('button', {name: 'Démarrer la partie'}));
  await screen.findByText("Salon de l'hôte");
  const body = JSON.parse(String(calls.find(c => c.path.endsWith('/games') && c.options?.method === 'POST')?.options?.body));
  expect(body).toMatchObject({gm_type: 'human', universe_version: 'campaign/22222222-2222-2222-2222-222222222222'});
});
it('shows invitation, TV code, player status and retries the preparation', async () => {
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111');
  const calls = stub(path => path.includes('/games/1111') ? lobby() : undefined);
  render(<App/>);
  expect(await screen.findByLabelText('Code TV')).toHaveTextContent('K7P2QX');
  expect(screen.getByAltText("QR code du lien d'invitation")).toHaveAttribute('src', '/api/v1/games/x/qr.svg');
  expect(screen.getByDisplayValue('https://hub.test/join/tok')).toBeVisible();
  expect(screen.getByText('Table prête')).toBeVisible();
  expect(screen.getByText('MJ IA non branché')).toBeVisible();
  expect(screen.getByText('Prêt')).toBeVisible(); expect(screen.getByText('En cours')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Réessayer'}));
  await waitFor(() => expect(calls.some(c => c.path.endsWith('/prepare') && c.options?.method === 'POST')).toBe(true));
  fireEvent.click(screen.getByRole('button', {name: 'Démarrer la partie'}));
  await waitFor(() => expect(calls.some(c => c.path.endsWith('/start') && c.options?.method === 'POST')).toBe(true));
});
it('joins through the link then picks a pregen and private audio on one screen', async () => {
  history.replaceState(null, '', '/join/abcdefghijklmnopqrstuvwx');
  const seat = {session_id: 'session/11111111-1111-1111-1111-111111111111', name: 'La crypte', state: 'open', gm_type: 'ai', universe_ref: 'codex:universe/demo', scenario: null, status: 'joining', character_ref: null, private_audio: false, characters: [], characters_unavailable: false, pregens: [{id: 'guerriere-naine', name: 'Brunhild', label: 'Guerrière naine', pitch: 'Solide'}], create_url: 'https://characters.test/', table_url: null};
  const calls = stub((path, options) => {
    if (path.endsWith('/join')) return '{"session_id":"session/11111111-1111-1111-1111-111111111111"}';
    if (path.endsWith('/seat') && options?.method === 'PUT') return JSON.stringify({...seat, status: 'ready', character_ref: 'characters:character/x', private_audio: true});
    if (path.endsWith('/seat')) return JSON.stringify(seat);
  });
  render(<App/>);
  await screen.findByText('Rejoindre la partie');
  expect(JSON.parse(String(calls.find(c => c.path.endsWith('/join'))?.options?.body))).toEqual({token: 'abcdefghijklmnopqrstuvwx'});
  expect(screen.getByRole('link', {name: /Créer un nouveau personnage/})).toHaveAttribute('href', 'https://characters.test/');
  fireEvent.click(screen.getByLabelText(/Recevoir l'audio privé/));
  fireEvent.click(screen.getByRole('button', {name: 'Je suis prêt'}));
  await waitFor(() => expect(calls.some(c => c.options?.method === 'PUT')).toBe(true));
  expect(JSON.parse(String(calls.find(c => c.options?.method === 'PUT')?.options?.body))).toEqual({character_ref: null, pregen: 'guerriere-naine', private_audio: true});
});
it('warns the host anonymously when a scenario theme crosses a player line, checks again for the same group only', async () => {
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111');
  let check = {status: 'waiting', warnings: [] as unknown[], complete: false, stale: false};
  const calls = stub(path => path.endsWith('/limits-check') ? JSON.stringify(check) : path.includes('/games/1111') ? lobby() : undefined);
  const runs = () => calls.filter(c => c.path.endsWith('/limits-check') && c.options?.method === 'POST').length;
  render(<App/>);
  expect(await screen.findByText(/Quand tous les joueurs sont là/)).toBeVisible();
  expect(runs()).toBe(0);  // jamais lancé tout seul pendant que les joueurs arrivent
  check = {status: 'checked', warnings: [{theme: 'torture', label: 'Torture'}], complete: true, stale: false};
  fireEvent.click(screen.getByRole('button', {name: 'Comparer les limites'}));
  expect(await screen.findByText('Un joueur a une ligne sur ce thème :')).toBeVisible();
  expect(screen.getByText('Torture')).toBeVisible();
  expect(screen.getByText(/Le nom du joueur n'est jamais donné/)).toBeVisible();
  // Le groupe a changé : le hub garde l'ancien verdict, le salon ne propose plus de le refaire.
  check = {...check, stale: true};
  fireEvent.click(screen.getByRole('button', {name: 'Vérifier de nouveau'}));
  expect(await screen.findByText(/Le groupe a changé depuis ce contrôle/)).toBeVisible();
  expect(screen.queryByRole('button', {name: 'Vérifier de nouveau'})).toBeNull();
  expect(runs()).toBe(2);
});
it('checks the limits at start when the host did not, never as players join', async () => {
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111');
  let players: unknown[] = []; let state = 'open'; let check = {status: 'waiting', warnings: [] as unknown[], complete: false};
  const calls = stub(path => path.endsWith('/limits-check') ? JSON.stringify(check) : path.includes('/games/1111') ? lobby({players, state}) : undefined);
  const runs = () => calls.filter(c => c.path.endsWith('/limits-check') && c.options?.method === 'POST').length;
  render(<App/>);
  expect(await screen.findByText(/Quand tous les joueurs sont là/)).toBeVisible();
  // Un joueur rejoint (le salon se relit, ici via « Réessayer ») : aucun contrôle.
  players = [{user_id: 'user/bob', username: 'bob', status: 'joining', character_ref: null, private_audio: false}];
  fireEvent.click(screen.getByRole('button', {name: 'Réessayer'}));
  expect(await screen.findByText('bob')).toBeVisible();
  expect(runs()).toBe(0);
  // La partie démarre : le contrôle est lancé sur tout le groupe.
  state = 'running'; check = {status: 'unavailable', warnings: [], complete: false};
  fireEvent.click(screen.getByRole('button', {name: 'Réessayer'}));
  expect(await screen.findByText(/n'a pas pu être fait/)).toBeVisible();
  expect(runs()).toBe(1);
});
