import {Link, Navigate, useNavigate} from 'react-router-dom';
import {useEffect} from 'react';
import {useAuth} from '../context/AuthContext';
import {ActionForm, field} from '../components/Feedback';
import {ssoReturn} from '../utils/navigation';
export default function Login() {
  const {user, login} = useAuth(); const navigate = useNavigate();
  const next = ssoReturn(new URLSearchParams(location.search).get('next'));
  useEffect(() => {if (user && next) location.replace(next);}, [user, next]);
  if (user && next) return <p role="status">Retour à votre demande de connexion…</p>;
  if (user) return <Navigate to="/dashboard" replace/>;
  return <section className="auth panel"><p className="eyebrow">Le prochain chapitre commence ici</p><h1>Retrouvez votre table.</h1><p>Vos campagnes, vos compagnons et les histoires que vous écrivez ensemble.</p><ActionForm label="Se connecter" action={async form => {await login(field(form, 'username'), String(form.get('password'))); if (!next) navigate('/dashboard');}}><label>Identifiant<input name="username" autoComplete="username" required minLength={3} maxLength={64}/></label><label>Mot de passe<input name="password" type="password" autoComplete="current-password" required minLength={12} maxLength={128}/></label></ActionForm><p>Une invitation ? <Link className="touch-link" to="/register">Créer un compte</Link></p></section>;
}
