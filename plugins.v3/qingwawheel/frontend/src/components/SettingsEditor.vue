<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Icon from './Icon.vue';
import { cloneConfig } from '../lib/api';
import type { PluginConfig, SiteWheelRules } from '../types';

const props = withDefaults(
  defineProps<{
    initialConfig?: PluginConfig;
    mode?: 'emit' | 'standalone';
    loading?: boolean;
    saving?: boolean;
    feedback?: string;
    error?: string;
    savingLabel?: string;
    rules?: SiteWheelRules;
    costPerDraw?: number | null;
  }>(),
  {
    initialConfig: () => ({}),
    mode: 'standalone',
    loading: false,
    saving: false,
    feedback: '',
    error: '',
    savingLabel: '保存配置',
    rules: () => ({
      vip_conversion_bonus: 250_000,
      badge_conversion_bonus: 100_000,
      rename_stacks: false,
      rainbow_stacks: true,
    }),
    costPerDraw: 2500,
  },
);
const emit = defineEmits<{ save: [config: PluginConfig]; reload: [] }>();
const draft = ref<PluginConfig>(cloneConfig(props.initialConfig));
const initialConfig = computed(() => cloneConfig(props.initialConfig));
const localError = ref('');
const isDirty = computed(() => JSON.stringify(draft.value) !== JSON.stringify(initialConfig.value));
const batchOptions = [
  { label: '单抽', value: 1 },
  { label: '5 连抽', value: 5 },
  { label: '10 连抽', value: 10 },
];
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
  },
  { deep: true },
);

function integer(
  name: 'interval' | 'max_count' | 'reserve_beans' | 'notify_interval' | 'batch_size',
) {
  const value = Number(draft.value[name]);
  return Number.isFinite(value) && Number.isInteger(value) ? value : null;
}

function normalizeCookie(raw: unknown): string {
  return String(raw ?? '')
    .trim()
    .replace(/^cookie\s*:\s*/i, '')
    .replace(/\s*(?:\r?\n)+\s*/g, '; ')
    .replace(/;\s*;+/g, ';')
    .replace(/;\s*$/, '')
    .trim();
}

const manualCookie = computed({
  get: () => Boolean(draft.value.cookie_source === 'manual'),
  set: (value) => {
    draft.value.cookie_source = value ? 'manual' : 'site';
    if (!value) draft.value.cookie = '';
  },
});
// 上限小于所选连抽时，后端无法兑现批量；默认自动同步上限，避免静默降级成单抽。
const batchLimitConflict = computed(() => {
  if (draft.value.gambler_mode) return false;
  const maxCount = Number(draft.value.max_count);
  const batchSize = Number(draft.value.batch_size);
  return (
    Number.isFinite(maxCount) &&
    Number.isFinite(batchSize) &&
    maxCount > 0 &&
    batchSize > 1 &&
    maxCount < batchSize
  );
});
const autoRaiseTip = ref('');

// 用户主动选择批量时，把每轮上限同步为该批量：一次“5 连抽”就是本轮抽 5 次。
// 这样不会出现“选了 5/10 连抽却只抽 1 次”，用户仍可随后手动调高上限做多批连抽。
function handleBatchChange(): void {
  const batchSize = Number(draft.value.batch_size);
  if (draft.value.gambler_mode || ![1, 5, 10].includes(batchSize)) {
    autoRaiseTip.value = '';
    return;
  }
  if (Number(draft.value.max_count) !== batchSize) {
    draft.value.max_count = batchSize;
    autoRaiseTip.value = `已将每轮上限同步为 ${batchSize} 抽，本轮执行一次该批量；需要多批可再调高上限。`;
  } else {
    autoRaiseTip.value = '';
  }
}

function alignLimit(): void {
  const batchSize = Number(draft.value.batch_size);
  draft.value.max_count = batchSize;
  autoRaiseTip.value = `已将每轮上限改为 ${batchSize} 抽。`;
  localError.value = '';
}

function validate(): string {
  if ((integer('interval') ?? 0) < 1) return '抽奖间隔必须是大于等于 1 的整数秒。';
  for (const [name, label] of [
    ['max_count', '每轮抽奖上限'],
    ['reserve_beans', '保留蝌蚪'],
    ['notify_interval', '状态播报间隔'],
  ] as const) {
    const value = integer(name);
    if (value === null || value < 0) return `${label}必须是大于等于 0 的整数。`;
  }
  if (![1, 5, 10].includes(integer('batch_size') ?? 0)) return '请选择有效的单次抽奖批量。';
  if (batchLimitConflict.value) {
    return `每轮上限 ${integer('max_count')} 抽小于所选 ${integer('batch_size')} 连抽，请提高上限或改回单抽。`;
  }
  if (manualCookie.value && !normalizeCookie(draft.value.cookie))
    return '选择手动填写时必须填写有效 Cookie。';
  const cron = String(draft.value.cron ?? '').trim();
  if (cron && cron.split(/\s+/).length !== 5) return '定时表达式应为空或包含 5 段 Cron 字段。';
  return '';
}

function save(event: Event) {
  event.preventDefault();
  if (props.loading || props.saving) return;
  localError.value = validate();
  if (localError.value) return;
  emit('save', {
    enabled: Boolean(draft.value.enabled),
    cron: String(draft.value.cron ?? '').trim(),
    interval: integer('interval') ?? 8,
    max_count: integer('max_count') ?? 1,
    reserve_beans: integer('reserve_beans') ?? 2500,
    notify: Boolean(draft.value.notify),
    notify_interval: integer('notify_interval') ?? 0,
    grand_stop: Boolean(draft.value.grand_stop),
    gambler_mode: Boolean(draft.value.gambler_mode),
    big_prize_keywords: String(draft.value.big_prize_keywords ?? '').trim(),
    onlyonce: Boolean(draft.value.onlyonce),
    stop_current: Boolean(draft.value.stop_current),
    batch_size: integer('batch_size') ?? 1,
    cookie_source: manualCookie.value ? 'manual' : 'site',
    cookie: manualCookie.value ? normalizeCookie(draft.value.cookie) : '',
    clean_mail: Boolean(draft.value.clean_mail),
    confirm_unknown_mail: Boolean(draft.value.confirm_unknown_mail),
  });
}

function resetLocal() {
  localError.value = '';
  draft.value = cloneConfig(props.initialConfig);
}

function applyCronPreset(event: Event) {
  const value = (event.target as HTMLSelectElement).value;
  if (value) draft.value.cron = value;
}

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
        <span class="section-kicker">青蛙 PREFERENCES</span>
        <h2>幸运策略</h2>
        <a href="#settings-basic" @click.prevent="scrollToGroup('settings-basic')">01　任务计划</a>
        <a href="#settings-site" @click.prevent="scrollToGroup('settings-site')">02　站点与凭据</a>
        <a href="#settings-lottery" @click.prevent="scrollToGroup('settings-lottery')"
          >03　抽奖策略</a
        >
        <div class="settings-summary">
          <span>当前策略</span>
          <p>
            {{
              draft.gambler_mode
                ? '持续抽奖：持续抽取至余额保护线或手动停止。'
                : `每轮最多 ${Number(draft.max_count || 0).toLocaleString('zh-CN')} 抽`
            }}
          </p>
          <p>
            每批 {{ Number(draft.batch_size || 1) }} 抽；保留
            {{ Number(draft.reserve_beans || 0).toLocaleString('zh-CN') }} 蝌蚪。
          </p>
        </div>
        <p class="settings-memory-note">
          Cookie 可选站点管理或手动填写。<br />手动值只保存在本插件配置，不会写入日志与工作台。
        </p>
      </aside>

      <fieldset
        class="settings-sections"
        :disabled="loading || saving"
        :aria-busy="loading || saving"
        aria-label="幸运转盘设置"
      >
        <section id="settings-basic" class="panel settings-card config-section">
          <div class="section-heading">
            <div class="config-section-title">
              <span class="config-section-icon"><Icon name="settings" /></span>
              <div>
                <span class="section-kicker">01 · SCHEDULE</span>
                <h2>任务计划</h2>
                <p>自动运行和任务通知</p>
              </div>
            </div>
            <span class="config-section-count">5 项设置</span>
          </div>
          <div class="config-grid">
            <label class="setting-row config-switch"
              ><span><strong>启用插件</strong><small>根据 Cron 计划自动运行</small></span
              ><input v-model="draft.enabled" type="checkbox" role="switch" /><span class="switch"
            /></label>
            <label class="setting-row config-switch"
              ><span><strong>开启通知</strong><small>任务结果与中奖事件推送</small></span
              ><input v-model="draft.notify" type="checkbox" role="switch" /><span class="switch"
            /></label>
            <label class="setting-row config-switch"
              ><span><strong>立即运行一次</strong><small>保存后触发一次并由后端复位</small></span
              ><input v-model="draft.onlyonce" type="checkbox" role="switch" /><span class="switch"
            /></label>
            <label class="setting-row config-switch"
              ><span
                ><strong>停止当前抽奖</strong><small>保存后请求结束当前轮并由后端复位</small></span
              ><input v-model="draft.stop_current" type="checkbox" role="switch" /><span
                class="switch"
            /></label>
            <div class="form-field config-field config-wide">
              <label for="qingwawheel-cron">定时表达式</label
              ><input
                id="qingwawheel-cron"
                v-model="draft.cron"
                type="text"
                spellcheck="false"
                placeholder="5 0 * * *"
              /><small>留空时使用后端默认计划。</small>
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
                <span class="section-kicker">02 · QINGWAPT</span>
                <h2>站点与凭据</h2>
                <p>Cookie 来源二选一，规则与站点一致</p>
              </div>
            </div>
            <span class="config-section-count">2 项设置</span>
          </div>
          <div class="config-grid">
            <label class="setting-row config-switch config-wide">
              <span
                ><strong>手动填写 Cookie</strong
                ><small>关闭时读取 MoviePilot 站点管理中的 www.qingwapt.com 凭据</small></span
              >
              <input
                v-model="manualCookie"
                type="checkbox"
                role="switch"
                aria-label="手动填写 Cookie"
              /><span class="switch" />
            </label>
            <div v-if="manualCookie" class="form-field config-field config-wide">
              <label for="qingwawheel-cookie">www.qingwapt.com Cookie</label>
              <textarea
                id="qingwawheel-cookie"
                v-model="draft.cookie"
                rows="3"
                autocomplete="off"
                spellcheck="false"
                placeholder="可直接粘贴整段 Cookie 请求头，例如 uid=1; pass=..."
              />
              <small>仅保存在本插件配置；工作台快照与日志不会输出该值。</small>
            </div>
          </div>
          <div class="site-rule-card">
            <strong>www.qingwapt.com</strong
            ><span v-if="manualCookie"
              >当前使用手动填写的 Cookie 访问站点；失效后需回到这里更新。</span
            ><span v-else
              >当前从 MoviePilot 站点管理读取 www.qingwapt.com 凭据；页面不暴露凭据内容。</span
            ><a href="https://www.qingwapt.com" target="_blank" rel="noreferrer"
              >打开站点 <Icon name="external"
            /></a>
          </div>
          <div class="rules-grid">
            <div>
              <strong>VIP 转换奖励</strong
              ><span>{{ rules.vip_conversion_bonus.toLocaleString('zh-CN') }} 蝌蚪</span>
            </div>
            <div>
              <strong>徽章转换奖励</strong
              ><span>{{ rules.badge_conversion_bonus.toLocaleString('zh-CN') }} 蝌蚪</span>
            </div>
            <div>
              <strong>当前单抽费用</strong
              ><span>{{
                costPerDraw === null ? '暂不可用' : `${costPerDraw.toLocaleString('zh-CN')} 蝌蚪`
              }}</span>
            </div>
          </div>
        </section>

        <section id="settings-lottery" class="panel settings-card config-section">
          <div class="section-heading">
            <div class="config-section-title">
              <span class="config-section-icon success"><Icon name="sparkle" /></span>
              <div>
                <span class="section-kicker">03 · WHEEL STRATEGY</span>
                <h2>抽奖策略</h2>
                <p>批量、次数上限与蝌蚪保护</p>
              </div>
            </div>
            <span class="config-section-count">10 项设置</span>
          </div>
          <div class="config-grid">
            <div class="form-field config-field">
              <label for="qingwawheel-interval">抽奖间隔（秒）</label
              ><input
                id="qingwawheel-interval"
                v-model.number="draft.interval"
                type="number"
                min="1"
                step="1"
                required
              /><small>两次抽奖请求之间的间隔。</small>
            </div>
            <div class="form-field config-field">
              <label for="qingwawheel-batch">单次批量</label
              ><select
                id="qingwawheel-batch"
                v-model.number="draft.batch_size"
                @change="handleBatchChange"
              >
                <option v-for="option in batchOptions" :key="option.value" :value="option.value">
                  {{ option.label }}
                </option></select
              ><small>仅支持单抽、5 连抽、10 连抽；选择连抽会自动同步每轮上限。</small>
            </div>
            <div class="form-field config-field" :class="{ 'is-inactive': draft.gambler_mode }">
              <label for="qingwawheel-max-count">每轮最多抽取次数</label
              ><input
                id="qingwawheel-max-count"
                v-model.number="draft.max_count"
                type="number"
                min="0"
                step="1"
                :disabled="Boolean(draft.gambler_mode)"
              /><small>0 表示不设上限；持续抽奖忽略该上限。</small>
            </div>
            <p v-if="batchLimitConflict" class="settings-inline-warning config-wide" role="alert">
              每轮上限 {{ Number(draft.max_count) }} 抽小于所选
              {{ Number(draft.batch_size) }} 连抽，启动会被拒绝（不会静默降级成单抽）。
              <button class="text-link" type="button" @click="alignLimit">
                将上限改为 {{ Number(draft.batch_size) }} 抽
              </button>
            </p>
            <p v-else-if="autoRaiseTip" class="settings-inline-tip config-wide" role="status">
              {{ autoRaiseTip }}
            </p>
            <div class="form-field config-field">
              <label for="qingwawheel-reserve">保留蝌蚪</label
              ><input
                id="qingwawheel-reserve"
                v-model.number="draft.reserve_beans"
                type="number"
                min="0"
                step="1"
              /><small>余额达到保护线后停止继续抽取。</small>
            </div>
            <label class="setting-row config-switch"
              ><span><strong>大奖止损</strong><small>命中大奖或关键词后停止本轮</small></span
              ><input v-model="draft.grand_stop" type="checkbox" role="switch" /><span
                class="switch"
            /></label>
            <label class="setting-row config-switch config-warning"
              ><span
                ><strong>持续抽奖</strong
                ><small>忽略次数上限和大奖止损，直到余额保护或手动停止</small></span
              ><input v-model="draft.gambler_mode" type="checkbox" role="switch" /><span
                class="switch"
            /></label>
            <div class="form-field config-field">
              <label for="qingwawheel-notify-interval">状态播报间隔</label
              ><input
                id="qingwawheel-notify-interval"
                v-model.number="draft.notify_interval"
                type="number"
                min="0"
                step="1"
              /><small>每 N 抽播报一次，0 关闭。</small>
            </div>
            <div class="form-field config-field">
              <label for="qingwawheel-keywords">大奖关键词</label
              ><input
                id="qingwawheel-keywords"
                v-model="draft.big_prize_keywords"
                type="text"
              /><small>多个关键词用逗号分隔。</small>
            </div>
            <label class="setting-row config-switch config-wide" for="qingwawheel-clean-mail">
              <span
                ><strong>清理中奖站内信</strong
                ><small id="qingwawheel-clean-mail-help"
                  >默认关闭。开启后仅在轮次收尾清理主题精确为「幸运大转盘 中奖通知」的站内信，
                  不删除其他信件；当前待确认或历史未知结果未经核对时保留。
                  清理失败不影响抽奖与统计，配置重载或服务关闭不清信。</small
                ></span
              >
              <input
                id="qingwawheel-clean-mail"
                v-model="draft.clean_mail"
                type="checkbox"
                role="switch"
                aria-label="清理中奖站内信"
                aria-describedby="qingwawheel-clean-mail-help"
              /><span class="switch" />
            </label>
            <label
              class="setting-row config-switch config-wide"
              for="qingwawheel-confirm-unknown-mail"
            >
              <span
                ><strong>已在站点核对所有未知抽奖结果</strong
                ><small id="qingwawheel-confirm-unknown-mail-help"
                  >默认关闭。仅在你已人工核对站点上的所有未知抽奖结果后勾选并保存；
                  一次性确认由后端消费后复位，不补记抽奖或收益统计。</small
                ></span
              >
              <input
                id="qingwawheel-confirm-unknown-mail"
                v-model="draft.confirm_unknown_mail"
                type="checkbox"
                role="switch"
                aria-label="已在站点核对所有未知抽奖结果"
                aria-describedby="qingwawheel-confirm-unknown-mail-help"
              /><span class="switch" />
            </label>
          </div>
          <div class="config-alert warning">
            <Icon name="info" />
            <p>
              默认单抽 2,500 蝌蚪，费用随站点更新。VIP
              与徽章转换仅在响应明确确认后计入收益，未确认时不按理论价值入账。
            </p>
          </div>
        </section>

        <div class="settings-savebar">
          <div class="save-feedback" aria-live="polite">
            <span v-if="localError" class="feedback-error">{{ localError }}</span
            ><span v-else-if="error" class="feedback-error">{{ error }}</span
            ><span v-else>{{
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
              重新读取</button
            ><button
              class="button button-secondary"
              type="button"
              :disabled="loading || saving || !isDirty"
              @click="resetLocal"
            >
              撤销修改</button
            ><button class="button button-primary" type="submit" :disabled="loading || saving">
              <Icon name="check" /><span>{{ saving ? '正在保存…' : savingLabel }}</span>
            </button>
          </div>
        </div>
      </fieldset>
    </div>
  </form>
</template>
