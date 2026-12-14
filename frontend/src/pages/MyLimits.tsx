import {useState} from 'react';
import {useAuth} from '../context/AuthContext';
import {useResource} from '../hooks/useResource';
import {ActionForm, Feedback} from '../components/Feedback';
import {uuid, type Campaign, type Page} from '../types';
type Kind = 'line' | 'veil';
type Limit = {type: Kind; theme?: string | null; text?: string | null};
type Limits = {scope: 'profile' | 'campaign'; source: 'profile' | 'campaign'; items: Limit[]};
const kinds: Record<Kind, string> = {line: 'Ligne : jamais dans l\'histoire', veil: 'Voile : présent, jamais décrit'};
const payload = (items: Limit[]) => items.map(i => i.theme ? {type: i.type, theme: i.theme} : {type: i.type, text: i.text});
// « Mes limites » (garde-fous GF-1 à GF-3) : lignes et voiles privés, par défaut dans le profil ou propres à une campagne.
export default function MyLimits() {
  const {mutate} = useAuth();
  const themes = useResource<{items: {id: string; label: string}[]}>('/limits/themes?lang=fr');
  const campaigns = useResource<Page<Campaign>>('/campaigns?lang=fr&limit=100&offset=0');
  const [scope, setScope] = useState('profile'); const [saved, setSaved] = useState<Limits | null>(null);
  const [draft, setDraft] = useState<Limit[] | null>(null); const [text, setText] = useState(''); const [kind, setKind] = useState<Kind>('line');
  const path = scope === 'profile' ? '/me/limits' : '/me/campaigns/'+uuid(scope)+'/limits';
  const current = useResource<Limits>(path);
  const data = saved ?? current.data;
  if (!themes.data || !data) return <Feedback error={themes.error || current.error} loading={!themes.error && !current.error}/>;
  const items = draft ?? data.items;
  const choose = (next: string) => {setScope(next); setSaved(null); setDraft(null);};
  const store = (next: Limits) => {setSaved(next); setDraft(null);};
  const setTheme = (theme: string, value: string) => setDraft([...items.filter(i => i.theme !== theme), ...(value ? [{type: value as Kind, theme}] : [])]);
  // Même comparaison que le serveur : espaces réduits, sans tenir compte des majuscules.
  const same = (a: string, b: string) => a.split(/\s+/).join(' ').toLocaleLowerCase() === b.split(/\s+/).join(' ').toLocaleLowerCase();
  const add = () => {const value = text.trim(); if (value && !items.some(i => i.text && same(i.text, value))) setDraft([...items, {type: kind, text: value}]); setText('');};
  const free = items.filter(i => i.text);
  return <><header className="page-heading"><p className="eyebrow">Votre profil</p><h1>Mes limites</h1><p>Une <strong>ligne</strong> : ce thème n'apparaît jamais dans l'histoire. Un <strong>voile</strong> : il peut exister, mais rien n'est décrit. Personne ne voit vos limites, pas même l'hôte ; le MJ IA les reçoit mêlées à celles des autres joueurs, sans nom, et ne dit jamais qui a demandé quoi.</p><p>Exception : si la partie est menée par le Claude MJ, il tourne dans le compte d'un membre, souvent l'hôte, qui voit les thèmes de la table (jamais vos textes libres). En comparant avant et après votre arrivée, ce membre peut deviner vos thèmes.</p></header>
    <section className="panel"><label>Pour<select aria-label="Pour" value={scope} onChange={e => choose(e.target.value)}><option value="profile">Par défaut, pour chaque nouvelle campagne</option>{campaigns.data?.items.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
      {scope !== 'profile' && <p>{data.source === 'campaign' ? 'Limites propres à cette campagne.' : 'Vos limites par défaut s\'appliquent à cette campagne ; modifiez-les ici pour elle seule.'}</p>}
      <ActionForm label="Enregistrer mes limites" action={async () => store(await mutate<Limits>(path, {items: payload(items)}, 'PUT'))}>
        <fieldset><legend>Thèmes courants</legend>{themes.data.items.map(t => <label key={t.id}>{t.label}<select aria-label={t.label} value={items.find(i => i.theme === t.id)?.type ?? ''} onChange={e => setTheme(t.id, e.target.value)}><option value="">Aucune limite</option><option value="line">{kinds.line}</option><option value="veil">{kinds.veil}</option></select></label>)}</fieldset>
        <fieldset><legend>Vos propres limites</legend><ul aria-label="Vos limites écrites">{free.map(i => <li key={i.text} className="member"><span>{i.text}<small>{kinds[i.type]}</small></span><button type="button" className="secondary" aria-label={'Retirer « '+i.text+' »'} onClick={() => setDraft(items.filter(x => x !== i))}>Retirer</button></li>)}</ul>
          <label>Votre limite<input value={text} maxLength={200} onChange={e => setText(e.target.value)} onKeyDown={e => {if (e.key === 'Enter') {e.preventDefault(); add();}}}/></label>
          <label>Type<select value={kind} onChange={e => setKind(e.target.value as Kind)}><option value="line">{kinds.line}</option><option value="veil">{kinds.veil}</option></select></label>
          <button type="button" className="secondary" onClick={add}>Ajouter</button></fieldset>
      </ActionForm>
      {scope !== 'profile' && data.source === 'campaign' && <ActionForm label="Reprendre mes limites par défaut" action={async () => store(await mutate<Limits>(path, undefined, 'DELETE'))}><span className="sr-only">Revenir aux limites du profil</span></ActionForm>}</section></>;
}
