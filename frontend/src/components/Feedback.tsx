import {useState, type FormEvent, type ReactNode} from 'react';
export function Feedback({error, loading = false}: {error?: string; loading?: boolean}) {
  return error ? <p className="notice error" role="alert">{error}</p> : loading ? <p className="notice" role="status">Chargement…</p> : null;
}
export function ActionForm({action, children, label = 'Enregistrer', disabled = false}: {action: (form: FormData) => Promise<void>; children: ReactNode; label?: string; disabled?: boolean}) {
  const [busy, setBusy] = useState(false); const [error, setError] = useState(''); const [success, setSuccess] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = event.currentTarget; setBusy(true); setError(''); setSuccess(false);
    try {await action(new FormData(form)); setSuccess(true);}
    catch (err) {setError((err as Error).message);}
    finally {setBusy(false);}
  }
  return <form onSubmit={submit}>{children}<Feedback error={error}/>{success && <p role="status" className="notice">Action effectuée.</p>}<button disabled={busy || disabled} type="submit">{busy ? 'Veuillez patienter…' : label}</button></form>;
}
export const field = (form: FormData, key: string) => String(form.get(key) ?? '').trim();
export function Pager({total, offset, change, limit = 20}: {total: number; offset: number; change: (n: number) => void; limit?: number}) {
  return <div className="pager"><button className="secondary" disabled={offset === 0} onClick={() => change(Math.max(0, offset - limit))}>Précédent</button><span>{total ? offset + 1 : 0}–{Math.min(offset + limit, total)} / {total}</span><button className="secondary" disabled={offset + limit >= total} onClick={() => change(offset + limit)}>Suivant</button></div>;
}
