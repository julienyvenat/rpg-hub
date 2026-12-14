import {useState} from 'react';
import {useAuth} from '../context/AuthContext';
import {ApiError} from '../utils/api';
import {ActionForm, field} from './Feedback';
import type {Campaign, Progression} from '../types';

export const DEFAULT_PROGRESSION: Progression = {mode: 'xp', absents_included: true, hit_points: 'average'};

export const readProgression = (form: FormData): Progression => ({
  mode: field(form, 'progression_mode') === 'milestones' ? 'milestones' : 'xp',
  absents_included: form.get('absents_included') === 'on',
  hit_points: field(form, 'hit_points') === 'roll' ? 'roll' : 'average',
});

/** Champs de progression (XP-1, XP-6, XP-9) : création de la campagne, lancement d'une partie et réglage du MJ. */
export function ProgressionFields({value = DEFAULT_PROGRESSION}: {value?: Progression}) {
  return <fieldset className="settings"><legend>Progression des personnages</legend>
    <label>Mode de progression<select name="progression_mode" defaultValue={value.mode}>
      <option value="xp">Points d'expérience (XP)</option><option value="milestones">Jalons du scénario</option>
    </select></label>
    <label className="check"><input name="absents_included" type="checkbox" defaultChecked={value.absents_included}/>Les absents reçoivent l'XP et les jalons</label>
    <label>Points de vie à la montée de niveau<select name="hit_points" defaultValue={value.hit_points}>
      <option value="average">Moyenne du dé de vie</option><option value="roll">Lancer du dé de vie</option>
    </select></label>
    <small>Le groupe progresse ensemble. Modifiable ensuite entre deux sessions par l'hôte ou le MJ.</small>
  </fieldset>;
}

export function CampaignProgression({base, campaign, reload}: {base: string; campaign: Campaign; reload: () => void}) {
  const {mutate} = useAuth();
  const [notice, setNotice] = useState('');
  return <section className="panel"><h2>Progression</h2>
    {notice && <p role="status" className="notice">{notice}</p>}
    <ActionForm key={campaign.version} label="Enregistrer la progression" action={async form => {
      setNotice('');
      try {
        await mutate(base+'/progression', {...readProgression(form), expected_version: campaign.version}, 'PUT');
        setNotice('Progression enregistrée.'); reload();
      } catch (error) {
        if (error instanceof ApiError && error.status === 409 && error.code === 'session_in_progress') {
          throw new Error('Une session est ouverte ou en cours : modifiez la progression entre deux sessions.');
        }
        if (error instanceof ApiError && error.status === 409) {reload(); throw new Error('La campagne a été modifiée entre-temps. Vérifiez le réglage rechargé avant de réessayer.');}
        throw error;
      }
    }}><ProgressionFields value={campaign.progression}/></ActionForm>
  </section>;
}
