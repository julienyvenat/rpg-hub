import {render, screen, fireEvent} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); localStorage.removeItem('hub-lang'); history.replaceState(null, '', '/');});
const me = '{"user":{"id":"user/alice","username":"alice","role":"user"},"csrf_token":"csrf"}';
const running = {session_id: 'session/11111111-1111-4111-8111-111111111111', campaign_id: 'campaign/c', name: 'La crypte', state: 'running', gm_type: 'ai', role: 'player', host: false, character_ref: 'characters:character/k', last_seen: '2026-12-15T10:00:00Z', table_url: 'https://table.test/sessions/11111111-1111-4111-8111-111111111111', resume_url: 'https://table.test/sessions/11111111-1111-4111-8111-111111111111'};
const open = {...running, session_id: 'session/22222222-2222-4222-8222-222222222222', name: 'Le phare', state: 'open', last_seen: null, table_url: null, resume_url: '/games/22222222-2222-4222-8222-222222222222/seat'};
function stub(items: unknown[]) {
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('/auth/me?optional=true')) return new Response(me);
    if (path.endsWith('/ui/config')) return new Response('{"characters":"https://characters.test","codex":"https://codex.test","rules":"https://rules.test"}');
    if (path.endsWith('/games/current')) return new Response(JSON.stringify({items}));
    if (path.includes('/campaigns')) return new Response('{"items":[],"total":0,"limit":20,"offset":0}');
    return new Response('{"status":"none","items":[],"total":0}');
  }));
}
it('puts the games in progress first with « Reprendre » and their direct link (ART-2, ART-3)', async () => {
  localStorage.setItem('hub-lang', 'fr'); history.replaceState(null, '', '/dashboard'); stub([running, open]);
  const writeText = vi.fn(async () => undefined); Object.defineProperty(navigator, 'clipboard', {value: {writeText}, configurable: true});
  render(<App/>);
  const section = await screen.findByRole('region', {name: 'Parties en cours'});
  const [resume, seat] = await screen.findAllByRole('link', {name: /Reprendre/});
  expect(resume).toHaveAttribute('href', running.table_url);
  expect(seat).toHaveAttribute('href', open.resume_url);
  expect(section.compareDocumentPosition(screen.getByRole('heading', {name: 'Vos campagnes'})) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  // Le lien direct n'existe que pour une partie lancée ; il se copie pour un favori ou l'écran d'accueil du téléphone.
  expect(screen.getAllByLabelText('Lien direct de la partie')).toHaveLength(1);
  expect(screen.getByLabelText('Lien direct de la partie')).toHaveValue(running.table_url);
  fireEvent.click(screen.getByRole('button', {name: 'Copier le lien direct'}));
  expect(writeText).toHaveBeenCalledWith(running.table_url);
  expect(await screen.findByRole('button', {name: 'Lien copié'})).toBeInTheDocument();
});
it('speaks English and hides the section without a game in progress', async () => {
  localStorage.setItem('hub-lang', 'en'); history.replaceState(null, '', '/dashboard'); stub([running]);
  const {unmount} = render(<App/>);
  expect(await screen.findByRole('region', {name: 'Games in progress'})).toBeInTheDocument();
  expect(screen.getByRole('link', {name: /Resume/})).toHaveAttribute('href', running.table_url);
  expect(screen.getByLabelText('Direct link to the game')).toHaveValue(running.table_url);
  unmount(); stub([]); render(<App/>);
  await screen.findByRole('heading', {name: 'Vos campagnes'});
  expect(screen.queryByRole('region', {name: 'Games in progress'})).toBeNull();
});
it('selects the direct link when the phone cannot copy it (no clipboard)', async () => {
  localStorage.setItem('hub-lang', 'fr'); history.replaceState(null, '', '/dashboard'); stub([running]);
  Object.defineProperty(navigator, 'clipboard', {value: undefined, configurable: true});
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: 'Copier le lien direct'}));
  expect(await screen.findByRole('button', {name: 'Lien sélectionné : copie-le'})).toBeInTheDocument();
  const field = screen.getByLabelText('Lien direct de la partie') as HTMLInputElement;
  expect(document.activeElement).toBe(field);
});
it('prefetches the table bundle only while a game can be resumed at the table, and only its public static files (ART-4, ART-17)', async () => {
  const prefetched = () => [...document.head.querySelectorAll<HTMLLinkElement>('link[rel="prefetch"]')].map(l => [l.getAttribute('as'), l.href]);
  localStorage.setItem('hub-lang', 'fr'); history.replaceState(null, '', '/dashboard'); stub([running, {...running, session_id: 'session/33333333-3333-4333-8333-333333333333'}, open]);
  const {unmount} = render(<App/>);
  await screen.findByRole('region', {name: 'Parties en cours'});
  expect(prefetched()).toEqual([['script', 'https://table.test/static/play/app.js'], ['style', 'https://table.test/static/play/app.css']]);
  unmount(); expect(prefetched()).toEqual([]);
  // Une partie pas encore lancée n'a pas de table : rien à préparer.
  stub([open]); const second = render(<App/>);
  await screen.findByRole('region', {name: 'Parties en cours'});
  expect(prefetched()).toEqual([]);
  second.unmount();
});
it('marks a paused human-GM game and resumes it from its lobby (ART-10)', async () => {
  localStorage.setItem('hub-lang', 'fr'); history.replaceState(null, '', '/dashboard');
  stub([{...running, gm_type: 'human', role: 'gm', host: true, paused: true, resume_url: '/games/11111111-1111-4111-8111-111111111111'}]);
  render(<App/>);
  expect(await screen.findByText('En pause')).toBeVisible();
  expect(screen.getByRole('link', {name: /Reprendre/})).toHaveAttribute('href', '/games/11111111-1111-4111-8111-111111111111');
});
