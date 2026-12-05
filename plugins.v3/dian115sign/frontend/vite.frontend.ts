import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import type { Plugin as PostcssPlugin, Rule } from 'postcss';
import federation from '@originjs/vite-plugin-federation';
import vue from '@vitejs/plugin-vue';
import { defineConfig } from 'vitest/config';
import type { Plugin as VitePlugin } from 'vite';
const frontendRoot = dirname(fileURLToPath(import.meta.url));
const federationCssFilter: PostcssPlugin = {
  postcssPlugin: 'dian115sign-federation-css-filter',
  Root(root) {
    const source = root.source?.input.file?.replaceAll('\\', '/') ?? '';
    if (source.includes('/node_modules/vuetify/') || source.includes('/node_modules/@mdi/')) {
      root.removeAll();
      return;
    }
    root.walkRules((rule: Rule) => {
      if (
        /(^|[\s,])(?:html|body|:root)(?:[\s,.:#[]|$)/i.test(rule.selector) ||
        /\.(?:v-[\w-]+|mdi-[\w-]+)/.test(rule.selector)
      )
        rule.remove();
    });
  },
};
// 联邦生成器可能自行加 hash；统一改为稳定文件名，再修正 remoteEntry 同目录相对路径。
// 宿主对「带当前版本参数的入口」发一年 immutable 缓存：同版本重建后，老浏览器仍会
// 用缓存里的旧 remoteEntry，它引用的历史文件名必须继续存在，否则整页无样式/白屏。
// 这里为历史上发布过的样式名保留同内容副本（样式固定名仍是 styles.css）。
const LEGACY_STYLESHEETS = ['AppPage.css'];
const federationRemotePathFix: VitePlugin = {
  name: 'dian115sign-federation-remote-path-fix',
  enforce: 'post',
  generateBundle(_options, bundle) {
    const renames = new Map<string, string>();
    for (const [key, item] of Object.entries(bundle)) {
      const base = item.fileName.slice(item.fileName.lastIndexOf('/') + 1);
      const stable = base.replace(/-[A-Za-z0-9_-]{8}(\.(?:js|css))$/, '$1');
      if (base === stable) continue;
      const next = item.fileName.slice(0, item.fileName.lastIndexOf('/') + 1) + stable;
      if (bundle[next]) throw new Error(`Duplicate stable chunk: ${next}`);
      delete bundle[key];
      item.fileName = next;
      bundle[next] = item;
      renames.set(base, stable);
    }
    const rewrite = (value: string) => {
      let next = value.replaceAll('./assets/', './');
      for (const [before, after] of renames) next = next.replaceAll(before, after);
      return next;
    };
    for (const item of Object.values(bundle)) {
      if (item.type === 'chunk') item.code = rewrite(item.code);
      else if (typeof item.source === 'string') item.source = rewrite(item.source);
    }
    const stylesheet = Object.values(bundle).find(
      (item) => item.type === 'asset' && /(^|\/)styles\.css$/.test(item.fileName),
    );
    if (stylesheet && stylesheet.type === 'asset') {
      for (const legacy of LEGACY_STYLESHEETS) {
        const fileName = `assets/${legacy}`;
        if (!bundle[fileName]) bundle[fileName] = { ...stylesheet, fileName };
      }
    }
    // 入口写入整包内容摘要：App 客户端按 remoteEntry.js 的内容哈希（bundle_hash）
    // 给全部联邦分片做磁盘缓存命名。文件名固定后入口字节不再变化，
    // 同版本重建就会一直命中旧缓存；摘要让「代码变了」重新触发下载。
    // 必须放在所有改名之后：摘要要覆盖最终的文件名与内容。
    const remote = Object.values(bundle).find((item) => item.fileName.endsWith('remoteEntry.js'));
    if (!remote) return;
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
export default defineConfig(({ mode }) => {
  const plugins = [vue()];
  if (mode === 'federation')
    plugins.push(
      federation({
        name: 'dian115sign',
        filename: 'remoteEntry.js',
        exposes: {
          './Page': './src/components/Page.vue',
          './Config': './src/components/Config.vue',
          './AppPage': './src/components/AppPage.vue',
        },
        shared: { vue: { requiredVersion: false, generate: false } },
      }),
      federationRemotePathFix,
    );
  return {
    base: './',
    plugins,
    server: { host: '127.0.0.1', port: 4176, strictPort: true },
    css: { postcss: { plugins: [federationCssFilter] } },
    build: {
      outDir: resolve(frontendRoot, '../dist'),
      emptyOutDir: true,
      target: 'esnext',
      cssCodeSplit: true,
      assetsInlineLimit: 262144,
      rollupOptions: {
        input: resolve(frontendRoot, mode === 'federation' ? 'remote-entry.html' : 'preview.html'),
        output: { chunkFileNames: 'assets/[name].js', assetFileNames: 'assets/[name][extname]' },
      },
    },
    test: { environment: 'jsdom', include: ['src/**/*.spec.ts'], restoreMocks: true },
  };
});
