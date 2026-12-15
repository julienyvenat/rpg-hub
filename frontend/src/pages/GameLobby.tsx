import {useEffect, useState} from 'react';
import {Link, useParams} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback, field} from '../components/Feedback';
import {TvBlock} from '../components/TvBlock';
import {ApiError} from '../utils/api';
import {makeText, useLang} from '../utils/i18n';
import {aiModes, consentNames, playerStatus, stateName, type AiDesignee, type AiMode, type AiModel, type GameLobby as Lobby} from '../types';
const aiGm: Record<string, string> = {connected: 'MJ IA branché', waiting_start: 'MJ IA branché au démarrage', waiting_players: 'MJ IA en attente d\'un perso', failed: 'MJ IA non branché', not_needed: 'MJ humain'};
type LimitsCheck = {status: 'checked' | 'unavailable' | 'no_scenario' | 'waiting'; warnings: {theme: string; label: string}[]; complete: boolean; stale?: boolean};
/** Garde-fous (GF-6) : thèmes du scénario qui heurtent la ligne d'un joueur, sans jamais dire de qui elle vient.
 * L'hôte lance le contrôle quand le groupe est là (sinon au démarrage) ; il n'est refait que pour le même groupe. */
function LimitsPanel({check, run, busy}: {check: LimitsCheck | null; run: () => void; busy: boolean}) {
  if (!check || check.status === 'no_scenario') return null;
  if (check.status === 'waiting') return <section className="panel"><h2>Limites des joueurs</h2><p>Quand tous les joueurs sont là, comparez leurs limites aux thèmes du scénario (sinon, ce sera fait au démarrage). Le contrôle ne sera refait que si le groupe ne change pas, pour ne désigner personne.</p><button className="secondary" disabled={busy} onClick={run}>Comparer les limites</button></section>;
  const warnings = check.warnings ?? [];
  return <section className="panel"><h2>Limites des joueurs</h2>
    {warnings.map(w => <p key={w.theme} className="notice error" role="alert"><span>Un joueur a une ligne sur ce thème :</span> <strong>{w.label}</strong></p>)}
    {warnings.length > 0 && <p>Le nom du joueur n'est jamais donné. Adaptez le scénario dans le Studio (traiter le thème en voile ou le retirer) ou choisissez un autre scénario.</p>}
    {check.status === 'checked' && !warnings.length && <p>Aucun thème du scénario ne heurte la ligne d'un joueur.</p>}
    {!check.complete && <p>Le contrôle des limites n'a pas pu être fait entièrement ; la partie peut quand même commencer.</p>}
    {check.stale ? <p>Le groupe a changé depuis ce contrôle : il n'est pas refait, pour ne désigner personne. Le MJ IA respecte quand même les limites de chacun.</p> : <button className="secondary" disabled={busy} onClick={run}>Vérifier de nouveau</button>}</section>;
}
const designee = (d: AiDesignee) => (d.username || '?')+' · '+aiModes[d.mode]+(d.model ? ' ('+d.model+')' : '')+' · '+consentNames[d.consent]+(d.ready ? '' : ' · non enregistré');
/** Fournisseur du MJ IA (FIP-1, FIP-2, FIP-11) : qui fournit, son accord, qui n'a pas répondu ; changement entre deux séances. */
function AiPanel({data, change}: {data: Lobby; change: (body: unknown) => Promise<void>}) {
  const {user} = useAuth(); const models = useResource<{items: Record<AiMode, AiModel[]>}>('/games/ai-models'); const ai = data.ai!;
  const members = ai.members.map(m => m.user_id === user?.id ? {...m, username: m.username+' (vous)'} : m);
  const choice = (prefix: string, label: string, current?: AiDesignee, optional = false) => <fieldset className="settings" key={prefix}><legend>{label}</legend>
    <label>Membre<select name={prefix+'user'} defaultValue={current?.user_id ?? (optional ? '' : user?.id)}>{optional && <option value="">Aucun</option>}{members.map(m => <option key={m.user_id} value={m.user_id}>{m.username}</option>)}</select></label>
    <label>Façon<select name={prefix+'mode'} defaultValue={current?.mode ?? 'claude_api'}>{(Object.keys(aiModes) as AiMode[]).map(m => <option key={m} value={m}>{aiModes[m]}</option>)}</select></label>
    <label>Modèle (sauf abonnement)<select name={prefix+'model'} defaultValue={current?.model ?? ''}><option value="">—</option>{(['claude_api', 'openrouter'] as AiMode[]).flatMap(m => (models.data?.items?.[m] ?? []).map(x => <option key={x.id} value={x.id}>{aiModes[m]} · {x.name} · environ {x.session_usd} $ par séance</option>))}</select></label></fieldset>;
  // Sans modèle choisi pour une clé, le premier de la liste courte de cette façon.
  const read = (f: FormData, prefix: string) => {const mode = field(f, prefix+'mode') as AiMode; return {user_id: field(f, prefix+'user'), mode, model: mode === 'claude_subscription' ? null : field(f, prefix+'model') || models.data?.items?.[mode]?.[0]?.id || null};};
  return <section className="panel"><h2>Fournisseur du MJ IA</h2><p>{designee(ai.provider)}</p>{ai.fallback.length > 0 && <ol>{ai.fallback.map(f => <li key={f.user_id+f.mode}>Relève : {designee(f)}</li>)}</ol>}
    {ai.pending.length > 0 && <p className="notice" role="status">En attente de l'accord de : {ai.pending.join(', ')}. La partie ne peut pas démarrer en MJ IA avant l'accord du fournisseur principal.</p>}
    {ai.provider.consent === 'refused' && <p className="notice error" role="alert">{ai.provider.username} a refusé : désignez un autre membre.</p>}
    {ai.editable && models.data && <details><summary>Changer le fournisseur ou la relève</summary><ActionForm label="Enregistrer et demander les accords" action={async f => {const main = read(f, 'p_'); const relays = ['r1_', 'r2_'].map(p => read(f, p)).filter(r => r.user_id); await change({mode: main.mode, model: main.model, provider_id: main.user_id, fallback: relays});}}>{choice('p_', 'Fournisseur principal', ai.provider)}{choice('r1_', 'Relève 1', ai.fallback[0], true)}{choice('r2_', 'Relève 2', ai.fallback[1], true)}</ActionForm></details>}</section>;
}
const text = makeText({
  active: 'Vous menez déjà « {name} » : un MJ humain ne mène qu’une partie à la fois.',
  pauseStart: 'Mettre « {name} » en pause et démarrer celle-ci', pauseResume: 'Mettre « {name} » en pause et reprendre celle-ci',
  paused: 'Cette partie est en pause : sa table est figée jusqu’à sa reprise.', resume: 'Reprendre la partie',
}, {
  active: 'You are already running “{name}”: a human GM runs one game at a time.',
  pauseStart: 'Pause “{name}” and start this one', pauseResume: 'Pause “{name}” and resume this one',
  paused: 'This game is paused: its table is frozen until you resume it.', resume: 'Resume the game',
});
/** Salon de l'hôte (P-3, P-5, OT-4) : invitation, télé, statut des joueurs, état de la table et « Réessayer ». */
export default function GameLobby() {
  const {id} = useParams(); const {mutate} = useAuth(); const base = '/games/'+id; const lang = useLang();
  const {data, error, reload} = useResource<Lobby>(base, 5000);
  const limits = useResource<LimitsCheck>(base+'/limits-check'); const [check, setCheck] = useState<LimitsCheck | null>(null);
  const [busy, setBusy] = useState(false); const [actionError, setActionError] = useState('');
  async function runCheck() {
    setBusy(true); setActionError('');
    try {setCheck(await mutate<LimitsCheck>(base+'/limits-check'));} catch (err) {setActionError((err as Error).message);} finally {setBusy(false);}
  }
  const shown = check ?? limits.data;
  // Au démarrage, le contrôle est fait s'il ne l'a pas encore été.
  const state = data?.state;
  useEffect(() => {if (state && state !== 'open' && shown?.status === 'waiting' && !busy) void runCheck();}, [state, shown?.status]); // eslint-disable-line react-hooks/exhaustive-deps
  // ART-10 : un MJ humain ne mène qu'une partie active ; le refus du hub nomme celle à mettre en pause.
  const [active, setActive] = useState<{session_id: string; name: string; retry: string} | null>(null);
  async function act(path: string, body?: unknown, method?: string) {
    setBusy(true); setActionError(''); setActive(null);
    try {await mutate(base+path, body, method); reload();} catch (err) {
      const other = err instanceof ApiError ? err.details.find((d): d is {code: string; session_id: string; name: string} =>
        typeof d === 'object' && d !== null && (d as {code?: unknown}).code === 'gm_game_active') : undefined;
      if (other) setActive({session_id: other.session_id, name: other.name || other.session_id, retry: path});
      else setActionError((err as Error).message);
    } finally {setBusy(false);}
  }
  async function pauseOther() {
    if (!active) return;
    setBusy(true); setActionError('');
    try {await mutate('/games/'+active.session_id.split('/').pop()+'/pause');} catch (err) {setActionError((err as Error).message); setBusy(false); return;}
    setBusy(false); await act(active.retry);
  }
  if (!data) return <Feedback error={error} loading={!error}/>;
  const tr = text(lang);
  const configure = async (body: unknown) => {await mutate(base+'/ai', body, 'PUT'); reload();};
  const t = data.table; const ready = data.players.filter(p => p.status === 'ready').length;
  return <><Link to="/dashboard">← Vos campagnes</Link><header className="page-heading"><p className="eyebrow">Salon de l'hôte</p><h1>{data.name}</h1><p>{data.scenario?.name || 'Partie libre'} · <span className="badge">{stateName[data.state]}</span></p></header><Feedback error={error || actionError}/>
  <LimitsPanel check={shown} run={() => void runCheck()} busy={busy}/>
  <div className="grid forms"><section className="panel"><h2>Inviter les joueurs</h2><img className="qr" src={data.qr_url} alt="QR code du lien d'invitation" width={180} height={180}/><label>Lien d'invitation<input readOnly value={data.join_url} onFocus={e => e.currentTarget.select()}/></label><TvBlock base={base} tvUrl={t.tv_url} tvs={data.tvs ?? []} unavailable={data.tvs_unavailable} changed={reload}/></section>
  <section className="panel"><h2>La table</h2><ul className="checks"><li className={t.table_ready ? 'ok' : 'ko'}>{t.table_ready ? 'Table prête' : 'Table en préparation'}</li>{data.gm_type === 'ai' && <li className={t.ai_gm === 'connected' ? 'ok' : t.ai_gm === 'failed' ? 'ko' : ''}>{aiGm[t.ai_gm || ''] || 'MJ IA en attente'}</li>}</ul>{t.status === 'failed' && <p className="notice error" role="alert">La préparation a échoué{t.error_code ? ' ('+t.error_code+')' : ''}. Vous pouvez réessayer : seul ce qui manque sera refait.</p>}<button className="secondary" disabled={busy} onClick={() => void act('/prepare')}>Réessayer</button>
  <h2>Les joueurs · {ready} prêt{ready > 1 ? 's' : ''} / {data.expected_players}</h2>{!data.players.length && <p>Personne n'a encore rejoint. Partagez le QR code ou le lien.</p>}{data.players.map(p => <div className="member" key={p.user_id}><span>{p.username}<small>{p.character_ref || 'Choisit son personnage…'}{p.private_audio ? ' · audio privé' : ''}</small></span><span className={'badge status-'+p.status}>{playerStatus[p.status]}</span></div>)}
  {data.players.length > 0 && data.state !== 'closed' && <label>Remplaçant si vous vous déconnectez<select value={data.substitute_id ?? ''} disabled={busy} onChange={e => void act('/substitute', {user_id: e.target.value || null}, 'PUT')}><option value="">Le premier joueur arrivé</option>{data.players.map(p => <option key={p.user_id} value={p.user_id}>{p.username}</option>)}</select><small>Il reçoit vos boutons d'hôte à la table pendant votre absence et vous les rend à votre retour.</small></label>}
  {active && <div className="notice error" role="alert"><p>{tr('active', {name: active.name})}</p><button disabled={busy} onClick={() => void pauseOther()}>{tr(active.retry === '/resume' ? 'pauseResume' : 'pauseStart', {name: active.name})}</button></div>}
  {data.paused && <div className="notice" role="status"><p>{tr('paused')}</p><button disabled={busy} onClick={() => void act('/resume')}>{tr('resume')}</button></div>}
  {data.state === 'open' && <><button disabled={busy || !data.can_start} onClick={() => void act('/start')}>Démarrer la partie</button>{!data.can_start && <p>Il suffit d'un joueur prêt pour démarrer ; les retardataires pourront rejoindre en cours de partie.</p>}</>}
  {data.state === 'open' && data.gm_type === 'ai' && data.ai && !data.ai.ready && <p>Le démarrage en MJ IA attend l'accord du fournisseur principal.</p>}
  {data.table_url && <p><a className="button" href={data.table_url} rel="noreferrer">Ouvrir la table de jeu →</a></p>}</section>{data.ai && <AiPanel data={data} change={configure}/>}</div></>;
}
