import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {Souvenir, SouvenirNotices} from './Souvenir';

const mutate = vi.fn();
const api = vi.fn();
vi.mock('../context/AuthContext', () => ({useAuth: () => ({mutate})}));
vi.mock('../utils/api', async original => ({...(await original<typeof import('../utils/api')>()), api: (...args: unknown[]) => api(...args)}));
const item = (version: string, lang: string, status = 'ready') => ({version, lang, status, size: status === 'ready' ? 1000 : null});
beforeEach(() => localStorage.setItem('hub-lang', 'fr'));
afterEach(() => {vi.clearAllMocks(); vi.restoreAllMocks(); localStorage.clear();});

it('lets the GM end the campaign after a confirmation', async () => {
  api.mockResolvedValueOnce({ended_at: null, items: []}).mockResolvedValue({ended_at: '2026-12-20T10:00:00Z', items: [item('players', 'fr', 'pending')]});
  mutate.mockResolvedValue({ended_at: '2026-12-20T10:00:00Z'});
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
  render(<Souvenir base="/campaigns/demo" gm={true}/>);
  const button = await screen.findByRole('button', {name: 'Terminer la campagne'});
  fireEvent.click(button);
  expect(mutate).not.toHaveBeenCalled();
  fireEvent.click(button);
  await waitFor(() => expect(mutate).toHaveBeenCalledWith('/campaigns/demo/end'));
  expect(confirm).toHaveBeenCalledTimes(2);
  expect(await screen.findByText('Le journal souvenir est en préparation…')).toBeVisible();
});

it('offers a player the players version in the language of the device only', async () => {
  api.mockResolvedValue({ended_at: '2026-12-20T10:00:00Z', items: [item('players', 'fr'), item('players', 'en')]});
  const {unmount} = render(<Souvenir base="/campaigns/demo" gm={false}/>);
  const link = await screen.findByRole('link', {name: 'Télécharger le journal souvenir'});
  expect(link).toHaveAttribute('href', '/api/v1/campaigns/demo/souvenirs/players/fr');
  expect(screen.getAllByRole('link')).toHaveLength(1);
  unmount();
  localStorage.setItem('hub-lang', 'en');
  render(<Souvenir base="/campaigns/demo" gm={false}/>);
  expect(await screen.findByRole('link', {name: 'Download the souvenir journal'})).toHaveAttribute('href', '/api/v1/campaigns/demo/souvenirs/players/en');
});

it('shows nothing to a player before the end, and the full version and a retry to the GM', async () => {
  api.mockResolvedValueOnce({ended_at: null, items: []});
  const {container, unmount} = render(<Souvenir base="/campaigns/demo" gm={false}/>);
  await waitFor(() => expect(api).toHaveBeenCalled());
  expect(container).toBeEmptyDOMElement();
  unmount();
  api.mockResolvedValue({ended_at: '2026-12-20T10:00:00Z', items: [item('players', 'fr', 'failed'), item('gm', 'fr')]});
  mutate.mockResolvedValue({ended_at: '2026-12-20T10:00:00Z'});
  render(<Souvenir base="/campaigns/demo" gm={true}/>);
  expect(await screen.findByRole('link', {name: 'Version complète (MJ seul)'})).toHaveAttribute('href', '/api/v1/campaigns/demo/souvenirs/gm/fr');
  expect(screen.getByText('Le journal souvenir n’a pas pu être écrit.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Réessayer'}));
  await waitFor(() => expect(mutate).toHaveBeenCalledWith('/campaigns/demo/end'));
});

it('tells each member which souvenir is waiting for them', async () => {
  api.mockResolvedValue({items: [{campaign_ref: 'campaign/0e7c1f2a-0000-4000-8000-000000000000', name: 'Le phare'}], unseen: 1});
  render(<MemoryRouter><SouvenirNotices/></MemoryRouter>);
  expect(await screen.findByText(/Le journal souvenir de « Le phare » est prêt\./)).toBeVisible();
  expect(screen.getByRole('link', {name: 'Le télécharger →'})).toHaveAttribute('href', '/campaigns/0e7c1f2a-0000-4000-8000-000000000000');
});
