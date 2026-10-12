import {expect, it} from 'vitest';
import {ssoReturn} from './navigation';
it('resumes only same-origin OAuth consent and rejects open redirects', () => {
  expect(ssoReturn('/oauth/authorize?client_id=characters')).toBe('/oauth/authorize?client_id=characters');
  for (const value of [null, 'https://evil.test/oauth/authorize', '//evil.test/oauth/authorize', 'javascript:alert(1)', '/dashboard', '/oauth/authorize#secret']) expect(ssoReturn(value)).toBeNull();
});
