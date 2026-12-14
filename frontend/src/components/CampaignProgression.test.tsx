import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import {CampaignProgression} from './CampaignProgression';
import {ApiError} from '../utils/api';
import type {Campaign} from '../types';

const mutate = vi.fn();
const reload = vi.fn();
vi.mock('../context/AuthContext', () => ({useAuth: () => ({mutate})}));
afterEach(() => {vi.clearAllMocks();});
const campaign = {id: 'campaign/demo', names: {fr: 'Demo'}, name: 'Demo', owner_id: 'user/gm', universe_ref: 'codex:universe/demo',
  edition_id: 'dnd5e-srd-5.2.1', gm_type: 'human', version: 4,
  progression: {mode: 'xp', absents_included: true, hit_points: 'average'}} as Campaign;

it('saves milestones, absents excluded and rolled hit points with the observed version', async () => {
  mutate.mockResolvedValue({});
  render(<CampaignProgression base="/campaigns/demo" campaign={campaign} reload={reload}/>);
  fireEvent.change(screen.getByLabelText('Mode de progression'), {target: {value: 'milestones'}});
  fireEvent.click(screen.getByLabelText("Les absents reçoivent l'XP et les jalons"));
  fireEvent.change(screen.getByLabelText('Points de vie à la montée de niveau'), {target: {value: 'roll'}});
  fireEvent.click(screen.getByRole('button', {name: 'Enregistrer la progression'}));
  await waitFor(() => expect(mutate).toHaveBeenCalledWith('/campaigns/demo/progression',
    {mode: 'milestones', absents_included: false, hit_points: 'roll', expected_version: 4}, 'PUT'));
  expect(await screen.findByText('Progression enregistrée.')).toBeVisible();
});

it('explains that the setting waits for the end of the session', async () => {
  mutate.mockRejectedValue(new ApiError(409, 'session_in_progress'));
  render(<CampaignProgression base="/campaigns/demo" campaign={campaign} reload={reload}/>);
  fireEvent.click(screen.getByRole('button', {name: 'Enregistrer la progression'}));
  expect(await screen.findByText(/modifiez la progression entre deux sessions/)).toBeVisible();
  expect(reload).not.toHaveBeenCalled();
});
