// Page santé, SA-12b : le texte d'une tâche Paperclip préparée à partir d'un signalement. Rien ne part tout seul : le
// bouton copie ce texte, l'admin le colle. Le signalement est déjà masqué par le serveur (`[redacted]`) ; ni le nom du
// compte, ni jeton, ni cookie, ni capture n'y entrent.
export type Entry = {at: string; text: string};
export type TaskReport = {number?: number | null; text: string; screen: string; at: string; session_id: string | null; request_id: string | null; logs: Record<string, string | undefined>; capture?: boolean;
  state?: {viewport?: {width: number; height: number; ratio: number} | null; browser?: string; version?: string | null; errors?: Entry[]; events?: Entry[]} | null};
export const LOG_KEYS = ['service', 'level', 'session_id', 'user', 'request_id', 'since', 'until'] as const;
export type LogFilters = Partial<Record<typeof LOG_KEYS[number], string>>;
/** Les filtres de la page lus dans l'adresse (`?request_id=…`) : seules les clés connues, jamais d'autre paramètre. */
export function filtersFromSearch(search: string): LogFilters {
  const params = new URLSearchParams(search); const filters: LogFilters = {};
  for (const key of LOG_KEYS) { const value = params.get(key); if (value) filters[key] = value; }
  return filters;
}
/** Lien vers les journaux du signalement : sa requête, sa partie et sa fenêtre de temps, sans le nom du compte. */
export function logsLink(origin: string, logs: Record<string, string | undefined>) {
  const query = new URLSearchParams();
  for (const key of ['request_id', 'session_id', 'since', 'until'] as const) if (logs[key]) query.set(key, logs[key]);
  return `${origin}/admin/sante${query.size ? '?'+query : ''}`;
}
const stamp = (value: string) => new Date(value).toISOString();
export function taskText(report: TaskReport, origin: string, screenName: string) {
  const s = report.state; const lines: string[] = [];
  lines.push(`Signalement n° ${report.number ?? '?'}`, '', `Phrase du joueur : ${report.text || 'Sans phrase'}`, `Écran : ${screenName} · ${stamp(report.at)}`);
  if (report.session_id) lines.push(`Partie : ${report.session_id}`);
  if (report.request_id) lines.push(`Requête : ${report.request_id}`);
  lines.push('', 'État technique :');
  if (s) {
    lines.push(`- écran : ${s.viewport ? `${s.viewport.width} × ${s.viewport.height}` : 'inconnu'}`, `- navigateur : ${s.browser || 'inconnu'}`, `- version : ${s.version || 'inconnue'}`);
    for (const [title, entries] of [['Dernières erreurs', s.errors], ['Derniers événements', s.events]] as const)
      if (entries?.length) lines.push(`${title} :`, ...entries.map(e => `- ${stamp(e.at)} · ${e.text}`));
  } else lines.push('- non relevé');
  lines.push('', `Journaux : ${logsLink(origin, report.logs)}`);
  if (report.capture) lines.push('Capture : dans le hub (non jointe)');
  return lines.join('\n');
}
/** Adresse de Paperclip saisie par l'admin : http ou https seulement (pas de `javascript:`), sinon `null`. */
export function paperclipAddress(value: string) {
  try { const url = new URL(value.trim()); return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null; } catch { return null; }
}
