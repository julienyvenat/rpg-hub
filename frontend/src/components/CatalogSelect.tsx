import {useEffect, useId, useRef, useState} from 'react';
import {api} from '../utils/api';
import {Feedback} from './Feedback';
export type Choice = {ref: string; label: string; edition_id?: string; editions?: string[]};
type Catalog = {items: Choice[]; total: number; limit: number; offset: number};
/** Server references stay in option values. Refresh invalidates the previous choice. */
export function CatalogSelect({path, label, name, value, change, optional = false}: {
  path: string; label: string; name: string; value: string;
  change: (ref: string, choice?: Choice) => void; optional?: boolean;
}) {
  const [items, setItems] = useState<Choice[]>([]), [total, setTotal] = useState(0), [next, setNext] = useState(0);
  const [busy, setBusy] = useState(true), [error, setError] = useState(''), [version, setVersion] = useState(0);
  const controlId=useId();
  const epoch = useRef(0), controller = useRef<AbortController | null>(null), onChange = useRef(change);
  onChange.current = change;
  async function load(offset: number, append: boolean, generation: number, signal: AbortSignal) {
    setBusy(true); setError('');
    try {
      const page = await api<Catalog>(path+(path.includes('?')?'&':'?')+'limit=200&offset='+offset, {signal});
      if (signal.aborted || generation!==epoch.current) return;
      setItems(old=>[...new Map([...(append?old:[]),...page.items].map(item=>[item.ref,item])).values()]);
      setTotal(page.total); setNext(offset+page.limit);
    } catch (err) {if (!signal.aborted && generation===epoch.current) setError((err as Error).message);}
    finally {if (!signal.aborted && generation===epoch.current) setBusy(false);}
  }
  useEffect(()=>{
    const generation=++epoch.current; const pending=new AbortController(); controller.current=pending;
    setItems([]); setTotal(0); setNext(0); onChange.current('');
    void load(0,false,generation,pending.signal);
    return ()=>pending.abort();
  },[path,version]);
  return <div><label htmlFor={controlId}>{label}</label><select id={controlId} name={name} value={value} required={!optional} disabled={busy || Boolean(error)}
    onChange={event=>change(event.target.value, items.find(item=>item.ref===event.target.value))}>
    <option value="">{optional?'Aucun personnage · rôle de MJ':'Choisir…'}</option>
    {items.map(item=><option key={item.ref} value={item.ref}>{item.label}</option>)}
  </select><Feedback error={error} loading={busy}/>
    {!busy && !error && !items.length && next>=total && <p role="status">Aucun choix disponible. Créez d’abord la ressource correspondante, puis actualisez.</p>}
    {next<total && <button type="button" className="secondary" disabled={busy} onClick={()=>{if(controller.current) void load(next,true,epoch.current,controller.current.signal);}}>Afficher davantage</button>}
    <button type="button" className="secondary" disabled={busy} onClick={()=>{onChange.current('');setVersion(version+1);}}>Actualiser les choix</button>
  </div>;
}
