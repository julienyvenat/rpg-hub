import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ApiError} from '../utils/api';
import {ActionForm, Feedback, field} from './Feedback';

type Selection = {
  campaign_ref: string; model_id: string | null; effective_model_id: string;
  choices: {id: string; label: string}[]; version: number; server_default: boolean;
};

export function CampaignModel({base}: {base: string}) {
  const {mutate} = useAuth();
  const selection = useResource<Selection>(base+'/model');
  const [notice, setNotice] = useState('');
  const [conflict, setConflict] = useState('');
  const data = selection.data;
  return <section className="panel"><h2>Modèle du MJ IA</h2>
    <p>Choisissez un modèle gratuit autorisé par le serveur. Ce choix s’applique aux prochains tours ; les tours déjà joués restent inchangés.</p>
    <Feedback error={selection.error} loading={!data && !selection.error}/>
    <Feedback error={conflict}/>
    {notice && <p role="status" className="notice">{notice}</p>}
    {selection.error && <button type="button" onClick={selection.reload}>Réessayer</button>}
    {data && <ActionForm key={data.version} label="Enregistrer le modèle" action={async form => {
      setNotice(''); setConflict('');
      try {
        await mutate(base+'/model', {model_id: field(form, 'model') || null, expected_version: data.version}, 'PUT');
        setNotice('Modèle enregistré pour les prochains tours.');
        selection.reload();
      } catch (error) {
        if (error instanceof ApiError && error.status === 409) {setConflict('Le choix a été modifié entre-temps. Le réglage actuel a été rechargé ; vérifiez-le avant de réessayer.'); selection.reload();}
        throw error;
      }
    }}><label>Modèle<select name="model" defaultValue={data.model_id ?? ''}>
      <option value="">Par défaut du serveur</option>
      {data.model_id && !data.choices.some(choice => choice.id === data.model_id) && <option value={data.model_id} disabled>Modèle précédent indisponible</option>}
      {data.choices.map(choice => <option key={choice.id} value={choice.id}>{choice.label}</option>)}
    </select></label><p>Modèle effectif : {data.choices.find(choice => choice.id === data.effective_model_id)?.label ?? data.effective_model_id}</p>
    <p>La connexion au fournisseur est gérée par le serveur. Aucune clé personnelle n’est nécessaire.</p></ActionForm>}
  </section>;
}
import {useState} from 'react';
