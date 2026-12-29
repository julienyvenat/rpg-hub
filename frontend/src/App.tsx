import {useEffect, useState} from 'react';
import {BrowserRouter, Link, Navigate, Outlet, Route, Routes, useLocation} from 'react-router-dom';
import {AuthProvider, useAuth} from './context/AuthContext';
import {useResource} from './hooks/useResource';
import {Feedback} from './components/Feedback';
import Login from './pages/Login';
import Register from './pages/Register';
import Dashboard from './pages/Dashboard';
import Campaign from './pages/Campaign';
import Lobby from './pages/Lobby';
import Journal from './pages/Journal';
import NewGame from './pages/NewGame';
import GameLobby from './pages/GameLobby';
import Seat from './pages/Seat';
import Join from './pages/Join';
import Observe from './pages/Observe';
import TvPair from './pages/TvPair';
import ClaudeProfile from './pages/ClaudeProfile';
import CoCreation from './pages/CoCreation';
import Library from './pages/Library';
import MyLimits from './pages/MyLimits';
import AiProviders from './pages/AiProviders';
import Prepare from './pages/Prepare';
import HowToPlay from './pages/HowToPlay';
import Demo from './pages/Demo';
import AdminHealth from './pages/AdminHealth';
import {HealthLight} from './components/HealthLight';
import {ReportProblem} from './components/ReportProblem';
import {ssoReturn} from './utils/navigation';
import type {AiRequests, Links} from './types';
function Protected() { const auth = useAuth(); const location = useLocation(); const next = ssoReturn(location.pathname + location.search); return auth.user ? <Outlet/> : <Navigate to={next ? '/login?next='+encodeURIComponent(next) : '/login'} replace/>; }
// Notification des demandes d'accord (FIP-12) : le nombre de demandes en attente, relu à chaque page et chaque minute.
function AiLink() { const requests = useResource<AiRequests>('/me/ai-requests', 60000); const {reload} = requests; useEffect(() => {window.addEventListener('ai-alerts-seen', reload); return () => window.removeEventListener('ai-alerts-seen', reload);}, [reload]); const pending = requests.data?.pending ?? 0; const alerts = requests.data?.alerts ?? 0; return <Link to="/profile/ai">Fournisseurs d'IA{pending > 0 && <span className="badge" aria-label={pending+' demande'+(pending > 1 ? 's' : '')+" d'accord"}>{pending}</span>}{alerts > 0 && <span className="badge" aria-label={alerts+' alerte'+(alerts > 1 ? 's' : '')+' de plafond'}>!</span>}</Link>; }
// Journal souvenir de fin de campagne (CDC Exports PDF, PDF-9) : souvenirs prêts et pas encore téléchargés.
function CampaignsLink() { const souvenirs = useResource<{unseen: number}>('/me/souvenirs', 300000); const {reload} = souvenirs; useEffect(() => {window.addEventListener('souvenirs-seen', reload); return () => window.removeEventListener('souvenirs-seen', reload);}, [reload]); const unseen = souvenirs.data?.unseen ?? 0; return <Link to="/dashboard">Campagnes{unseen > 0 && <span className="badge" aria-label={unseen+' journal'+(unseen > 1 ? 'x' : '')+' souvenir'+(unseen > 1 ? 's' : '')+' à télécharger'}>{unseen}</span>}</Link>; }
function Layout() {
  const auth = useAuth(); const location = useLocation(); const links = useResource<Links>('/ui/config'); const [error, setError] = useState('');
  if (auth.loading) return <main><Feedback loading/></main>;
  if (auth.error) return <main><Feedback error={auth.error}/><button onClick={() => void auth.refresh()}>Réessayer</button></main>;
  return <><header className="site-header"><Link className="brand" to={auth.user ? '/dashboard' : '/login'}><span className="brand-mark" aria-hidden="true">◆</span> RPG Hub</Link><nav aria-label="Navigation principale">{auth.user && <><CampaignsLink key={'campaigns'+location.pathname}/><Link to="/profile/claude">Claude</Link><AiLink key={location.pathname}/><Link to="/bibliotheque">Bibliothèque</Link><Link to="/profile/universes">Co-création</Link><Link to="/profile/limits">Mes limites</Link>{auth.user.role === 'admin' && <Link to="/admin/sante">Santé</Link>}</>}<Link to="/comment-jouer">Comment jouer</Link>{links.data && <><a href={links.data.characters} rel="noreferrer">Personnages</a><a href={links.data.codex} rel="noreferrer">Univers</a><a href={links.data.rules} rel="noreferrer">Règles</a></>}{auth.user && <button className="secondary" onClick={() => {void auth.logout().catch(err => setError((err as Error).message));}}>Déconnexion</button>}</nav></header>{auth.user && <HealthLight/>}<main><Feedback error={error || links.error}/><Routes><Route path="/" element={<Navigate to={auth.user ? '/dashboard' : '/login'} replace/>}/><Route path="/login" element={<Login/>}/><Route path="/register" element={<Register/>}/><Route path="/join/:token" element={<Join/>}/><Route path="/observe/:code" element={<Observe/>}/><Route path="/tv/:code" element={<TvPair/>}/><Route path="/comment-jouer" element={<HowToPlay lang="fr"/>}/><Route path="/how-to-play" element={<HowToPlay lang="en"/>}/><Route element={<Protected/>}><Route path="/dashboard" element={<Dashboard/>}/><Route path="/campaigns/:id" element={<Campaign/>}/><Route path="/sessions/:id/lobby" element={<Lobby/>}/><Route path="/sessions/:id/journal" element={<Journal/>}/><Route path="/prepare" element={<Prepare/>}/><Route path="/play/new" element={<NewGame/>}/><Route path="/demo" element={<Demo lang="fr"/>}/><Route path="/demo/en" element={<Demo lang="en"/>}/><Route path="/games/:id" element={<GameLobby/>}/><Route path="/games/:id/seat" element={<Seat/>}/><Route path="/profile/claude" element={<ClaudeProfile/>}/><Route path="/profile/ai" element={<AiProviders/>}/><Route path="/bibliotheque" element={<Library/>}/><Route path="/profile/universes" element={<CoCreation/>}/><Route path="/profile/limits" element={<MyLimits/>}/><Route path="/admin/sante" element={<AdminHealth/>}/></Route><Route path="*" element={<section className="panel"><h1>Page introuvable</h1><Link to="/">Retour à l'accueil</Link></section>}/></Routes></main><footer>RPG Hub · Les belles histoires se jouent ensemble.{auth.user && <ReportProblem/>}</footer></>;
}
export default function App() { return <BrowserRouter><AuthProvider><Layout/></AuthProvider></BrowserRouter>; }
