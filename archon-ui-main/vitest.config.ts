/// <reference types="vitest" />
import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'
import { existsSync } from 'fs';
import type { ConfigEnv } from 'vite';

export default defineConfig(({ mode }: ConfigEnv) => {
  const env = loadEnv(mode, process.cwd(), '');
  const isDocker = process.env.DOCKER_ENV === 'true' || existsSync('/.dockerenv');
  const internalHost = 'archon-server';
  const externalHost = process.env.HOST || 'localhost';
  const host = isDocker ? internalHost : externalHost;
  const port = process.env.ARCHON_SERVER_PORT || env.ARCHON_SERVER_PORT || '8181';

  return {
    plugins: [react()],
    test: {
      globals: true,
      environment: 'jsdom',
      setupFiles: './tests/setup.ts',
      include: [
        'src/**/*.test.{ts,tsx}',     // Colocated tests in features
        'src/**/*.spec.{ts,tsx}',
        'tests/**/*.test.{ts,tsx}',   // Tests in tests directory  
        'tests/**/*.spec.{ts,tsx}',
        'test/components.test.tsx',
        'test/pages.test.tsx', 
        'test/user_flows.test.tsx',
        'test/errors.test.tsx',
        'test/services/projectService.test.ts',
        'test/components/project-tasks/DocsTab.integration.test.tsx',
        'test/config/api.test.ts',
        'test/components/settings/OllamaConfigurationPanel.test.tsx',
        'test/components/settings/OllamaInstanceHealthIndicator.test.tsx',
        'test/components/settings/OllamaModelDiscoveryModal.test.tsx'
      ],
      exclude: ['node_modules', 'dist', '.git', '.cache', 'test.backup', '*.backup/**', 'test-backups'],
      reporters: ['dot', 'json'],
      outputFile: { 
        json: './public/test-results/test-results.json' 
      },
      testTimeout: 10000, // 10 seconds timeout
      hookTimeout: 10000, // 10 seconds for setup/teardown
      env: {
        VITE_HOST: host,
        VITE_PORT: port,
        VITE_API_BASE_URL: `http://${host}:${port}`,
      },
      coverage: {
        provider: 'v8',
        reporter: [
          'text', 
          'text-summary', 
          'html', 
          'json', 
          'json-summary',
          'lcov'
        ],
        reportsDirectory: './public/test-results/coverage',
        clean: false, // Don't clean the directory as it may be in use
        reportOnFailure: true, // Generate coverage reports even when tests fail
        exclude: [
          'node_modules/',
          'tests/',
          '**/*.d.ts',
          '**/*.config.*',
          '**/mockData.ts',
          '**/*.test.{ts,tsx}',
          'src/env.d.ts',
          'coverage/**',
          'dist/**',
          'public/**',
          '**/*.stories.*',
          '**/*.story.*',
          'src/features/style-guide/**',
        ],
        include: [
          'src/**/*.{ts,tsx}',
        ],
        thresholds: {
          statements: 21,
          branches: 63,
          functions: 46,
          lines: 21,
        }
      },
    },
    resolve: {
      alias: {
        '@': path.resolve(__dirname, './src'),
      },
    },
  }
})