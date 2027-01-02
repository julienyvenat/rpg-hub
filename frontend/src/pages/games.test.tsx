import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); localStorage.removeItem('hub-lang'); history.replaceState(null, '', '/');});
const back = 'campaign_ref=campaign%2Fc&return_to='+encodeURIComponent('/games/11111111-1111-1111-1111-111111111111/seat');
const create = {create_url: 'https://characters.test/characters/new?'+back, describe_url: 'https://characters.test/characters/describe?'+back};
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
    if (path.endsWith('/games/ai-models')) return '{"items":{"claude_api":[{"id":"claude-haiku-5-5","name":"Claude Haiku 5.5","session_usd":"0.25"}],"openrouter":[{"id":"anthropic/claude-sonnet-5.5","name":"Claude Sonnet 5.5 (OpenRouter)","session_usd":"4.50"}],"claude_subscription":[]}}';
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
  // FIP-1, FIP-5 : façon de faire tourner le MJ IA et modèle, avec le coût estimé d'une séance.
  fireEvent.change(screen.getByLabelText('Le MJ IA tourne avec'), {target: {value: 'openrouter'}});
  expect(await screen.findByRole('option', {name: /Claude Sonnet 5.5 \(OpenRouter\) · environ 4.50 \$ par séance/})).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: 'Démarrer la partie'}));
  await screen.findByText("Salon de l'hôte");
  const body = JSON.parse(String(calls.find(c => c.path.endsWith('/games') && c.options?.method === 'POST')?.options?.body));
  expect(body).toMatchObject({universe_ref: 'codex:universe/demo', edition_id: 'dnd5e-srd-5.2.1', scenario: {id: 'codex:scenario/crypte'}, gm_type: 'ai', expected_players: 2, universe_version: 'base', return_delay_minutes: 20, player_assistance: false, ai: {mode: 'openrouter', model: 'anthropic/claude-sonnet-5.5'}});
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
  localStorage.setItem('hub-lang', 'fr');
  history.replaceState(null, '', '/join/abcdefghijklmnopqrstuvwx');
  const seat = {session_id: 'session/11111111-1111-1111-1111-111111111111', name: 'La crypte', state: 'open', gm_type: 'ai', universe_ref: 'codex:universe/demo', scenario: null, status: 'joining', character_ref: null, private_audio: false, characters: [], characters_unavailable: false, sheet_mode: 'rules', pregens: [{id: 'guerriere-naine', name: 'Brunhild', label: 'Guerrière naine', summary: 'Solide', class_ref: 'class/fighter', species_ref: 'species/dwarf', background_ref: 'background/soldier', has_portrait: false}], create_url: 'https://characters.test/characters/new?campaign_ref=c', describe_url: 'https://characters.test/characters/describe?campaign_ref=c', table_url: null};
  const calls = stub((path, options) => {
    if (path.endsWith('/join')) return '{"session_id":"session/11111111-1111-1111-1111-111111111111"}';
    if (path.endsWith('/seat') && options?.method === 'PUT') return JSON.stringify({...seat, status: 'ready', character_ref: 'characters:character/x', private_audio: true});
    if (path.endsWith('/seat')) return JSON.stringify(seat);
  });
  render(<App/>);
  await screen.findByText('Rejoindre la partie');
  expect(JSON.parse(String(calls.find(c => c.path.endsWith('/join'))?.options?.body))).toEqual({token: 'abcdefghijklmnopqrstuvwx'});
  expect(screen.getByRole('link', {name: /Créer un nouveau personnage/})).toHaveAttribute('href', 'https://characters.test/characters/new?campaign_ref=c&lang=fr');
  const describe = screen.getByRole('link', {name: /Tu préfères inventer \? Décrire mon personnage en une phrase/});
  expect(describe).toHaveAttribute('href', 'https://characters.test/characters/describe?campaign_ref=c&lang=fr');
  expect(screen.getByText('Solide')).toBeVisible();
  expect(screen.getByText(/MJ IA · rejoindre/)).toBeVisible();
  expect(screen.queryByText('Ta part')).toBeNull(); expect(screen.queryByRole('button', {name: 'Je suis prêt'})).toBeNull();
  // Les personnages prêts passent avant le lien « en une phrase », en bas de page.
  expect(screen.getByRole('button', {name: 'Jouer Brunhild'}).compareDocumentPosition(describe) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  fireEvent.click(screen.getByLabelText(/J'ai une oreillette/));
  fireEvent.click(screen.getByRole('button', {name: 'Jouer Brunhild'}));
  await waitFor(() => expect(calls.some(c => c.options?.method === 'PUT')).toBe(true));
  expect(JSON.parse(String(calls.find(c => c.options?.method === 'PUT')?.options?.body))).toEqual({character_ref: null, pregen: 'guerriere-naine', private_audio: true});
});
it('attaches a TV by its code, explains an unknown code and detaches it', async () => {
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111');
  let tvs: unknown[] = [];
  const calls = stub((path, options) => {
    if (path.endsWith('/tv') && options?.method === 'POST') {
      if (JSON.parse(String(options.body)).code !== '4F7K2M') return new Response('{"error":{"code":"validation_error","details":[{"code":"tv_code_unknown"}]}}', {status: 422});
      tvs = [{id: 'tv-1', paired_at: '2026-11-27T20:00:00Z', last_seen_at: null}];
    }
    if (path.includes('/tv/tv-1') && options?.method === 'DELETE') tvs = [];
    if (path.includes('/games/1111')) return lobby({tvs});
  });
  render(<App/>);
  const input = await screen.findByLabelText('Code affiché sur la télé');
  fireEvent.change(input, {target: {value: 'zz zz zz'}}); fireEvent.click(screen.getByRole('button', {name: 'Connecter'}));
  expect(await screen.findByText('Code inconnu ou expiré : vérifiez le code affiché sur la télé.')).toBeVisible();
  fireEvent.change(input, {target: {value: ' 4f 7k 2m'}}); fireEvent.click(screen.getByRole('button', {name: 'Connecter'}));
  expect(await screen.findByText('Télé 1')).toBeVisible();
  expect(JSON.parse(String(calls.filter(c => c.path.endsWith('/tv')).at(-1)?.options?.body))).toEqual({code: '4F7K2M'});
  fireEvent.click(screen.getByRole('button', {name: 'Détacher'}));
  expect(await screen.findByText('Aucune télé rattachée.')).toBeVisible();
  expect(calls.some(c => c.path.endsWith('/games/11111111-1111-1111-1111-111111111111/tv/tv-1') && c.options?.method === 'DELETE')).toBe(true);
});
it('the TV QR page attaches the TV to the only hosted game, or lets the host choose', async () => {
  history.replaceState(null, '', '/tv/4f7k2m');
  let items = [{session_id: 'session/11111111-1111-1111-1111-111111111111', name: 'La crypte', state: 'open'}];
  const calls = stub(path => path.endsWith('/games?role=host') ? JSON.stringify({items}) : path.includes('/games/1111') ? lobby() : undefined);
  const view = render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: 'Rattacher la télé à « La crypte »'}));
  await screen.findByText("Salon de l'hôte");
  expect(history.state && location.pathname).toBe('/games/11111111-1111-1111-1111-111111111111');
  expect(JSON.parse(String(calls.find(c => c.path.endsWith('/games/11111111-1111-1111-1111-111111111111/tv'))?.options?.body))).toEqual({code: '4F7K2M'});
  view.unmount(); history.replaceState(null, '', '/tv/4F7K2M');
  items = [...items, {session_id: 'session/22222222-2222-2222-2222-222222222222', name: 'Le phare', state: 'running'}];
  render(<App/>);
  const attach = await screen.findByRole('button', {name: 'Rattacher la télé'});
  expect(attach).toBeDisabled(); fireEvent.click(screen.getByLabelText(/Le phare/)); fireEvent.click(attach);
  await waitFor(() => expect(calls.some(c => c.path.endsWith('/games/22222222-2222-2222-2222-222222222222/tv') && c.options?.method === 'POST')).toBe(true));
});
it('sends a logged-out visitor of the TV QR page to the login, then back', async () => {
  history.replaceState(null, '', '/tv/4F7K2M');
  vi.stubGlobal('fetch', vi.fn(async (path: string) => new Response(path.endsWith('/auth/me?optional=true') ? '{"user":null,"csrf_token":null}' : '{}')));
  render(<App/>);
  await screen.findByRole('heading', {name: 'Retrouvez votre table.'});
  expect(location.pathname + location.search).toBe('/login?next=%2Ftv%2F4F7K2M');
});
it('preselects the character created in rpg-characters on return, and shows scenario pregens', async () => {
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111/seat?character=characters%3Acharacter%2Fnew');
  const seat = {session_id: 'session/11111111-1111-1111-1111-111111111111', name: 'La crypte', state: 'open', gm_type: 'ai', universe_ref: 'codex:universe/demo', scenario: {id: 'codex:scenario/crypte', name: 'La crypte'}, status: 'ready', character_ref: 'characters:character/old', private_audio: false,
    characters: [{ref: 'characters:character/old', name: 'Ancien', in_campaign: true}, {ref: 'characters:character/new', name: 'Nouvelle', in_campaign: true}], characters_unavailable: false, sheet_mode: 'rules',
    pregens: [{id: 'ysolde', name: 'Ysolde', label: null, summary: 'Garde du phare', class_ref: 'class/fighter', species_ref: 'species/dwarf', background_ref: 'background/soldier', has_portrait: true}], ...create, table_url: null};
  const calls = stub((path, options) => path.endsWith('/seat') ? JSON.stringify(options?.method === 'PUT' ? {...seat, character_ref: 'characters:character/new'} : seat) : undefined);
  render(<App/>);
  await screen.findByRole('button', {name: 'Jouer Nouvelle'});
  expect(screen.getByText('Garde du phare')).toBeVisible(); expect(screen.getByRole('button', {name: 'Jouer Ysolde'})).toBeVisible();
  expect(screen.getAllByText('déjà dans cette campagne')).toHaveLength(2);
  expect(screen.getByRole('button', {name: 'Jouer Nouvelle'})).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Jouer Nouvelle'}));
  await waitFor(() => expect(calls.some(c => c.options?.method === 'PUT')).toBe(true));
  expect(JSON.parse(String(calls.find(c => c.options?.method === 'PUT')?.options?.body))).toMatchObject({character_ref: 'characters:character/new', pregen: null});
  await waitFor(() => expect(location.search).toBe(''));
});
it('ignores a returned character that is not in the compatible list', async () => {
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111/seat?character=characters%3Acharacter%2Fforeign');
  const seat = {session_id: 'session/11111111-1111-1111-1111-111111111111', name: 'La crypte', state: 'open', gm_type: 'ai', universe_ref: 'codex:universe/demo', scenario: null, status: 'joining', character_ref: null, private_audio: false,
    characters: [{ref: 'characters:character/old', name: 'Ancien', in_campaign: false, continuation: false}, {ref: 'characters:character/suite', name: 'Vétéran', in_campaign: false, continuation: true}], characters_unavailable: false, sheet_mode: 'text', pregens: [], ...create, table_url: null};
  stub(path => path.endsWith('/seat') ? JSON.stringify(seat) : undefined);
  render(<App/>);
  expect(await screen.findByRole('button', {name: 'Jouer Ancien'})).toBeVisible();
  expect(screen.getByText('continue dans cette campagne').closest('li')).toHaveTextContent(/Vétéran/);
  expect(screen.getAllByText('continue dans cette campagne')).toHaveLength(1);
});
it('never links a TV address that is not http(s)', async () => {
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111');
  stub(path => path.includes('/games/1111') ? lobby({table: {status: 'ready', table_ready: true, tv_url: 'javascript:alert(1)'}}) : undefined);
  render(<App/>);
  expect(await screen.findByText("L'adresse de la télé apparaît quand la table est prête.")).toBeVisible();
  expect(screen.queryByRole('link', {name: /javascript/})).toBeNull();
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
it('offers the one-sentence creation and preselects the character created there (PRS-10)', async () => {
  localStorage.setItem('hub-lang', 'fr');
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111/seat?character='+encodeURIComponent('characters:character/n'));
  const back = 'campaign_ref=campaign%2Fc&return_to=%2Fgames%2F11111111-1111-1111-1111-111111111111%2Fseat';
  const seat = {session_id: 'session/11111111-1111-1111-1111-111111111111', name: 'La crypte', state: 'open', gm_type: 'ai', universe_ref: 'codex:universe/demo', scenario: null, status: 'joining', character_ref: null, private_audio: false, characters: [{ref: 'characters:character/o', name: 'Ancien', in_campaign: false}, {ref: 'characters:character/n', name: 'Alix', in_campaign: true}], characters_unavailable: false, pregens: [], create_url: 'https://characters.test/characters/new?'+back, describe_url: 'https://characters.test/characters/describe?'+back, table_url: null};
  const calls = stub((path, options) => {
    if (path.endsWith('/seat') && options?.method === 'PUT') return JSON.stringify({...seat, status: 'ready', character_ref: 'characters:character/n'});
    if (path.endsWith('/seat')) return JSON.stringify(seat);
  });
  render(<App/>);
  expect(await screen.findByText(/Alix est créé/)).toBeVisible();
  expect(screen.queryByRole('link', {name: /Décrire mon personnage en une phrase/})).toBeNull();
  expect(screen.getByRole('link', {name: /Créer un nouveau personnage/})).toHaveAttribute('href', seat.create_url+'&lang=fr');
  fireEvent.click(screen.getByRole('button', {name: 'Jouer Alix'}));
  await waitFor(() => expect(calls.some(c => c.options?.method === 'PUT')).toBe(true));
  expect(JSON.parse(String(calls.find(c => c.options?.method === 'PUT')?.options?.body))).toEqual({character_ref: 'characters:character/n', pregen: null, private_audio: false});
  await waitFor(() => expect(location.search).toBe(''));
});
it('shows who provides the AI GM, who has not answered, and designates a player between sessions (FIP-1, FIP-11)', async () => {
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111');
  const ai = {mode: 'claude_api', model: 'claude-haiku-5-5', provider: {user_id: 'user/alice', username: 'alice', mode: 'claude_api', model: 'claude-haiku-5-5', consent: 'requested', ready: true}, fallback: [], pending: ['alice'], ready: false, session_id: 'session/11111111-1111-1111-1111-111111111111', editable: true, members: [{user_id: 'user/alice', username: 'alice'}, {user_id: 'user/bob', username: 'bob'}]};
  const calls = stub((path, options) => {
    if (path.endsWith('/games/ai-models')) return '{"items":{"claude_api":[{"id":"claude-haiku-5-5","name":"Claude Haiku 5.5","session_usd":"0.25"}],"openrouter":[],"claude_subscription":[]}}';
    if (path.endsWith('/ai') && options?.method === 'PUT') return lobby({ai, can_start: false});
    if (path.includes('/games/1111')) return lobby({ai, can_start: false});
  });
  render(<App/>);
  expect(await screen.findByText(/En attente de l'accord de : alice/)).toBeVisible();
  expect(screen.getByRole('button', {name: 'Démarrer la partie'})).toBeDisabled();
  fireEvent.click(await screen.findByText('Changer le fournisseur ou la relève'));
  const selects = screen.getAllByLabelText('Membre');
  fireEvent.change(selects[0], {target: {value: 'user/bob'}});
  fireEvent.change(selects[1], {target: {value: 'user/alice'}});
  fireEvent.click(screen.getByRole('button', {name: 'Enregistrer et demander les accords'}));
  await waitFor(() => expect(calls.some(c => c.path.endsWith('/ai') && c.options?.method === 'PUT')).toBe(true));
  const body = JSON.parse(String(calls.find(c => c.path.endsWith('/ai'))?.options?.body));
  expect(body).toEqual({mode: 'claude_api', model: 'claude-haiku-5-5', provider_id: 'user/bob', fallback: [{user_id: 'user/alice', mode: 'claude_api', model: 'claude-haiku-5-5'}]});
});
it('tells every player which provider, model and member run the AI GM, warns where exchanges go and lets them leave (FIP-21, FIP-22)', async () => {
  localStorage.setItem('hub-lang', 'fr');
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111/seat');
  const provider = {mode: 'claude_api', model: 'claude-sonnet-5-5', model_name: 'Claude Sonnet 5.5', member: 'marc', user_id: 'user/m', recipient: 'anthropic', accepted: true};
  const seat = {session_id: 'session/11111111-1111-1111-1111-111111111111', campaign_id: 'campaign/22222222-2222-2222-2222-222222222222', name: 'La crypte', state: 'open', gm_type: 'ai', universe_ref: 'codex:universe/demo', scenario: null, status: 'joining', character_ref: null, private_audio: false, characters: [], characters_unavailable: false, pregens: [], create_url: 'https://characters.test/new', describe_url: 'https://characters.test/describe', table_url: null, ai_provider: provider};
  const calls = stub(path => {if (path.endsWith('/seat')) return JSON.stringify(seat);});
  vi.stubGlobal('confirm', vi.fn(() => true));
  const {unmount} = render(<App/>);
  expect(await screen.findByText('MJ IA : Claude Sonnet 5.5, clé de marc')).toBeVisible();
  expect(screen.getByRole('note')).toHaveTextContent('Les échanges de la partie (vos actions, la narration) sont envoyés à Anthropic');
  expect(document.body.textContent).not.toMatch(/\$|USD|coût/i);  // FIP-23 : aucun montant
  fireEvent.click(screen.getByRole('button', {name: 'Quitter la partie'}));
  await waitFor(() => expect(calls.some(c => c.options?.method === 'DELETE')).toBe(true));
  expect(calls.find(c => c.options?.method === 'DELETE')?.path).toMatch(/\/campaigns\/22222222-2222-2222-2222-222222222222\/members\/alice$/);
  unmount();
  localStorage.setItem('hub-lang', 'en');
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111/seat');
  stub(path => {if (path.endsWith('/seat')) return JSON.stringify({...seat, ai_provider: {...provider, mode: 'claude_subscription', model: null, model_name: null, accepted: false}});});
  render(<App/>);
  expect(await screen.findByText('AI GM: Claude, marc’s subscription')).toBeVisible();
  expect(screen.getByText('marc has not accepted yet.')).toBeVisible();
  expect(screen.getByRole('button', {name: 'Leave the game'})).toBeVisible();
});

it('refuses a second active game of a human GM and offers to pause the first, then start this one (ART-10)', async () => {
  localStorage.setItem('hub-lang', 'fr');
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111');
  let paused = false;
  const calls = stub((path, options) => {
    if (path.endsWith('/start') && !paused) return new Response(JSON.stringify({error: {code: 'conflict', details: [{code: 'gm_game_active', session_id: 'session/99999999-9999-9999-9999-999999999999', name: 'Les Brumes'}]}}), {status: 409});
    if (path.endsWith('/99999999-9999-9999-9999-999999999999/pause') && options?.method === 'POST') {paused = true; return '{"paused":true}';}
    return path.includes('/games/1111') ? lobby({gm_type: 'human', ai: null}) : undefined;
  });
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: 'Démarrer la partie'}));
  expect(await screen.findByText(/Vous menez déjà « Les Brumes »/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Mettre « Les Brumes » en pause et démarrer celle-ci'}));
  await waitFor(() => expect(calls.filter(c => c.path.endsWith('/start') && c.options?.method === 'POST')).toHaveLength(2));
  const order = calls.filter(c => c.options?.method === 'POST').map(c => c.path.replace(/^.*\/games\//, ''));
  expect(order).toEqual(['11111111-1111-1111-1111-111111111111/start', '99999999-9999-9999-9999-999999999999/pause', '11111111-1111-1111-1111-111111111111/start']);
  await waitFor(() => expect(screen.queryByText(/Vous menez déjà/)).toBeNull());
});

it('resumes a paused human-GM game from the lobby, in English too (ART-10)', async () => {
  localStorage.setItem('hub-lang', 'en');
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111');
  const calls = stub(path => path.includes('/games/1111') && !path.endsWith('/resume') ? lobby({gm_type: 'human', ai: null, state: 'running', paused: true, table_url: 'https://table.test/sessions/1111'}) : undefined);
  render(<App/>);
  expect(await screen.findByText('This game is paused: its table is frozen until you resume it.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Resume the game'}));
  await waitFor(() => expect(calls.some(c => c.path.endsWith('/resume') && c.options?.method === 'POST')).toBe(true));
});
it('picks the campaign rules system among those of the universe (SR-7)', async () => {
  history.replaceState(null, '', '/play/new');
  const calls = stub((path, options) => {
    if (path.endsWith('/games/universes')) return '{"items":[{"id":"codex:universe/pact","name":"Pacte","edition_id":"dnd5e-srd-5.2.1","editions":["dnd5e-srd-5.2.1","sf2e-player-core"]}]}';
    if (path.includes('/games/scenarios')) return '{"items":[]}';
    if (path.endsWith('/games') && options?.method === 'POST') return lobby();
    if (path.includes('/games/1111')) return lobby();
  });
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: /Pacte/}));
  fireEvent.click(await screen.findByRole('button', {name: /Partie libre/}));
  fireEvent.click(await screen.findByRole('button', {name: /MJ humain/}));
  fireEvent.change(await screen.findByLabelText('Système de règles · fixé pour toute la campagne'), {target: {value: 'sf2e-player-core'}});
  await waitFor(() => expect(calls.some(c => c.path.includes('edition_id=sf2e-player-core'))).toBe(true));
  fireEvent.click(screen.getByRole('button', {name: 'Démarrer la partie'}));
  await screen.findByText("Salon de l'hôte");
  const body = JSON.parse(String(calls.find(c => c.path.endsWith('/games') && c.options?.method === 'POST')?.options?.body));
  expect(body).toMatchObject({universe_ref: 'codex:universe/pact', edition_id: 'sf2e-player-core'});
});
const waiting = {session_id: 'session/11111111-1111-1111-1111-111111111111', name: 'La crypte', state: 'open', gm_type: 'ai', universe_ref: 'codex:universe/demo', scenario: null, status: 'absent', character_ref: 'characters:character/x', private_audio: false, characters: [{ref: 'characters:character/x', name: 'Alix', in_campaign: true}], characters_unavailable: false, sheet_mode: 'rules', pregens: [], create_url: 'https://characters.test/new', describe_url: 'https://characters.test/describe', table_url: null};
const table = 'https://table.test/sessions/11111111-1111-1111-1111-111111111111';
it('opens the table by itself when the host starts, even after the seat went « Absent » (YVE-544)', async () => {
  localStorage.setItem('hub-lang', 'fr');
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111/seat');
  let started = false;
  stub(path => {if (path.endsWith('/seat')) return JSON.stringify(started ? {...waiting, state: 'running', table_url: table} : waiting);});
  vi.useFakeTimers({shouldAdvanceTime: true});
  const assign = vi.fn();
  render(<App/>);
  await screen.findByText('Rejoindre la partie');
  vi.stubGlobal('location', {...window.location, assign});
  expect(screen.getByText(/La table s'ouvrira quand l'hôte démarrera la partie/)).toBeInTheDocument();
  started = true;
  await vi.advanceTimersByTimeAsync(11000);
  await waitFor(() => expect(assign).toHaveBeenCalledWith(table));
  expect(screen.getByRole('link', {name: /Ouvrir la table de jeu/})).toHaveAttribute('href', table);
  vi.useRealTimers();
});
it('saves the earpiece setting at once for a player who is already ready (YVE-556)', async () => {
  localStorage.setItem('hub-lang', 'fr');
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111/seat');
  const calls = stub((path, options) => {
    if (path.endsWith('/seat') && options?.method === 'PUT') return JSON.stringify({...waiting, private_audio: true});
    if (path.endsWith('/seat')) return JSON.stringify(waiting);
  });
  render(<App/>);
  await screen.findByText('Rejoindre la partie');
  fireEvent.click(screen.getByLabelText(/J'ai une oreillette/));
  await waitFor(() => expect(calls.some(c => c.options?.method === 'PUT')).toBe(true));
  expect(JSON.parse(String(calls.find(c => c.options?.method === 'PUT')?.options?.body))).toEqual({character_ref: 'characters:character/x', pregen: null, private_audio: true});
});
it('shows the table button at once on a running game, whatever the presence status (YVE-544)', async () => {
  localStorage.setItem('hub-lang', 'fr');
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111/seat');
  stub(path => {if (path.endsWith('/seat')) return JSON.stringify({...waiting, state: 'running', table_url: table});});
  const assign = vi.fn();
  vi.stubGlobal('location', {...window.location, assign});
  render(<App/>);
  expect(await screen.findByRole('link', {name: /Ouvrir la table de jeu/})).toHaveAttribute('href', table);
  expect(assign).not.toHaveBeenCalled();  // déjà démarrée à l'arrivée : un bouton, pas de départ imposé
});

it('offers the one-sentence description as the first choice when there is no ready-made nor existing character', async () => {
  localStorage.setItem('hub-lang', 'fr');
  history.replaceState(null, '', '/games/11111111-1111-1111-1111-111111111111/seat');
  const seat = {session_id: 'session/11111111-1111-1111-1111-111111111111', name: 'La crypte', state: 'open', gm_type: 'human', universe_ref: 'codex:universe/demo', scenario: null, status: 'joining', character_ref: null, private_audio: false, characters: [], characters_unavailable: false, pregens: [], create_url: 'https://characters.test/new', describe_url: 'https://characters.test/describe', table_url: null};
  stub(path => path.endsWith('/seat') ? JSON.stringify(seat) : undefined);
  render(<App/>);
  const describe = await screen.findByRole('link', {name: /Décrire mon personnage en une phrase/});
  expect(describe).toHaveAttribute('href', 'https://characters.test/describe?lang=fr');
  expect(describe.compareDocumentPosition(screen.getByRole('link', {name: /Créer un nouveau personnage/})) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByText(/MJ humain · rejoindre/)).toBeVisible();
  expect(screen.queryByRole('button', {name: /^Jouer /})).toBeNull();
});
