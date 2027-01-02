import {useEffect} from 'react';
import {applyTheme, type Theme} from '../theme';
import {useResource} from './useResource';

// Pages d'une campagne ou d'une séance (direction artistique, lot 6) : le thème de l'univers de la partie, retiré en les quittant.
export function useUniverseTheme(path: string) {
  const {data} = useResource<{theme: Theme | null}>(path);
  useEffect(() => {applyTheme(data?.theme ?? null); return () => applyTheme(null);}, [data]);
}
