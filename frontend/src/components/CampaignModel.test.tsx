import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import {CampaignModel} from './CampaignModel';
import {ApiError} from '../utils/api';

const mutate = vi.fn();
const reload = vi.fn();
const state = {data: {campaign_ref:'campaign/demo',model_id:null as string|null,effective_model_id:'vendor/a:free',choices:[{id:'vendor/a:free',label:'Gratuit A'},{id:'vendor/b:free',label:'Gratuit B'}],version:3,server_default:true},error:'',reload};
vi.mock('../context/AuthContext', () => ({useAuth: () => ({mutate})}));
vi.mock('../hooks/useResource', () => ({useResource: () => state}));
afterEach(() => {vi.clearAllMocks();});

it('saves a free catalogue choice with its observed version', async () => {
  mutate.mockResolvedValue({});
  render(<CampaignModel base="/campaigns/demo"/>);
  expect(screen.getByLabelText('Modèle')).toHaveValue('');
  expect(screen.getByText('Modèle effectif : Gratuit A')).toBeVisible();
  fireEvent.change(screen.getByLabelText('Modèle'),{target:{value:'vendor/b:free'}});
  fireEvent.click(screen.getByRole('button',{name:'Enregistrer le modèle'}));
  await waitFor(() => expect(mutate).toHaveBeenCalledWith('/campaigns/demo/model',{model_id:'vendor/b:free',expected_version:3},'PUT'));
  expect(await screen.findByText('Modèle enregistré pour les prochains tours.')).toBeVisible();
  expect(reload).toHaveBeenCalledTimes(1);
});

it('restores the server default as null', async () => {
  mutate.mockResolvedValue({});
  render(<CampaignModel base="/campaigns/demo"/>);
  fireEvent.click(screen.getByRole('button',{name:'Enregistrer le modèle'}));
  await waitFor(() => expect(mutate).toHaveBeenCalledWith('/campaigns/demo/model',{model_id:null,expected_version:3},'PUT'));
});

it('reloads a concurrent change and explains why it must be reviewed', async () => {
  mutate.mockRejectedValue(new ApiError(409,'conflict'));
  render(<CampaignModel base="/campaigns/demo"/>);
  fireEvent.click(screen.getByRole('button',{name:'Enregistrer le modèle'}));
  expect(await screen.findByText(/Le choix a été modifié entre-temps/)).toBeVisible();
  expect(reload).toHaveBeenCalledTimes(1);
  expect(screen.queryByText('Modèle enregistré pour les prochains tours.')).not.toBeInTheDocument();
});
