import '@testing-library/jest-dom/vitest';
import { afterEach, vi } from 'vitest';
import { cleanup, configure } from '@testing-library/react';
import { clearCsrfToken } from './services/api';

configure({ asyncUtilTimeout: 4000 });

afterEach(() => {
  cleanup();
  clearCsrfToken();
  vi.restoreAllMocks();
});
