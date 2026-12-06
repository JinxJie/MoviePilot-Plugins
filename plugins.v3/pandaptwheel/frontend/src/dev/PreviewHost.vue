<script setup lang="ts">
import { ref } from 'vue';
import AppPage from '../components/AppPage.vue';
import Config from '../components/Config.vue';
import Page from '../components/Page.vue';
import { cloneConfig, errorMessage, requestHost } from '../lib/api';
import type { PluginConfig } from '../types';
import { createPreviewApi, previewConfig, previewPluginId } from './fixtures';
import './preview.css';

const api = createPreviewApi();
const active = ref<'workbench' | 'config' | 'detail'>('workbench');
const config = ref<PluginConfig>(cloneConfig(previewConfig));
const notice = ref('预览数据仅保存在当前浏览器内存中。');
const error = ref('');
const busy = ref(false);

async function saveFromHost(next: PluginConfig): Promise<void> {
  busy.value = true;
  error.value = '';
  try {
    const result = await requestHost(api, 'put', `plugin/${previewPluginId}`, next);
    const reloaded = await requestHost(api, 'get', `plugin/${previewPluginId}`);
    config.value = cloneConfig(reloaded as PluginConfig);
    notice.value =
      typeof result === 'object' && result !== null && 'message' in result
        ? String(result.message)
        : '本地预览配置已保存。';
  } catch (reason) {
    error.value = errorMessage(reason);
    notice.value = '保存失败；配置仍保留在表单中。';
  } finally {
    busy.value = false;
  }
}

function simulateFailure(): void {
  api.failNextWrite();
  notice.value = '已安排下一次写入返回失败，可在设置页验证错误反馈。';
}
</script>

<template>
  <div class="preview-host">
    <header class="preview-host-bar">
      <div><strong>PANDA 幸运大转盘 · 本地宿主预览</strong><span>模拟数据 · 不连接站点</span></div>
      <nav aria-label="预览入口">
        <button :aria-pressed="active === 'workbench'" @click="active = 'workbench'">
          AppPage
        </button>
        <button :aria-pressed="active === 'config'" @click="active = 'config'">Config</button>
        <button :aria-pressed="active === 'detail'" @click="active = 'detail'">Page</button>
      </nav>
      <button class="preview-host-fail" type="button" @click="simulateFailure">
        模拟下次保存失败
      </button>
    </header>
    <p class="preview-host-notice" :class="{ 'has-error': error }" role="status">
      {{ error || notice }}
    </p>
    <AppPage
      v-if="active === 'workbench'"
      :api="api"
      :plugin-id="previewPluginId"
      :initial-config="config"
    />
    <Config
      v-else-if="active === 'config'"
      :api="api"
      :plugin-id="previewPluginId"
      :source-plugin-id="previewPluginId"
      :initial-config="config"
      @save="saveFromHost"
    />
    <Page v-else :api="api" :plugin-id="previewPluginId" :source-plugin-id="previewPluginId" />
    <span v-if="busy" class="preview-host-busy">宿主正在保存配置…</span>
  </div>
</template>
