import {render, screen, fireEvent, within} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); localStorage.removeItem('hub-lang'); history.replaceState(null, '', '/');});
const me = '{"user":{"id":"user/alice","username":"alice","role":"user"},"csrf_token":"csrf"}';
const campaign = (id: string, name: string, finished: boolean) => ({id: 'campaign/'+id, names: {fr: name}, name, owner_id: 'user/alice', universe_ref: 'codex:universe/u', edition_id: 'dnd5e-srd-5.2.1', gm_type: 'human', version: 1, progression: {mode: 'xp', absents_included: true, hit_points: 'average'}, finished});
function stub(items: unknown[]) {
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('/auth/me?optional=true')) return new Response(me);
    if (path.endsWith('/ui/config')) return new Response('{"characters":"https://characters.test","codex":"https://codex.test","rules":"https://rules.test"}');
    if (path.endsWith('/games/current')) return new Response('{"items":[]}');
    if (path.includes('/campaigns?')) return new Response(JSON.stringify({items, total: items.length, limit: 20, offset: 0}));
    return new Response('{"status":"none","items":[],"total":0}');
  }));
}
it('folds the finished campaigns under « Parties terminées (N) » and keeps the others in the list (YVE-572)', async () => {
  localStorage.setItem('hub-lang', 'fr'); history.replaceState(null, '', '/dashboard');
  stub([campaign('1', 'Le phare', false), campaign('2', 'La crypte', true), campaign('3', 'Les brumes', true), campaign('4', 'Le port', false)]);
  render(<App/>);
  const main = await screen.findByRole('group', {name: 'Vos campagnes'});
  expect(within(main).getAllByRole('link').map(a => a.textContent)).toEqual([expect.stringContaining('Le phare'), expect.stringContaining('Le port')]);
  const summary = screen.getByText('Parties terminées (2)');
  const group = summary.closest('details')!;
  expect(group).not.toHaveAttribute('open');
  expect(group.compareDocumentPosition(main) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
  fireEvent.click(summary);
  expect(group).toHaveAttribute('open');
  expect(within(group).getAllByRole('link').map(a => a.textContent)).toEqual([expect.stringContaining('La crypte'), expect.stringContaining('Les brumes')]);
});
it('shows no folded group when every campaign is running or planned (YVE-572)', async () => {
  localStorage.setItem('hub-lang', 'fr'); history.replaceState(null, '', '/dashboard');
  stub([campaign('1', 'Le phare', false)]);
  render(<App/>);
  await screen.findByRole('group', {name: 'Vos campagnes'});
  expect(screen.queryByText(/Parties terminées/)).toBeNull();
});
