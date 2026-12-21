/** Only the hub's validated OAuth consent route, game and observer invitation links, the TV QR page and the seat page (rally QR of the TV) can resume after login. */
export function ssoReturn(value: string | null): string | null {
  if (!value) return null;
  try {
    const url = new URL(value, location.origin);
    if (url.origin !== location.origin || url.hash) return null;
    if (url.pathname === '/oauth/authorize' || url.pathname === '/oauth/claude/authorize') return url.pathname + url.search;
    return /^\/(?:join\/[A-Za-z0-9_-]{16,128}|observe\/[A-Za-z0-9-]{12,32}|tv\/[A-Za-z0-9]{6}|games\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/seat)$/.test(url.pathname) && !url.search ? url.pathname : null;
  } catch { return null; }
}
