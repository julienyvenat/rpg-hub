import {useState} from 'react';
import {Link, useNavigate} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {ApiError} from '../utils/api';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback, Pager, field} from '../components/Feedback';
import {uuid, type Campaign, type Page} from '../types';
export default function Dashboard() {
  const {user, mutate} = useAuth(); const navigate = useNavigate(); const [offset, setOffset] = useState(0);
  const {data, error, reload} = useResource<Page<Campaign>>('/campaigns?lang=fr&limit=20&offset='+offset);
  async function createCampaign(form: FormData) {
    const universe = field(form, 'universe');
    const edition = field(form, 'edition');
    if (!/^codex:universe\/[a-z0-9]+(?:[_-][a-z0-9]+)*$/.test(universe)) {
      throw new Error("Référence de l’univers : utilisez codex:universe/test pour l’univers test, avec son identifiant en minuscules.");
    }
    if (!/^[a-z0-9]+(?:[_.-][a-z0-9]+)*$/.test(edition)) {
      throw new Error("Édition des règles : utilisez l’identifiant exact de l’édition de votre univers, par exemple dnd5e-srd-5.2.1.");
    }
    try {
      const campaign = await mutate<Campaign>('/campaigns', {names: {fr: field(form, 'name')}, universe_ref: universe, edition_id: edition, gm_type: field(form, 'gm')});
      navigate('/campaigns/'+uuid(campaign.id));
    } catch (error) {
      if (error instanceof ApiError && error.status === 422 && error.detailCodes.includes('invalid_reference')) {
        throw new Error("Univers ou édition introuvable ou incompatible. Vérifiez que l’univers existe dans le Codex, que vous pouvez y accéder et que son édition correspond à celle renseignée.");
      }
      throw error;
    }
  }
  return <><header className="page-heading"><p className="eyebrow">Votre espace de jeu</p><h1>Bonjour, {user?.username}.</h1><p>Une table, une histoire, mille possibilités.</p></header><section><h2>Vos campagnes</h2><Feedback error={error} loading={!data && !error}/>{error && <button onClick={reload}>Réessayer</button>}{data && <>{!data.items.length && <p className="panel">Aucune campagne pour le moment. Créez une aventure ou acceptez une invitation.</p>}<div className="grid">{data.items.map(c => <Link className="card" key={c.id} to={'/campaigns/'+uuid(c.id)}><span className="badge">{c.gm_type === 'ai' ? 'MJ assisté par IA' : 'MJ humain'}</span><h3>{c.name || 'Campagne'}</h3><p>{c.edition_id}</p><span>Ouvrir la campagne →</span></Link>)}</div><Pager total={data.total} offset={offset} change={setOffset}/></>}</section><div className="grid forms"><section className="panel"><h2>Nouvelle aventure</h2><ActionForm label="Créer une campagne" action={createCampaign}><label>Nom de la campagne<input name="name" required maxLength={200}/></label><label>Référence de l'univers<input name="universe" required placeholder="codex:universe/test" maxLength={128} aria-describedby="universe-help"/></label><p id="universe-help">Créez d’abord votre univers depuis le lien Univers dans la navigation. Utilisez son identifiant : pour <code>universe/test</code>, saisissez <code>codex:universe/test</code>. Le nom seul ne suffit pas.</p><label>Édition des règles<input name="edition" required placeholder="dnd5e-srd-5.2.1" defaultValue="dnd5e-srd-5.2.1" maxLength={128} aria-describedby="edition-help"/></label><p id="edition-help">Renseignez la même édition que celle de votre univers dans le Codex.</p><label>Maître de jeu<select name="gm"><option value="human">Humain</option><option value="ai">Assisté par IA</option></select></label></ActionForm></section><section className="panel"><h2>Rejoindre une campagne</h2><p>Un MJ vous a invité ? Collez son code ici.</p><ActionForm label="Accepter l'invitation" action={async f => {const result = await mutate<{campaign_ref: string}>('/campaign-invitations/accept', {token: field(f, 'token')}); navigate('/campaigns/'+uuid(result.campaign_ref));}}><label>Code d'invitation<input name="token" required minLength={32} maxLength={128} autoComplete="off"/></label></ActionForm></section></div></>;
}
