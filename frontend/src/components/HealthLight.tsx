import {useResource} from '../hooks/useResource';
import {useLang} from '../utils/i18n';
// Voyant des membres (page santé, lot 3, SA-1 à SA-3) : vert, orange, rouge ou inconnu, une phrase simple FR + EN, et le
// message manuel de l'admin jusqu'à sa date de fin. Relu chaque minute ; sans réponse lisible, « état inconnu ».
export type HealthLevel = 'green' | 'orange' | 'red' | 'unknown';
export type HealthStatus = {level: HealthLevel; message: {fr: string; en: string}; notice: {text: string; ends_at: string} | null; computed_at: string | null};
const LEVELS = ['green', 'orange', 'red', 'unknown'];
const UNKNOWN = {fr: 'État de la plateforme inconnu pour le moment.', en: 'Platform status is unknown right now.'};
const UNTIL = {fr: "jusqu'au", en: 'until'};
export const readable = (value: HealthStatus | null): HealthStatus => value && LEVELS.includes(value.level) && value.message?.fr && value.message?.en ? value : {level: 'unknown', message: UNKNOWN, notice: value?.notice ?? null, computed_at: null};
export function HealthLight() {
  // Une relecture en échec ne garde jamais l'ancien vert ; avant la première réponse, rien n'est affiché.
  const lang = useLang(); const resource = useResource<HealthStatus>('/health/status', 60000);
  if (!resource.data && !resource.error) return null;
  const status = readable(resource.error ? null : resource.data);
  const phrase = status.message[lang]; const notice = status.notice?.text ? status.notice : null;
  return <div className="health-bar"><span className={'health health-'+status.level} role="status" title={phrase}><span className="health-dot" aria-hidden="true"/>{status.level === 'green' ? <span className="health-sr">{phrase}</span> : <span className="health-text">{phrase}</span>}</span>
    {notice && <p className="health-notice" role="status">{notice.text} <small>({UNTIL[lang]} {new Date(notice.ends_at).toLocaleString(lang === 'fr' ? 'fr-FR' : 'en-GB')})</small></p>}</div>;
}
