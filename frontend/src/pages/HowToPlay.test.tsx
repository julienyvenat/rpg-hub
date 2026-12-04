import {render, screen, fireEvent} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); history.replaceState(null, '', '/');});
const anonymous = () => vi.stubGlobal('fetch', vi.fn(async (path: string) => {
  if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":null,"csrf_token":null}');
  if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
  return new Response('{}', {status: 404});
}));

it('PRS-9: « Comment jouer » is open without an account and answers the four questions of a beginner', async () => {
  anonymous();
  render(<App/>);
  await screen.findByRole('heading', {name: 'Retrouvez votre table.'});
  fireEvent.click(screen.getByRole('link', {name: 'Comment jouer'}));
  await screen.findByRole('heading', {level: 1, name: 'Comment jouer'});
  for (const name of ['Un jeu de rôle, c’est quoi ?', 'Le rôle du MJ', 'Lancer un dé', 'Où trouver sa fiche'])
    expect(screen.getByRole('heading', {level: 2, name})).toBeVisible();
  expect(screen.getByText(/Dés de la table/)).toBeVisible();
  expect(screen.getByRole('link', {name: 'Retour à l’accueil'})).toHaveAttribute('href', '/');
});

it('reads in about a minute in French and in English', async () => {
  anonymous();
  history.replaceState(null, '', '/comment-jouer');
  const view = render(<App/>);
  await screen.findByRole('heading', {level: 1, name: 'Comment jouer'});
  const words = (view.container.querySelector('.how-to-play')!.textContent || '').split(/\s+/).length;
  expect(words).toBeLessThan(330);
  fireEvent.click(screen.getByRole('link', {name: 'English'}));
  await screen.findByRole('heading', {level: 1, name: 'How to play'});
  for (const name of ['What is a role-playing game?', 'What the GM does', 'Rolling a die', 'Where to find your sheet'])
    expect(screen.getByRole('heading', {level: 2, name})).toBeVisible();
  expect(document.documentElement.lang).toBe('en');
  expect(screen.getByRole('link', {name: 'Français'})).toHaveAttribute('href', '/comment-jouer');
});
