<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import Icon from './Icon.vue';
import SettingsEditor from './SettingsEditor.vue';
import { cloneConfig, configFromResponse, errorMessage, pluginPath, requestHost } from '../lib/api';
import { useHostEnvironment } from '../lib/hostEnv';
import type { FederationProps, PluginConfig } from '../types';
import QingWaMark from './QingWaMark.vue';
import '../styles.css';

const props = withDefaults(defineProps<FederationProps>(), {
  api: () => ({}),
  pluginId: '',
  sourcePluginId: '',
  initialConfig: () => ({}),
});
// 配置页与工作台共用根节点样式：App 端同样要铺满系统弹窗，否则会出现双层边框。
const { host } = useHostEnvironment();
const hostAttributes = computed(() => ({
  'data-host': host.value.isShell ? 'app' : 'web',
  'data-platform': host.value.platform,
}));
const rootTheme = computed(() => host.value.theme ?? 'light');
const emit = defineEmits<{ save: [config: PluginConfig] }>();
const config = ref<PluginConfig>(cloneConfig(props.initialConfig));
const reading = ref(false);
const readError = ref('');
const feedback = ref('保存由 MoviePilot 宿主处理；宿主会反馈写入结果。');
let alive = true;
let activeController: AbortController | undefined;
const canRead = computed(() => Boolean(props.pluginId && props.api?.get));

watch(
  () => props.initialConfig,
  (value) => {
    config.value = cloneConfig(value);
  },
  { deep: true },
);

async function reloadConfig(): Promise<void> {
  if (!canRead.value) {
    config.value = cloneConfig(props.initialConfig);
    feedback.value = '已恢复为宿主传入的初始配置。';
    readError.value = '';
    return;
  }
  activeController?.abort();
  const controller = new AbortController();
  activeController = controller;
  reading.value = true;
  readError.value = '';
  try {
    const result = await requestHost(
      props.api,
      'get',
      pluginPath(props.pluginId),
      undefined,
      controller.signal,
    );
    if (!alive || controller.signal.aborted) return;
    config.value = configFromResponse(result);
    feedback.value = '已重新读取当前配置。';
  } catch (error) {
    if (alive && !controller.signal.aborted) readError.value = errorMessage(error);
  } finally {
    if (activeController === controller) activeController = undefined;
    if (alive && !controller.signal.aborted) reading.value = false;
  }
}

function submit(next: PluginConfig): void {
  config.value = { ...next };
  feedback.value = '保存请求已交给 MoviePilot 宿主。';
  readError.value = '';
  emit('save', { ...next });
}

onBeforeUnmount(() => {
  alive = false;
  activeController?.abort();
});
</script>

<template>
  <div class="qingwawheel-root config-page" :data-theme="rootTheme" v-bind="hostAttributes">
    <main>
      <div class="config-host-heading">
        <QingWaMark class="brand-mark" :size="42" />
        <div>
          <span class="eyebrow">PLUGIN CONFIGURATION</span>
          <h1>青蛙抽奖设置</h1>
          <p>
            实例 {{ pluginId || '未提供'
            }}<span v-if="sourcePluginId"> · 源 {{ sourcePluginId }}</span>
          </p>
        </div>
      </div>
      <div class="host-config-note">
        <Icon name="info" /><span
          >本组件只向宿主发出 save 事件，不直接 PUT，避免重复保存。保存成功/失败由 MoviePilot
          宿主负责通知。</span
        >
      </div>
      <SettingsEditor
        :initial-config="config"
        mode="emit"
        :loading="reading"
        :feedback="feedback"
        :error="readError"
        saving-label="提交给宿主"
        @save="submit"
        @reload="reloadConfig"
      />
    </main>
  </div>
</template>
