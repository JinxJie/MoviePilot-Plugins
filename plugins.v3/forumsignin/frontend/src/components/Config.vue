<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import SettingsEditor from './SettingsEditor.vue';
import { useHostEnvironment } from '../lib/hostEnv';
import {
  DEFAULT_CONFIG,
  configFromResponse,
  errorMessage,
  pluginPath,
  requestHost,
} from '../lib/api';
import type { Config, FederationProps } from '../types';
import '../styles.css';
const props = withDefaults(defineProps<FederationProps>(), {
  api: () => ({}),
  pluginId: 'ForumSignin',
  initialConfig: () => ({}),
});
const emit = defineEmits<{ save: [config: Config]; cancel: []; close: [] }>();
// 配置页与工作台共用根节点样式：App 端同样要铺满系统弹窗，否则会出现双层边框。
// 配置页没有主题按钮，直接跟随宿主。
const { host } = useHostEnvironment();
const hostAttributes = computed(() => ({
  'data-host': host.value.isShell ? 'app' : 'web',
  'data-platform': host.value.platform,
}));
const rootTheme = computed(() => host.value.theme ?? 'light');
const config = ref<Config>({ ...DEFAULT_CONFIG, ...props.initialConfig });
const loaded = ref(false);
const error = ref('');
const feedback = ref('');
watch(
  () => props.initialConfig,
  (value) => {
    config.value = { ...DEFAULT_CONFIG, ...value, onlyonce: false, refresh_now: false };
  },
  { deep: true },
);
async function reload(): Promise<void> {
  loaded.value = false;
  error.value = '';
  try {
    const response = await requestHost(props.api, 'get', pluginPath(props.pluginId));
    config.value = {
      ...DEFAULT_CONFIG,
      ...props.initialConfig,
      ...configFromResponse(response),
      onlyonce: false,
      refresh_now: false,
    };
    loaded.value = true;
    feedback.value = '配置已载入，保存由宿主处理。';
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}
function submit(next: Config): void {
  if (!loaded.value) return;
  emit('save', { ...config.value, ...next });
  config.value = { ...next, onlyonce: false, refresh_now: false };
  feedback.value = '已提交给宿主；请以宿主保存结果为准。';
}
onMounted(() => {
  void reload();
});
</script>
<template>
  <div class="forumsignin-root config-page" :data-theme="rootTheme" v-bind="hostAttributes">
    <div class="app-shell">
      <main>
        <div class="page-heading">
          <div>
            <div class="eyebrow">FORUM AUTOMATION · SETTINGS</div>
            <h1>PT 论坛签到设置</h1>
            <p>设置全局策略与各论坛的独立签到计划。</p>
          </div>
        </div>
        <SettingsEditor
          :initial-config="config"
          :can-save="loaded"
          :error="error"
          :feedback="feedback"
          @save="submit"
          @reload="reload"
          @cancel="emit('cancel')"
        />
      </main>
    </div>
  </div>
</template>
