import {useEffect, useState} from 'react';
import {api} from '../utils/api';
export function useResource<T>(path: string, poll = 0) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState('');
  const [version, setVersion] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    setData(null); setError('');
    async function load() {
      try { const value = await api<T>(path, {signal: controller.signal}); if (!controller.signal.aborted) {setData(value); setError('');} }
      catch (err) { if (!controller.signal.aborted) setError((err as Error).message); }
      finally { if (poll && !controller.signal.aborted) timer = setTimeout(() => void load(), poll); }
    }
    void load();
    return () => {controller.abort(); clearTimeout(timer);};
  }, [path, poll, version]);
  return {data, error, reload: () => setVersion(v => v + 1)};
}
