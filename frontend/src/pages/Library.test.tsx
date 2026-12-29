import {render, screen, fireEvent, within} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); history.replaceState(null, '', '/');});
// Bibliothèque publique (PU-22 à PU-25) : fiche d'aperçu, genre, avis, signalement.
const card = {universe_id: 'universe/aube', name: 'Aube', summary: 'Un monde de lanternes.', genre: ['fantasy'], cover: 'asset/aube', sensitive_themes: ['horror'], recommended_level: 3,
  systems: ['srd-5.2.1'], creator: {user_id: 'user/22222222-2222-4222-8222-222222222222', username: 'cora'}, rating: 4.5, reviews: 2, campaigns: 3,
  scenarios: [{universe_id: 'universe/aube', scenario_id: 'scenario/brume', name: 'La brume', summary: 'Une nuit blanche.', sensitive_themes: ['horror']}]};
it('browses public universes by genre, reads reviews, rates and reports', async () => {
  const calls: {path: string; method?: string; body?: unknown}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({path, method: options?.method, body: options?.body ? JSON.parse(String(options.body)) : undefined});
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":{"id":"user/11111111-1111-4111-8111-111111111111","username":"celia","role":"user"},"csrf_token":"csrf"}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.includes('/library?genre=fantasy')) return new Response(JSON.stringify({items: [], orphan_scenarios: [], total: 0, limit: 24, offset: 0}));
    if (path.endsWith('/library')) return new Response(JSON.stringify({items: [card], orphan_scenarios: [], total: 1, limit: 24, offset: 0}));
    if (path.endsWith('/library/aube/reviews')) return new Response(JSON.stringify({universe_id: 'universe/aube', items: [{user_id: 'user/3', username: 'eve', rating: 5, comment: 'Superbe', at: '2026-12-29T10:00:00Z'}]}));
    if (path.endsWith('/library/aube/review') || path.endsWith('/library/aube/reports')) return new Response('{"status":"ok"}', {status: options?.method === 'POST' ? 201 : 200});
    return new Response('{}', {status: 404});
  }));
  history.replaceState(null, '', '/bibliotheque');
  render(<App/>);
  const aube = await screen.findByRole('article', {name: 'Aube'});
  expect(within(aube).getByText('Un monde de lanternes.')).toBeVisible();
  expect(within(aube).getByText(/niveau conseillé 3/)).toBeVisible();
  expect(within(aube).getByText(/systèmes : srd-5.2.1/)).toBeVisible();
  expect(within(aube).getAllByText(/Thèmes sensibles déclarés : horror/).length).toBe(2);
  expect(within(aube).getByText(/4,5 \/ 5 \(2 avis\) · 3 campagnes jouées/)).toBeVisible();
  expect(within(aube).getByText('La brume')).toBeVisible();
  fireEvent.click(within(aube).getByRole('button', {name: 'Voir les avis'}));
  expect(await within(aube).findByText(/Superbe/)).toBeVisible();
  fireEvent.change(within(aube).getByLabelText('Note de Aube'), {target: {value: '4'}});
  fireEvent.click(within(aube).getByRole('button', {name: 'Publier mon avis'}));
  await vi.waitFor(() => expect(calls.find(c => c.method === 'PUT')?.body).toEqual({rating: 4, comment: ''}));
  fireEvent.change(within(aube).getByLabelText('Motif du signalement de Aube'), {target: {value: 'rights'}});
  fireEvent.click(within(aube).getByRole('button', {name: 'Signaler cet univers'}));
  await vi.waitFor(() => expect(calls.find(c => c.method === 'POST' && c.path.endsWith('/library/aube/reports'))?.body).toEqual({reason: 'rights', comment: ''}));
  fireEvent.change(screen.getByLabelText('Genre'), {target: {value: 'fantasy'}});
  await vi.waitFor(() => expect(calls.some(c => c.path.endsWith('/library?genre=fantasy'))).toBe(true));
});
it('does not offer a review nor a report on its own universe', async () => {
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":{"id":"user/22222222-2222-4222-8222-222222222222","username":"cora","role":"user"},"csrf_token":"csrf"}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.endsWith('/library')) return new Response(JSON.stringify({items: [card], orphan_scenarios: [{universe_id: 'universe/lune', scenario_id: 'scenario/solo', name: 'Solo', summary: '', sensitive_themes: []}], total: 1, limit: 24, offset: 0}));
    if (path.endsWith('/library/aube/reviews')) return new Response(JSON.stringify({universe_id: 'universe/aube', items: []}));
    return new Response('{}', {status: 404});
  }));
  history.replaceState(null, '', '/bibliotheque');
  render(<App/>);
  const aube = await screen.findByRole('article', {name: 'Aube'});
  fireEvent.click(within(aube).getByRole('button', {name: 'Voir les avis'}));
  expect(await within(aube).findByText('Aucun avis.')).toBeVisible();
  expect(within(aube).queryByRole('button', {name: 'Publier mon avis'})).toBeNull();
  expect(within(aube).queryByRole('button', {name: 'Signaler cet univers'})).toBeNull();
  expect(screen.getByText('Solo')).toBeVisible();
  expect(screen.getByText('Aucun thème sensible déclaré')).toBeVisible();
});
