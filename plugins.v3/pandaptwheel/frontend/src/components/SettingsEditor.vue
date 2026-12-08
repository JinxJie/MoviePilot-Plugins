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
const emit = defineEmits<{ save: [config: PluginConfig]; reload: [] }>();
const draft = ref<PluginConfig>(cloneConfig(props.initialConfig));
const initialConfig = computed(() => cloneConfig(props.initialConfig));
const localError = ref('');
const isDirty = computed(() => JSON.stringify(draft.value) !== JSON.stringify(initialConfig.value));
const batchOptions = [
  { label: '单抽', value: 1 },
  { label: '10 连抽', value: 10 },
  { label: '20 连抽', value: 20 },
  { label: '50 连抽', value: 50 },
  { label: '100 连抽', value: 100 },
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

// 一次连抽计入本轮 batch 次；上限小于批量时该批根本发不出去。
const batchConflict = computed(() => {
  const batch = Number(draft.value.batch_size) || 1;
  const max = Number(draft.value.max_count) || 0;
  return batch > 1 && max > 0 && max < batch ? { batch, max } : null;
});
const batchNote = ref('');

watch(
  () => draft.value.batch_size,
  (value) => {
    const batch = Number(value) || 1;
    const max = Number(draft.value.max_count) || 0;
    if (batch > 1 && max > 0 && max < batch) {
      // 用户切换到连抽时同步上限并明确告知，不静默改写。
      draft.value.max_count = batch;
      batchNote.value = `一次连抽计 ${batch} 次，已把「每轮最多抽取次数」同步为 ${batch} 次。`;
    } else {
      batchNote.value = '';
    }
  },
);

function fixBatchConflict(): void {
  const conflict = batchConflict.value;
  if (!conflict) return;
  draft.value.max_count = conflict.batch;
  batchNote.value = `已把「每轮最多抽取次数」调整为 ${conflict.batch} 次。`;
}

function validate(): string {
  if ((integer('interval') ?? 0) < 1) return '抽奖间隔必须是大于等于 1 的整数秒。';
  for (const [name, label] of [
    ['max_count', '每轮抽奖上限'],
    ['reserve_beans', '保留魔力'],
    ['notify_interval', '状态播报间隔'],
  ] as const) {
    const value = integer(name);
    if (value === null || value < 0) return `${label}必须是大于等于 0 的整数。`;
  }
  if (![1, 10, 20, 50, 100].includes(integer('batch_size') ?? 0))
    return '请选择有效的单次抽奖批量。';
  if (batchConflict.value)
    return `每轮最多抽取次数（${batchConflict.value.max}）不能小于单次批量（${batchConflict.value.batch}），否则一批都发不出去。`;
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
    max_count: integer('max_count') ?? 0,
    reserve_beans: integer('reserve_beans') ?? 0,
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
        <span class="section-kicker">PANDA PREFERENCES</span>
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
                ? '魔力模式：持续抽取至余额保护线或手动停止。'
                : Number(draft.max_count || 0) > 0
                  ? `每轮最多 ${Number(draft.max_count).toLocaleString('zh-CN')} 抽`
                  : '每轮抽数不限'
            }}
          </p>
          <p>
            每批 {{ Number(draft.batch_size || 1) }} 抽；保留
            {{ Number(draft.reserve_beans || 0).toLocaleString('zh-CN') }} 魔力。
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
              <label for="pandaptwheel-cron">定时表达式</label
              ><input
                id="pandaptwheel-cron"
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
                <span class="section-kicker">02 · PANDAPT</span>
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
                ><small>关闭时读取 MoviePilot 站点管理中的 pandapt.net 凭据</small></span
              >
              <input
                v-model="manualCookie"
                type="checkbox"
                role="switch"
                aria-label="手动填写 Cookie"
              /><span class="switch" />
            </label>
            <div v-if="manualCookie" class="form-field config-field config-wide">
              <label for="pandaptwheel-cookie">pandapt.net Cookie</label>
              <textarea
                id="pandaptwheel-cookie"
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
            <strong>pandapt.net</strong
            ><span v-if="manualCookie"
              >当前使用手动填写的 Cookie 访问站点；失效后需回到这里更新。</span
            ><span v-else
              >当前从 MoviePilot 站点管理读取 pandapt.net 凭据；页面不暴露凭据内容。</span
            ><a href="https://pandapt.net" target="_blank" rel="noreferrer"
              >打开站点 <Icon name="external"
            /></a>
          </div>
          <div class="rules-grid">
            <div><strong>VIP 转换奖励</strong><span>50,000 魔力</span></div>
            <div><strong>改名卡叠加</strong><span>不可叠加</span></div>
            <div><strong>彩虹卡叠加</strong><span>可叠加</span></div>
          </div>
        </section>

        <section id="settings-lottery" class="panel settings-card config-section">
          <div class="section-heading">
            <div class="config-section-title">
              <span class="config-section-icon success"><Icon name="sparkle" /></span>
              <div>
                <span class="section-kicker">03 · WHEEL STRATEGY</span>
                <h2>抽奖策略</h2>
                <p>批量、次数上限与魔力保护</p>
              </div>
            </div>
            <span class="config-section-count">10 项设置</span>
          </div>
          <div class="config-grid">
            <div class="form-field config-field">
              <label for="pandaptwheel-interval">抽奖间隔（秒）</label
              ><input
                id="pandaptwheel-interval"
                v-model.number="draft.interval"
                type="number"
                min="1"
                step="1"
                required
              /><small>两次抽奖请求之间的间隔。</small>
            </div>
            <div class="form-field config-field">
              <label for="pandaptwheel-batch">单次批量</label
              ><select id="pandaptwheel-batch" v-model.number="draft.batch_size">
                <option v-for="option in batchOptions" :key="option.value" :value="option.value">
                  {{ option.label }}
                </option></select
              ><small>{{ batchNote || '一次连抽计为该档位的抽数，会计入每轮上限。' }}</small>
            </div>
            <div class="form-field config-field" :class="{ 'is-inactive': draft.gambler_mode }">
              <label for="pandaptwheel-max-count">每轮最多抽取次数</label
              ><input
                id="pandaptwheel-max-count"
                v-model.number="draft.max_count"
                type="number"
                min="0"
                step="1"
                :disabled="Boolean(draft.gambler_mode)"
              /><small>0 表示不设上限；魔力模式忽略该上限。</small>
              <div v-if="batchConflict" class="batch-conflict" role="alert">
                上限 {{ batchConflict.max }} 小于批量
                {{ batchConflict.batch }}，保存与启动都会被拒绝。
                <button type="button" @click="fixBatchConflict">
                  一键改为 {{ batchConflict.batch }} 次
                </button>
              </div>
            </div>
            <div class="form-field config-field">
              <label for="pandaptwheel-reserve">保留魔力</label
              ><input
                id="pandaptwheel-reserve"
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
                ><strong>魔力模式</strong
                ><small>忽略次数上限和大奖止损，直到余额保护或手动停止</small></span
              ><input v-model="draft.gambler_mode" type="checkbox" role="switch" /><span
                class="switch"
            /></label>
            <div class="form-field config-field">
              <label for="pandaptwheel-notify-interval">状态播报间隔</label
              ><input
                id="pandaptwheel-notify-interval"
                v-model.number="draft.notify_interval"
                type="number"
                min="0"
                step="1"
              /><small>每 N 抽播报一次，0 关闭。</small>
            </div>
            <div class="form-field config-field">
              <label for="pandaptwheel-keywords">大奖关键词</label
              ><input
                id="pandaptwheel-keywords"
                v-model="draft.big_prize_keywords"
                type="text"
              /><small>多个关键词用逗号分隔。</small>
            </div>
            <label class="setting-row config-switch config-wide" for="pandaptwheel-clean-mail">
              <span
                ><strong>清理中奖站内信</strong
                ><small id="pandaptwheel-clean-mail-help"
                  >默认关闭。开启后仅在轮次收尾清理主题精确为「幸运大转盘 中奖通知」的站内信，
                  不删除其他信件；当前待确认或历史未知结果未经核对时保留。
                  清理失败不影响抽奖与统计，配置重载或服务关闭不清信。</small
                ></span
              >
              <input
                id="pandaptwheel-clean-mail"
                v-model="draft.clean_mail"
                type="checkbox"
                role="switch"
                aria-label="清理中奖站内信"
                aria-describedby="pandaptwheel-clean-mail-help"
              /><span class="switch" />
            </label>
            <label
              class="setting-row config-switch config-wide"
              for="pandaptwheel-confirm-unknown-mail"
            >
              <span
                ><strong>已在站点核对所有未知抽奖结果</strong
                ><small id="pandaptwheel-confirm-unknown-mail-help"
                  >默认关闭。仅在你已人工核对站点上的所有未知抽奖结果后勾选并保存；
                  一次性确认由后端消费后复位，不补记抽奖或收益统计。</small
                ></span
              >
              <input
                id="pandaptwheel-confirm-unknown-mail"
                v-model="draft.confirm_unknown_mail"
                type="checkbox"
                role="switch"
                aria-label="已在站点核对所有未知抽奖结果"
                aria-describedby="pandaptwheel-confirm-unknown-mail-help"
              /><span class="switch" />
            </label>
          </div>
          <div class="config-alert warning">
            <Icon name="info" />
            <p>启动前会展示已知的单抽费用及本次批量预估。实际消耗以站点返回结果为准。</p>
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
