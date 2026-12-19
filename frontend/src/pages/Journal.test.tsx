import {render, screen, within} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); history.replaceState(null, '', '/'); localStorage.clear();});
const entry = (sequence: number, type: string, text: string, data: Record<string, unknown>) =>
  ({id: 'id-' + sequence, sequence, type, text, data, visibility: 'public', sender_ref: 'service/table', created_at: '2026-12-19T10:00:00Z'});

it('JU-17: the journal tells a real die from a virtual one, and keeps the correction note', async () => {
  localStorage.setItem('hub-lang', 'fr');
  const items = [entry(1, 'roll', 'Perception', {source: 'manual', total: 19}), entry(2, 'roll', 'Initiative', {source: 'server', total: 12}),
    entry(3, 'roll', 'Correction du jet par le joueur · Perception : 19 → 14', {source: 'manual', corrects: 'roll/x', previous_total: 19, total: 14}),
    entry(4, 'message', 'Bonsoir', {})];
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":{"id":"user/test","username":"alice","role":"user"},"csrf_token":"csrf"}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.includes('/journal?')) return new Response(JSON.stringify({items, total: 4, limit: 20, offset: 0}));
    if (path.includes('/context')) return new Response(JSON.stringify({session: {name: 'Le Phare'}}));
    return new Response('{}');
  }));
  history.replaceState(null, '', '/sessions/11111111-1111-4111-8111-111111111111/journal');
  render(<App/>);
  const rows = await screen.findAllByRole('article');
  expect(rows).toHaveLength(4);
  expect(within(rows[0]).getByRole('img', {name: 'Vrai dé'})).toBeVisible();
  expect(within(rows[1]).getByRole('img', {name: 'Dé virtuel'})).toBeVisible();
  expect(within(rows[2]).getByRole('img', {name: 'Vrai dé'})).toBeVisible();
  expect(within(rows[2]).getByText(/Correction du jet par le joueur/)).toBeVisible();
  expect(within(rows[3]).queryByRole('img')).toBeNull();
});
