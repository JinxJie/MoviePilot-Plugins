// 仅用于本地核对 App 插件壳外观，不参与联邦产物。
import { createApp } from 'vue';
import AppPage from '../components/AppPage.vue';
import Config from '../components/Config.vue';
import { createPreviewApi, previewConfig, previewPluginId } from './fixtures';

// 复刻 plugin-shell.html 的透明底：WebView 透出 App 原生背景。
document.body.style.margin = '0';
document.body.style.minHeight = '100vh';
document.body.style.background = '#0b0a12';
const style = document.documentElement.style;
style.setProperty('--mp-safe-top', '0px');
style.setProperty('--mp-safe-bottom', '34px');
style.setProperty('--mp-safe-left', '0px');
style.setProperty('--mp-safe-right', '0px');

const api = createPreviewApi();
const surface = new URLSearchParams(location.search).get('surface') ?? 'workbench';
const component = surface === 'config' ? Config : AppPage;

createApp(component, {
  api,
  pluginId: previewPluginId,
  sourcePluginId: previewPluginId,
  initialConfig: previewConfig,
}).mount('#host');
