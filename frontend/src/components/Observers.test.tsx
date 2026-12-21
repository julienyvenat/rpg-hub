import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); localStorage.removeItem('hub-lang'); history.replaceState(null, '', '/');});
const me = '{"user":{"id":"user/alice","username":"alice","role":"user"},"csrf_token":"csrf"}';
const ident = '11111111-1111-1111-1111-111111111111';
const oid = '22222222-2222-2222-2222-222222222222';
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
const seat = JSON.stringify({session_id: 'session/'+ident, campaign_id: 'campaign/c', name: 'La crypte', state: 'open', gm_type: 'ai', universe_ref: 'codex:universe/demo', scenario: null, status: 'ready', character_ref: 'characters:character/a', private_audio: false, characters: [], characters_unavailable: false, sheet_mode: 'rules', pregens: [], create_url: 'https://characters.test/new', describe_url: 'https://characters.test/describe', table_url: null, ai_provider: null, progress: null});

it('lets a player object to an observer, anonymously (OB-4, OB-5)', async () => {
  localStorage.setItem('hub-lang', 'fr');
  history.replaceState(null, '', '/games/'+ident+'/seat');
  let status = 'invited';
  const calls = stub((path, options) => {
    if (path.endsWith('/opposition') && options?.method === 'POST') status = 'refused';
    if (path.endsWith('/observers') || path.endsWith('/opposition')) return JSON.stringify({items: [{id: 'observer/'+oid, username: 'zoe', status, can_oppose: status === 'invited'}], limit: 5});
    if (path.endsWith('/seat')) return seat;
  });
  vi.stubGlobal('confirm', vi.fn(() => true));
  render(<App/>);
  expect(await screen.findByText('zoe')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: 'Je m’y oppose'}));
  expect(await screen.findByText('Refusé par un joueur')).toBeInTheDocument();
  expect(calls.some(c => c.path.endsWith('/games/'+ident+'/observers/'+oid+'/opposition') && c.options?.method === 'POST')).toBe(true);
  expect(screen.queryByRole('button', {name: 'Je m’y oppose'})).toBeNull();
});

it('accepts an observer link in English and shows the place status (OB-3, OB-7)', async () => {
  localStorage.setItem('hub-lang', 'en');
  history.replaceState(null, '', '/observe/ABCDEFGHJKMN');
  const calls = stub((path, options) => {
    const place = {id: 'observer/'+oid, session_id: 'session/'+ident, name: 'La crypte', state: 'running', admitted_at: null, table_url: null, status: 'invited'};
    if (path.endsWith('/observe') && options?.method === 'POST') return JSON.stringify(place);
    if (path.endsWith('/observing')) return JSON.stringify({items: [{...place, status: 'admitted', table_url: 'https://table.test/sessions/'+ident}]});
  });
  render(<App/>);
  expect(await screen.findByRole('link', {name: 'Open the table →'})).toHaveAttribute('href', 'https://table.test/sessions/'+ident);
  expect(JSON.parse(String(calls.find(c => c.path.endsWith('/observe'))?.options?.body))).toEqual({code: 'ABCDEFGHJKMN'});
});

it('explains a refused observer link', async () => {
  localStorage.setItem('hub-lang', 'fr');
  history.replaceState(null, '', '/observe/ABCDEFGHJKMN');
  stub(path => path.endsWith('/observe') ? new Response('{"error":{"code":"forbidden","details":[{"code":"invitation_invalid"}]}}', {status: 403}) : undefined);
  render(<App/>);
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('n’est plus valable'));
});

it('turns a typed observer code into the observer link (OB-3)', async () => {
  localStorage.setItem('hub-lang', 'fr');
  history.replaceState(null, '', '/dashboard');
  const calls = stub(path => {
    if (path.includes('/campaigns')) return '{"items":[],"total":0,"limit":20,"offset":0}';
    if (path.endsWith('/observe')) return JSON.stringify({id: 'observer/'+oid, session_id: 'session/'+ident, name: 'La crypte', state: 'open', admitted_at: null, table_url: null, status: 'invited'});
    if (path.endsWith('/observing')) return '{"items":[]}';
    if (path.includes('/onboarding')) return '{"status":"done"}';
    return '{"items":[],"total":0,"limit":20,"offset":0,"pending":0,"alerts":0,"unseen":0}';
  });
  render(<App/>);
  fireEvent.change(await screen.findByLabelText('Code d’observateur'), {target: {value: 'abcd-efgh-jkmn'}});
  fireEvent.click(screen.getByRole('button', {name: 'Continuer'}));
  await waitFor(() => expect(calls.some(c => c.path.endsWith('/observe') && c.options?.body === '{"code":"ABCDEFGHJKMN"}')).toBe(true));
});

it('shows the players’ summary only once the host opened it (OB-11)', async () => {
  localStorage.setItem('hub-lang', 'fr');
  history.replaceState(null, '', '/observe/ABCDEFGHJKMN');
  let open = false;
  const calls = stub((path, options) => {
    const place = {id: 'observer/'+oid, session_id: 'session/'+ident, name: 'La crypte', state: 'running', admitted_at: '2026-12-21T10:00:00Z', table_url: null, status: 'admitted', summary_access: open};
    if (path.endsWith('/observe') && options?.method === 'POST') return JSON.stringify(place);
    if (path.endsWith('/observing')) return JSON.stringify({items: [place]});
    if (path.endsWith('/observing/'+oid+'/summary')) return JSON.stringify({session_ref: null, lang: 'fr', text: 'Précédemment : le phare.', created_at: null});
  });
  const {unmount} = render(<App/>);
  expect(await screen.findByText('Vous êtes admis. Vous verrez la partie comme sur la télé, sans y jouer.')).toBeInTheDocument();
  expect(screen.queryByText('Résumé de la campagne')).toBeNull();
  expect(calls.some(c => c.path.includes('/summary'))).toBe(false);
  unmount(); open = true;
  render(<App/>);
  expect(await screen.findByText('Précédemment : le phare.')).toBeInTheDocument();
  expect(screen.getByRole('heading', {name: 'Résumé de la campagne'})).toBeInTheDocument();
});
