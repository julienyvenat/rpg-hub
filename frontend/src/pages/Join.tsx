import {useEffect, useState} from 'react';
import {Link, Navigate, useNavigate, useParams} from 'react-router-dom';
import {useAuth} from '../context/AuthContext';
import {Feedback} from '../components/Feedback';
import {uuid} from '../types';
/** Lien du salon : connecte (ou renvoie vers la connexion) puis donne un siège de joueur, retardataires compris (P-4). */
export default function Join() {
  const {token = ''} = useParams(); const {user, mutate} = useAuth(); const navigate = useNavigate(); const [error, setError] = useState('');
  useEffect(() => {
    if (!user) return;
    let active = true;
    mutate<{session_id: string}>('/join', {token}).then(r => {if (active) navigate('/games/'+uuid(r.session_id)+'/seat', {replace: true});}).catch(err => {if (active) setError((err as Error).message);});
    return () => {active = false;};
  }, [user, token]);
  if (!user) return <Navigate to={'/login?next='+encodeURIComponent('/join/'+token)} replace/>;
  return error ? <section className="panel"><Feedback error={error}/><p>Le lien a peut-être expiré ou la partie est terminée.</p><Link to="/dashboard">Retour à vos campagnes</Link></section> : <Feedback loading/>;
}
