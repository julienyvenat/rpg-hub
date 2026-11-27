/** Only the hub's validated OAuth consent route and game invitation links can resume after login. */
export function ssoReturn(value: string | null): string | null {
  if (!value) return null;
  try {
    const url = new URL(value, location.origin);
    if (url.origin !== location.origin || url.hash) return null;
    if (url.pathname === '/oauth/authorize' || url.pathname === '/oauth/claude/authorize') return url.pathname + url.search;
    return /^\/join\/[A-Za-z0-9_-]{16,128}$/.test(url.pathname) && !url.search ? url.pathname : null;
  } catch { return null; }
}
