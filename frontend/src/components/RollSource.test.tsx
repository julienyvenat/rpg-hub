import {render, screen} from '@testing-library/react';
import {afterEach, expect, it} from 'vitest';
import {RollSource, rollSource} from './RollSource';
afterEach(() => localStorage.clear());
const entry = (data: Record<string, unknown>, type = 'roll') => ({id: 'e', sequence: 1, type, text: '1d20', data, visibility: 'public', sender_ref: 'x', created_at: '2026-12-19T10:00:00Z'});

it('JU-17: a roll shows the real die or the virtual die icon from the source the table sent', () => {
  expect(rollSource(entry({source: 'manual'}))).toBe('manual');
  expect(rollSource(entry({source: 'server'}))).toBe('server');
  // Older entries carry no source, and only rolls have one: no icon, nothing invented.
  expect(rollSource(entry({}))).toBeNull();
  expect(rollSource(entry({source: 'manual'}, 'message'))).toBeNull();
  expect(rollSource(entry({source: 'dice'}))).toBeNull();
});

it('names the icon in French and in English for screen readers', () => {
  localStorage.setItem('hub-lang', 'fr');
  const {unmount} = render(<RollSource source="manual"/>);
  expect(screen.getByRole('img', {name: 'Vrai dé'})).toBeVisible();
  unmount();
  localStorage.setItem('hub-lang', 'en');
  render(<RollSource source="server"/>);
  expect(screen.getByRole('img', {name: 'Virtual die'})).toBeVisible();
});
