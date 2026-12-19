import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from './App';
afterEach(() => {vi.unstubAllGlobals(); history.replaceState(null, '', '/');});
it('redirects anonymous users and logs in through a cookie session', async () => {
  const calls: {path: string; options?: RequestInit}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({path, options});
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":null,"csrf_token":null}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.endsWith('/auth/login')) return new Response(JSON.stringify({user: {id: 'user/test', username: 'alice', role: 'user'}, csrf_token: 'csrf'}));
    return new Response('{"items":[],"total":0,"limit":20,"offset":0}');
  }));
  render(<App/>);
  await screen.findByRole('heading', {name: 'Retrouvez votre table.'});
  fireEvent.change(screen.getByLabelText('Identifiant'), {target: {value: 'alice'}});
  fireEvent.change(screen.getByLabelText('Mot de passe'), {target: {value: 'A-private-long-password'}});
  fireEvent.click(screen.getByRole('button', {name: 'Se connecter'}));
  await screen.findByRole('heading', {name: 'Bonjour, alice.'});
  expect(calls.find(c => c.path.endsWith('/auth/login'))?.options?.credentials).toBe('same-origin');
  expect(localStorage.length).toBe(0); expect(sessionStorage.length).toBe(0);
  await waitFor(() => expect(screen.getByRole('link', {name: 'Règles'})).toHaveAttribute('href', 'https://rules.test'));
});
it('renders server failures with a retry action instead of an empty login screen', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}', {status: 503})));
  render(<App/>);
  expect(await screen.findByRole('alert')).toHaveTextContent('temporairement indisponible');
  expect(screen.getByRole('button', {name: 'Réessayer'})).toBeVisible();
});
it('offers the single « Nouvel univers » entry and prefills a campaign launched from the Studio', async () => {
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":{"id":"user/test","username":"alice","role":"user"},"csrf_token":"csrf"}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.includes('/ui/universes')) return new Response('{"items":[{"ref":"codex:universe/demo-world","label":"Monde de démo","edition_id":"dnd5e-srd-5.2.1"}],"total":1,"limit":200,"offset":0}');
    return new Response('{"items":[],"total":0,"limit":20,"offset":0}');
  }));
  history.replaceState(null, '', '/dashboard?universe=codex:universe/demo-world&edition=dnd5e-srd-5.2.1');
  const view = render(<App/>);
  await screen.findByRole('heading', {name: 'Nouvel univers'});
  await waitFor(() => expect(screen.getByRole('link', {name: 'Créer un univers'})).toHaveAttribute('href', 'https://codex.test/studio?nouvel-univers'));
  await waitFor(() => expect(screen.getByLabelText('Univers')).toBeEnabled());
  expect(screen.getByLabelText('Univers')).toHaveValue('codex:universe/demo-world');
  expect(screen.getByText('Règles : D&D 5e · SRD 5.2.1')).toBeVisible();
  expect(screen.getByText(/Univers prêt à jouer : codex:universe\/demo-world/)).toBeVisible();
  view.unmount();
  history.replaceState(null, '', '/dashboard?universe=javascript:alert(1)&edition=%3Cb%3E');
  render(<App/>);
  await screen.findByRole('heading', {name: 'Nouvel univers'});
  await waitFor(() => expect(screen.getByLabelText('Univers')).toBeEnabled());
  expect(screen.getByLabelText('Univers')).toHaveValue('');
  expect(screen.getByText('Règles : Choisissez un univers')).toBeVisible();
  expect(screen.queryByText(/Univers prêt à jouer/)).toBeNull();
});
it('sends an anonymous player who scanned the TV rally QR back to the seat page after login', async () => {
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":null,"csrf_token":null}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    return new Response('{}');
  }));
  history.replaceState(null, '', '/games/11111111-1111-4111-8111-111111111111/seat');
  render(<App/>);
  await screen.findByRole('heading', {name: 'Retrouvez votre table.'});
  expect(location.pathname + location.search).toBe('/login?next='+encodeURIComponent('/games/11111111-1111-4111-8111-111111111111/seat'));
});
