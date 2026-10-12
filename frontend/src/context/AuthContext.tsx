import {createContext, useContext, useEffect, useState, type ReactNode} from 'react';
import {api, ApiError} from '../utils/api';
import type {User} from '../types';
type Session = {user: User; csrf_token: string};
type Auth = {user: User | null; loading: boolean; error: string; refresh: () => Promise<void>; login: (username: string, password: string) => Promise<void>; logout: () => Promise<void>; mutate: <T>(path: string, body?: unknown, method?: string) => Promise<T>};
const AuthContext = createContext<Auth | null>(null);
export function AuthProvider({children}: {children: ReactNode}) {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  async function refresh() {
    setLoading(true); setError('');
    try {
      const result = await api<{user: User | null; csrf_token: string | null}>('/auth/me?optional=true');
      setSession(result.user && result.csrf_token ? {user: result.user, csrf_token: result.csrf_token} : null);
    }
    catch (err) { setSession(null); if (!(err instanceof ApiError && err.status === 401)) setError((err as Error).message); }
    finally { setLoading(false); }
  }
  useEffect(() => { void refresh(); const reset = () => setSession(null); window.addEventListener('hub:unauthorized', reset); return () => window.removeEventListener('hub:unauthorized', reset); }, []);
  async function login(username: string, password: string) { setSession(await api<Session>('/auth/login', {method: 'POST', body: JSON.stringify({username, password})})); }
  async function mutate<T>(path: string, body?: unknown, method = 'POST') {
    if (!session) throw new Error('Connectez-vous pour continuer.');
    return api<T>(path, {method, body: body === undefined ? undefined : JSON.stringify(body)}, session.csrf_token);
  }
  async function logout() { await mutate('/auth/logout'); setSession(null); }
  return <AuthContext.Provider value={{user: session?.user ?? null, loading, error, refresh, login, logout, mutate}}>{children}</AuthContext.Provider>;
}
export function useAuth() { const auth = useContext(AuthContext); if (!auth) throw new Error('AuthProvider missing'); return auth; }
