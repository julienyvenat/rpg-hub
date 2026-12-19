import {makeText, useLang} from '../utils/i18n';
import type {Entry} from '../types';
/** JU-17 : l'icône d'un jet du journal : vrai dé (lu par le joueur) ou dé virtuel (tiré par la table), d'après `data.source`. */
const text = makeText({manual: 'Vrai dé', server: 'Dé virtuel'}, {manual: 'Real die', server: 'Virtual die'});
export const rollSource = (entry: Entry): 'manual' | 'server' | null =>
  entry.type === 'roll' && (entry.data.source === 'manual' || entry.data.source === 'server') ? entry.data.source : null;
export function RollSource({source}: {source: 'manual' | 'server'}) {
  const label = text(useLang())(source);
  return <span className={'roll-source ' + source} role="img" aria-label={label} title={label}>{source === 'manual' ? '🎲' : '💻'}</span>;
}
