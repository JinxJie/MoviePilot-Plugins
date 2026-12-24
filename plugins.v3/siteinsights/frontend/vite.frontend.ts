import { createHash } from 'node:crypto';
import { readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import federation from '@originjs/vite-plugin-federation';
import vue from '@vitejs/plugin-vue';
import { defineConfig } from 'vitest/config';

const root = dirname(fileURLToPath(import.meta.url));
const outputDirectory = resolve(root, '../dist');
function inlineRemoteStyles(remote: string, assetsDirectory: string): string {
  // OriginJS 运行时用异步 <link> 注入样式：桌面端或 localhost 下可能加载过晚或路径拼错，
  // 导致首屏无样式。这里把全部 CSS 内联进 remoteEntry，并在模块求值时立即写入 <style>。
  const order: string[] = [];
  for (const match of remote.matchAll(/c\(\[([^\]]*)\],/g)) {
    for (const name of match[1].matchAll(/"([^"]+\.css)"/g)) {
      if (!order.includes(name[1])) order.push(name[1]);
    }
  }
  for (const name of readdirSync(assetsDirectory).sort()) {
    if (name.endsWith('.css') && !order.includes(name)) order.push(name);
  }
  const css = order
    .map((name) => {
      const path = resolve(assetsDirectory, name);
      return statSync(path).isFile() ? readFileSync(path, 'utf8') : '';
    })
    .filter(Boolean)
    .join('\n');
  const injector =
    `;(()=>{try{const id="si-siteinsights-styles";if(document.getElementById(id))return;` +
    `const style=document.createElement("style");style.id=id;style.textContent=${JSON.stringify(css)};` +
    `document.head.appendChild(style)}catch{}})();`;
  // OriginJS 以 `v.includes(".")` 判断基线是否包含点，localhost 等无点主机名会拼出 `assets./` 造成 404。
  const fixed = remote.replace('v.includes(u)', '!!v');
  if (fixed === remote) throw new Error('OriginJS 样式路径逻辑已变化，无法修正');
  return injector + fixed;
}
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
    const remote = inlineRemoteStyles(
      readFileSync(remotePath, 'utf8').replace(/^\/\* mp-bundle:[a-f0-9]+ \*\/\n/, ''),
      assetsDirectory,
    );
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
