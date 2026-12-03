import {useEffect, useState} from 'react';
import {Link} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback, field} from '../components/Feedback';
import {aiModes, consentNames, uuid, type AiMode, type AiProvider, type AiProviders as Overview, type AiRequests, type AiUsage} from '../types';
const results = {valid: 'Clé valide', refused: 'Clé refusée par le fournisseur', no_credit: 'Crédit épuisé', unavailable: 'Fournisseur injoignable, réessayez plus tard'};
const date = (value: string) => new Date(value).toLocaleString('fr-FR');
const usd = (value: number) => (value < 1 ? value.toFixed(3) : value.toFixed(2)).replace('.', ',') + ' $';
const tokens = (value: number) => value.toLocaleString('fr-FR');
/** Plafonds et coûts (FIP-15, FIP-16) : visibles du seul membre qui paie ; les alertes vues ici ne s'affichent plus dans la navigation. */
function Costs() {
  const {mutate} = useAuth(); const usage = useResource<AiUsage>('/me/ai-usage'); const [view, setView] = useState<AiUsage | null>(null); const data = view ?? usage.data;
  const unseen = data?.unseen ?? 0; const [marked, setMarked] = useState(false);
  useEffect(() => {if (unseen > 0 && !marked) {setMarked(true); void mutate<AiUsage>('/me/ai-alerts/seen').then(() => window.dispatchEvent(new Event('ai-alerts-seen'))).catch(() => undefined);}}, [unseen, marked, mutate]);
  if (!data) return <section className="panel"><h2>Mes plafonds et mes coûts</h2><Feedback error={usage.error} loading={!usage.error}/></section>;
  const amount = (value: string | null) => Number((value || '').replace(',', '.'));
  return <section className="panel"><h2>Mes plafonds et mes coûts</h2>
    <p>Vos plafonds valent pour toutes les parties qui utilisent vos clés. Chaque appel du MJ IA est vérifié avant d'être envoyé ; une alerte vous prévient à 80 %. Vous seul voyez ces montants (coût estimé, en dollars).</p>
    {data.alerts.filter(a => !a.seen).map(a => <p className="notice error" role="alert" key={a.id}>{a.threshold >= 100 ? 'Plafond' : a.threshold+' % de votre plafond'} {a.scope === 'session' ? 'de séance'+(a.name ? ' (« '+a.name+' »)' : '') : 'du mois '+a.period} atteint{a.threshold >= 100 ? ' : un appel du MJ IA a été refusé ('+usd(a.spent_usd)+' déjà dépensés sur '+usd(a.cap_usd)+').' : ' : '+usd(a.spent_usd)+' sur '+usd(a.cap_usd)+'.'}</p>)}
    <ActionForm label="Enregistrer mes plafonds" action={async f => setView(await mutate<AiUsage>('/me/ai-limits', {session_usd: amount(field(f, 'session_usd')), month_usd: amount(field(f, 'month_usd'))}, 'PUT'))}>
      <label>Plafond par séance ($)<input name="session_usd" inputMode="decimal" required defaultValue={String(data.limits.session_usd)}/></label>
      <label>Plafond par mois ($)<input name="month_usd" inputMode="decimal" required defaultValue={String(data.limits.month_usd)}/></label>
      <small>Par défaut : {usd(data.defaults.session_usd)} par séance, {usd(data.defaults.month_usd)} par mois.</small>
    </ActionForm>
    <p>Ce mois-ci ({data.month.period}) : <strong>{usd(data.month.spent_usd)}</strong> sur {usd(data.limits.month_usd)} ({Math.round(data.month.percent)} %).</p>
    {!data.games.length ? <p>Aucune dépense pour le moment.</p> : data.games.map(g => <div key={g.campaign_id}><h3>{g.name || 'Partie'} · {usd(g.spent_usd)}</h3>
      <table><thead><tr><th>Séance</th><th>Appels</th><th>Jetons (entrée / sortie)</th><th>Coût estimé</th></tr></thead><tbody>
        {g.sessions.map(s => <tr key={s.session_id}><td>{s.name || 'Séance'} · {date(s.first_call_at)}</td><td>{s.calls}</td><td>{tokens(s.input_tokens + s.cache_read_tokens + s.cache_write_tokens)} / {tokens(s.output_tokens)}</td><td>{usd(s.spent_usd)} ({Math.round(s.percent)} % du plafond)</td></tr>)}
      </tbody></table></div>)}
  </section>;
}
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
    <Costs/>
    <section className="panel"><h2>{aiModes.claude_subscription}</h2><p>Un abonnement Claude (Pro, Max) ne peut pas être appelé par la plateforme : il sert depuis votre application Claude, connectée à la passerelle MCP. Aucune clé n'est enregistrée. <Link to="/profile/claude">Connecter mon Claude</Link></p>
      {lent ? <><p>Vous acceptez de prêter votre abonnement Claude aux parties pour lesquelles vous donnez votre accord.</p><ActionForm label="Ne plus prêter mon abonnement" action={() => remove('claude_subscription')}><span className="sr-only">Retirer la déclaration</span></ActionForm></>
        : <ActionForm label="Je prête mon abonnement Claude" action={async () => replace(await mutate<AiProvider>('/me/ai-providers/claude_subscription', {}, 'PUT'))}><span className="sr-only">Déclarer le prêt de l'abonnement</span></ActionForm>}</section></>;
}
