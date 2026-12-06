import type {SeatProvider} from '../types';
import {makeText, useLang} from '../utils/i18n';
import {ActionForm} from './Feedback';
const text = makeText({
  title: 'Le MJ IA de la partie',
  key: 'MJ IA : {model}, clé de {member}',
  subscription: 'MJ IA : Claude, abonnement de {member}',
  pending: '{member} n’a pas encore accepté.',
  warning: 'Les échanges de la partie (vos actions, la narration) sont envoyés à {recipient} pour faire tourner le MJ IA.',
  leaveHelp: 'Si vous ne le souhaitez pas, vous pouvez quitter la partie.',
  leave: 'Quitter la partie',
  confirm: 'Quitter la partie ? Votre place sera libérée.',
}, {
  title: 'The game’s AI GM',
  key: 'AI GM: {model}, {member}’s key',
  subscription: 'AI GM: Claude, {member}’s subscription',
  pending: '{member} has not accepted yet.',
  warning: 'The game’s exchanges (your actions, the narration) are sent to {recipient} to run the AI GM.',
  leaveHelp: 'If you do not agree, you can leave the game.',
  leave: 'Leave the game',
  confirm: 'Leave the game? Your seat will be freed.',
});
const recipients = {anthropic: 'Anthropic', openrouter: 'OpenRouter'};
/** FIP-21, FIP-22 : chaque joueur voit qui fait tourner le MJ IA (façon, modèle, clé ou abonnement de qui) et à qui
 * partent les échanges, et peut quitter la partie ; jamais un montant (FIP-23). */
export function AiProviderNotice({provider, leave}: {provider: SeatProvider; leave?: () => Promise<void>}) {
  const t = text(useLang());
  const member = provider.member || '?';
  return <section className="panel" aria-labelledby="ai-provider-title"><h2 id="ai-provider-title">{t('title')}</h2>
    <p><strong>{provider.mode === 'claude_subscription' ? t('subscription', {member}) : t('key', {model: provider.model_name || provider.model || '', member})}</strong></p>
    {!provider.accepted && <p><small>{t('pending', {member})}</small></p>}
    <p className="notice" role="note">{t('warning', {recipient: recipients[provider.recipient]})} {t('leaveHelp')}</p>
    {leave && <ActionForm label={t('leave')} action={async () => {if (window.confirm(t('confirm'))) await leave();}}><span className="sr-only">{t('leave')}</span></ActionForm>}
  </section>;
}
