import {useEffect, useState} from 'react';
import {Link, useNavigate} from 'react-router-dom';
import {ActionForm, field} from '../components/Feedback';
import {api} from '../utils/api';
export default function Register() {
  const [invitation] = useState(() => new URLSearchParams(location.search).get('invitation') ?? '');
  const navigate = useNavigate();
  useEffect(() => {if (location.search) history.replaceState(null, '', '/register');}, []);
  return <section className="auth panel"><p className="eyebrow">Rejoignez l'aventure</p><h1>Créer votre compte</h1><p>Utilisez l'invitation reçue de votre administrateur.</p><ActionForm label="Créer le compte" action={async form => {await api('/auth/register', {method: 'POST', body: JSON.stringify({username: field(form, 'username'), password: String(form.get('password')), invitation: field(form, 'invitation') || null})}); navigate('/login');}}><label>Identifiant<input name="username" autoComplete="username" required minLength={3} maxLength={64}/></label><label>Mot de passe · 12 caractères minimum<input name="password" type="password" autoComplete="new-password" required minLength={12} maxLength={128}/></label><label>Invitation<input name="invitation" defaultValue={invitation} autoComplete="off" maxLength={128}/></label></ActionForm><p><Link to="/login">Retour à la connexion</Link></p></section>;
}
