import '@testing-library/jest-dom/vitest';
import {afterEach} from 'vitest';
import {cleanup, configure} from '@testing-library/react';
// Machine de CI chargée : 1 s ne suffit pas toujours au premier rendu de l'application entière.
configure({asyncUtilTimeout: 5000});
afterEach(() => cleanup());
