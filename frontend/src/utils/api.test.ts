import {afterEach, describe, expect, it, vi} from 'vitest';
import {api, ApiError} from './api';
afterEach(() => vi.unstubAllGlobals());
describe('API cookie session boundary', () => {
  it('sends same-origin credentials and CSRF, without bearer tokens', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response('{"status":"ok"}'));
    vi.stubGlobal('fetch', fetch);
    await api('/sessions/demo', {method: 'PATCH', body: '{}'}, 'csrf-token');
    expect(fetch).toHaveBeenCalledOnce();
    const [path, options] = fetch.mock.calls[0];
    expect(path).toBe('/api/v1/sessions/demo');
    expect(options.credentials).toBe('same-origin');
    expect(options.headers.get('X-CSRF-Token')).toBe('csrf-token');
    expect(options.headers.has('Authorization')).toBe(false);
    expect(options.headers.get('X-Request-ID')).toMatch(/^[0-9a-f-]{36}$/);
  });
  it('clears user state after a session expires and exposes a useful message', async () => {
    const listener = vi.fn(); window.addEventListener('hub:unauthorized', listener);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{"error":{"code":"unauthorized"},"request_id":"r"}', {status: 401})));
    await expect(api('/auth/me')).rejects.toBeInstanceOf(ApiError);
    expect(listener).toHaveBeenCalledOnce();
    window.removeEventListener('hub:unauthorized', listener);
  });
  it('preserves aborted requests so unmounted screens can cancel work', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('Aborted', 'AbortError')));
    await expect(api('/campaigns')).rejects.toHaveProperty('name', 'AbortError');
  });
});
it('retains detail codes for contextual errors without rendering upstream messages', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({error: {
    code: 'validation_error', message: 'PRIVATE UPSTREAM MESSAGE',
    details: [{code: 'invalid_reference'}, null, {code: 42}, 'bad']}, request_id: 'r'}), {status: 422})));
  await expect(api('/campaigns')).rejects.toMatchObject({status: 422, detailCodes: ['invalid_reference'], message: 'Vérifiez les champs renseignés.'});
});
