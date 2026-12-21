import {useEffect, useState, type FormEvent} from 'react';
import {useLocation} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {lastFailedRequestId} from '../utils/api';
import {captureScreen, noteEvent, technicalState} from '../utils/bugReport';
// « Signaler un problème » (CDC Messages d'erreur guidés, lot 4, ME-8 à ME-10) : une phrase facultative ; le hub ajoute
// le compte et l'heure, l'écran envoie la partie ouverte et l'identifiant de la dernière requête en échec. Seul l'admin
// lit les signalements (page santé) ; aucune réponse automatique n'est promise.
// v1.1 (ME-17 à ME-19) : la capture de l'écran est prise à l'ouverture, avant le formulaire, montrée et décochable ;
// l'état technique part toujours ; la personne reçoit le numéro de son signalement.
const GAME = /^\/(?:games|sessions)\/([0-9a-f-]{36})(?:\/|$)/;
export function ReportProblem() {
  const {mutate} = useAuth(); const location = useLocation();
  const [open, setOpen] = useState(false); const [state, setState] = useState<'idle' | 'busy' | 'sent' | 'failed'>('idle');
  const [capture, setCapture] = useState<string>(); const [attach, setAttach] = useState(true); const [number, setNumber] = useState<number>();
  useEffect(() => { noteEvent(location.pathname); }, [location.pathname]);
  async function start() {
    setState('busy'); setAttach(true);
    setCapture(await captureScreen()); setState('idle'); setOpen(true);
  }
  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setState('busy');
    const text = String(new FormData(event.currentTarget).get('text') ?? '').trim();
    const game = GAME.exec(location.pathname)?.[1]; const requestId = lastFailedRequestId();
    try {
      const sent = await mutate<{number: number}>('/reports', {screen: 'hub', text, ...(game ? {session_id: 'session/'+game} : {}), ...(requestId ? {request_id: requestId} : {}),
        ...(capture && attach ? {capture} : {}), state: technicalState()});
      setNumber(sent?.number); setState('sent'); setOpen(false); setCapture(undefined);
    } catch { setState('failed'); }
  }
  return <div className="report-problem">
    {state === 'sent' && !open && <p className="notice" role="status">Merci, c'est transmis.{number ? ` Signalement n° ${number}.` : ''}</p>}
    {open ? <form onSubmit={e => void send(e)} aria-label="Signaler un problème"><label>Que s'est-il passé ? (facultatif)<textarea name="text" maxLength={1000} rows={3}/></label>
      {capture && <><label className="checkbox"><input type="checkbox" checked={attach} onChange={e => setAttach(e.target.checked)}/> Joindre une capture de mon écran</label>
        {attach && <img className="report-capture" src={capture} alt="Capture qui sera jointe" width={160}/>}</>}
      {state === 'failed' && <p className="notice error" role="alert">Le signalement n'est pas parti. Réessayez dans un instant.</p>}
      <button type="submit" disabled={state === 'busy'}>Envoyer</button> <button type="button" className="secondary" onClick={() => {setOpen(false); setState('idle'); setCapture(undefined);}}>Annuler</button></form>
      : <button type="button" className="link" disabled={state === 'busy'} onClick={() => void start()}>Signaler un problème</button>}
  </div>;
}
