import {useState, type FormEvent} from 'react';
import {useLocation} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {lastFailedRequestId} from '../utils/api';
// « Signaler un problème » (CDC Messages d'erreur guidés, lot 4, ME-8 à ME-10) : une phrase facultative ; le hub ajoute
// le compte et l'heure, l'écran envoie la partie ouverte et l'identifiant de la dernière requête en échec. Seul l'admin
// lit les signalements (page santé) ; aucune réponse automatique n'est promise.
const GAME = /^\/(?:games|sessions)\/([0-9a-f-]{36})(?:\/|$)/;
export function ReportProblem() {
  const {mutate} = useAuth(); const location = useLocation();
  const [open, setOpen] = useState(false); const [state, setState] = useState<'idle' | 'busy' | 'sent' | 'failed'>('idle');
  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setState('busy');
    const text = String(new FormData(event.currentTarget).get('text') ?? '').trim();
    const game = GAME.exec(location.pathname)?.[1]; const requestId = lastFailedRequestId();
    try {
      await mutate('/reports', {screen: 'hub', text, ...(game ? {session_id: 'session/'+game} : {}), ...(requestId ? {request_id: requestId} : {})});
      setState('sent'); setOpen(false);
    } catch { setState('failed'); }
  }
  return <div className="report-problem">
    {state === 'sent' && !open && <p className="notice" role="status">Merci, c'est transmis.</p>}
    {open ? <form onSubmit={e => void send(e)} aria-label="Signaler un problème"><label>Que s'est-il passé ? (facultatif)<textarea name="text" maxLength={1000} rows={3}/></label>
      {state === 'failed' && <p className="notice error" role="alert">Le signalement n'est pas parti. Réessayez dans un instant.</p>}
      <button type="submit" disabled={state === 'busy'}>Envoyer</button> <button type="button" className="secondary" onClick={() => {setOpen(false); setState('idle');}}>Annuler</button></form>
      : <button type="button" className="link" onClick={() => {setOpen(true); setState('idle');}}>Signaler un problème</button>}
  </div>;
}
