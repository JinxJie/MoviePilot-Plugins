import { createHash } from 'node:crypto';
import { readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import federation from '@originjs/vite-plugin-federation';
import vue from '@vitejs/plugin-vue';
import { defineConfig } from 'vitest/config';

const root = dirname(fileURLToPath(import.meta.url));
const outputDirectory = resolve(root, '../dist');
const stableFederationPaths = {
  name: 'siteinsights-stable-federation-paths',
  enforce: 'post' as const,
  generateBundle(_options: unknown, bundle: Record<string, any>) {
    for (const item of Object.values(bundle)) {
      if (item.type === 'chunk') item.code = item.code.replaceAll('./assets/', './');
      if (item.type === 'asset' && typeof item.source === 'string') {
        item.source = item.source.replaceAll('./assets/', './');
      }
    }
  },
  // OriginJS 会在 generateBundle 阶段继续输出分片。落盘后计算最终 assets，
  // 保证入口摘要覆盖全部实际文件，同版本重建也能刷新 App bundle_hash。
  writeBundle() {
    const assetsDirectory = resolve(outputDirectory, 'assets');
    const remotePath = resolve(assetsDirectory, 'remoteEntry.js');
    const remote = readFileSync(remotePath, 'utf8').replace(/^\/\* mp-bundle:[a-f0-9]+ \*\/\n/, '');
    const digest = createHash('sha256');
    const files = readdirSync(assetsDirectory, { recursive: true })
      .map(String)
      .filter((name) => statSync(resolve(assetsDirectory, name)).isFile())
      .sort();
    for (const name of files) {
      digest.update(`assets/${name.replaceAll('\\', '/')}`).update('\0');
      digest
        .update(name === 'remoteEntry.js' ? remote : readFileSync(resolve(assetsDirectory, name)))
        .update('\0');
    }
    writeFileSync(remotePath, `/* mp-bundle:${digest.digest('hex').slice(0, 16)} */\n${remote}`);
  },
};

export default defineConfig(({ mode }) => ({
  base: './',
  plugins: [
    vue(),
    ...(mode === 'federation'
      ? [
          federation({
            name: 'siteinsights',
            filename: 'remoteEntry.js',
            exposes: {
              './Page': './src/components/Page.vue',
              './Dashboard': './src/components/Dashboard.vue',
              './Config': './src/components/Config.vue',
              './AppPage': './src/components/AppPage.vue',
            },
            shared: { vue: { requiredVersion: false, generate: false } },
          }),
          stableFederationPaths,
        ]
      : []),
  ],
  server: { host: '127.0.0.1', port: 4175, strictPort: true },
  build: {
    outDir: outputDirectory,
    emptyOutDir: true,
    target: 'esnext',
    cssCodeSplit: true,
    assetsInlineLimit: 262144,
    rollupOptions: {
      input: resolve(root, mode === 'federation' ? 'remote-entry.html' : 'preview.html'),
      output: {
        entryFileNames: 'assets/[name].js',
        chunkFileNames: 'assets/[name].js',
        assetFileNames: 'assets/[name][extname]',
      },
    },
  },
  test: { environment: 'jsdom', include: ['src/**/*.spec.ts'], restoreMocks: true },
}));
