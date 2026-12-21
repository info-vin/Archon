/// <reference types="vitest" />
import path from 'path';
import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import { existsSync } from 'fs';
import { execSync } from 'child_process';

function resolveBuildSha(): string {
  const fromEnv = (process.env.VERCEL_GIT_COMMIT_SHA || process.env.GITHUB_SHA || '').trim();
  if (/^[0-9a-fA-F]{7,40}$/.test(fromEnv)) return fromEnv.slice(0, 8).toLowerCase();
  try {
    const out = execSync('git rev-parse --short=8 HEAD', { stdio: ['ignore', 'pipe', 'ignore'] }).toString().trim();
    if (/^[0-9a-fA-F]{7,40}$/.test(out)) return out.toLowerCase();
  } catch {
    // Fall back to UNKNOWN so Twin Scout refuses sign-off.
  }
  return 'UNKNOWN';
}

export default defineConfig(({ mode }) => {
    const rootEnvDir = existsSync(path.resolve(__dirname, '../.env')) ? path.resolve(__dirname, '..') : process.cwd();
    const env = loadEnv(mode, rootEnvDir, '');

    // Logic ported from archon-ui-main to handle Docker environment
    const isDocker = process.env.DOCKER_ENV === 'true' || existsSync('/.dockerenv');
    const internalHost = 'archon-server'; // Docker service name for internal communication
    const externalHost = process.env.HOST || 'localhost'; // Host for external access
    const proxyHost = isDocker ? internalHost : externalHost;
    const port = process.env.ARCHON_SERVER_PORT || env.ARCHON_SERVER_PORT || '8181';

    return {
      envDir: rootEnvDir,
      plugins: [
        react(),
        {
          name: 'archon-build-version',
          generateBundle() {
            this.emitFile({
              type: 'asset',
              fileName: 'version.json',
              source: JSON.stringify({ git_sha: resolveBuildSha() }),
            });
          },
        },
      ],
      define: {
        'process.env.API_KEY': JSON.stringify(env.GEMINI_API_KEY),
        'process.env.GEMINI_API_KEY': JSON.stringify(env.GEMINI_API_KEY)
      },
      resolve: {
        alias: {
          '@': path.resolve(__dirname, './src'),
        }
      },
      server: {
        host: '0.0.0.0',
        port: 5173,
        allowedHosts: true,
        hmr: isDocker ? false : undefined,
        proxy: {
          '/api': {
            target: `http://${proxyHost}:${port}`,
            changeOrigin: true,
            secure: false,
            configure: (proxy, options) => {
              proxy.on('error', (err, req, res) => {
                console.log(`🚨 [VITE PROXY ERROR][enduser-ui-fe]: ${err.message}`);
                console.log('   Target:', `http://${proxyHost}:${port}`);
                console.log('   Request:', req.url);
              });
              proxy.on('proxyReq', (proxyReq, req, res) => {
                console.log(`🔄 [VITE PROXY][enduser-ui-fe]: Forwarding: ${req.method} ${req.url} to http://${proxyHost}:${port}${req.url}`);
              });
            }
          },
          '/socket.io': {
            target: `http://${proxyHost}:${port}`,
            changeOrigin: true,
            ws: true
          }
        }
      },
      build: {
        emptyOutDir: true,
      },
      preview: {
        host: '0.0.0.0',
        port: 5173,
        strictPort: true,
      },
      test: {
        globals: true,
        environment: 'jsdom',
        setupFiles: './test/setup.ts',
        exclude: ['tests/playwright/**', 'node_modules', 'tests/e2e/**'],
        testTimeout: 10000,
        hookTimeout: 10000,
        coverage: {
          provider: 'v8',
          reporter: ['text', 'text-summary', 'json-summary', 'lcov'],
          reportsDirectory: './coverage',
          exclude: ['node_modules/**', 'tests/**', 'test/**', '**/*.d.ts', '**/*.config.*', 'public/**'],
          thresholds: {
            statements: 24,
            branches: 62,
            functions: 51,
            lines: 24,
          },
        },
      }
    };
});