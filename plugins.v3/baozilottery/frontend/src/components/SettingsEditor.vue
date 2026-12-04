<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Icon from './Icon.vue';
import { cloneConfig } from '../lib/api';
import type { PluginConfig } from '../types';

const props = withDefaults(
  defineProps<{
    initialConfig?: PluginConfig;
    mode?: 'emit' | 'standalone';
    loading?: boolean;
    saving?: boolean;
    feedback?: string;
    error?: string;
    savingLabel?: string;
  }>(),
  {
    initialConfig: () => ({}),
    mode: 'standalone',
    loading: false,
    saving: false,
    feedback: '',
    error: '',
    savingLabel: '保存配置',
  },
);

const emit = defineEmits<{
  save: [config: PluginConfig];
  reload: [];
}>();

const draft = ref<PluginConfig>(cloneConfig(props.initialConfig));
const initialConfig = computed(() => cloneConfig(props.initialConfig));
const localError = ref('');
const cookieVisible = ref(false);
const cronPresets = [
  { label: '每天 10:00（默认）', value: '0 10 * * *' },
  { label: '每天 00:05', value: '5 0 * * *' },
  { label: '每 6 小时', value: '0 */6 * * *' },
];

watch(
  () => props.initialConfig,
  (value) => {
    draft.value = cloneConfig(value);
    localError.value = '';
    cookieVisible.value = false;
  },
  { deep: true },
);

function numericField(name: 'count' | 'reserve' | 'interval' | 'notify_interval'): number | null {
  const value = Number(draft.value[name]);
  if (!Number.isFinite(value) || !Number.isInteger(value)) return null;
  return value;
}

function validate(): string {
  const interval = numericField('interval');
  if (interval === null || interval < 3 || interval > 300) return '抽奖最小间隔必须是 3 到 300 之间的整数秒。';
  const count = numericField('count');
  if (count === null || count < 1 || count > 5000) return '自定义次数必须是 1 到 5000 之间的整数。';
  for (const [name, label] of [
    ['reserve', '至少保留魔力'],
    ['notify_interval', '状态播报间隔'],
  ] as const) {
    const value = numericField(name);
    if (value === null || value < 0) return `${label}必须是大于等于 0 的整数。`;
  }
  const cron = String(draft.value.cron ?? '').trim();
  if (cron && cron.split(/\s+/).length !== 5) return '定时表达式应为空或包含 5 段 Cron 字段。';
  if (draft.value.cookie_source === 'manual' && !String(draft.value.cookie ?? '').trim()
      && !draft.value.stop_current) {
    return 'Cookie 来源为手动填写时需要提供 Cookie（仅停止当前抽奖时可不填）。';
  }
  return '';
}

function save(event: Event): void {
  event.preventDefault();
  if (props.loading || props.saving) return;
  localError.value = validate();
  if (localError.value) return;
  const next: PluginConfig = {
    ...props.initialConfig,
    ...draft.value,
    enabled: Boolean(draft.value.enabled),
    notify: Boolean(draft.value.notify),
    maximum: Boolean(draft.value.maximum),
    continuous: Boolean(draft.value.continuous),
    grand_stop: Boolean(draft.value.grand_stop),
    clean_mail: Boolean(draft.value.clean_mail),
    auto_reclaim: Boolean(draft.value.auto_reclaim),
    confirm_unknown: Boolean(draft.value.confirm_unknown),
    use_system_proxy: Boolean(draft.value.use_system_proxy),
    onlyonce: Boolean(draft.value.onlyonce),
    stop_current: Boolean(draft.value.stop_current),
    cron: String(draft.value.cron ?? '').trim(),
    cookie_source: String(draft.value.cookie_source ?? 'manual'),
    cookie: String(draft.value.cookie ?? ''),
    mode: String(draft.value.mode ?? 'auto'),
    proxy: String(draft.value.proxy ?? '').trim(),
    big_prize_keywords: String(draft.value.big_prize_keywords ?? '').trim(),
    count: numericField('count') ?? 50,
    reserve: numericField('reserve') ?? 0,
    interval: numericField('interval') ?? 8,
    notify_interval: numericField('notify_interval') ?? 100,
  };
  emit('save', next);
}

function resetLocal(): void {
  localError.value = '';
  cookieVisible.value = false;
  draft.value = cloneConfig(props.initialConfig);
}

function applyCronPreset(event: Event): void {
  const value = (event.target as HTMLSelectElement).value;
  if (value) draft.value.cron = value;
}
</script>

<template>
  <form class="bz-settings-form" novalidate @submit.prevent="save">
    <section class="bz-form-section">
      <div class="bz-form-head">
        <Icon name="settings" :size="15" />
        <h2>基础设置</h2>
        <small>定时与通知</small>
      </div>
      <div class="bz-form-body">
        <label class="bz-switch-row" for="bz-enabled">
          <span class="bz-switch">
            <input id="bz-enabled" v-model="draft.enabled" type="checkbox" role="switch" />
            <span />
          </span>
          <span class="bz-switch-copy">
            <strong>启用定时抽奖</strong>
            <small>仅控制 Cron 定时任务，默认关闭；手动「立即执行」不受影响。</small>
          </span>
        </label>
        <label class="bz-switch-row" for="bz-notify">
          <span class="bz-switch">
            <input id="bz-notify" v-model="draft.notify" type="checkbox" role="switch" />
            <span />
          </span>
          <span class="bz-switch-copy">
            <strong>开启通知</strong>
            <small>过程播报、大奖通知和结束结算都会发送到 MoviePilot。</small>
          </span>
        </label>
        <label class="bz-switch-row" for="bz-onlyonce">
          <span class="bz-switch">
            <input id="bz-onlyonce" v-model="draft.onlyonce" type="checkbox" role="switch" />
            <span />
          </span>
          <span class="bz-switch-copy">
            <strong>保存后立即运行一次</strong>
            <small>会消耗魔力；保存后该开关自动复位。</small>
          </span>
        </label>
        <label class="bz-switch-row" for="bz-stop-current">
          <span class="bz-switch">
            <input id="bz-stop-current" v-model="draft.stop_current" type="checkbox" role="switch" />
            <span />
          </span>
          <span class="bz-switch-copy">
            <strong>停止当前抽奖</strong>
            <small>保存后中止进行中的任务，并等待写账和收尾完成。</small>
          </span>
        </label>
        <div class="bz-field is-wide">
          <label for="bz-cron">定时表达式</label>
          <input id="bz-cron" v-model="draft.cron" class="bz-input" placeholder="0 10 * * *" />
          <span class="bz-hint">仅在启用定时抽奖后生效；留空表示不排程。</span>
          <select class="bz-select" aria-label="常用定时预设" @change="applyCronPreset">
            <option value="">选择常用预设…</option>
            <option v-for="preset in cronPresets" :key="preset.value" :value="preset.value">{{ preset.label }}</option>
          </select>
        </div>
      </div>
    </section>

    <section class="bz-form-section">
      <div class="bz-form-head">
        <Icon name="coin" :size="15" />
        <h2>站点设置</h2>
        <small>Cookie 与网络</small>
      </div>
      <div class="bz-form-body">
        <div class="bz-field">
          <label for="bz-cookie-source">Cookie 来源</label>
          <select id="bz-cookie-source" v-model="draft.cookie_source" class="bz-select">
            <option value="manual">手动填写</option>
            <option value="site">站点管理（t-baozi.cc）</option>
          </select>
          <span class="bz-hint">站点管理会读取 MoviePilot 站点配置里 t-baozi.cc 的 Cookie。</span>
        </div>
        <div class="bz-field">
          <label for="bz-proxy">自定义代理</label>
          <input id="bz-proxy" v-model="draft.proxy" class="bz-input" placeholder="http://127.0.0.1:7890" />
          <span class="bz-hint">留空直连；开启系统代理时优先使用宿主配置。</span>
        </div>
        <label class="bz-switch-row" for="bz-system-proxy">
          <span class="bz-switch">
            <input id="bz-system-proxy" v-model="draft.use_system_proxy" type="checkbox" role="switch" />
            <span />
          </span>
          <span class="bz-switch-copy">
            <strong>使用系统代理</strong>
            <small>读取宿主代理配置；关闭后不读取环境代理。</small>
          </span>
        </label>
        <div v-if="draft.cookie_source === 'manual'" class="bz-field is-wide">
          <label for="bz-cookie">站点 Cookie</label>
          <textarea
            id="bz-cookie"
            v-model="draft.cookie"
            class="bz-textarea"
            :style="cookieVisible ? '' : '-webkit-text-security: disc'"
            placeholder="粘贴浏览器中 t-baozi.cc 的完整 Cookie"
            spellcheck="false"
          />
          <span class="bz-hint">
            仅保存在 MoviePilot 本地配置；请勿发到聊天或日志。
            <button class="bz-link" type="button" @click="cookieVisible = !cookieVisible">
              {{ cookieVisible ? '隐藏' : '显示' }}
            </button>
          </span>
        </div>
        <div v-else class="bz-field is-wide">
          <span class="bz-hint">当前使用站点管理 Cookie；若读取失败，请检查站点管理中的 t-baozi.cc。</span>
        </div>
      </div>
    </section>

    <section class="bz-form-section">
      <div class="bz-form-head">
        <Icon name="dice" :size="15" />
        <h2>抽奖参数</h2>
        <small>次数、节奏与止损</small>
      </div>
      <div class="bz-form-body">
        <div class="bz-field">
          <label for="bz-mode">抽奖模式</label>
          <select id="bz-mode" v-model="draft.mode" class="bz-select">
            <option value="auto">智能（十连 + 单抽）</option>
            <option value="single">仅单抽</option>
            <option value="bulk">优先十连</option>
          </select>
          <span class="bz-hint">智能模式在目标与余额都足够时优先十连。</span>
        </div>
        <div class="bz-field">
          <label for="bz-count">自定义次数</label>
          <input id="bz-count" v-model.number="draft.count" class="bz-input" type="number" min="1" max="5000" />
          <span class="bz-hint">关闭最大次数和梭哈时生效。</span>
        </div>
        <div class="bz-field">
          <label for="bz-reserve">至少保留魔力</label>
          <input id="bz-reserve" v-model.number="draft.reserve" class="bz-input" type="number" min="0" />
          <span class="bz-hint">每次消费前核对，低于该值即停。</span>
        </div>
        <div class="bz-field">
          <label for="bz-interval">抽奖最小间隔（秒）</label>
          <input id="bz-interval" v-model.number="draft.interval" class="bz-input" type="number" min="3" max="300" />
          <span class="bz-hint">两笔请求至少间隔此值；转盘时长更长或限流时自动延长。</span>
        </div>
        <div class="bz-field">
          <label for="bz-notify-interval">状态播报间隔（次）</label>
          <input
            id="bz-notify-interval"
            v-model.number="draft.notify_interval"
            class="bz-input"
            type="number"
            min="0"
          />
          <span class="bz-hint">每 N 抽发送一次状态；0 关闭播报。</span>
        </div>
        <div class="bz-field">
          <label for="bz-keywords">大奖关键词</label>
          <input id="bz-keywords" v-model="draft.big_prize_keywords" class="bz-input" placeholder="1000000,勋章" />
          <span class="bz-hint">逗号分隔，按奖品名称匹配。</span>
        </div>
        <label class="bz-switch-row" for="bz-maximum">
          <span class="bz-switch">
            <input id="bz-maximum" v-model="draft.maximum" type="checkbox" role="switch" />
            <span />
          </span>
          <span class="bz-switch-copy">
            <strong>最大次数</strong>
            <small>按实时余额扣除保留魔力后动态估算，本轮最多 5000 次。</small>
          </span>
        </label>
        <label class="bz-switch-row" for="bz-continuous">
          <span class="bz-switch">
            <input id="bz-continuous" v-model="draft.continuous" type="checkbox" role="switch" />
            <span />
          </span>
          <span class="bz-switch-copy">
            <strong>⚠️ 梭哈</strong>
            <small>无限次数持续抽取，仍受保留魔力保护；可能消耗大量魔力。</small>
          </span>
        </label>
        <label class="bz-switch-row" for="bz-grand-stop">
          <span class="bz-switch">
            <input id="bz-grand-stop" v-model="draft.grand_stop" type="checkbox" role="switch" />
            <span />
          </span>
          <span class="bz-switch-copy">
            <strong>命中大奖后停止</strong>
            <small>关闭仍可收到大奖通知（须开启通知）。</small>
          </span>
        </label>
      </div>
    </section>

    <section class="bz-form-section">
      <div class="bz-form-head">
        <Icon name="gift" :size="15" />
        <h2>站内信与回收</h2>
        <small>默认关闭</small>
      </div>
      <div class="bz-form-body">
        <label class="bz-switch-row" for="bz-clean-mail">
          <span class="bz-switch">
            <input id="bz-clean-mail" v-model="draft.clean_mail" type="checkbox" role="switch" />
            <span />
          </span>
          <span class="bz-switch-copy">
            <strong>自动清理中奖站内信</strong>
            <small>任务结束后只删除标题完全等于「幸运大转盘 中奖通知」的邮件；无法识别的页面不会视为成功。</small>
          </span>
        </label>
        <label class="bz-switch-row" for="bz-confirm-unknown">
          <span class="bz-switch">
            <input id="bz-confirm-unknown" v-model="draft.confirm_unknown" type="checkbox" role="switch" />
            <span />
          </span>
          <span class="bz-switch-copy">
            <strong>已在站点核对所有未知抽奖结果</strong>
            <small>只做标记，不补记奖品、不删除历史；保存后自动关闭。</small>
          </span>
        </label>
        <label class="bz-switch-row" for="bz-auto-reclaim">
          <span class="bz-switch">
            <input id="bz-auto-reclaim" v-model="draft.auto_reclaim" type="checkbox" role="switch" />
            <span />
          </span>
          <span class="bz-switch-copy">
            <strong>自动回收临时邀请（测试功能）</strong>
            <small>默认关闭；抽奖前后检查实时库存，大于 0 时逐个回收为魔力。不处理永久邀请。</small>
          </span>
        </label>
        <div class="bz-test-warning is-wide">
          测试功能，不保证稳定性：回收环节异常只会暂停本轮回收，不会中断自动抽奖、数据统计、站内信清理和通知。
        </div>
      </div>
    </section>

    <div class="bz-form-actions">
      <span class="bz-feedback" :class="{ 'is-error': Boolean(localError || error) }">
        {{ localError || error || feedback || '保存由 MoviePilot 宿主处理；保存后会重新读取一次配置。' }}
      </span>
      <button class="bz-button bz-button-ghost" type="button" :disabled="loading || saving" @click="resetLocal">
        重置修改
      </button>
      <button class="bz-button bz-button-ghost" type="button" :disabled="loading || saving" @click="emit('reload')">
        重新读取
      </button>
      <button class="bz-button bz-button-primary" type="submit" :disabled="loading || saving">
        {{ saving ? '保存中…' : savingLabel }}
      </button>
    </div>
  </form>
</template>
