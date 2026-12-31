import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

const LOCALHOST_URL_RE = /^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?(\/|$)/i;

export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, process.cwd(), 'VITE_');
  const rawApiBase = (env.VITE_API_BASE_URL || '').trim();
  const forceSameOriginBuild =
    command === 'build' &&
    mode === 'production' &&
    (!rawApiBase || LOCALHOST_URL_RE.test(rawApiBase));

  return {
    plugins: [react()],
    ...(forceSameOriginBuild
      ? {
          define: {
            // Prevent local dev .env localhost backend URLs from leaking into Vercel production bundles.
            'import.meta.env.VITE_API_BASE_URL': JSON.stringify(''),
          },
        }
      : {}),
    server: {
      port: 5173,
      strictPort: true,
    },
    build: {
      rollupOptions: {
        output: {
          manualChunks: {
            'react-vendor': ['react', 'react-dom', 'react-router-dom'],
            'ui-icons': ['lucide-react'],
          },
        },
      },
    },
    test: {
      environment: 'jsdom',
      globals: true,
      setupFiles: './src/testSetup.js',
      maxWorkers: 2,
    },
  };
});

