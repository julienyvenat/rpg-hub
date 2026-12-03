import {useEffect, useState} from 'react';
import {Link, useParams} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {Feedback} from '../components/Feedback';
import {playerStatus, stateName, type GameLobby as Lobby} from '../types';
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
/** Salon de l'hôte (P-3, OT-4) : invitation, code TV, statut des joueurs, état de la table et « Réessayer ». */
export default function GameLobby() {
  const {id} = useParams(); const {mutate} = useAuth(); const base = '/games/'+id;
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
  async function act(path: string) {
    setBusy(true); setActionError('');
    try {await mutate(base+path); reload();} catch (err) {setActionError((err as Error).message);} finally {setBusy(false);}
  }
  if (!data) return <Feedback error={error} loading={!error}/>;
  const t = data.table; const ready = data.players.filter(p => p.status === 'ready').length;
  return <><Link to="/dashboard">← Vos campagnes</Link><header className="page-heading"><p className="eyebrow">Salon de l'hôte</p><h1>{data.name}</h1><p>{data.scenario?.name || 'Partie libre'} · <span className="badge">{stateName[data.state]}</span></p></header><Feedback error={error || actionError}/>
  <LimitsPanel check={shown} run={() => void runCheck()} busy={busy}/>
  <div className="grid forms"><section className="panel"><h2>Inviter les joueurs</h2><img className="qr" src={data.qr_url} alt="QR code du lien d'invitation" width={180} height={180}/><label>Lien d'invitation<input readOnly value={data.join_url} onFocus={e => e.currentTarget.select()}/></label><h3>Connecter la TV</h3>{t.tv_code ? <><p className="tv-code" aria-label="Code TV">{t.tv_code}</p><p>Sur la TV, ouvrez <a href={t.tv_url || '#'} rel="noreferrer">{t.tv_url}</a> et saisissez ce code.</p></> : <p>Le code TV apparaît quand la table est prête.</p>}</section>
  <section className="panel"><h2>La table</h2><ul className="checks"><li className={t.table_ready ? 'ok' : 'ko'}>{t.table_ready ? 'Table prête' : 'Table en préparation'}</li>{data.gm_type === 'ai' && <li className={t.ai_gm === 'connected' ? 'ok' : t.ai_gm === 'failed' ? 'ko' : ''}>{aiGm[t.ai_gm || ''] || 'MJ IA en attente'}</li>}</ul>{t.status === 'failed' && <p className="notice error" role="alert">La préparation a échoué{t.error_code ? ' ('+t.error_code+')' : ''}. Vous pouvez réessayer : seul ce qui manque sera refait.</p>}<button className="secondary" disabled={busy} onClick={() => void act('/prepare')}>Réessayer</button>
  <h2>Les joueurs · {ready} prêt{ready > 1 ? 's' : ''} / {data.expected_players}</h2>{!data.players.length && <p>Personne n'a encore rejoint. Partagez le QR code ou le lien.</p>}{data.players.map(p => <div className="member" key={p.user_id}><span>{p.username}<small>{p.character_ref || 'Choisit son personnage…'}{p.private_audio ? ' · audio privé' : ''}</small></span><span className={'badge status-'+p.status}>{playerStatus[p.status]}</span></div>)}
  {data.state === 'open' && <><button disabled={busy || !data.can_start} onClick={() => void act('/start')}>Démarrer la partie</button>{!data.can_start && <p>Il suffit d'un joueur prêt pour démarrer ; les retardataires pourront rejoindre en cours de partie.</p>}</>}
  {data.table_url && <p><a className="button" href={data.table_url} rel="noreferrer">Ouvrir la table de jeu →</a></p>}</section></div></>;
}
