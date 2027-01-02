import {useEffect, useRef, useState} from 'react';
import {Link, useNavigate, useSearchParams} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {ApiError} from '../utils/api';
import {CatalogSelect, type Choice} from '../components/CatalogSelect';
import {CurrentGames} from '../components/CurrentGames';
import {ObserveCode} from '../components/Observers';
import {SouvenirNotices} from '../components/Souvenir';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback, Pager, field} from '../components/Feedback';
import {ProgressionFields, readProgression} from '../components/CampaignProgression';
import {uuid, type Campaign, type Links, type Onboarding, type Page} from '../types';
import {useLang} from '../utils/i18n';
import {prepareText} from '../utils/prepare-text';
// « Lancer une partie » depuis le Studio codex préremplit l'univers et l'édition ; toute autre valeur est ignorée.
const UNIVERSE = /^codex:universe\/[a-z0-9]+(?:[_-][a-z0-9]+)*$/, EDITION = /^[a-z0-9]+(?:[_.-][a-z0-9]+)*$/;
const prefill = (value: string | null, pattern: RegExp) => value && value.length <= 128 && pattern.test(value) ? value : undefined;
// La liste arrive de la plus récente à la plus ancienne, les campagnes terminées (`finished`) en dernier : le tri est côté hub.
const campaignCard = (c: Campaign) => <Link className="card" key={c.id} to={'/campaigns/'+uuid(c.id)}><span className="badge">{c.gm_type === 'ai' ? 'MJ assisté par IA' : 'MJ humain'}</span><h3>{c.name || 'Campagne'}</h3><p>{c.edition_id}</p><span>Ouvrir la campagne →</span></Link>;
export default function Dashboard() {
  const {user, mutate} = useAuth(); const navigate = useNavigate(); const [offset, setOffset] = useState(0);
  const {data, error, reload} = useResource<Page<Campaign>>('/campaigns?lang=fr&limit=20&offset='+offset);
  const links = useResource<Links>('/ui/config'); const [params] = useSearchParams();
  // Parcours (PRS-1) : un hôte dont l'assistant est ouvert y est conduit une fois par session ; « Quitter » le ramène ici.
  const onboarding = useResource<Onboarding>('/onboarding'); const t = prepareText(useLang());
  useEffect(() => {if (onboarding.data?.status === 'active' && !sessionStorage.getItem('prepare-offered')) {sessionStorage.setItem('prepare-offered', '1'); navigate('/prepare');}}, [onboarding.data]);
  const preset = useRef(prefill(params.get('universe'), UNIVERSE));
  const [universe, setUniverse] = useState(preset.current || ''); const [edition, setEdition] = useState((preset.current && prefill(params.get('edition'), EDITION)) || ''); const [editions, setEditions] = useState<string[]>([]);
  // Le catalogue se vide au chargement : l'univers prérempli par le Studio est gardé jusqu'au premier choix explicite.
  function chooseUniverse(ref: string, choice?: Choice) {
    if (!ref && preset.current) return;
    preset.current = undefined; setUniverse(ref); setEdition(choice?.edition_id || ''); setEditions(choice?.editions || []);
  }
  async function createCampaign(form: FormData) {
    if (!UNIVERSE.test(universe)) {
      throw new Error("Choisissez un univers dans la liste avant de créer votre aventure.");
    }
    if (!EDITION.test(edition)) {
      throw new Error("Les règles de cet univers sont indisponibles. Actualisez les choix, puis sélectionnez à nouveau votre univers.");
    }
    try {
      const campaign = await mutate<Campaign>('/campaigns', {names: {fr: field(form, 'name')}, universe_ref: universe, edition_id: edition, gm_type: field(form, 'gm'), progression: readProgression(form)});
      navigate('/campaigns/'+uuid(campaign.id));
    } catch (error) {
      if (error instanceof ApiError && error.status === 422 && error.detailCodes.includes('invalid_reference')) {
        throw new Error("Cet univers ou ses règles ne sont plus disponibles. Actualisez les choix, puis sélectionnez à nouveau votre univers.");
      }
      throw error;
    }
  }
  return <><header className="page-heading"><p className="eyebrow">Votre espace de jeu</p><h1>Bonjour, {user?.username}.</h1><p>Une table, une histoire, mille possibilités.</p><Link className="button" to="/play/new">Lancer une partie</Link> <Link className="button secondary" to="/demo">Essayer une démo</Link></header><SouvenirNotices/><CurrentGames/>{onboarding.data && ['active', 'none', 'dismissed', 'done'].includes(onboarding.data.status) && <section className="panel"><h2>{t('title')}</h2><p>{onboarding.data.status === 'active' ? t('resumeHelp') : t('beginHelp')}</p><Link className="button" to="/prepare">{onboarding.data.status === 'active' ? t('resume') : t('begin')}</Link></section>}<section><h2>Vos campagnes</h2><Feedback error={error} loading={!data && !error}/>{error && <button onClick={reload}>Réessayer</button>}{data && <>{!data.items.length && <p className="panel">Aucune campagne pour le moment. Créez une aventure ou acceptez une invitation.</p>}<div className="grid" role="group" aria-label="Vos campagnes">{data.items.filter(c => !c.finished).map(campaignCard)}</div>{data.items.some(c => c.finished) && <details className="finished-campaigns"><summary>Parties terminées ({data.items.filter(c => c.finished).length})</summary><div className="grid" role="group" aria-label="Parties terminées">{data.items.filter(c => c.finished).map(campaignCard)}</div></details>}<Pager total={data.total} offset={offset} change={setOffset}/></>}</section><div className="grid forms"><section className="panel"><h2>Nouvel univers</h2><p>Partir d'un exemple, importer vos notes, générer avec l'IA ou partir de zéro : le Studio vérifie les fiches et indique quand l'univers est prêt à jouer.</p>{links.data && <a className="button" href={links.data.codex+'/studio?nouvel-univers'} rel="noreferrer">Créer un univers</a>}</section><section className="panel"><h2>Nouvelle aventure</h2>{preset.current && <p>Univers prêt à jouer : {preset.current}. Nommez la campagne et choisissez le maître de jeu.</p>}<ActionForm label="Créer une campagne" action={createCampaign}><label>Nom de la campagne<input name="name" required maxLength={200}/></label><CatalogSelect path="/ui/universes?lang=fr" label="Univers" name="universe" value={universe} change={chooseUniverse}/><p>Choisissez votre univers par son nom. Vous pouvez en créer un depuis le lien Univers.</p>{editions.length > 1 ? <label>Système de règles · fixé pour toute la campagne<select name="edition" value={edition} onChange={e => setEdition(e.target.value)}>{editions.map(e => <option key={e} value={e}>{e}</option>)}</select></label> : <><input type="hidden" name="edition" value={edition}/><p>Règles : {edition === 'dnd5e-srd-5.2.1' ? 'D&D 5e · SRD 5.2.1' : edition || 'Choisissez un univers'}</p></>}<label>Maître de jeu<select name="gm"><option value="human">Humain</option><option value="ai">Assisté par IA</option></select></label><ProgressionFields/></ActionForm></section><section className="panel"><h2>Rejoindre une campagne</h2><p>Un MJ vous a invité ? Collez son code ici.</p><ActionForm label="Accepter l'invitation" action={async f => {const result = await mutate<{campaign_ref: string}>('/campaign-invitations/accept', {token: field(f, 'token')}); navigate('/campaigns/'+uuid(result.campaign_ref));}}><label>Code d'invitation<input name="token" required minLength={32} maxLength={128} autoComplete="off"/></label></ActionForm></section><ObserveCode/></div></>;
}
