import {render, screen, fireEvent} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); history.replaceState(null, '', '/');});
const me = '{"user":{"id":"user/alice","username":"alice","role":"user"},"csrf_token":"csrf"}';
const demo = (lang: string) => JSON.stringify({scenario: {id: 'codex:scenario/phare-des-brumes', name: lang === 'fr' ? 'Le Phare des Brumes' : 'The Mist Lighthouse'}, characters: [
  {id: 'guerriere-naine', name: 'Brunhild', label: lang === 'fr' ? 'Guerrière naine' : 'Dwarf fighter', pitch: 'Solide.'},
  {id: 'clerc-elfe', name: 'Liraël', label: lang === 'fr' ? 'Clerc elfe' : 'Elf cleric', pitch: 'Soigne.'}]});
function stub() {
  const calls: {path: string; options?: RequestInit}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({path, options});
    if (path.endsWith('/auth/me?optional=true')) return new Response(me);
    if (path.endsWith('/ui/config')) return new Response('{"characters":"https://characters.test","codex":"https://codex.test","rules":"https://rules.test"}');
    if (path.includes('/demo?lang=')) return new Response(demo(path.endsWith('=en') ? 'en' : 'fr'));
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
