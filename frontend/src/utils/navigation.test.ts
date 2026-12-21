import {expect, it} from 'vitest';
import {ssoReturn} from './navigation';
it('resumes only same-origin OAuth consent and rejects open redirects', () => {
  expect(ssoReturn('/oauth/authorize?client_id=characters')).toBe('/oauth/authorize?client_id=characters');
  for (const value of [null, 'https://evil.test/oauth/authorize', '//evil.test/oauth/authorize', 'javascript:alert(1)', '/dashboard', '/oauth/authorize#secret']) expect(ssoReturn(value)).toBeNull();
});
it('resumes a game invitation link after login', () => {
  expect(ssoReturn('/join/abcdefghijklmnop_-12')).toBe('/join/abcdefghijklmnop_-12');
  for (const value of ['/join/short', '/join/abcdefghijklmnop?x=1', 'https://evil.test/join/abcdefghijklmnop', '/join/abcdefghijklmnop/../dashboard']) expect(ssoReturn(value)).toBeNull();
});
it('resumes an observer invitation link after login', () => {
  expect(ssoReturn('/observe/ABCDEFGHJKMN')).toBe('/observe/ABCDEFGHJKMN');
  for (const value of ['/observe/short', '/observe/ABCDEFGHJKMN?x=1', '/observe/ABCDEFGHJKMN/../dashboard', 'https://evil.test/observe/ABCDEFGHJKMN']) expect(ssoReturn(value)).toBeNull();
});
it('resumes the TV QR page after login', () => {
  expect(ssoReturn('/tv/4F7K2M')).toBe('/tv/4F7K2M');
  for (const value of ['/tv/4F7K', '/tv/4F7K2', '/tv/4F7K2M7', '/tv/4F7K2M?x=1', '/tv/4F7K2M/../dashboard', 'https://evil.test/tv/4F7K2M']) expect(ssoReturn(value)).toBeNull();
});
it('resumes the seat page opened from the rally QR of the TV after login', () => {
  expect(ssoReturn('/games/11111111-1111-4111-8111-111111111111/seat')).toBe('/games/11111111-1111-4111-8111-111111111111/seat');
  for (const value of ['/games/11111111-1111-4111-8111-111111111111', '/games/not-a-uuid/seat', '/games/11111111-1111-4111-8111-111111111111/seat?x=1', 'https://evil.test/games/11111111-1111-4111-8111-111111111111/seat']) expect(ssoReturn(value)).toBeNull();
});
