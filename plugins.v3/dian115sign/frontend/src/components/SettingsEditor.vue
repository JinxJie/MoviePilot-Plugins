<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Icon from './Icon.vue';
import { cloneConfig } from '../api';
import type { PluginConfig, RetryState } from '../types';

const props = withDefaults(
  defineProps<{
    initialConfig?: PluginConfig;
    saving?: boolean;
    canSave?: boolean;
    feedback?: string;
    error?: string;
    retryState?: RetryState;
  }>(),
  {
    initialConfig: () => ({}),
    saving: false,
    canSave: false,
    feedback: '',
    error: '',
    retryState: undefined,
  },
);
const emit = defineEmits<{ save: [config: PluginConfig]; reload: []; cancel: [] }>();
const draft = ref<PluginConfig>(cloneConfig(props.initialConfig));
const revealed = ref<Record<string, boolean>>({});
const localError = ref('');
const dirty = computed(
  () => JSON.stringify(draft.value) !== JSON.stringify(cloneConfig(props.initialConfig)),
);
watch(
  () => props.initialConfig,
  (value) => {
    draft.value = cloneConfig(value);
    localError.value = '';
  },
  { deep: true },
);
const retrySummary = computed(() => {
  const state = props.retryState;
  if (!state) return '';
  if (state.count === 0) return '当前为不重试。';
  const pending = state.next_at ? `，下次重试 ${state.next_at}` : '';
  return `今日已尝试 ${state.attempts}/${state.budget} 次${pending}。`;
});

function submit(event: Event): void {
  event.preventDefault();
  if (!props.canSave || props.saving) return;
  const retry = Number(draft.value.retry);
  if (!Number.isInteger(retry) || retry < 0 || retry > 5) {
    localError.value = '失败重试次数必须是 0 到 5 之间的整数。';
    return;
  }
  const interval = Number(draft.value.retry_interval);
  if (!Number.isInteger(interval) || interval < 1 || interval > 240) {
    localError.value = '失败重试间隔必须是 1 到 240 分钟之间的整数。';
    return;
  }
  const cron = String(draft.value.cron ?? '').trim();
  if (cron && cron.split(/\s+/).length !== 5) {
    localError.value = '定时表达式应包含 5 段 Cron 字段。';
    return;
  }
  localError.value = '';
  emit('save', {
    ...cloneConfig(props.initialConfig),
    ...draft.value,
    retry,
    retry_interval: interval,
    cron: cron || '30 9 * * *',
  });
}
function reset(): void {
  draft.value = cloneConfig(props.initialConfig);
  localError.value = '';
  emit('cancel');
}
</script>

<template>
  <form class="dian115sign-settings-form" autocomplete="off" @submit="submit">
    <fieldset :disabled="saving || !canSave" :aria-busy="saving" class="settings-sections">
      <section class="panel settings-card">
        <div class="section-heading">
          <div>
            <span class="section-kicker">01 · GENERAL</span>
            <h2>全局设置</h2>
            <p>总开关、重试策略与一次性操作</p>
          </div>
          <span class="config-section-count">08 项配置</span>
        </div>
        <div class="config-grid">
          <label class="setting-row"
            ><span><strong>启用插件</strong><small>按定时计划自动签到。</small></span
            ><input v-model="draft.enabled" name="enabled" type="checkbox" role="switch" /><i
              class="switch"
          /></label>
          <label class="setting-row"
            ><span
              ><strong>签到结果通知</strong
              ><small>签到成功 / 已签到 / 失败时发送消息通知。</small></span
            ><input v-model="draft.notify" name="notify" type="checkbox" role="switch" /><i
              class="switch"
          /></label>
          <label class="setting-row config-wide"
            ><span
              ><strong>签到后最大抽奖（消耗积分）</strong
              ><small
                >定时任务及保存“立即运行一次”时，签到成功或今日已签到后按剩余额度逐次抽奖，至少保留
                5 积分。请关闭独立转盘定时任务，避免双重执行。</small
              ></span
            ><input
              v-model="draft.maximum_wheel"
              name="maximum_wheel"
              type="checkbox"
              role="switch" /><i class="switch"
          /></label>
          <label class="setting-row config-wide"
            ><span
              ><strong>保存后立即签到一次</strong
              ><small>仅勾选并保存时触发；执行后由后端自动复位。</small></span
            ><input v-model="draft.onlyonce" name="onlyonce" type="checkbox" role="switch" /><i
              class="switch"
          /></label>
          <div class="form-field config-field config-wide">
            <label for="dian-cron">定时表达式</label
            ><input
              id="dian-cron"
              v-model="draft.cron"
              name="cron"
              type="text"
              spellcheck="false"
              placeholder="30 9 * * *"
            /><small>五段 Cron；默认每天 09:30，时间以 MoviePilot 宿主时区为准。</small>
            <div class="field-inline">
              <button type="button" class="text-link" @click="draft.cron = '30 9 * * *'">
                每天 09:30</button
              ><button type="button" class="text-link" @click="draft.cron = '5 0 * * *'">
                每天 00:05
              </button>
            </div>
          </div>
          <div class="form-field config-field">
            <label for="dian-retry">失败重试次数</label
            ><input
              id="dian-retry"
              v-model.number="draft.retry"
              name="retry"
              type="number"
              min="0"
              max="5"
              step="1"
            /><small>0 为不重试；含首次共 N+1 次，当日封顶。</small>
          </div>
          <div class="form-field config-field">
            <label for="dian-retry-interval">失败重试间隔（分钟）</label
            ><input
              id="dian-retry-interval"
              v-model.number="draft.retry_interval"
              name="retry_interval"
              type="number"
              min="1"
              max="240"
              step="1"
            /><small>失败后等待 1–240 分钟再重试。{{ retrySummary }}</small>
          </div>
          <label class="setting-row"
            ><span
              ><strong>运气签模式</strong
              ><small>49% 得 3~10 倍、10% 平手、20% 空签、21% 扣分。</small></span
            ><input v-model="draft.lucky_mode" name="lucky_mode" type="checkbox" role="switch" /><i
              class="switch"
          /></label>
        </div>
      </section>

      <section class="panel settings-card forum-dian">
        <div class="section-heading">
          <div>
            <span class="section-kicker">M.DIAN115.COM</span>
            <h2>癫影账号与网络</h2>
            <p>凭据只保存在插件配置中，工作台接口不会返回。</p>
          </div>
          <span class="badge badge-forum">站点任务</span>
        </div>
        <div class="config-grid">
          <div class="form-field config-field">
            <label for="dian-email">登录邮箱</label
            ><input
              id="dian-email"
              v-model="draft.email"
              name="email"
              type="text"
              inputmode="email"
              placeholder="you@example.com"
            /><small>与密码配合，用于 Token 过期后自动续期。</small>
          </div>
          <div class="form-field config-field">
            <label for="dian-password">登录密码</label>
            <div class="password-control">
              <input
                id="dian-password"
                v-model="draft.password"
                name="password"
                :type="revealed.password ? 'text' : 'password'"
                autocomplete="new-password"
              /><button
                class="button button-secondary"
                type="button"
                @click="revealed.password = !revealed.password"
              >
                {{ revealed.password ? '隐藏' : '显示' }}
              </button>
            </div>
            <small>仅保存在插件配置中。</small>
          </div>
          <div class="form-field config-field config-wide">
            <label for="dian-token">登录 Token（可选）</label>
            <div class="password-control">
              <input
                id="dian-token"
                v-model="draft.token"
                name="token"
                :type="revealed.token ? 'text' : 'password'"
                autocomplete="new-password"
                placeholder="可留空；也可粘贴 __Host-portal_token"
              /><button
                class="button button-secondary"
                type="button"
                @click="revealed.token = !revealed.token"
              >
                {{ revealed.token ? '隐藏' : '显示' }}
              </button>
            </div>
            <small>有邮箱与密码时可留空；手动粘贴仍可用。</small>
          </div>
          <div class="form-field config-field">
            <label for="dian-proxy">自定义代理（可选）</label
            ><input
              id="dian-proxy"
              v-model="draft.proxy"
              name="proxy"
              type="text"
              spellcheck="false"
              placeholder="http://10.0.0.2:7890"
            /><small>被 WAF 拦截时换个出口 IP；使用系统代理时忽略此项。</small>
          </div>
          <label class="setting-row"
            ><span
              ><strong>使用系统代理</strong
              ><small>使用 MoviePilot 系统设置中的代理服务器。</small></span
            ><input
              v-model="draft.use_system_proxy"
              name="use_system_proxy"
              type="checkbox"
              role="switch" /><i class="switch"
          /></label>
        </div>
      </section>

      <div class="config-alert">
        <Icon name="info" /><span
          >页面展示后端本地缓存。打开页面与刷新数据都不会发起签到或访问站点。</span
        >
      </div>
    </fieldset>
    <div class="settings-savebar">
      <div class="save-feedback" aria-live="polite">
        <span v-if="localError || error" class="feedback-error">{{ localError || error }}</span
        ><span v-else>{{ feedback || (dirty ? '有尚未保存的更改。' : '配置已载入。') }}</span>
        <small v-if="error && feedback">{{ feedback }}</small>
      </div>
      <div class="save-actions">
        <button
          class="button button-secondary"
          type="button"
          :disabled="saving"
          @click="emit('reload')"
        >
          重新读取
        </button>
        <button
          class="button button-secondary"
          type="button"
          :disabled="saving || !canSave"
          @click="reset"
        >
          撤销修改
        </button>
        <button class="button button-primary" type="submit" :disabled="saving || !canSave">
          <Icon name="check" /><span>{{ saving ? '正在保存…' : '保存配置' }}</span>
        </button>
      </div>
    </div>
  </form>
</template>
