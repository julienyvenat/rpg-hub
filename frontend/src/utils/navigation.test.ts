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
it('resumes the TV QR page after login', () => {
  expect(ssoReturn('/tv/4F7K2M')).toBe('/tv/4F7K2M');
  for (const value of ['/tv/4F7K', '/tv/4F7K2', '/tv/4F7K2M7', '/tv/4F7K2M?x=1', '/tv/4F7K2M/../dashboard', 'https://evil.test/tv/4F7K2M']) expect(ssoReturn(value)).toBeNull();
});
