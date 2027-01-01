import {render, screen, fireEvent, within} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.restoreAllMocks(); vi.useRealTimers(); vi.unstubAllGlobals(); history.replaceState(null, '', '/');});
const me = '{"user":{"id":"user/alice","username":"alice","role":"user"},"csrf_token":"csrf"}';
const demo = (lang: string) => JSON.stringify({scenario: {id: 'codex:scenario/phare-des-brumes', name: lang === 'fr' ? 'Le Phare des Brumes' : 'The Mist Lighthouse'}, characters: [
  {id: 'guerriere-naine', name: 'Brunhild', label: lang === 'fr' ? 'Guerrière naine' : 'Dwarf fighter', pitch: 'Solide.'},
  {id: 'clerc-elfe', name: 'Liraël', label: lang === 'fr' ? 'Clerc elfe' : 'Elf cleric', pitch: 'Soigne.'}]});
function stub(start?: () => Response | Promise<Response>) {
  const calls: {path: string; options?: RequestInit}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({path, options});
    if (path.endsWith('/auth/me?optional=true')) return new Response(me);
    if (path.endsWith('/ui/config')) return new Response('{"characters":"https://characters.test","codex":"https://codex.test","rules":"https://rules.test"}');
    if (path.includes('/demo?lang=')) return new Response(demo(path.endsWith('=en') ? 'en' : 'fr'));
    if (path.endsWith('/demo') && options?.method === 'POST' && start) return start();
    if (path.endsWith('/demo') && options?.method === 'POST') return new Response('{"session_id":"session/11111111-1111-1111-1111-111111111111","state":"running","table_url":"https://table.test/sessions/11111111-1111-1111-1111-111111111111"}', {status: 201});
    return new Response('{"items":[],"total":0}');
  }));
  return calls;
}
it('plays the demo in two clicks from the dashboard (PRS-6)', async () => {
  history.replaceState(null, '', '/dashboard');
  const calls = stub();
  render(<App/>);
  fireEvent.click(await screen.findByRole('link', {name: 'Essayer une démo'}));
  expect(await screen.findByRole('heading', {name: 'Le Phare des Brumes'})).toBeInTheDocument();
  expect(screen.getByText(/sans clé/)).toBeInTheDocument();
  const assign = vi.fn();
  vi.stubGlobal('location', {...window.location, assign});  // après le routeur : la table est sur une autre origine
  fireEvent.click(screen.getByRole('button', {name: /Jouer Liraël/}));
  const link = await screen.findByRole('link', {name: /Ouvrir la table de jeu/});
  expect(link).toHaveAttribute('href', 'https://table.test/sessions/11111111-1111-1111-1111-111111111111');
  expect(assign).toHaveBeenCalledWith('https://table.test/sessions/11111111-1111-1111-1111-111111111111');
  const post = calls.find(c => c.path.endsWith('/demo') && c.options?.method === 'POST');
  expect(JSON.parse(String(post?.options?.body))).toEqual({character: 'clerc-elfe', lang: 'fr'});
});
it('offers the demo in English', async () => {
  history.replaceState(null, '', '/demo/en');
  vi.stubGlobal('location', {...window.location, assign: vi.fn()});
  const calls = stub();
  render(<App/>);
  expect(await screen.findByRole('heading', {name: 'The Mist Lighthouse'})).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: /Play Brunhild/}));
  await screen.findByRole('link', {name: /Open the game table/});
  const post = calls.find(c => c.path.endsWith('/demo') && c.options?.method === 'POST');
  expect(JSON.parse(String(post?.options?.body))).toEqual({character: 'guerriere-naine', lang: 'en'});
});
it('shows named steps and the elapsed time while the table is prepared (YVE-549)', async () => {
  history.replaceState(null, '', '/demo');
  vi.stubGlobal('location', {...window.location, assign: vi.fn()});
  let release: (r: Response) => void = () => {};
  stub(() => new Promise<Response>(resolve => { release = resolve; }));
  vi.useFakeTimers({shouldAdvanceTime: true});
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: /Jouer Brunhild/}));
  const wait = (await screen.findByRole('heading', {name: /Préparation de votre partie/})).closest('section') as HTMLElement;
  expect(within(wait).getAllByRole('listitem').map(li => li.textContent)).toEqual(['… Univers', 'Personnage', 'MJ']);
  await vi.advanceTimersByTimeAsync(11000);
  expect(within(wait).getAllByRole('listitem').map(li => li.textContent)).toEqual(['✓ Univers', '✓ Personnage', '… MJ']);
  expect(screen.getByText(/1\d s écoulées/)).toBeInTheDocument();
  release(new Response('{"session_id":"session/11111111-1111-1111-1111-111111111111","state":"running","table_url":"https://table.test/sessions/11111111-1111-1111-1111-111111111111"}', {status: 201}));
  expect(await screen.findByRole('link', {name: /Ouvrir la table de jeu/})).toBeInTheDocument();
});
it.each([['fr', '/demo', /Jouer Liraël/, /n’a pas pu démarrer/, 'Réessayer'], ['en', '/demo/en', /Play Liraël/, /could not start/, 'Try again']])(
  'offers to retry the same character without reloading after a failure (%s, YVE-549)', async (_lang, path, play, message, retry) => {
  history.replaceState(null, '', path);
  const assign = vi.fn();
  vi.stubGlobal('location', {...window.location, assign});
  let attempts = 0;
  const calls = stub(() => ++attempts === 1 ? new Response('{"error":{"code":"dependency_unavailable"}}', {status: 503}) : new Response('{"session_id":"session/11111111-1111-1111-1111-111111111111","state":"running","table_url":"https://table.test/sessions/11111111-1111-1111-1111-111111111111"}', {status: 201}));
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: play}));
  expect(await screen.findByText(message)).toBeInTheDocument();
  const loads = calls.filter(c => c.path.includes('/demo?lang=')).length;
  fireEvent.click(screen.getByRole('button', {name: retry}));
  await screen.findByRole('link', {name: /table/i});
  expect(assign).toHaveBeenCalledWith('https://table.test/sessions/11111111-1111-1111-1111-111111111111');
  const posts = calls.filter(c => c.path.endsWith('/demo') && c.options?.method === 'POST').map(c => JSON.parse(String(c.options?.body)).character);
  expect(posts).toEqual(['clerc-elfe', 'clerc-elfe']);  // le même personnage
  expect(calls.filter(c => c.path.includes('/demo?lang=')).length).toBe(loads);  // page non rechargée
});
it.each([['fr', '/demo', /Jouer Liraël/, 'Session expirée, reconnectez-vous', /le service ne répond pas/], ['en', '/demo/en', /Play Liraël/, 'Session expired, please sign in again', /not answering/]])(
  'says the session expired on a 401 instead of blaming the service (%s, YVE-551)', async (_lang, path, play, message, generic) => {
  history.replaceState(null, '', path);
  vi.stubGlobal('location', {...window.location, assign: vi.fn()});
  // En vrai, le 401 émet aussi `hub:unauthorized` : la session est vidée et la route protégée renvoie vers /login. On coupe
  // ici cet événement pour ne tester que l'écran d'erreur de la démo (ce que la page affiche si elle reste à l'écran).
  const dispatch = window.dispatchEvent.bind(window);
  vi.spyOn(window, 'dispatchEvent').mockImplementation(event => event.type === 'hub:unauthorized' ? true : dispatch(event));
  stub(() => new Response('{"error":{"code":"unauthenticated"}}', {status: 401}));
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: play}));
  expect(await screen.findByText(message)).toBeInTheDocument();
  expect(screen.queryByText(generic)).toBeNull();
});
it.each([[500], [503]])('keeps the service message on a %i (YVE-551)', async status => {
  history.replaceState(null, '', '/demo');
  vi.stubGlobal('location', {...window.location, assign: vi.fn()});
  stub(() => new Response('{"error":{"code":"dependency_unavailable"}}', {status}));
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: /Jouer Liraël/}));
  expect(await screen.findByText(/le service ne répond pas/)).toBeInTheDocument();
});
