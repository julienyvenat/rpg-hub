import {useSyncExternalStore} from 'react';
/** FR + EN de l'assistant de l'hôte (parcours, lot 3) : la langue du navigateur, ou celle choisie et gardée sur l'appareil. */
export type Lang = 'fr' | 'en';
const KEY = 'hub-lang';
export const currentLang = (): Lang => {
  const saved = localStorage.getItem(KEY);
  return saved === 'fr' || saved === 'en' ? saved : navigator.language?.toLowerCase().startsWith('fr') ? 'fr' : 'en';
};
export const setLang = (lang: Lang) => {localStorage.setItem(KEY, lang); window.dispatchEvent(new Event('hub:lang'));};
const subscribe = (notify: () => void) => {window.addEventListener('hub:lang', notify); return () => window.removeEventListener('hub:lang', notify);};
export const useLang = () => useSyncExternalStore(subscribe, currentLang);
/** Remplace {n}, {total}… dans un texte. */
export const fill = (text: string, values: Record<string, string | number> = {}) => text.replace(/\{(\w+)\}/g, (_, key: string) => String(values[key] ?? ''));
export function makeText<T extends Record<string, string>>(fr: T, en: Record<keyof T, string>) {
  return (lang: Lang) => (key: keyof T, values?: Record<string, string | number>) => fill((lang === 'fr' ? fr : en)[key], values);
}
