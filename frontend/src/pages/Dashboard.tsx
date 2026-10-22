import {useState} from 'react';
import {Link, useNavigate} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {ApiError} from '../utils/api';
import {CatalogSelect} from '../components/CatalogSelect';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback, Pager, field} from '../components/Feedback';
import {uuid, type Campaign, type Page} from '../types';
export default function Dashboard() {
  const {user, mutate} = useAuth(); const navigate = useNavigate(); const [offset, setOffset] = useState(0);
  const {data, error, reload} = useResource<Page<Campaign>>('/campaigns?lang=fr&limit=20&offset='+offset);
  const [universe, setUniverse] = useState(''); const [edition, setEdition] = useState('');
  async function createCampaign(form: FormData) {
    if (!/^codex:universe\/[a-z0-9]+(?:[_-][a-z0-9]+)*$/.test(universe)) {
      throw new Error("Choisissez un univers dans la liste avant de créer votre aventure.");
    }
    if (!/^[a-z0-9]+(?:[_.-][a-z0-9]+)*$/.test(edition)) {
      throw new Error("Les règles de cet univers sont indisponibles. Actualisez les choix, puis sélectionnez à nouveau votre univers.");
    }
    try {
      const campaign = await mutate<Campaign>('/campaigns', {names: {fr: field(form, 'name')}, universe_ref: universe, edition_id: edition, gm_type: field(form, 'gm')});
      navigate('/campaigns/'+uuid(campaign.id));
    } catch (error) {
      if (error instanceof ApiError && error.status === 422 && error.detailCodes.includes('invalid_reference')) {
        throw new Error("Cet univers ou ses règles ne sont plus disponibles. Actualisez les choix, puis sélectionnez à nouveau votre univers.");
      }
      throw error;
    }
  }
  return <><header className="page-heading"><p className="eyebrow">Votre espace de jeu</p><h1>Bonjour, {user?.username}.</h1><p>Une table, une histoire, mille possibilités.</p></header><section><h2>Vos campagnes</h2><Feedback error={error} loading={!data && !error}/>{error && <button onClick={reload}>Réessayer</button>}{data && <>{!data.items.length && <p className="panel">Aucune campagne pour le moment. Créez une aventure ou acceptez une invitation.</p>}<div className="grid">{data.items.map(c => <Link className="card" key={c.id} to={'/campaigns/'+uuid(c.id)}><span className="badge">{c.gm_type === 'ai' ? 'MJ assisté par IA' : 'MJ humain'}</span><h3>{c.name || 'Campagne'}</h3><p>{c.edition_id}</p><span>Ouvrir la campagne →</span></Link>)}</div><Pager total={data.total} offset={offset} change={setOffset}/></>}</section><div className="grid forms"><section className="panel"><h2>Nouvelle aventure</h2><ActionForm label="Créer une campagne" action={createCampaign}><label>Nom de la campagne<input name="name" required maxLength={200}/></label><CatalogSelect path="/ui/universes?lang=fr" label="Univers" name="universe" value={universe} change={(ref, choice)=>{setUniverse(ref);setEdition(choice?.edition_id || '');}}/><p>Choisissez votre univers par son nom. Vous pouvez en créer un depuis le lien Univers.</p><input type="hidden" name="edition" value={edition}/><p>Règles : {edition === 'dnd5e-srd-5.2.1' ? 'D&D 5e · SRD 5.2.1' : edition || 'Choisissez un univers'}</p><label>Maître de jeu<select name="gm"><option value="human">Humain</option><option value="ai">Assisté par IA</option></select></label></ActionForm></section><section className="panel"><h2>Rejoindre une campagne</h2><p>Un MJ vous a invité ? Collez son code ici.</p><ActionForm label="Accepter l'invitation" action={async f => {const result = await mutate<{campaign_ref: string}>('/campaign-invitations/accept', {token: field(f, 'token')}); navigate('/campaigns/'+uuid(result.campaign_ref));}}><label>Code d'invitation<input name="token" required minLength={32} maxLength={128} autoComplete="off"/></label></ActionForm></section></div></>;
}
