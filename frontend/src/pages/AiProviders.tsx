import {useState} from 'react';
import {Link} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback, field} from '../components/Feedback';
import {aiModes, consentNames, uuid, type AiMode, type AiProvider, type AiProviders as Overview, type AiRequests} from '../types';
const results = {valid: 'Clé valide', refused: 'Clé refusée par le fournisseur', no_credit: 'Crédit épuisé', unavailable: 'Fournisseur injoignable, réessayez plus tard'};
const date = (value: string) => new Date(value).toLocaleString('fr-FR');
const hints: Record<'claude_api' | 'openrouter', string> = {claude_api: 'Clé créée sur console.anthropic.com (commence par sk-ant-).', openrouter: 'Clé créée sur openrouter.ai (commence par sk-or-). Fixez-y une limite de dépense.'};
/** « Mes fournisseurs d'IA » (FIP-6 à FIP-14) : clés enregistrées une fois, jamais réaffichées, et demandes d'accord. */
export default function AiProviders() {
  const {mutate} = useAuth(); const overview = useResource<Overview>('/me/ai-providers'); const requests = useResource<AiRequests>('/me/ai-requests');
  const [view, setView] = useState<Overview | null>(null); const data = view ?? overview.data;
  if (!data) return <Feedback error={overview.error} loading={!overview.error}/>;
  const mine = (kind: AiMode) => data.items.find(item => item.kind === kind);
  const replace = (item: AiProvider) => setView({...data, items: [...data.items.filter(i => i.kind !== item.kind), item]});
  const remove = async (kind: AiMode) => {setView(await mutate<Overview>('/me/ai-providers/'+kind, undefined, 'DELETE')); requests.reload();};
  const key = (kind: 'claude_api' | 'openrouter') => {
    const item = mine(kind);
    return <section className="panel" key={kind}><h2>{aiModes[kind]}</h2>
      {item?.last4 ? <p>Clé enregistrée : <strong aria-label={'Fin de la clé '+aiModes[kind]}>••••{item.last4}</strong>{item.tested_at && <small> · testée le {date(item.tested_at)} : {results[item.test_result || 'unavailable']}</small>}</p> : <p>Aucune clé enregistrée.</p>}
      {item?.test_result && <p className={'notice'+(item.test_result === 'valid' ? '' : ' error')} role="status">{results[item.test_result]}</p>}
      <ActionForm label={item?.last4 ? 'Remplacer la clé' : 'Enregistrer la clé'} action={async f => {replace(await mutate<AiProvider>('/me/ai-providers/'+kind, {api_key: field(f, 'api_key'), ...(kind === 'openrouter' ? {media: f.get('media') === 'on'} : {})}, 'PUT')); (document.getElementById('key-'+kind) as HTMLInputElement | null)?.form?.reset();}}>
        <label>Nouvelle clé<input id={'key-'+kind} name="api_key" type="password" autoComplete="off" required minLength={8} maxLength={512} disabled={!data.keys_enabled}/></label><small>{hints[kind]}</small>
        {kind === 'openrouter' && <label className="inline"><input type="checkbox" name="media" defaultChecked={item?.media}/> Utiliser aussi pour mes images et voix (après le fournisseur local)</label>}
      </ActionForm>
      {item?.last4 && <div className="inline"><ActionForm label="Tester" action={async () => replace(await mutate<AiProvider>('/me/ai-providers/'+kind+'/test'))}><span className="sr-only">Tester la clé {aiModes[kind]}</span></ActionForm>
        <ActionForm label="Supprimer" action={() => remove(kind)}><span className="sr-only">Supprimer définitivement la clé {aiModes[kind]}</span></ActionForm></div>}</section>;
  };
  const lent = mine('claude_subscription');
  return <><header className="page-heading"><p className="eyebrow">Votre profil</p><h1>Mes fournisseurs d'IA</h1><p>La plateforme ne fournit aucune IA : le MJ IA d'une partie tourne avec la clé ou l'abonnement d'un membre qui a donné son accord. Votre clé est chiffrée dès l'enregistrement ; elle n'est jamais réaffichée, seuls ses 4 derniers caractères restent visibles. Elle ne sert que pour les parties que vous acceptez.</p></header>
    {!data.keys_enabled && <p className="notice error" role="alert">L'enregistrement des clés n'est pas encore activé sur cette plateforme (clé maître absente). Prévenez l'administrateur.</p>}
    <section className="panel"><h2>Demandes d'accord</h2><Feedback error={requests.error}/>{requests.data && !requests.data.items.length && <p>Aucune demande pour le moment.</p>}
      {requests.data?.items.map(r => <div className="member" key={r.id}><span>{r.name || 'Partie'}<small>{r.host ? 'Demandé par '+r.host : ''} · {r.terms.map(t => aiModes[t.mode]+(t.model ? ' ('+t.model+')' : '')).join(', ')} · {consentNames[r.status]}{r.status === 'accepted' ? (r.scope === 'campaign' ? ' pour toute la campagne' : ' pour cette partie') : ''}{r.missing.length ? ' · à enregistrer d\'abord : '+r.missing.map(m => aiModes[m]).join(', ') : ''}</small></span>
        <span className="inline">{r.status !== 'accepted' && !r.closed && <>{r.session_id && <ActionForm label="Accepter pour cette partie" action={async () => {await mutate('/me/ai-requests/'+uuid(r.id), {decision: 'accept', scope: 'game'}); requests.reload();}}><span className="sr-only">{r.name}</span></ActionForm>}<ActionForm label="Accepter pour toute la campagne" action={async () => {await mutate('/me/ai-requests/'+uuid(r.id), {decision: 'accept', scope: 'campaign'}); requests.reload();}}><span className="sr-only">{r.name}</span></ActionForm></>}
          {r.status === 'requested' && <ActionForm label="Refuser" action={async () => {await mutate('/me/ai-requests/'+uuid(r.id), {decision: 'refuse'}); requests.reload();}}><span className="sr-only">{r.name}</span></ActionForm>}
          {r.status === 'accepted' && <ActionForm label="Retirer mon accord" action={async () => {await mutate('/me/ai-requests/'+uuid(r.id), {decision: 'withdraw'}); requests.reload();}}><span className="sr-only">{r.name}</span></ActionForm>}</span></div>)}</section>
    <div className="grid forms">{key('claude_api')}{key('openrouter')}</div>
    <section className="panel"><h2>{aiModes.claude_subscription}</h2><p>Un abonnement Claude (Pro, Max) ne peut pas être appelé par la plateforme : il sert depuis votre application Claude, connectée à la passerelle MCP. Aucune clé n'est enregistrée. <Link to="/profile/claude">Connecter mon Claude</Link></p>
      {lent ? <><p>Vous acceptez de prêter votre abonnement Claude aux parties pour lesquelles vous donnez votre accord.</p><ActionForm label="Ne plus prêter mon abonnement" action={() => remove('claude_subscription')}><span className="sr-only">Retirer la déclaration</span></ActionForm></>
        : <ActionForm label="Je prête mon abonnement Claude" action={async () => replace(await mutate<AiProvider>('/me/ai-providers/claude_subscription', {}, 'PUT'))}><span className="sr-only">Déclarer le prêt de l'abonnement</span></ActionForm>}</section></>;
}
