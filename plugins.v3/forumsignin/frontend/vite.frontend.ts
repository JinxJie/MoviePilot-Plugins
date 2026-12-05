import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import federation from '@originjs/vite-plugin-federation';
import vue from '@vitejs/plugin-vue';
import { defineConfig } from 'vitest/config';

const root = dirname(fileURLToPath(import.meta.url));
const outputDirectory = resolve(root, '../dist');
const stableFederationPaths = {
  name: 'forumsignin-stable-federation-paths',
  enforce: 'post' as const,
  generateBundle(_options: unknown, bundle: Record<string, any>) {
    const remote = Object.values(bundle).find((item) => item.fileName?.endsWith('remoteEntry.js'));
    if (!remote) return;
    for (const item of Object.values(bundle)) {
      if (item.type === 'chunk') item.code = item.code.replaceAll('./assets/', './');
      if (item.type === 'asset' && typeof item.source === 'string') {
        item.source = item.source.replaceAll('./assets/', './');
      }
    }
    if (remote.type === 'asset' && typeof remote.source === 'string') {
      remote.source = remote.source.replaceAll('./assets/', './');
    } else if (remote.type === 'chunk') {
      remote.code = remote.code.replaceAll('./assets/', './');
    }

    // 入口写入整包内容摘要：App 客户端按 remoteEntry.js 的内容哈希（bundle_hash）
    // 给全部联邦分片做磁盘缓存命名。文件名固定后入口字节不再变化，
    // 同版本重建就会一直命中旧缓存；摘要让「代码变了」重新触发下载。
    // 必须放在所有改名之后：摘要要覆盖最终的文件名与内容。
    const digest = createHash('sha256');
    for (const item of Object.values(bundle).sort((a, b) =>
      a.fileName < b.fileName ? -1 : a.fileName > b.fileName ? 1 : 0,
    )) {
      digest.update(item.fileName).update('\0');
      digest.update(item.type === 'chunk' ? item.code : String(item.source ?? '')).update('\0');
    }
    const marker = `/* mp-bundle:${digest.digest('hex').slice(0, 16)} */\n`;
    if (remote.type === 'asset' && typeof remote.source === 'string') {
      remote.source = marker + remote.source;
    } else if (remote.type === 'chunk') {
      remote.code = marker + remote.code;
    }
  },
};

export default defineConfig(({ mode }) => ({
  base: './',
  plugins: [
    vue(),
    ...(mode === 'federation'
      ? [
          federation({
            name: 'forumsignin',
            filename: 'remoteEntry.js',
            exposes: {
              './Page': './src/components/Page.vue',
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
      input: resolve(root, mode === 'federation' ? 'build/remote-entry.html' : 'preview.html'),
      output: {
        entryFileNames: 'assets/[name].js',
        chunkFileNames: 'assets/[name].js',
        assetFileNames: 'assets/[name][extname]',
      },
    },
  },
  test: { environment: 'jsdom', include: ['src/**/*.spec.ts'], restoreMocks: true },
}));
