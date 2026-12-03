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
const isDirty = computed(() => JSON.stringify(draft.value) !== JSON.stringify(initialConfig.value));
const cronPresets = [
  { label: '每天 00:05（默认）', value: '5 0 * * *' },
  { label: '每天 09:00', value: '0 9 * * *' },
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

function numericField(name: 'interval' | 'max_count' | 'reserve_beans' | 'notify_interval') {
  const value = Number(draft.value[name]);
  if (!Number.isFinite(value) || !Number.isInteger(value)) return null;
  return value;
}

function validate(): string {
  const interval = numericField('interval');
  if (interval === null || interval < 1) return '兜底间隔必须是大于等于 1 的整数秒。';
  for (const [name, label] of [
    ['max_count', '每次抽奖次数'],
    ['reserve_beans', '保留憨豆'],
    ['notify_interval', '状态播报间隔'],
  ] as const) {
    const value = numericField(name);
    if (value === null || value < 0) return `${label}必须是大于等于 0 的整数。`;
  }
  const cron = String(draft.value.cron ?? '').trim();
  if (cron && cron.split(/\s+/).length !== 5) return '定时表达式应为空或包含 5 段 Cron 字段。';
  if (draft.value.cookie_source === 'manual' && !String(draft.value.cookie ?? '').trim()) {
    return 'Cookie 来源为手动填写时需要提供 Cookie。';
  }
  return '';
}

function save(event: Event) {
  event.preventDefault();
  if (props.loading || props.saving) return;
  localError.value = validate();
  if (localError.value) return;
  const next: PluginConfig = {
    ...props.initialConfig,
    ...draft.value,
    interval: numericField('interval') ?? 8,
    max_count: numericField('max_count') ?? 0,
    reserve_beans: numericField('reserve_beans') ?? 0,
    notify_interval: numericField('notify_interval') ?? 0,
    enabled: Boolean(draft.value.enabled),
    notify: Boolean(draft.value.notify),
    onlyonce: Boolean(draft.value.onlyonce),
    stop_current: Boolean(draft.value.stop_current),
    grand_stop: Boolean(draft.value.grand_stop),
    gambler_mode: Boolean(draft.value.gambler_mode),
    clean_mail: Boolean(draft.value.clean_mail),
    cron: String(draft.value.cron ?? '').trim(),
    cookie_source: String(draft.value.cookie_source ?? 'site'),
    host: String(draft.value.host ?? '').trim(),
    site_url: String(draft.value.site_url ?? '').trim(),
    cookie: String(draft.value.cookie ?? ''),
    big_prize_keywords: String(draft.value.big_prize_keywords ?? '').trim(),
  };
  emit('save', next);
}

function resetLocal() {
  localError.value = '';
  cookieVisible.value = false;
  draft.value = cloneConfig(props.initialConfig);
}

function applyCronPreset(event: Event) {
  const value = (event.target as HTMLSelectElement).value;
  if (value) draft.value.cron = value;
}

// 分组导航不能改 URL hash：宿主按路由变化关闭插件弹窗，点击会被误判为退出。
function scrollToGroup(id: string): void {
  if (typeof document === 'undefined') return;
  const target = document.getElementById(id);
  target?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  target?.focus?.({ preventScroll: true });
}
</script>

<template>
  <form class="settings-form" autocomplete="off" @submit="save">
    <div class="settings-layout">
      <aside class="settings-toc" aria-label="设置分组">
        <span class="section-kicker">PREFERENCES</span>
        <h2>任务设置</h2>
        <a href="#settings-basic" @click.prevent="scrollToGroup('settings-basic')"
          >01　基础设置 <small>05</small></a
        >
        <a href="#settings-site" @click.prevent="scrollToGroup('settings-site')"
          >02　站点设置 <small>04</small></a
        >
        <a href="#settings-lottery" @click.prevent="scrollToGroup('settings-lottery')"
          >03　抽奖参数 <small>08</small></a
        >
        <div class="settings-summary">
          <span>当前策略</span>
          <p v-if="draft.gambler_mode">
            赌徒模式：忽略每轮次数上限与大奖止损，余额低于保留线或手动停止时结束。
          </p>
          <p v-else>
            {{
              Number(draft.max_count) > 0
                ? `每轮最多 ${Number(draft.max_count).toLocaleString('zh-CN')} 抽`
                : '不限制每轮次数'
            }}； 保留 {{ Number(draft.reserve_beans || 0).toLocaleString('zh-CN') }} 憨豆。
          </p>
          <p>
            {{ draft.grand_stop && !draft.gambler_mode ? '大奖止损已启用。' : '大奖止损未生效。' }}
          </p>
        </div>
        <p class="settings-memory-note">
          设置保存后由插件重新载入。<br />内部配置键会随表单一并保留。
        </p>
      </aside>

      <fieldset
        class="settings-sections"
        :disabled="loading || saving"
        :aria-busy="loading || saving"
        aria-label="任务设置"
      >
        <section id="settings-basic" class="panel settings-card config-section">
          <div class="section-heading">
            <div class="config-section-title">
              <span class="config-section-icon"><Icon name="settings" /> </span>
              <div>
                <span class="section-kicker">01 · BASIC</span>
                <h2>基础设置</h2>
                <p>任务开关、定时计划与一次性操作</p>
              </div>
            </div>
            <span class="config-section-count">05 项配置</span>
          </div>
          <div class="config-grid">
            <label class="setting-row config-switch"
              ><span><strong>启用插件</strong><small>打开后按 Cron 表达式定时运行</small></span
              ><input v-model="draft.enabled" type="checkbox" role="switch" /><span class="switch"
            /></label>
            <label class="setting-row config-switch"
              ><span><strong>开启通知</strong><small>任务结束和命中大奖时推送</small></span
              ><input v-model="draft.notify" type="checkbox" role="switch" /><span class="switch"
            /></label>
            <label class="setting-row config-switch"
              ><span
                ><strong>立即运行一次</strong><small>保存后触发一轮；插件处理后会复位</small></span
              ><input v-model="draft.onlyonce" type="checkbox" role="switch" /><span class="switch"
            /></label>
            <label class="setting-row config-switch"
              ><span
                ><strong>停止当前抽奖</strong
                ><small>保存后请求停止当前轮；该开关会复位</small></span
              ><input v-model="draft.stop_current" type="checkbox" role="switch" /><span
                class="switch"
            /></label>
            <div class="form-field config-field config-wide">
              <label for="hhlottery-cron">定时表达式</label>
              <input
                id="hhlottery-cron"
                v-model="draft.cron"
                type="text"
                spellcheck="false"
                placeholder="5 0 * * *"
              />
              <small>留空时使用默认的每天 00:05 计划；启用插件时按有效 Cron 运行。</small>
              <div class="field-inline">
                <span>快捷选择</span
                ><select aria-label="Cron 快捷选择" @change="applyCronPreset">
                  <option value="">自定义表达式</option>
                  <option v-for="preset in cronPresets" :key="preset.value" :value="preset.value">
                    {{ preset.label }}
                  </option>
                </select>
              </div>
            </div>
          </div>
        </section>

        <section id="settings-site" class="panel settings-card config-section">
          <div class="section-heading">
            <div class="config-section-title">
              <span class="config-section-icon info"><Icon name="globe" /></span>
              <div>
                <span class="section-kicker">02 · SITE</span>
                <h2>站点设置</h2>
                <p>Cookie 来源与连接信息</p>
              </div>
            </div>
            <span class="config-section-count">04 项配置</span>
          </div>
          <div class="config-grid">
            <div class="form-field config-field">
              <label for="hhlottery-cookie-source">Cookie 来源</label
              ><select id="hhlottery-cookie-source" v-model="draft.cookie_source">
                <option value="manual">手动填写</option>
                <option value="site">MoviePilot 站点管理</option></select
              ><small>站点管理模式从 MoviePilot 站点 Cookie 获取凭据。</small>
            </div>
            <div class="form-field config-field">
              <label for="hhlottery-host">站点域名</label
              ><input
                id="hhlottery-host"
                v-model="draft.host"
                type="text"
                placeholder="hhanclub.net"
              /><small>用于匹配站点 Cookie 的域名。</small>
            </div>
            <div class="form-field config-field">
              <label for="hhlottery-site-url">站点地址</label
              ><input
                id="hhlottery-site-url"
                v-model="draft.site_url"
                type="url"
                placeholder="https://hhanclub.net"
              /><small>插件抽奖请求使用的站点地址。</small>
            </div>
            <div class="form-field config-field config-wide">
              <label for="hhlottery-cookie"
                >Cookie <span class="label-note">凭据会随配置保存</span></label
              >
              <div class="password-control">
                <input
                  id="hhlottery-cookie"
                  v-model="draft.cookie"
                  :type="cookieVisible ? 'text' : 'password'"
                  autocomplete="off"
                /><button
                  type="button"
                  :aria-pressed="cookieVisible"
                  @click="cookieVisible = !cookieVisible"
                >
                  {{ cookieVisible ? '隐藏' : '显示' }}
                </button>
              </div>
              <small>手动来源使用；站点管理模式下自动获取。请勿在本地预览中填写真实 Cookie。</small>
            </div>
          </div>
        </section>

        <section id="settings-lottery" class="panel settings-card config-section">
          <div class="section-heading">
            <div class="config-section-title">
              <span class="config-section-icon success"><Icon name="sparkle" /></span>
              <div>
                <span class="section-kicker">03 · LOTTERY</span>
                <h2>抽奖参数</h2>
                <p>抽取次数、余额保护与结果处理</p>
              </div>
            </div>
            <span class="config-section-count">08 项配置</span>
          </div>
          <div class="config-grid">
            <div class="form-field config-field">
              <label for="hhlottery-interval">自适应兜底间隔（秒）</label
              ><input
                id="hhlottery-interval"
                v-model.number="draft.interval"
                type="number"
                min="1"
                step="1"
                required
              /><small>仅在接口未提供有效转盘时长时使用；必须为正整数。</small>
            </div>
            <div class="form-field config-field" :class="{ 'is-inactive': draft.gambler_mode }">
              <label for="hhlottery-max-count">每次抽多少抽</label
              ><input
                id="hhlottery-max-count"
                v-model.number="draft.max_count"
                type="number"
                min="0"
                step="1"
                :disabled="Boolean(draft.gambler_mode)"
              /><small>0 不限次数；赌徒模式开启时忽略此上限。</small>
            </div>
            <div class="form-field config-field">
              <label for="hhlottery-reserve">保留憨豆</label
              ><input
                id="hhlottery-reserve"
                v-model.number="draft.reserve_beans"
                type="number"
                min="0"
                step="1"
              /><small>每次抽取前检查余额，避免扣除单抽费用后低于此保留线。</small>
            </div>
            <label class="setting-row config-switch"
              ><span
                ><strong>大奖止损</strong
                ><small>非赌徒模式下，命中后端识别的大额奖品/关键词时停止本轮。</small></span
              ><input v-model="draft.grand_stop" type="checkbox" role="switch" /><span
                class="switch"
            /></label>
            <label class="setting-row config-switch config-warning"
              ><span
                ><strong>赌徒模式</strong
                ><small
                  >忽略次数上限与大奖止损，继续抽至余额保护线、任务停止或其他终止条件。</small
                ></span
              ><input v-model="draft.gambler_mode" type="checkbox" role="switch" /><span
                class="switch"
            /></label>
            <label class="setting-row config-switch"
              ><span
                ><strong>清理站内信</strong><small>任务运行过程中会清理中奖通知邮件。</small></span
              ><input v-model="draft.clean_mail" type="checkbox" role="switch" /><span
                class="switch"
            /></label>
            <div class="form-field config-field">
              <label for="hhlottery-notify-interval">状态播报间隔</label
              ><input
                id="hhlottery-notify-interval"
                v-model.number="draft.notify_interval"
                type="number"
                min="0"
                step="1"
              /><small>每 N 抽发送一次运行状态，0 关闭。</small>
            </div>
            <div class="form-field config-field">
              <label for="hhlottery-keywords">大奖关键词</label
              ><input
                id="hhlottery-keywords"
                v-model="draft.big_prize_keywords"
                type="text"
              /><small>逗号分隔的匹配词；命中时的止损受大奖止损/赌徒模式共同控制。</small>
            </div>
          </div>
          <div class="config-alert warning">
            <Icon name="info" />
            <p>抽奖次数、余额保护线与赌徒模式会影响憨豆消耗。请确认站点规则并自行评估账号风险。</p>
          </div>
        </section>

        <div class="settings-savebar">
          <div class="save-feedback" aria-live="polite">
            <span v-if="localError" class="feedback-error">{{ localError }}</span>
            <span v-else-if="error" class="feedback-error">{{ error }}</span>
            <span v-else>{{
              feedback || (isDirty ? '有尚未保存的更改。' : '配置与当前载入值一致。')
            }}</span>
          </div>
          <div class="save-actions">
            <button
              class="button button-secondary"
              type="button"
              :disabled="loading || saving"
              @click="emit('reload')"
            >
              重新读取
            </button>
            <button
              class="button button-secondary"
              type="button"
              :disabled="loading || saving || !isDirty"
              @click="resetLocal"
            >
              撤销修改
            </button>
            <button class="button button-primary" type="submit" :disabled="loading || saving">
              <Icon name="check" /><span>{{ saving ? '正在保存…' : savingLabel }}</span>
            </button>
          </div>
        </div>
      </fieldset>
    </div>
  </form>
</template>
