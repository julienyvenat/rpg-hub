import {useState, type FormEvent} from 'react';
import {useAuth} from '../context/AuthContext';
import {ApiError} from '../utils/api';
import {Feedback} from './Feedback';
import type {Tv} from '../types';
const time = (value: string) => new Date(value).toLocaleTimeString('fr-FR', {hour: '2-digit', minute: '2-digit'});
/** Message d'un refus de la table, compréhensible depuis le téléphone de l'hôte (P-5). */
export function tvError(err: unknown) {
  if (err instanceof ApiError && err.detailCodes.includes('tv_code_unknown')) return 'Code inconnu ou expiré : vérifiez le code affiché sur la télé.';
  if (err instanceof ApiError && err.status === 429) return "Trop d'essais : patientez une minute avant de réessayer.";
  return (err as Error).message;
}
/** « Télé » du salon (P-5) : la télé affiche un code, l'hôte le saisit ici ; il peut ensuite la détacher. */
export function TvBlock({base, tvUrl, tvs, unavailable, changed}: {base: string; tvUrl?: string | null; tvs: Tv[]; unavailable: boolean; changed: () => void}) {
  const {mutate} = useAuth(); const [busy, setBusy] = useState(false); const [error, setError] = useState(''); const [code, setCode] = useState('');
  async function act(run: () => Promise<unknown>) {
    setBusy(true); setError('');
    try {await run(); setCode(''); changed();} catch (err) {setError(tvError(err));} finally {setBusy(false);}
  }
  function connect(event: FormEvent) {event.preventDefault(); void act(() => mutate(base+'/tv', {code: code.replace(/\s+/g, '').toUpperCase()}));}
  const link = tvUrl && /^https?:\/\//i.test(tvUrl) ? tvUrl : null; // jamais de javascript: ou autre schéma
  return <div className="tv-block"><h3>Télé</h3>{link ? <p>Ouvrez <a href={link} rel="noreferrer">{link}</a> sur la télé : elle affiche un code à six caractères.</p> : <p>L'adresse de la télé apparaît quand la table est prête.</p>}
  <form onSubmit={connect}><label>Code affiché sur la télé<input value={code} onChange={e => setCode(e.target.value)} required maxLength={12} placeholder="6 caractères" autoComplete="off" autoCapitalize="characters" spellCheck={false} className="tv-input"/></label><button type="submit" disabled={busy}>Connecter</button></form><Feedback error={error}/>
  {unavailable ? <p className="notice">La liste des télés est momentanément indisponible.</p> : tvs.length ? <ul className="tvs" aria-label="Télés rattachées">{tvs.map((tv, i) => <li className="member" key={tv.id}><span><strong>Télé {i + 1}</strong><small>Rattachée à {time(tv.paired_at)} · {tv.last_seen_at ? 'vue à '+time(tv.last_seen_at) : 'pas encore vue'}</small></span><button className="secondary" disabled={busy} onClick={() => void act(() => mutate(base+'/tv/'+tv.id, undefined, 'DELETE'))}>Détacher</button></li>)}</ul> : <p>Aucune télé rattachée.</p>}</div>;
}
