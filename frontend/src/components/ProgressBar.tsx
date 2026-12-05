import type {Progress} from '../types';
import {prepareText} from '../utils/prepare-text';
import {useLang} from '../utils/i18n';
/** Barre de progression (PRS-5) : comptes créés, personnages prêts, fournisseur accepté. */
export function ProgressBar({progress}: {progress: Progress}) {
  const t = prepareText(useLang()); const {accounts, characters, provider} = progress;
  const part = (done: number, total: number) => <progress max={Math.max(total, 1)} value={Math.min(done, total)} aria-hidden="true"/>;
  const line = (done: number, total: number, one: 'accounts' | 'characters') => <li className={done >= total ? 'ok' : ''}>{part(done, total)} <span>{t(done === 1 ? one : one === 'accounts' ? 'accountsMany' : 'charactersMany', {n: done, total})}</span></li>;
  return <ul className="checks progress-bar" aria-label={t('progressTitle')}>{line(accounts.done, accounts.expected, 'accounts')}{line(characters.done, characters.expected, 'characters')}{provider.required && <li className={provider.accepted ? 'ok' : ''}><span>{t(provider.accepted ? 'provider' : 'providerPending')}</span></li>}</ul>;
}
