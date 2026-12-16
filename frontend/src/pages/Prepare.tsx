import {useEffect, useState} from 'react';
import {Link, useNavigate} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback, field} from '../components/Feedback';
import {ProgressBar} from '../components/ProgressBar';
import {aiModes, uuid, type AiMode, type AiModel, type AiProviders, type Onboarding, type OnboardingStep, type Option} from '../types';
import {setLang, useLang} from '../utils/i18n';
import {prepareText} from '../utils/prepare-text';
import {gmGameActive} from '../utils/api';
const steps: OnboardingStep[] = ['account', 'universe', 'gm', 'invites'];
const names = {account: 'stepAccount', universe: 'stepUniverse', gm: 'stepGm', invites: 'stepInvites'} as const;
type Text = ReturnType<typeof prepareText>;
type Save = (body: Record<string, unknown>) => Promise<void>;
/** PRS-2 : la démo (si son scénario existe), un univers auquel l'hôte a accès, ou la création par chat. */
function UniverseStep({data, t, save}: {data: Onboarding; t: Text; save: Save}) {
  const [universe, setUniverse] = useState<Option | null>(null);
  const universes = useResource<{items: Option[]}>('/games/universes');
  const scenarios = useResource<{items: Option[]}>(universe ? '/games/scenarios?universe_ref='+encodeURIComponent(universe.id) : '/games/universes');
  const pick = (scenario: Option | null) => save({step: 'gm', universe_source: 'existing', universe_ref: universe!.id, edition_id: universe!.edition_id, scenario: scenario ? {id: scenario.id, name: scenario.name || scenario.id} : null});
  if (universe) return <section className="panel"><h2>{t('scenarioTitle')}</h2><p>{t('universe', {name: universe.name || universe.id})}</p><Feedback error={scenarios.error} loading={!scenarios.data && !scenarios.error}/><div className="grid">{scenarios.data?.items.map(s => <button type="button" className="card choice" key={s.id} onClick={() => void pick(s)}><strong>{s.name || s.id}</strong>{s.summary && <small>{s.summary}</small>}</button>)}<button type="button" className="card choice" onClick={() => void pick(null)}><strong>{t('freeGame')}</strong><small>{t('freeGameHelp')}</small></button></div><div className="inline"><button type="button" className="secondary" onClick={() => setUniverse(null)}>{t('back')}</button></div></section>;
  return <section className="panel"><h2>{t('universeTitle')}</h2>{data.universe_ref && <p role="status">{t('selected', {name: (data.scenario?.name || data.universe_ref)})}</p>}<div className="grid">
    {data.demo && <button type="button" className="card choice" onClick={() => void save({step: 'gm', universe_source: 'demo'})}><strong>{t('demo')}</strong><small>{t('demoHelp', {scenario: data.demo.scenario.name})}</small></button>}
    <Link className="card choice" to="/profile/universes"><strong>{t('chat')}</strong><small>{t('chatHelp')}</small></Link></div>
    <h3>{t('existing')}</h3><Feedback error={universes.error} loading={!universes.data && !universes.error}/>{universes.data && !universes.data.items.length && <p>{t('noUniverse')}</p>}
    <div className="grid">{universes.data?.items.map(u => <button type="button" className="card choice" key={u.id} onClick={() => setUniverse(u)}><strong>{u.name || u.id}</strong><small>{u.edition_id}</small></button>)}</div></section>;
}
/** PRS-3 : MJ humain, ou MJ IA avec le fournisseur choisi (ou le lien vers « Mes fournisseurs d'IA » s'il n'y en a pas). */
function GmStep({data, t, save, create}: {data: Onboarding; t: Text; save: Save; create: () => Promise<void>}) {
  const [gm, setGm] = useState<'human' | 'ai'>(data.gm_type ?? 'ai'); const [mode, setMode] = useState<AiMode | ''>(data.ai?.mode ?? '');
  const providers = useResource<AiProviders>('/me/ai-providers'); const models = useResource<{items: Record<AiMode, AiModel[]>}>('/games/ai-models');
  const available = (Object.keys(aiModes) as AiMode[]).filter(m => providers.data?.items.some(i => i.kind === m && (m === 'claude_subscription' || i.last4)));
  const chosen: AiMode | '' = mode && available.includes(mode) ? mode : available[0] ?? '';
  const ai = gm === 'ai';
  return <section className="panel"><h2>{t('gmTitle')}</h2><div className="grid"><button type="button" className="card choice" aria-pressed={gm === 'ai'} onClick={() => setGm('ai')}><strong>{t('gmAi')}</strong><small>{t('gmAiHelp')}</small></button><button type="button" className="card choice" aria-pressed={gm === 'human'} onClick={() => setGm('human')}><strong>{t('gmHuman')}</strong><small>{t('gmHumanHelp')}</small></button></div>
    <ActionForm label={t('createGame')} action={async f => {
      if (ai && !chosen) throw new Error(t('providerNone'));
      await save({gm_type: gm, expected_players: Number(field(f, 'players')), ...(ai ? {ai: {mode: chosen, model: chosen === 'claude_subscription' ? null : field(f, 'ai_model') || models.data?.items?.[chosen]?.[0]?.id || null}} : {})});
      await create();
    }}>
      <label>{t('players')}<input name="players" type="number" min={1} max={12} defaultValue={data.expected_players} required/></label>
      {ai && <fieldset className="settings"><legend>{t('providerTitle')}</legend>
        {!providers.data ? <Feedback error={providers.error} loading={!providers.error}/> : !available.length ? <><p className="notice" role="status">{t('providerNone')}</p><p><Link className="touch-link" to="/profile/ai">{t('providerLink')}</Link></p><small>{t('providerBack')}</small></> : <>
          <label>{t('providerMode')}<select name="ai_mode" value={chosen} onChange={e => setMode(e.target.value as AiMode)}>{available.map(m => <option key={m} value={m}>{aiModes[m]}</option>)}</select></label>
          {chosen && chosen !== 'claude_subscription' && <label>{t('providerModel')}<select name="ai_model" defaultValue={data.ai?.model ?? ''}>{(models.data?.items?.[chosen] ?? []).map(m => <option key={m.id} value={m.id}>{m.name} · {t('providerCost', {usd: m.session_usd})}</option>)}</select></label>}</>}</fieldset>}
    </ActionForm></section>;
}
/** PRS-4 et PRS-5 : lien d'invitation, barre de progression, « Lancer la partie ». L'invité crée son personnage depuis sa place (PRS-10). */
function InvitesStep({data, t, launch}: {data: Onboarding; t: Text; launch: (anyway: boolean) => Promise<void>}) {
  const game = data.game!; const progress = game.progress; const [copied, setCopied] = useState(false);
  const present = progress.present ?? 0; const lit = progress.all_ready && !!progress.can_launch;
  return <section className="panel"><h2>{t('invitesTitle')}</h2><img className="qr" src={game.qr_url} alt={t('qrAlt')} width={180} height={180}/>
    <label>{t('inviteLink')}<input readOnly value={game.join_url} onFocus={e => e.currentTarget.select()}/></label>
    <button type="button" className="secondary" onClick={() => {void navigator.clipboard?.writeText(game.join_url).then(() => setCopied(true));}}>{copied ? t('copied') : t('copy')}</button><p>{t('inviteHelp')}</p>
    <h3>{t('progressTitle')}</h3><ProgressBar progress={progress}/>
    {!game.players.length && <p>{t('noPlayer')}</p>}{game.players.map(p => <div className="member" key={p.user_id}><span>{p.username}</span><span className={'badge status-'+p.status}>{t(('status_'+p.status) as 'status_ready')}</span></div>)}
    <ActionForm label={t('launch')} disabled={!lit} action={() => launch(false)}>{!lit && <small>{t('waiting')}</small>}</ActionForm>
    {!progress.all_ready && <ActionForm label={t('launchAnyway', {n: present})} disabled={!progress.can_launch} action={() => launch(true)}><span className="sr-only">{t('launchHelp')}</span></ActionForm>}<p>{t('launchHelp')}</p></section>;
}
/** « Préparer ta première partie » (PRS-1) : quatre étapes, progression gardée côté hub, on peut quitter et reprendre. */
export default function Prepare() {
  const {user, mutate} = useAuth(); const navigate = useNavigate(); const lang = useLang(); const t = prepareText(lang);
  const {data, error, reload} = useResource<Onboarding>('/onboarding', 5000); const [fresh, setFresh] = useState<Onboarding | null>(null); const [actionError, setActionError] = useState('');
  const [started, setStarted] = useState(false);
  // ART-10 : la partie qu'un MJ humain mène déjà est nommée ; il peut la mettre en pause et lancer celle-ci.
  const [active, setActive] = useState<{session_id: string; name: string; anyway: boolean} | null>(null);
  const view = fresh ?? data;
  useEffect(() => {setFresh(null);}, [data]);
  // Un compte sans assistant (inscrit avant ce parcours) en ouvre un en arrivant ici.
  useEffect(() => {if (data && data.status !== 'active' && !started) {setStarted(true); void mutate<Onboarding>('/onboarding').then(setFresh).catch(err => setActionError((err as Error).message));}}, [data]);
  if (!view || view.status === 'none' || (view.status !== 'active' && !fresh)) return <Feedback error={error || actionError} loading={!error && !actionError}/>;
  const step = view.step; const index = steps.indexOf(step);
  const save: Save = async body => {setActionError(''); try {setFresh(await mutate<Onboarding>('/onboarding', body, 'PUT'));} catch (err) {setActionError((err as Error).message); throw err;}};
  const create = async () => {setFresh(await mutate<Onboarding>('/onboarding/game', {lang}));};
  const launch = async (anyway: boolean) => {
    setActive(null);
    try {const done = await mutate<Onboarding>('/onboarding/launch', {anyway}); navigate('/games/'+uuid(done.session_id!));}
    catch (err) {const other = gmGameActive(err); if (!other) throw err; setActive({...other, anyway});}
  };
  const pauseAndLaunch = async () => {if (!active) return; await mutate('/games/'+uuid(active.session_id)+'/pause'); await launch(active.anyway);};
  const back = index > 1 && !view.session_id && <button type="button" className="secondary" onClick={() => void save({step: steps[index - 1]})}>{t('back')}</button>;
  return <><header className="page-heading"><p className="eyebrow">{t('eyebrow', {n: index + 1, step: t(names[step])})}</p><h1>{t('title')}</h1>
    <ol className="steps">{steps.map((s, i) => <li key={s} aria-current={i === index ? 'step' : undefined} className={i < index ? 'done' : ''}>{t(names[s])}</li>)}</ol>
    <div className="inline"><Link className="touch-link" to="/dashboard">{t('leave')}</Link><button type="button" className="secondary" onClick={() => setLang(lang === 'fr' ? 'en' : 'fr')}>{t('language')}</button></div><small>{t('leaveHelp')}</small></header>
  <Feedback error={error || actionError}/><p className="notice" role="status">{t('accountDone', {name: user?.username ?? ''})}</p>
  {step === 'universe' && <UniverseStep data={view} t={t} save={save}/>}
  {step === 'gm' && <GmStep data={view} t={t} save={save} create={async () => {await create(); reload();}}/>}
  {active && <div className="notice error" role="alert"><p>{t('active', {name: active.name})}</p><ActionForm label={t('pauseLaunch', {name: active.name})} action={pauseAndLaunch}>{null}</ActionForm></div>}
  {step === 'invites' && view.game && <InvitesStep data={view} t={t} launch={launch}/>}
  <div className="inline">{back}</div></>;
}
