import {render, screen, fireEvent, within} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); history.replaceState(null, '', '/');});
it('invites a co-creator, removes them and joins another universe with a code', async () => {
  let co = [{user_id: 'user/22222222-2222-4222-8222-222222222222', username: 'cora', since: '2026-11-28T10:00:00Z'}];
  let joined: unknown[] = [];
  const calls: {path: string; method?: string; body?: unknown}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({path, method: options?.method, body: options?.body ? JSON.parse(String(options.body)) : undefined});
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":{"id":"user/11111111-1111-4111-8111-111111111111","username":"celia","role":"user"},"csrf_token":"csrf"}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.endsWith('/me/universes')) return new Response(JSON.stringify({owned: [{universe_id: 'universe/aube', name: 'Aube'}], co_created: joined}));
    if (path.endsWith('/universes/aube/invitations')) return new Response(JSON.stringify({token: 'code-'+'x'.repeat(40), universe_id: 'universe/aube', expires_at: '2026-12-05T10:00:00Z'}), {status: 201});
    if (path.includes('/universes/aube/co-creators/') && options?.method === 'DELETE') {co = []; return new Response('{"status":"ok"}');}
    if (path.endsWith('/universes/aube/co-creators')) return new Response(JSON.stringify({universe_id: 'universe/aube', items: co}));
    if (path.endsWith('/universe-invitations/accept')) {joined = [{universe_id: 'universe/brume', invited_by: 'gina', since: '2026-11-28T11:00:00Z'}]; return new Response('{"universe_id":"universe/brume"}');}
    return new Response('{}', {status: 404});
  }));
  history.replaceState(null, '', '/profile/universes');
  render(<App/>);
  expect(await screen.findByText('cora')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: "Créer un code d'invitation"}));
  expect(await screen.findByLabelText("Code d'invitation pour Aube")).toHaveValue('code-'+'x'.repeat(40));
  fireEvent.click(screen.getByRole('button', {name: 'Retirer'}));
  expect(await screen.findByText('Aucun co-créateur.')).toBeVisible();
  expect(calls.some(c => c.method === 'DELETE' && c.path.endsWith('/universes/aube/co-creators/22222222-2222-4222-8222-222222222222'))).toBe(true);
  fireEvent.change(screen.getByLabelText("Code d'invitation"), {target: {value: 'invitation-'+'y'.repeat(30)}});
  fireEvent.click(screen.getByRole('button', {name: 'Rejoindre'}));
  const row = (await screen.findByText('universe/brume')).closest('.member') as HTMLElement;
  expect(within(row).getByText(/invité par gina/)).toBeVisible();
  expect(calls.find(c => c.path.endsWith('/universe-invitations/accept'))?.body).toEqual({token: 'invitation-'+'y'.repeat(30)});
});
