import {render, screen, fireEvent} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import App from '../App';
afterEach(() => {vi.unstubAllGlobals(); history.replaceState(null, '', '/');});
it('enables « Claude comme MJ », shows the MCP address and revokes a connection', async () => {
  let state = {enabled: false, connections: [] as unknown[], mcp_url: 'https://gm-agents.test/mcp'};
  const connection = {id: 'claude-grant/11111111-1111-4111-8111-111111111111', kind: 'oauth', label: 'Claude', created_at: '2026-11-27T10:00:00Z', expires_at: '2026-12-27T10:00:00Z', last_used_at: null};
  const calls: {path: string; method?: string; body?: unknown}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({path, method: options?.method, body: options?.body ? JSON.parse(String(options.body)) : undefined});
    if (path.endsWith('/auth/me?optional=true')) return new Response('{"user":{"id":"user/test","username":"alice","role":"user"},"csrf_token":"csrf"}');
    if (path.endsWith('/ui/config')) return new Response(JSON.stringify({characters: 'https://characters.test', codex: 'https://codex.test', rules: 'https://rules.test'}));
    if (path.endsWith('/me/claude') && options?.method === 'PUT') state = {...state, enabled: true, connections: [connection]};
    if (path.includes('/me/claude/connections/') && options?.method === 'DELETE') state = {...state, connections: []};
    return new Response(JSON.stringify(state));
  }));
  history.replaceState(null, '', '/profile/claude');
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', {name: 'Activer « Claude comme MJ »'}));
  expect(await screen.findByLabelText('Adresse MCP de la plateforme')).toHaveValue('https://gm-agents.test/mcp');
  expect(calls.find(c => c.method === 'PUT')?.body).toEqual({enabled: true});
  fireEvent.click(await screen.findByRole('button', {name: 'Révoquer'}));
  expect(await screen.findByText('Aucune connexion active.')).toBeVisible();
  expect(calls.some(c => c.method === 'DELETE' && c.path.endsWith('/me/claude/connections/11111111-1111-4111-8111-111111111111'))).toBe(true);
});
