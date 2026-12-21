import {noteError} from './bugReport';
export class ApiError extends Error {
  constructor(public status: number, public code: string, public requestId?: string, public detailCodes: string[] = [], public details: unknown[] = []) {
    const messages: Record<number, string> = {401: 'Votre connexion a expiré. Reconnectez-vous.', 403: 'Action refusée. Vérifiez votre connexion et vos droits.', 404: 'Cette ressource est indisponible pour votre compte.', 409: 'La situation a changé. Actualisez puis réessayez.', 422: 'Vérifiez les champs renseignés.', 429: 'Trop de tentatives. Réessayez plus tard.', 503: 'Un service est temporairement indisponible.'};
    super(messages[status] ?? 'Une erreur est survenue. Réessayez.');
  }
}
/** ART-10 : refus d'une deuxième partie active d'un MJ humain, avec la partie à mettre en pause. */
export function gmGameActive(error: unknown): {session_id: string; name: string} | null {
  const found = error instanceof ApiError ? error.details.find(d => typeof d === 'object' && d !== null && (d as {code?: unknown}).code === 'gm_game_active') as {session_id?: unknown; name?: unknown} | undefined : undefined;
  return found && typeof found.session_id === 'string' ? {session_id: found.session_id, name: typeof found.name === 'string' && found.name ? found.name : found.session_id} : null;
}
/** Identifiant de la dernière requête en échec : « Signaler un problème » l'envoie pour relier les journaux (ME-9). */
let failedRequestId: string | undefined;
export const lastFailedRequestId = () => failedRequestId;
export async function api<T>(path: string, options: RequestInit = {}, csrf?: string): Promise<T> {
  const headers = new Headers(options.headers);
  const requestId = crypto.randomUUID();
  headers.set('X-Request-ID', requestId);
  if (options.body) headers.set('Content-Type', 'application/json');
  if (csrf) headers.set('X-CSRF-Token', csrf);
  let response: Response;
  try { response = await fetch('/api/v1' + path, {...options, headers, credentials: 'same-origin'}); }
  catch (error) { if ((error as Error).name === 'AbortError') throw error; failedRequestId = requestId; noteError('network ' + requestId); throw new Error('Connexion au serveur impossible. Réessayez.'); }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    failedRequestId = typeof body.request_id === 'string' ? body.request_id : requestId;
    noteError(`${response.status} ${typeof body.error?.code === 'string' ? body.error.code : 'error'} ${failedRequestId}`);
    if (response.status === 401) window.dispatchEvent(new Event('hub:unauthorized'));
    const detailCodes = Array.isArray(body.error?.details) ? body.error.details.flatMap((detail: unknown) =>
      typeof detail === 'object' && detail !== null && 'code' in detail && typeof detail.code === 'string' ? [detail.code] : []) : [];
    throw new ApiError(response.status, body.error?.code ?? 'error', body.request_id, detailCodes, Array.isArray(body.error?.details) ? body.error.details : []);
  }
  return response.json() as Promise<T>;
}
