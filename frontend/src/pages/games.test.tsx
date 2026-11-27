import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); history.replaceState(null, '', '/');});
const back = encodeURIComponent('https://hub.test/games/11111111-1111-1111-1111-111111111111/seat');
const create = {step_by_step_url: 'https://characters.test/characters/new?campaign_ref=campaign%2Fc&return_to='+back, describe_url: 'https://characters.test/characters/describe?campaign_ref=campaign%2Fc&return_to='+back};
const me = '{"user":{"id":"user/alice","username":"alice","role":"user"},"csrf_token":"csrf"}';
const lobby = (over: Record<string, unknown> = {}) => JSON.stringify({session_id: 'session/11111111-1111-1111-1111-111111111111', campaign_id: 'campaign/c', name: 'La crypte', state: 'open', gm_type: 'ai', universe_ref: 'codex:universe/demo', scenario: {id: 'codex:scenario/crypte', name: 'La crypte'}, expected_players: 2, players: [{user_id: 'user/bob', username: 'bob', status: 'ready', character_ref: 'characters:character/b', private_audio: true}, {user_id: 'user/eve', username: 'eve', status: 'joining', character_ref: null, private_audio: false}], table: {status: 'failed', table_ready: true, ai_gm: 'failed', error_code: 'gm_unavailable', tv_url: 'https://table.test/tv'}, can_start: true, join_url: 'https://hub.test/join/tok', qr_url: '/api/v1/games/x/qr.svg', table_url: null, tvs: [], tvs_unavailable: false, ...over});
function stub(routes: (path: string, options?: RequestInit) => string | Response | undefined) {
  const calls: {path: string; options?: RequestInit}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({path, options});
    if (path.endsWith('/auth/me?optional=true')) return new Response(me);
    if (path.endsWith('/ui/config')) return new Response('{"characters":"https://characters.test","codex":"https://codex.test","rules":"https://rules.test"}');
    const result = routes(path, options); return result instanceof Response ? result : new Response(result ?? '{}');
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
  fireEvent.click(screen.getByRole('button', {name: 'Démarrer la partie'}));
  await screen.findByText("Salon de l'hôte");
  const body = JSON.parse(String(calls.find(c => c.path.endsWith('/games') && c.options?.method === 'POST')?.options?.body));
  expect(body).toMatchObject({universe_ref: 'codex:universe/demo', edition_id: 'dnd5e-srd-5.2.1', scenario: {id: 'codex:scenario/crypte'}, gm_type: 'ai', expected_players: 2, universe_version: 'base'});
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
it('shows invitation, TV block, player status and retries the preparation', async () => {
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111');
  const calls = stub(path => path.includes('/games/1111') ? lobby() : undefined);
  render(<App/>);
  expect(await screen.findByRole('link', {name: 'https://table.test/tv'})).toHaveAttribute('href', 'https://table.test/tv');
  expect(screen.getByText('Aucune télé rattachée.')).toBeVisible(); expect(screen.queryByLabelText('Code TV')).toBeNull();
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
  const seat = {session_id: 'session/11111111-1111-1111-1111-111111111111', name: 'La crypte', state: 'open', gm_type: 'ai', universe_ref: 'codex:universe/demo', scenario: null, status: 'joining', character_ref: null, private_audio: false, characters: [], characters_unavailable: false, sheet_mode: 'rules', pregens: [{id: 'guerriere-naine', name: 'Brunhild', label: 'Guerrière naine', summary: 'Solide', class_ref: 'class/fighter', species_ref: 'species/dwarf', background_ref: 'background/soldier', has_portrait: false}], create, table_url: null};
  const calls = stub((path, options) => {
    if (path.endsWith('/join')) return '{"session_id":"session/11111111-1111-1111-1111-111111111111"}';
    if (path.endsWith('/seat') && options?.method === 'PUT') return JSON.stringify({...seat, status: 'ready', character_ref: 'characters:character/x', private_audio: true});
    if (path.endsWith('/seat')) return JSON.stringify(seat);
  });
  render(<App/>);
  await screen.findByText('Rejoindre la partie');
  expect(JSON.parse(String(calls.find(c => c.path.endsWith('/join'))?.options?.body))).toEqual({token: 'abcdefghijklmnopqrstuvwx'});
  expect(screen.getByRole('link', {name: 'Pas à pas'})).toHaveAttribute('href', create.step_by_step_url);
  expect(screen.getByRole('link', {name: 'Décris ton personnage'})).toHaveAttribute('href', create.describe_url);
  expect(screen.getByText(/Prêt-à-jouer : Brunhild, Guerrière naine/)).toBeVisible();
  fireEvent.click(screen.getByLabelText(/Recevoir l'audio privé/));
  fireEvent.click(screen.getByRole('button', {name: 'Je suis prêt'}));
  await waitFor(() => expect(calls.some(c => c.options?.method === 'PUT')).toBe(true));
  expect(JSON.parse(String(calls.find(c => c.options?.method === 'PUT')?.options?.body))).toEqual({character_ref: null, pregen: 'guerriere-naine', private_audio: true});
});
it('attaches a TV by its code, explains an unknown code and detaches it', async () => {
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111');
  let tvs: unknown[] = [];
  const calls = stub((path, options) => {
    if (path.endsWith('/tv') && options?.method === 'POST') {
      if (JSON.parse(String(options.body)).code !== '4F7K') return new Response('{"error":{"code":"validation_error","details":[{"code":"tv_code_unknown"}]}}', {status: 422});
      tvs = [{id: 'tv-1', paired_at: '2026-11-27T20:00:00Z', last_seen_at: null}];
    }
    if (path.includes('/tv/tv-1') && options?.method === 'DELETE') tvs = [];
    if (path.includes('/games/1111')) return lobby({tvs});
  });
  render(<App/>);
  const input = await screen.findByLabelText('Code affiché sur la télé');
  fireEvent.change(input, {target: {value: 'zz zz'}}); fireEvent.click(screen.getByRole('button', {name: 'Connecter'}));
  expect(await screen.findByText('Code inconnu ou expiré : vérifiez le code affiché sur la télé.')).toBeVisible();
  fireEvent.change(input, {target: {value: ' 4f 7k'}}); fireEvent.click(screen.getByRole('button', {name: 'Connecter'}));
  expect(await screen.findByText('Télé 1')).toBeVisible();
  expect(JSON.parse(String(calls.filter(c => c.path.endsWith('/tv')).at(-1)?.options?.body))).toEqual({code: '4F7K'});
  fireEvent.click(screen.getByRole('button', {name: 'Détacher'}));
  expect(await screen.findByText('Aucune télé rattachée.')).toBeVisible();
  expect(calls.some(c => c.path.endsWith('/games/11111111-1111-1111-1111-111111111111/tv/tv-1') && c.options?.method === 'DELETE')).toBe(true);
});
it('the TV QR page attaches the TV to the only hosted game, or lets the host choose', async () => {
  history.replaceState(null, '', '/tv/4f7k');
  let items = [{session_id: 'session/11111111-1111-1111-1111-111111111111', name: 'La crypte', state: 'open'}];
  const calls = stub(path => path.endsWith('/games?role=host') ? JSON.stringify({items}) : path.includes('/games/1111') ? lobby() : undefined);
  const view = render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: 'Rattacher la télé à « La crypte »'}));
  await screen.findByText("Salon de l'hôte");
  expect(history.state && location.pathname).toBe('/games/11111111-1111-1111-1111-111111111111');
  expect(JSON.parse(String(calls.find(c => c.path.endsWith('/games/11111111-1111-1111-1111-111111111111/tv'))?.options?.body))).toEqual({code: '4F7K'});
  view.unmount(); history.replaceState(null, '', '/tv/4F7K');
  items = [...items, {session_id: 'session/22222222-2222-2222-2222-222222222222', name: 'Le phare', state: 'running'}];
  render(<App/>);
  const attach = await screen.findByRole('button', {name: 'Rattacher la télé'});
  expect(attach).toBeDisabled(); fireEvent.click(screen.getByLabelText(/Le phare/)); fireEvent.click(attach);
  await waitFor(() => expect(calls.some(c => c.path.endsWith('/games/22222222-2222-2222-2222-222222222222/tv') && c.options?.method === 'POST')).toBe(true));
});
it('sends a logged-out visitor of the TV QR page to the login, then back', async () => {
  history.replaceState(null, '', '/tv/4F7K');
  vi.stubGlobal('fetch', vi.fn(async (path: string) => new Response(path.endsWith('/auth/me?optional=true') ? '{"user":null,"csrf_token":null}' : '{}')));
  render(<App/>);
  await screen.findByRole('heading', {name: 'Retrouvez votre table.'});
  expect(location.pathname + location.search).toBe('/login?next=%2Ftv%2F4F7K');
});
it('preselects the character created in rpg-characters on return, and shows scenario pregens', async () => {
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111/seat?character=characters%3Acharacter%2Fnew');
  const seat = {session_id: 'session/11111111-1111-1111-1111-111111111111', name: 'La crypte', state: 'open', gm_type: 'ai', universe_ref: 'codex:universe/demo', scenario: {id: 'codex:scenario/crypte', name: 'La crypte'}, status: 'ready', character_ref: 'characters:character/old', private_audio: false,
    characters: [{ref: 'characters:character/old', name: 'Ancien', in_campaign: true}, {ref: 'characters:character/new', name: 'Nouvelle', in_campaign: true}], characters_unavailable: false, sheet_mode: 'rules',
    pregens: [{id: 'ysolde', name: 'Ysolde', label: null, summary: 'Garde du phare', class_ref: 'class/fighter', species_ref: 'species/dwarf', background_ref: 'background/soldier', has_portrait: true}], create, table_url: null};
  const calls = stub((path, options) => path.endsWith('/seat') ? JSON.stringify(options?.method === 'PUT' ? {...seat, character_ref: 'characters:character/new'} : seat) : undefined);
  render(<App/>);
  expect(await screen.findByLabelText(/^Nouvelle/)).toBeChecked();
  expect(screen.getByLabelText(/^Ancien/)).not.toBeChecked();
  expect(screen.getByText(/Prêt-à-jouer : Ysolde, fighter · dwarf/)).toBeVisible(); expect(screen.getByText('Garde du phare')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Mettre à jour'}));
  await waitFor(() => expect(calls.some(c => c.options?.method === 'PUT')).toBe(true));
  expect(JSON.parse(String(calls.find(c => c.options?.method === 'PUT')?.options?.body))).toMatchObject({character_ref: 'characters:character/new', pregen: null});
  await waitFor(() => expect(location.search).toBe(''));
});
it('ignores a returned character that is not in the compatible list', async () => {
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111/seat?character=characters%3Acharacter%2Fforeign');
  const seat = {session_id: 'session/11111111-1111-1111-1111-111111111111', name: 'La crypte', state: 'open', gm_type: 'ai', universe_ref: 'codex:universe/demo', scenario: null, status: 'joining', character_ref: null, private_audio: false,
    characters: [{ref: 'characters:character/old', name: 'Ancien', in_campaign: false, continuation: false}, {ref: 'characters:character/suite', name: 'Vétéran', in_campaign: false, continuation: true}], characters_unavailable: false, sheet_mode: 'text', pregens: [], create, table_url: null};
  stub(path => path.endsWith('/seat') ? JSON.stringify(seat) : undefined);
  render(<App/>);
  expect(await screen.findByLabelText(/Ancien/)).toBeChecked();
  expect(screen.getByText('continue dans cette campagne').closest('label')).toHaveTextContent(/^Vétéran/);
  expect(screen.getAllByText('continue dans cette campagne')).toHaveLength(1);
});
it('never links a TV address that is not http(s)', async () => {
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111');
  stub(path => path.includes('/games/1111') ? lobby({table: {status: 'ready', table_ready: true, tv_url: 'javascript:alert(1)'}}) : undefined);
  render(<App/>);
  expect(await screen.findByText("L'adresse de la télé apparaît quand la table est prête.")).toBeVisible();
  expect(screen.queryByRole('link', {name: /javascript/})).toBeNull();
});
