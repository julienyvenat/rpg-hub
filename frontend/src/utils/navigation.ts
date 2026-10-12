/** Only the hub's validated OAuth consent route can resume after login. */
export function ssoReturn(value: string | null): string | null {
  if (!value) return null;
  try {
    const url = new URL(value, location.origin);
    return url.origin === location.origin && url.pathname === '/oauth/authorize' && !url.hash
      ? url.pathname + url.search : null;
  } catch { return null; }
}
