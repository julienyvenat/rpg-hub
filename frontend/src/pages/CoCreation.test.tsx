import {render, screen, fireEvent, within} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); history.replaceState(null, '', '/');});
it('invites a co-creator, removes them and joins another universe with a code', async () => {
  let co = [{user_id: 'user/22222222-2222-4222-8222-222222222222', username: 'cora', role: 'co_creator', since: '2026-11-28T10:00:00Z'},
            {user_id: 'user/33333333-3333-4333-8333-333333333333', username: 'eve', role: 'contributor', since: '2026-11-28T10:00:00Z'}];
  let joined: unknown[] = [];
  const calls: {path: string; method?: string; body?: unknown}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({path, method: options?.method, body: options?.body ? JSON.parse(String(options.body)) : undefined});
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":{"id":"user/11111111-1111-4111-8111-111111111111","username":"celia","role":"user"},"csrf_token":"csrf"}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.endsWith('/me/universes')) return new Response(JSON.stringify({owned: [{universe_id: 'universe/aube', name: 'Aube'}], co_created: joined}));
    if (path.endsWith('/universes/aube/invitations')) return new Response(JSON.stringify({token: 'code-'+'x'.repeat(40), universe_id: 'universe/aube', role: 'contributor', expires_at: '2026-12-05T10:00:00Z'}), {status: 201});
    if (path.endsWith('/universes/aube/credits')) return new Response(JSON.stringify({universe_id: 'universe/aube', creator: 'celia', co_creators: co.filter(c => c.role === 'co_creator').map(c => c.username), contributors: co.filter(c => c.role === 'contributor').map(c => c.username)}));
    if (path.endsWith('/universes/brume/credits')) return new Response(JSON.stringify({universe_id: 'universe/brume', creator: 'gina', co_creators: ['celia'], contributors: []}));
    if (path.includes('/universes/aube/co-creators/') && options?.method === 'DELETE') {co = co.filter(c => !path.endsWith(c.user_id.slice(5))); return new Response('{"status":"ok"}');}
    if (path.endsWith('/universes/aube/co-creators')) return new Response(JSON.stringify({universe_id: 'universe/aube', items: co}));
    if (path.endsWith('/universe-invitations/accept')) {joined = [{universe_id: 'universe/brume', invited_by: 'gina', role: 'co_creator', since: '2026-11-28T11:00:00Z'}]; return new Response('{"universe_id":"universe/brume"}');}
    return new Response('{}', {status: 404});
  }));
  history.replaceState(null, '', '/profile/universes');
  render(<App/>);
  expect(await screen.findByText('cora')).toBeVisible();
  expect(screen.getByText(/contributeur depuis/)).toBeVisible();
  expect(await screen.findByText('Crédits : celia (création), cora (co-création), eve (contributions)')).toBeVisible();
  fireEvent.change(screen.getByLabelText("Rôle de l'invité dans Aube"), {target: {value: 'contributor'}});
  fireEvent.click(screen.getByRole('button', {name: "Créer un code d'invitation"}));
  expect(await screen.findByLabelText("Code d'invitation pour Aube")).toHaveValue('code-'+'x'.repeat(40));
  expect(calls.find(c => c.path.endsWith('/invitations'))?.body).toEqual({role: 'contributor'});
  expect(screen.getByText(/Code à transmettre à un contributeur/)).toBeVisible();
  fireEvent.click(screen.getAllByRole('button', {name: 'Retirer'})[1]);
  await vi.waitFor(() => expect(screen.queryByText('eve')).toBeNull());
  fireEvent.click(screen.getByRole('button', {name: 'Retirer'}));
  expect(await screen.findByText('Aucun co-créateur ni contributeur.')).toBeVisible();
  expect(calls.some(c => c.method === 'DELETE' && c.path.endsWith('/universes/aube/co-creators/22222222-2222-4222-8222-222222222222'))).toBe(true);
  fireEvent.change(screen.getByLabelText("Code d'invitation"), {target: {value: 'invitation-'+'y'.repeat(30)}});
  fireEvent.click(screen.getByRole('button', {name: 'Rejoindre'}));
  const row = (await screen.findByText('universe/brume')).closest('.member') as HTMLElement;
  expect(within(row).getByText(/co-créateur, invité par gina/)).toBeVisible();
  expect(await within(row).findByText('Crédits : gina (création), celia (co-création)')).toBeVisible();
  expect(calls.find(c => c.path.endsWith('/universe-invitations/accept'))?.body).toEqual({token: 'invitation-'+'y'.repeat(30)});
});
it('shares a universe without its scenarios, shares one scenario apart and receives a share link', async () => {
  let sharing = {universe_id: 'universe/aube', level: 'private', recipients: [{user_id: 'user/22222222-2222-4222-8222-222222222222', username: 'cora'}], scenarios: [] as unknown[], publications: [] as unknown[]};
  const calls: {path: string; method?: string; body?: unknown}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : undefined;
    calls.push({path, method: options?.method, body});
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":{"id":"user/11111111-1111-4111-8111-111111111111","username":"celia","role":"user"},"csrf_token":"csrf"}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.endsWith('/me/universes')) return new Response(JSON.stringify({owned: [{universe_id: 'universe/aube', name: 'Aube'}], co_created: []}));
    if (path.endsWith('/universes/aube/co-creators')) return new Response(JSON.stringify({universe_id: 'universe/aube', items: []}));
    if (path.includes('/games/scenarios?universe_ref=codex%3Auniverse%2Faube')) return new Response(JSON.stringify({items: [{id: 'codex:scenario/brume', name: 'La brume'}]}));
    if (path.endsWith('/universes/aube/sharing') && options?.method === 'PUT') {
      sharing = body.scenario_id ? {...sharing, scenarios: [{scenario_id: body.scenario_id, level: body.level, recipients: []}]} : {...sharing, level: body.level};
      return new Response(JSON.stringify(body));
    }
    if (path.endsWith('/universes/aube/sharing')) return new Response(JSON.stringify(sharing));
    if (path.includes('/sharing/recipients/') && options?.method === 'DELETE') {sharing = {...sharing, recipients: []}; return new Response('{"status":"ok"}');}
    if (path.endsWith('/universes/aube/share-links')) return new Response(JSON.stringify({token: 'share-'+'z'.repeat(40), universe_id: 'universe/aube', scenario_id: body.scenario_id, expires_at: '2027-01-05T10:00:00Z'}), {status: 201});
    if (path.endsWith('/share-links/accept')) return new Response('{"universe_id":"universe/nuit","scenario_id":null}');
    return new Response('{}', {status: 404});
  }));
  history.replaceState(null, '', '/profile/universes?partage=received-'+'w'.repeat(30));
  render(<App/>);
  fireEvent.change(await screen.findByLabelText('Partage de Aube'), {target: {value: 'people'}});
  fireEvent.click(within(screen.getByLabelText('Partage de Aube').closest('form') as HTMLElement).getByRole('button', {name: 'Enregistrer'}));
  await vi.waitFor(() => expect(calls.find(c => c.method === 'PUT')?.body).toEqual({level: 'people', scenario_id: null, rights_declaration: false}));
  fireEvent.change(await screen.findByLabelText('Scénario La brume'), {target: {value: 'public'}});
  fireEvent.click(within(screen.getByLabelText('Scénario La brume').closest('form') as HTMLElement).getByRole('checkbox'));  // PU-23
  fireEvent.click(within(screen.getByLabelText('Scénario La brume').closest('form') as HTMLElement).getByRole('button', {name: 'Enregistrer'}));
  await vi.waitFor(() => expect(calls.filter(c => c.method === 'PUT')[1]?.body).toEqual({level: 'public', scenario_id: 'scenario/brume', rights_declaration: true}));
  fireEvent.click(await screen.findByRole('button', {name: 'Retirer'}));
  await vi.waitFor(() => expect(calls.some(c => c.method === 'DELETE' && c.path.endsWith('/universes/aube/sharing/recipients/22222222-2222-4222-8222-222222222222'))).toBe(true));
  fireEvent.change(await screen.findByLabelText('Ce que partage le lien de Aube'), {target: {value: 'scenario/brume'}});
  fireEvent.click(screen.getByRole('button', {name: 'Créer un lien de partage'}));
  expect(await screen.findByLabelText('Lien de partage pour Aube')).toHaveValue(location.origin+'/profile/universes?partage=share-'+'z'.repeat(40));
  expect(calls.find(c => c.path.endsWith('/share-links'))?.body).toEqual({scenario_id: 'scenario/brume'});
  expect(screen.getByLabelText('Lien de partage')).toHaveValue('received-'+'w'.repeat(30));
  fireEvent.click(screen.getByRole('button', {name: 'Recevoir'}));
  expect(await screen.findByText(/Reçu : universe\/nuit/)).toBeVisible();
  expect(calls.find(c => c.path.endsWith('/share-links/accept'))?.body).toEqual({token: 'received-'+'w'.repeat(30)});
});
it('explains the missing rights declaration and shows the moderation status of a publication', async () => {
  const sharing = {universe_id: 'universe/aube', level: 'public', recipients: [], scenarios: [], publications: [
    {scenario_id: null, status: 'published', declared_at: '2026-12-29T08:00:00Z', warning: 'Retirez la marque déposée.', warned_at: '2026-12-29T09:00:00Z'},
    {scenario_id: 'scenario/brume', status: 'withdrawn', declared_at: '2026-12-29T08:00:00Z', warning: null, warned_at: null}]};
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":{"id":"user/11111111-1111-4111-8111-111111111111","username":"celia","role":"user"},"csrf_token":"csrf"}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.endsWith('/me/universes')) return new Response(JSON.stringify({owned: [{universe_id: 'universe/aube', name: 'Aube'}], co_created: []}));
    if (path.endsWith('/universes/aube/co-creators')) return new Response(JSON.stringify({universe_id: 'universe/aube', items: []}));
    if (path.includes('/games/scenarios?')) return new Response(JSON.stringify({items: [{id: 'codex:scenario/brume', name: 'La brume'}]}));
    if (path.endsWith('/universes/aube/sharing') && options?.method === 'PUT') return new Response(JSON.stringify({error: {code: 'validation_error', message: 'x', details: [{code: 'rights_declaration_required'}]}, request_id: 'r'}), {status: 422});
    if (path.endsWith('/universes/aube/sharing')) return new Response(JSON.stringify(sharing));
    return new Response('{}', {status: 404});
  }));
  history.replaceState(null, '', '/profile/universes');
  render(<App/>);
  expect(await screen.findByText(/Avertissement de la modération : Retirez la marque déposée\./)).toBeVisible();
  expect(screen.getByText(/Retiré de la bibliothèque par la modération/)).toBeVisible();
  expect(screen.getByText(/Publié dans la bibliothèque, déclaration du/)).toBeVisible();
  fireEvent.click(within(screen.getByLabelText('Partage de Aube').closest('form') as HTMLElement).getByRole('button', {name: 'Enregistrer'}));
  expect(await screen.findByText(/Cochez la déclaration de droits/)).toBeVisible();
});
