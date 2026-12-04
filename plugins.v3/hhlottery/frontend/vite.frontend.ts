import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import { dirname, resolve } from 'node:path';
import type { Plugin as PostcssPlugin, Rule } from 'postcss';
import federation from '@originjs/vite-plugin-federation';
import vue from '@vitejs/plugin-vue';
import { defineConfig } from 'vitest/config';
import type { Plugin as VitePlugin } from 'vite';

const frontendRoot = dirname(fileURLToPath(import.meta.url));
const outputDirectory = resolve(frontendRoot, '../dist');

// 联邦样式会进入宿主同一 document；剔除 Vuetify/MDI 依赖样式及未限定的全局规则。
const federationCssFilter: PostcssPlugin = {
  postcssPlugin: 'hhlottery-federation-css-filter',
  Root(root) {
    const sourcePath = root.source?.input.file?.replaceAll('\\', '/') ?? '';
    if (
      sourcePath.includes('/node_modules/vuetify/') ||
      sourcePath.includes('/node_modules/@mdi/')
    ) {
      root.removeAll();
      return;
    }
    root.walkRules((rule: Rule) => {
      const selector = rule.selector ?? '';
      if (
        /(^|[\s,])(?:html|body|:root)(?:[\s,.:#[]|$)/i.test(selector) ||
        /\.(?:v-[\w-]+|mdi-[\w-]+)/.test(selector)
      ) {
        rule.remove();
      }
    });
  },
};

// remoteEntry.js 与 federation chunks 同在 dist/assets，修正插件默认多拼的一层 assets。
// 宿主对「当前插件版本」的入口发送 immutable 一年缓存；版本不变而产物文件名带 hash 时，
// 旧缓存会引用已删除的 chunk。这里去掉所有 chunk 的 hash 并保留历史文件名别名。
const HASHED_CHUNK = /^(.*?)-[A-Za-z0-9_-]{8}\.js$/;
const LEGACY_CHUNKS: Record<string, string> = {
  // 历史构建里被旧入口引用过的文件名，全部指向同名稳定模块。
  '__federation_expose_Page-DVr-b4Rf.js': '__federation_expose_Page.js',
  '__federation_expose_Page-B_P3iNkD.js': '__federation_expose_Page.js',
  '__federation_expose_Page-MNKnjRFN.js': '__federation_expose_Page.js',
  '__federation_expose_Config-25OPhoLt.js': '__federation_expose_Config.js',
  '__federation_expose_Config-DIJwbKKd.js': '__federation_expose_Config.js',
  '__federation_expose_Config-BCIfT62B.js': '__federation_expose_Config.js',
  '__federation_expose_AppPage-aq_nEZDE.js': '__federation_expose_AppPage.js',
  '__federation_expose_AppPage-D9m-6kEM.js': '__federation_expose_AppPage.js',
  '__federation_expose_AppPage-Cks3Ty5i.js': '__federation_expose_AppPage.js',
};
const LEGACY_STYLESHEETS = [
  'styles-DshQqLeX.css',
  'styles-DWV7_Ebr.css',
  'styles-1rZ6rTML.css',
  'styles-W8M3KeSW.css',
  'styles-GAleuvvo.css',
  // 已发布过的样式别名，重建时必须继续保留，否则旧缓存入口会 404。
  'styles-B8cG4KoO.css',
];

// 已发布过的带 hash 依赖 chunk，旧缓存入口仍可能请求它们。
const LEGACY_HASHED_CHUNKS = [
  '__federation_fn_import-E6wRZccp.js',
  'AppPage.vue_vue_type_script_setup_true_lang-BlGetbg9.js',
  'AppPage.vue_vue_type_script_setup_true_lang-z9vQCqMJ.js',
  'AppPage.vue_vue_type_script_setup_true_lang-DTbv4zpG.js',
  'AppPage.vue_vue_type_script_setup_true_lang-CpCeuaZj.js',
  'AppPage.vue_vue_type_script_setup_true_lang-hICdGDnd.js',
  'AppPage.vue_vue_type_script_setup_true_lang-CuEBNZ8Z.js',
  'AppPage.vue_vue_type_script_setup_true_lang-rx_DNWGS.js',
  'AppPage.vue_vue_type_script_setup_true_lang-BV4AvbzV.js',
  'AppPage.vue_vue_type_script_setup_true_lang-DL1X3FCB.js',
  'AppPage.vue_vue_type_script_setup_true_lang-DoKrneLU.js',
  'AppPage.vue_vue_type_script_setup_true_lang-3Q8rYTyM.js',
  'AppPage.vue_vue_type_script_setup_true_lang-CTrL7DYC.js',
  'styles-CcRpDFUw.js',
  'styles-XLgOh7gH.js',
  'styles-Cv2wqtB1.js',
  'styles-DbifNr-K.js',
  'styles-DOaBfICw.js',
];

const federationRemotePathFix: VitePlugin = {
  name: 'hhlottery-federation-remote-path-fix',
  enforce: 'post',
  generateBundle(_options, bundle) {
    const remoteEntry = Object.values(bundle).find((item) =>
      item.fileName.endsWith('remoteEntry.js'),
    );
    if (!remoteEntry) return;

    // 1. 去掉全部 chunk 的 hash，保证重建后文件名不变。
    const renames: Array<[string, string]> = [];
    for (const item of Object.values(bundle)) {
      if (item.type !== 'chunk') continue;
      const directory = item.fileName.slice(0, item.fileName.lastIndexOf('/') + 1);
      const base = item.fileName.slice(directory.length);
      if (base === 'remoteEntry.js') continue;
      const matched = HASHED_CHUNK.exec(base);
      if (matched) renames.push([base, `${matched[1]}.js`]);
    }
    const previousToStable = new Map<string, string>();
    for (const [previousBase, stableBase] of renames) {
      const previousName = `assets/${previousBase}`;
      const stableName = `assets/${stableBase}`;
      const item = bundle[previousName];
      if (!item || bundle[stableName]) continue;
      delete bundle[previousName];
      item.fileName = stableName;
      bundle[stableName] = item;
      previousToStable.set(previousBase, stableBase);
    }

    // 2. 改写所有 chunk/asset 内部对旧文件名的引用。
    const normalize = (source: string): string => {
      let next = source.replaceAll('./assets/', './');
      for (const [previousBase, stableBase] of previousToStable) {
        next = next.replaceAll(previousBase, stableBase);
      }
      return next;
    };
    for (const item of Object.values(bundle)) {
      if (item === remoteEntry) continue;
      if (item.type === 'chunk') {
        item.code = normalize(item.code);
      } else if (typeof item.source === 'string') {
        item.source = normalize(item.source);
      }
    }
    if (remoteEntry.type === 'asset' && typeof remoteEntry.source === 'string') {
      remoteEntry.source = normalize(remoteEntry.source);
    } else if (remoteEntry.type === 'chunk') {
      remoteEntry.code = normalize(remoteEntry.code);
    }

    // 3. 为历史文件名生成兼容别名（含更早的 assets/ 嵌套路径）。
    const alias = (fileName: string, target: string) => {
      if (bundle[fileName]) return;
      bundle[fileName] = {
        type: 'asset',
        fileName,
        name: fileName,
        names: [],
        originalFileName: null,
        originalFileNames: [],
        source: `export * from '${target}';\nexport { default } from '${target}';\n`,
        needsCodeReference: false,
      };
    };
    for (const [legacyName, stableName] of Object.entries(LEGACY_CHUNKS)) {
      alias(`assets/${legacyName}`, `./${stableName}`);
      alias(`assets/assets/${legacyName}`, `../${stableName}`);
    }
    for (const legacyName of LEGACY_HASHED_CHUNKS) {
      const stableName = HASHED_CHUNK.exec(legacyName)?.[1] + '.js';
      if (!stableName || !bundle[`assets/${stableName}`]) continue;
      alias(`assets/${legacyName}`, `./${stableName}`);
      alias(`assets/assets/${legacyName}`, `../${stableName}`);
    }

    // 4. 样式固定名 + 历史样式名兼容。
    const stylesheet = Object.values(bundle).find(
      (item) =>
        item.type === 'asset' &&
        typeof item.fileName === 'string' &&
        /(^|\/)styles-[A-Za-z0-9_-]+\.css$/.test(item.fileName),
    );
    if (stylesheet && stylesheet.type === 'asset') {
      const currentBase = stylesheet.fileName.slice(stylesheet.fileName.lastIndexOf('/') + 1);
      if (!bundle['assets/styles.css']) {
        bundle['assets/styles.css'] = { ...stylesheet, fileName: 'assets/styles.css' };
      }
      const rewriteStyles = (source: string) => source.replaceAll(currentBase, 'styles.css');
      for (const item of Object.values(bundle)) {
        if (item === remoteEntry) continue;
        if (item.type === 'chunk') item.code = rewriteStyles(item.code);
        else if (typeof item.source === 'string') item.source = rewriteStyles(item.source);
      }
      if (remoteEntry.type === 'asset' && typeof remoteEntry.source === 'string') {
        remoteEntry.source = rewriteStyles(remoteEntry.source);
      } else if (remoteEntry.type === 'chunk') {
        remoteEntry.code = rewriteStyles(remoteEntry.code);
      }
      for (const legacyStylesheet of LEGACY_STYLESHEETS) {
        const fileName = `assets/${legacyStylesheet}`;
        if (!bundle[fileName]) {
          bundle[fileName] = { ...stylesheet, fileName };
        }
      }
      // 引用已全部改写为 styles.css，删掉本次带 hash 的样式，避免每次构建新增文件。
      if (!LEGACY_STYLESHEETS.includes(currentBase)) {
        delete bundle[stylesheet.fileName];
      }
    }

    // 5. 入口写入整包内容摘要：App 客户端按 remoteEntry.js 的内容哈希（bundle_hash）
    //    给全部联邦分片做磁盘缓存命名。文件名固定后入口字节不再变化，
    //    同版本重建就会一直命中旧缓存；摘要让「代码变了」重新触发下载。
    const digest = createHash('sha256');
    for (const item of Object.values(bundle).sort((a, b) =>
      a.fileName < b.fileName ? -1 : a.fileName > b.fileName ? 1 : 0,
    )) {
      digest.update(item.fileName).update('\0');
      digest.update(item.type === 'chunk' ? item.code : String(item.source ?? '')).update('\0');
    }
    const marker = `/* mp-bundle:${digest.digest('hex').slice(0, 16)} */\n`;
    if (remoteEntry.type === 'asset' && typeof remoteEntry.source === 'string') {
      remoteEntry.source = marker + remoteEntry.source;
    } else if (remoteEntry.type === 'chunk') {
      remoteEntry.code = marker + remoteEntry.code;
    }
  },
};

export default defineConfig(({ mode }) => {
  const plugins = [vue()];
  if (mode === 'federation') {
    plugins.push(
      federation({
        name: 'hhlottery',
        filename: 'remoteEntry.js',
        exposes: {
          './Page': './src/components/Page.vue',
          './Config': './src/components/Config.vue',
          './AppPage': './src/components/AppPage.vue',
        },
        shared: {
          vue: { requiredVersion: false, generate: false },
        },
      }),
      federationRemotePathFix,
    );
  }

  return {
    base: './',
    plugins,
    server: { host: '127.0.0.1', port: 4174, strictPort: true },
    css: { postcss: { plugins: [federationCssFilter] } },
    build: {
      outDir: outputDirectory,
      emptyOutDir: true,
      target: 'esnext',
      cssCodeSplit: true,
      // 宿主对当前版本入口长期缓存；图片内联进 JS，避免另生成会随内容变名的资源文件。
      assetsInlineLimit: 262144,
      rollupOptions: {
        input: resolve(
          frontendRoot,
          mode === 'federation' ? 'build/remote-entry.html' : 'preview.html',
        ),
      },
    },
    test: {
      environment: 'jsdom',
      include: ['src/**/*.spec.ts'],
      restoreMocks: true,
    },
  };
});
