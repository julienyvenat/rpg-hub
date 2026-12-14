import {useState} from 'react';
import {Link, Navigate, useNavigate, useParams} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {Feedback} from '../components/Feedback';
import {tvError} from '../components/TvBlock';
import {stateName, uuid, type HostedGame} from '../types';
/** Cible du QR de la télé (P-5) : l'hôte, connecté, choisit la partie qu'il anime et y rattache la télé. */
function Pair({code}: {code: string}) {
  const {mutate} = useAuth(); const navigate = useNavigate();
  const {data, error} = useResource<{items: HostedGame[]}>('/games?role=host');
  const [chosen, setChosen] = useState(''); const [busy, setBusy] = useState(false); const [actionError, setActionError] = useState('');
  if (!data) return <Feedback error={error} loading={!error}/>;
  const games = data.items; const target = games.length === 1 ? games[0].session_id : chosen;
  async function attach() {
    setBusy(true); setActionError('');
    try {await mutate('/games/'+uuid(target)+'/tv', {code}); navigate('/games/'+uuid(target));}
    catch (err) {setActionError(tvError(err));} finally {setBusy(false);}
  }
  return <section className="panel"><p className="eyebrow">Télé · code {code}</p><h1>Rattacher la télé</h1><Feedback error={actionError}/>
  {!games.length ? <><p>Vous n'animez aucune partie en cours. Lancez-en une, puis saisissez le code de la télé dans le salon.</p><Link className="button" to="/play/new">Lancer une partie</Link></>
  : games.length === 1 ? <button disabled={busy} onClick={() => void attach()}>Rattacher la télé à « {games[0].name} »</button>
  : <><fieldset><legend>Quelle partie ?</legend>{games.map(g => <label className="checkbox" key={g.session_id}><input type="radio" name="game" value={g.session_id} checked={chosen === g.session_id} onChange={() => setChosen(g.session_id)}/><span>{g.name}<small>{stateName[g.state]}</small></span></label>)}</fieldset><button disabled={busy || !chosen} onClick={() => void attach()}>Rattacher la télé</button></>}</section>;
}
export default function TvPair() {
  const {code = ''} = useParams(); const {user} = useAuth();
  if (!user) return <Navigate to={'/login?next='+encodeURIComponent('/tv/'+code)} replace/>;
  return <Pair code={code.toUpperCase()}/>;
}
