import {useState} from 'react';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback} from './Feedback';
import type {ClaudeHelp as Help} from '../types';
// CM-24 : l'aide du joueur par Claude est activée par défaut ; le joueur la coupe pour lui, le MJ pour tous ou pour un joueur.
export function ClaudeHelp({base}: {base: string}) {
  const {mutate} = useAuth(); const resource = useResource<Help>(base+'/claude-help'); const [view, setView] = useState<Help | null>(null);
  const data = view ?? resource.data;
  if (!data) return <Feedback error={resource.error} loading={!resource.error}/>;
  const set = async (target: string, enabled: boolean) => setView(await mutate<Help>(base+'/claude-help', {target, enabled}, 'PUT'));
  return <section className="panel"><h2>Aide du joueur par Claude</h2><p>Un joueur peut brancher son propre Claude pour l'aider : questions sur sa fiche, les règles et ce que son personnage sait. Cette aide ne voit que ce que voit le joueur et ne propose aucune action.</p>
    {data.role === 'gm' ? <><p>Pour toute la campagne : {data.campaign_enabled ? 'activée' : 'désactivée'}.</p><ActionForm label={data.campaign_enabled ? 'Désactiver pour tous' : 'Réactiver pour tous'} action={() => set('campaign', !data.campaign_enabled)}><span className="sr-only">Aide pour toute la campagne</span></ActionForm>
      {data.players?.map(p => <div className="member" key={p.user_id}><span>{p.username}<small>{p.effective ? 'Aide active' : !p.gm_enabled ? 'Coupée par le MJ' : !p.self_enabled ? 'Coupée par le joueur' : 'Coupée pour toute la campagne'}</small></span><ActionForm label={p.gm_enabled ? 'Couper pour ce joueur' : 'Rétablir pour ce joueur'} action={() => set(p.user_id, !p.gm_enabled)}><span className="sr-only">Aide de {p.username}</span></ActionForm></div>)}</>
    : <><p>{!data.campaign_enabled || !data.gm_enabled_for_me ? 'Le MJ a désactivé cette aide pour vous.' : data.self_enabled ? 'Votre aide est active.' : 'Vous avez désactivé votre aide.'}</p><ActionForm label={data.self_enabled ? 'Désactiver mon aide' : 'Réactiver mon aide'} action={() => set('me', !data.self_enabled)}><span className="sr-only">Mon aide</span></ActionForm></>}</section>;
}
