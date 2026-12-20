import {act, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {JournalExport} from './JournalExport';
import {ApiError} from '../utils/api';

const mutate = vi.fn();
const api = vi.fn();
vi.mock('../context/AuthContext', () => ({useAuth: () => ({mutate})}));
vi.mock('../utils/api', async original => ({...(await original<typeof import('../utils/api')>()), api: (...args: unknown[]) => api(...args)}));
const job = (status: string, progress: number) => ({id: 'journal-export/0e7c1f2a-0000-4000-8000-000000000000', status, progress, error: null});
beforeEach(() => {localStorage.setItem('hub-lang', 'fr'); vi.useFakeTimers({shouldAdvanceTime: true});});
afterEach(() => {vi.clearAllMocks(); vi.useRealTimers(); localStorage.clear();});

it('exports the players version with a progress bar, then downloads it once ready', async () => {
  const clicked = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
  mutate.mockResolvedValue(job('running', 15));
  api.mockResolvedValueOnce(job('running', 60)).mockResolvedValueOnce(job('ready', 100));
  render(<JournalExport base="/campaigns/demo" gm={false}/>);
  expect(screen.queryByRole('button', {name: 'Version complète (MJ seul)'})).not.toBeInTheDocument();
  fireEvent.click(screen.getByLabelText('Encre légère (pour imprimer)'));
  fireEvent.click(screen.getByRole('button', {name: 'Exporter en PDF'}));
  await waitFor(() => expect(mutate).toHaveBeenCalledWith('/campaigns/demo/journal-exports', {version: 'players', ink: 'light', lang: 'fr'}));
  expect(await screen.findByLabelText('Préparation du journal')).toHaveAttribute('value', '15');
  expect(screen.getByRole('button', {name: 'Exporter en PDF'})).toBeDisabled();
  await act(async () => {await vi.advanceTimersByTimeAsync(1500);});
  expect(await screen.findByText('Votre journal est prêt : le téléchargement démarre.')).toBeVisible();
  expect(api).toHaveBeenCalledWith('/journal-exports/0e7c1f2a-0000-4000-8000-000000000000');
  expect(clicked).toHaveBeenCalledTimes(1);
});

it('offers the full version to the GM and explains a running export, in English too', async () => {
  localStorage.setItem('hub-lang', 'en');
  mutate.mockRejectedValue(new ApiError(409, 'export_in_progress'));
  render(<JournalExport base="/campaigns/demo" gm={true}/>);
  fireEvent.click(screen.getByRole('button', {name: 'Full version (GM only)'}));
  await waitFor(() => expect(mutate).toHaveBeenCalledWith('/campaigns/demo/journal-exports', {version: 'gm', ink: 'normal', lang: 'en'}));
  expect(await screen.findByText('An export is already running.')).toBeVisible();
});
