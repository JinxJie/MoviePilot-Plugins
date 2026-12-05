<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import SettingsEditor from './SettingsEditor.vue';
import { useHostEnvironment } from '../hostEnv';
import { cloneConfig, errorMessage, readFullConfig } from '../api';
import type { FederationProps, PluginConfig } from '../types';
import '../styles.css';

const props = withDefaults(defineProps<FederationProps>(), {
  api: () => ({}),
  pluginId: '',
  initialConfig: () => ({}),
});
const emit = defineEmits<{ save: [config: PluginConfig]; cancel: []; close: [] }>();
// 配置页与工作台共用根节点样式：App 端同样要铺满系统弹窗，否则会出现双层边框。
const { host } = useHostEnvironment();
const hostAttributes = computed(() => ({
  'data-host': host.value.isShell ? 'app' : 'web',
  'data-platform': host.value.platform,
}));
const rootTheme = computed(() => host.value.theme ?? 'dark');
const config = ref<PluginConfig>(cloneConfig(props.initialConfig));
const loaded = ref(false);
const error = ref('');
const feedback = ref('');
watch(
  () => props.initialConfig,
  (value) => {
    config.value = { ...cloneConfig(value), onlyonce: false };
  },
  { deep: true },
);
async function reload(): Promise<void> {
  loaded.value = false;
  error.value = '';
  try {
    config.value = {
      ...(await readFullConfig(props.api, props.pluginId)),
      ...cloneConfig(props.initialConfig),
      onlyonce: false,
    };
    loaded.value = true;
    feedback.value = '配置已载入，保存由宿主处理。';
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}
function submit(next: PluginConfig): void {
  if (!loaded.value) return;
  emit('save', { ...config.value, ...next, onlyonce: false });
  config.value = { ...next, onlyonce: false };
  feedback.value = '已提交给宿主；请以宿主保存结果为准。';
}
onMounted(() => {
  void reload();
});
</script>

<template>
  <div class="dian115sign-root config-page" :data-theme="rootTheme" v-bind="hostAttributes">
    <div class="app-shell">
      <main>
        <div class="page-heading">
          <div>
            <div class="eyebrow">DIAN YING · SETTINGS</div>
            <h1>癫影签到设置</h1>
            <p>设置账号、定时计划与失败重试策略。</p>
          </div>
          <span class="badge" :class="loaded ? 'badge-success' : 'badge-warning'">{{
            loaded ? '配置已载入' : '保存已锁定'
          }}</span>
        </div>
        <div v-if="!loaded" class="empty-state panel">
          {{ error || '正在读取配置…' }}
          <button class="text-link" type="button" @click="reload">重新读取配置</button>
        </div>
        <SettingsEditor
          v-else
          :initial-config="config"
          :can-save="loaded"
          :error="error"
          :feedback="feedback"
          @save="submit"
          @reload="reload"
          @cancel="emit('cancel')"
        />
        <p class="quiet-note">配置页只做读取与提交，签到由宿主保存后按计划执行。</p>
      </main>
    </div>
  </div>
</template>
