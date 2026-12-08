import {render, screen, fireEvent, within} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); history.replaceState(null, '', '/');});
it('sets private lines and veils for the profile, then a campaign override and back to the defaults', async () => {
  const themes = {items: [{id: 'torture', label: 'Torture'}, {id: 'gore', label: 'Gore et mutilations'}]};
  let profile = {scope: 'profile', source: 'profile', items: [] as unknown[]};
  let campaign: typeof profile | null = null;
  const calls: {path: string; method?: string; body?: unknown}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : undefined;
    calls.push({path, method: options?.method, body});
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":{"id":"user/test","username":"alice","role":"user"},"csrf_token":"csrf"}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.includes('/limits/themes')) return new Response(JSON.stringify(themes));
    if (path.includes('/campaigns?')) return new Response(JSON.stringify({items: [{id: 'campaign/11111111-1111-4111-8111-111111111111', name: 'Le Phare', names: {}, owner_id: 'user/x', universe_ref: 'codex:universe/demo', edition_id: 'srd', gm_type: 'ai', version: 1}], total: 1, limit: 100, offset: 0}));
    if (path.endsWith('/me/limits')) { if (options?.method === 'PUT') profile = {...profile, items: body.items}; return new Response(JSON.stringify(profile)); }
    if (path.endsWith('/me/campaigns/11111111-1111-4111-8111-111111111111/limits')) {
      if (options?.method === 'PUT') campaign = {scope: 'campaign', source: 'campaign', items: body.items};
      if (options?.method === 'DELETE') campaign = null;
      return new Response(JSON.stringify(campaign ?? {...profile, scope: 'campaign'}));
    }
    return new Response('{}');
  }));
  history.replaceState(null, '', '/profile/limits');
  render(<App/>);
  expect(await screen.findByText(/pas même l'hôte/)).toBeVisible();
  expect(screen.getByText(/Claude MJ/)).toBeVisible();
  fireEvent.change(await screen.findByLabelText('Torture'), {target: {value: 'line'}});
  fireEvent.change(screen.getByLabelText('Gore et mutilations'), {target: {value: 'veil'}});
  fireEvent.change(screen.getByLabelText('Votre limite'), {target: {value: 'Les noyades'}});
  fireEvent.click(screen.getByRole('button', {name: 'Ajouter'}));
  expect(screen.getByText('Les noyades')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Enregistrer mes limites'}));
  expect(await screen.findByText('Action effectuée.')).toBeVisible();
  expect(calls.find(c => c.method === 'PUT')?.body).toEqual({items: [
    {type: 'line', theme: 'torture'}, {type: 'veil', theme: 'gore'}, {type: 'line', text: 'Les noyades'}]});
  // Une campagne reprend les limites du profil ; on la change, puis on revient au profil.
  fireEvent.change(screen.getByLabelText('Pour'), {target: {value: 'campaign/11111111-1111-4111-8111-111111111111'}});
  expect(await screen.findByText(/Vos limites par défaut s'appliquent/)).toBeVisible();
  expect(screen.getByLabelText('Torture')).toHaveValue('line');
  fireEvent.change(screen.getByLabelText('Torture'), {target: {value: 'veil'}});
  fireEvent.click(screen.getByRole('button', {name: 'Enregistrer mes limites'}));
  expect(await screen.findByText(/Limites propres à cette campagne/)).toBeVisible();
  const free = screen.getByRole('list', {name: 'Vos limites écrites'});
  fireEvent.click(within(free).getByRole('button', {name: 'Retirer « Les noyades »'}));
  expect(within(free).queryByText('Les noyades')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: 'Reprendre mes limites par défaut'}));
  expect(await screen.findByText(/Vos limites par défaut s'appliquent/)).toBeVisible();
  expect(calls.some(c => c.method === 'DELETE' && c.path.endsWith('/me/campaigns/11111111-1111-4111-8111-111111111111/limits'))).toBe(true);
});
