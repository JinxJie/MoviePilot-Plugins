<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import { computed, provide, ref, watch } from 'vue';
import {
  type Host,
  type Config,
  type Tile,
  type Entry,
  settings,
  payload,
  labels,
  periodLabel,
} from '../model';
import RetentionSettings from './RetentionSettings.vue';
import { resolveTheme, useHostEnvironment } from '../hostEnv';
import '../styles.css';
const props = defineProps<
  Host & {
    initialConfig?: Partial<Config>;
    initialTab?: string;
    embedded?: boolean;
    saving?: boolean;
  }
>();
const emit = defineEmits<{ save: [config: Config]; close: [] }>();
const { host } = useHostEnvironment(() => props.hostSdk);
const form = ref(settings(props.initialConfig));
const theme = computed(() => resolveTheme(form.value.theme, host.value.theme));
provide('si-theme', theme);
const cronError = ref('');
const intervalError = ref('');
const diagnoseError = ref('');
const retryError = ref('');
const validating = ref(false);
const retentionSettings = ref<InstanceType<typeof RetentionSettings>>();
const directory = ref<Entry[]>([]),
  error = ref(false);
watch(
  () => [props.pluginId, props.initialConfig] as const,
  async ([id, cfg], _, cleanup) => {
    let obsolete = false;
    cleanup(() => {
      obsolete = true;
    });
    form.value = settings(cfg);
    intervalError.value = '';
    retryError.value = '';
    error.value = false;
    directory.value = [];
    try {
      const response = payload<{ sites: Entry[] }>(await props.api.get(`plugin/${id}/directory`));
      if (!obsolete) directory.value = response.sites;
    } catch {
      if (!obsolete) error.value = true;
    }
  },
  { immediate: true },
);
const byId = computed(() => new Map(directory.value.map((s) => [s.id, s])));
const sorted = computed(() => {
  const ids = byId.value;
  return [...new Set([...form.value.order, ...ids.keys()])].filter((id) => ids.has(id));
});
function move<T>(items: T[], index: number) {
  const result = [...items];
  result.splice(index - 1, 0, ...result.splice(index, 1));
  return result;
}
async function submit() {
  if (validating.value || props.saving) return;
  const current = form.value;
  const cron = current.cron.trim().replace(/\s+/g, ' ');
  cronError.value = '';
  intervalError.value = '';
  diagnoseError.value = '';
  retryError.value = '';
  const retryKeyword = current.signin_retry_keyword.trim();
  try {
    if (retryKeyword) new RegExp(retryKeyword);
    retryError.value = '';
  } catch {
    retryError.value = '重试关键词不是有效的正则表达式。';
    return;
  }
  if (
    !Number.isInteger(current.refresh_interval_minutes) ||
    current.refresh_interval_minutes < 1 ||
    current.refresh_interval_minutes > 1440
  ) {
    intervalError.value = '自动刷新间隔请填写 1 至 1440 的整数。';
    return;
  }
  if (
    current.diagnose_enabled &&
    (!Number.isInteger(current.diagnose_interval_minutes) ||
      current.diagnose_interval_minutes < 1 ||
      current.diagnose_interval_minutes > 1440)
  ) {
    diagnoseError.value = '健康检查间隔请填写 1 至 1440 的整数。';
    return;
  }
  if (current.enabled && current.notify) {
    validating.value = true;
    try {
      const path = `plugin/${props.pluginId}/check-cron?cron=${encodeURIComponent(cron)}`;
      const check = payload<{ valid: boolean }>(await props.api.get(path));
      if (form.value !== current || current.cron.trim().replace(/\s+/g, ' ') !== cron) return;
      if (!check?.valid) {
        cronError.value = '定时表达式无效，请检查分钟、小时、日、月和星期。';
        return;
      }
    } catch {
      if (form.value === current) cronError.value = '暂时无法校验定时表达式，请稍后重试。';
      return;
    } finally {
      validating.value = false;
    }
  }
  const retention = retentionSettings.value?.collect();
  if (!retention) return;
  const next = settings({ ...current, cron, ...retention });
  for (const [key, val] of Object.entries(next.ratios))
    if (typeof val !== 'number') delete next.ratios[key];
  emit('save', next);
}
const thresholds = {
  min_ratio: '最低分享率',
  stale_hours: '过期时间（小时）',
  drop_percent: '做种骤降（%）',
  idle_days: '上传无增长（天）',
};
const options = {
  enabled: '启用定时任务',
  notify: '发送通知',
  daily: '每日统计',
  weekly: '每周一汇报上周',
  monthly: '每月首日汇报上月',
  warn: '异常提醒',
  warn_unread: '关注未读消息',
};
const tiles = Object.keys(labels) as Tile[];
const tabs = ['外观与显示', '统计范围', '站点保号', '自动签到', '统计报告', '异常阈值'] as const;
type SettingsTab = (typeof tabs)[number];
function resolveTab(value?: string): SettingsTab {
  return tabs.includes(value as SettingsTab) ? (value as SettingsTab) : '外观与显示';
}
const tab = ref<SettingsTab>(resolveTab(props.initialTab));
watch(
  () => props.initialTab,
  (value) => {
    tab.value = resolveTab(value);
  },
);

function toggleSigninAll(key: 'signin_sites' | 'signin_login_sites', event: Event) {
  const checked = (event.target as HTMLInputElement).checked;
  form.value[key] = checked ? ['all'] : [];
}
function toggleSigninSite(key: 'signin_sites' | 'signin_login_sites', id: string, event: Event) {
  const checked = (event.target as HTMLInputElement).checked;
  const current = form.value[key].filter((item) => item !== 'all');
  form.value[key] = checked
    ? [...new Set([...current, id])]
    : current.filter((item) => item !== id);
}
</script>
<template>
  <div
    :class="embedded ? 'si-form' : 'si-root si-standalone'"
    :data-host="host.isShell ? 'app' : 'web'"
    :data-theme="theme"
  >
    <form class="si-main si-settings" @submit.prevent="submit">
      <header class="si-settings-head">
        <strong>设置</strong>
        <nav class="si-segment" aria-label="设置分页">
          <button
            v-for="item in tabs"
            :key="item"
            type="button"
            :aria-pressed="tab === item"
            @click="tab = item"
          >
            {{ item }}
          </button>
        </nav>
        <button type="button" class="si-settings-close" :disabled="saving" @click="emit('close')">
          取消
        </button>
      </header>
      <section v-show="tab === '外观与显示'" data-settings-tab="appearance" class="si-card">
        <h2 class="si-heading">外观与显示</h2>
        <label class="si-line"
          >外观<select v-model="form.theme">
            <option value="auto">跟随系统</option>
            <option value="light">浅色</option>
            <option value="dark">深色</option>
          </select></label
        >
        <label class="si-line"
          >默认周期<select v-model="form.days">
            <option v-for="d in [1, 7, 30, 365]" :key="d" :value="d">{{ periodLabel(d) }}</option>
          </select></label
        >
        <label class="si-line"
          >站点视图<select v-model="form.view">
            <option value="cards">卡片</option>
            <option value="list">列表</option>
          </select></label
        >
        <label class="si-line"
          >隐藏用户名<input v-model="form.hide_username" type="checkbox"
        /></label>
        <label class="si-line">隐私模式<input v-model="form.privacy" type="checkbox" /></label>
        <details>
          <summary>首页指标 · {{ form.metrics.length }} 项</summary>
          <div
            v-for="(k, i) in [...form.metrics, ...tiles.filter((t) => !form.metrics.includes(t))]"
            :key="k"
            class="si-line"
          >
            <label
              ><input
                v-model="form.metrics"
                :disabled="form.metrics.length === 1 && form.metrics.includes(k)"
                type="checkbox"
                :value="k"
              />
              {{ labels[k] }}</label
            ><button
              v-if="i > 0 && i < form.metrics.length"
              type="button"
              @click="form.metrics = move(form.metrics, i)"
            >
              上移
            </button>
          </div>
        </details>
      </section>
      <section v-show="tab === '统计范围'" data-settings-tab="scope" class="si-card">
        <h2 class="si-heading">统计范围</h2>
        <p class="si-muted">可逐站排除、分组和调整顺序。单站分享率留空时沿用全局设置。</p>
        <label class="si-line"
          >自动刷新间隔（分钟）<input
            v-model.number="form.refresh_interval_minutes"
            name="refresh_interval_minutes"
            type="number"
            min="1"
            max="1440"
            required
        /></label>
        <p class="si-muted">
          后台定时刷新站点数据的间隔，默认 60
          分钟；插件启用后按该间隔自动刷新（与定时报告开关无关），手动刷新不受限制。
        </p>
        <p v-if="intervalError" role="alert" class="si-neg">{{ intervalError }}</p>
        <label class="si-line"
          >使用系统代理<input
            v-model="form.use_system_proxy"
            name="use_system_proxy"
            type="checkbox"
        /></label>
        <p class="si-muted">
          默认关闭；开启后插件的站点页面与 API 请求统一使用 MoviePilot
          系统代理。关闭时仅在站点管理中为该站点启用代理时使用系统代理。
        </p>
        <p v-if="error" role="alert">站点列表读取失败，原有范围将保留。</p>
        <details v-for="(id, i) in sorted" :key="id">
          <summary>
            <SiteIcon v-if="!form.privacy && byId.has(id)" :site="byId.get(id)!" small />
            {{ form.privacy ? `站点 ${i + 1}` : byId.get(id)?.name }} ·
            {{ form.excluded.includes(id) ? '已排除' : '统计中' }}
          </summary>
          <label class="si-line"
            >排除该站<input v-model="form.excluded" type="checkbox" :value="id" /></label
          ><label v-if="!form.privacy" class="si-line"
            >分组<input
              v-model.trim="form.groups[id]"
              type="text"
              maxlength="24"
              placeholder="未分组" /></label
          ><label class="si-line"
            >最低分享率<input
              v-model.number="form.ratios[id]"
              type="number"
              step="0.01"
              min="0"
              placeholder="默认" /></label
          ><button v-if="i" type="button" @click="form.order = move(sorted, i)">上移一位</button>
        </details>
      </section>
      <div v-show="tab === '站点保号'" data-settings-tab="retention">
        <RetentionSettings
          ref="retentionSettings"
          :config="form"
          :sites="sorted.map((id) => byId.get(id)!)"
          :failed="error"
        />
      </div>
      <section v-show="tab === '自动签到'" data-settings-tab="signin" class="si-card">
        <h2 class="si-heading">自动签到</h2>
        <p class="si-muted">
          自动执行站点签到或模拟登录。每天首次全量执行，其余任务仅重试未确认登录或命中重试关键词的站点。
        </p>
        <label class="si-line"
          >启用自动签到<input v-model="form.signin_enabled" name="signin_enabled" type="checkbox"
        /></label>
        <label class="si-line"
          >发送签到通知<input v-model="form.signin_notify" name="signin_notify" type="checkbox"
        /></label>
        <label class="si-line"
          >执行周期<input
            v-model.trim="form.signin_cron"
            name="signin_cron"
            type="text"
            autocomplete="off"
            maxlength="160"
            placeholder="留空随机，或 2.3/9-23、0 9 * * *"
        /></label>
        <p class="si-muted">
          支持 5 位 cron 表达式、间隔小时（如 2.3/9-23 表示 9–23 点之间每 2.3
          小时执行一次）；留空时每天 9–23 点随机执行 2 次。
        </p>
        <label class="si-line"
          >队列数量<input
            v-model.number="form.signin_queue_cnt"
            name="signin_queue_cnt"
            type="number"
            min="1"
            max="20"
            required
        /></label>
        <label class="si-line"
          >重试关键词<input
            v-model.trim="form.signin_retry_keyword"
            name="signin_retry_keyword"
            type="text"
            maxlength="80"
            placeholder="错误|失败"
            :aria-invalid="!!retryError"
            @input="retryError = ''"
        /></label>
        <p v-if="retryError" role="alert" class="si-neg">{{ retryError }}</p>
        <label class="si-line"
          >自动优选阈值<input
            v-model.number="form.signin_auto_cf"
            name="signin_auto_cf"
            type="number"
            min="0"
            max="100"
        /></label>
        <p class="si-muted">
          自动优选：0 关闭；命中重试关键词的站点数达到阈值时发送 Cloudflare IP
          优选事件（需安装对应插件）。
        </p>
        <div class="si-signin-config">
          <h3>签到站点</h3>
          <label class="si-line"
            ><input
              type="checkbox"
              :checked="form.signin_sites.includes('all')"
              @change="toggleSigninAll('signin_sites', $event)"
            />全部站点（自动包含后续新增站点）</label
          >
          <div
            class="si-signin-site-grid"
            :class="{ 'si-signin-site-disabled': form.signin_sites.includes('all') }"
          >
            <label v-for="id in sorted" :key="id"
              ><input
                type="checkbox"
                :checked="form.signin_sites.includes('all') || form.signin_sites.includes(id)"
                :disabled="form.signin_sites.includes('all')"
                @change="toggleSigninSite('signin_sites', id, $event)"
              />{{ byId.get(id)?.name || id }}</label
            >
          </div>
        </div>
        <div class="si-signin-config">
          <h3>模拟登录站点</h3>
          <label class="si-line"
            ><input
              type="checkbox"
              :checked="form.signin_login_sites.includes('all')"
              @change="toggleSigninAll('signin_login_sites', $event)"
            />全部站点（自动包含后续新增站点）</label
          >
          <div
            class="si-signin-site-grid"
            :class="{ 'si-signin-site-disabled': form.signin_login_sites.includes('all') }"
          >
            <label v-for="id in sorted" :key="id"
              ><input
                type="checkbox"
                :checked="
                  form.signin_login_sites.includes('all') || form.signin_login_sites.includes(id)
                "
                :disabled="form.signin_login_sites.includes('all')"
                @change="toggleSigninSite('signin_login_sites', id, $event)"
              />{{ byId.get(id)?.name || id }}</label
            >
          </div>
        </div>
        <p class="si-muted">若同时启用旧版 AutoSignIn 插件，请关闭其中一个，避免重复签到。</p>
      </section>
      <section v-show="tab === '统计报告'" data-settings-tab="reports" class="si-card">
        <h2 class="si-heading">统计报告</h2>
        <p class="si-muted">定时任务和发送通知仅控制统计报告，不影响保号提醒。</p>
        <label v-for="(label, k) in options" :key="k" class="si-line"
          >{{ label }}<input v-model="form[k]" type="checkbox"
        /></label>
        <label class="si-line"
          >定时表达式<input
            v-model="form.cron"
            type="text"
            name="cron"
            autocomplete="off"
            maxlength="160"
            placeholder="0 */12 * * *"
            :required="form.enabled && form.notify"
            :aria-invalid="!!cronError"
            @input="cronError = ''"
        /></label>
        <p class="si-muted">分 时 日 月 星期 · 默认每 12 小时发送一次（00:00、12:00）</p>
        <p v-if="form.weekly || form.monthly" class="si-muted">
          周报仅在周一触发，月报仅在每月首日触发。请让表达式覆盖对应日期。
        </p>
        <p v-if="cronError" role="alert" class="si-neg">{{ cronError }}</p>
        <label class="si-line"
          >排行数量<input v-model.number="form.top_n" required type="number" min="1" max="20"
        /></label>
        <p class="si-muted">通知渠道跟随 MoviePilot 的「插件」消息设置。</p>
        <div class="si-diagnose-config">
          <h3>系统健康检查</h3>
          <label class="si-line"
            >自动健康检查<input
              v-model="form.diagnose_enabled"
              name="diagnose_enabled"
              type="checkbox"
          /></label>
          <label class="si-line"
            >检查间隔（分钟）<input
              v-model.number="form.diagnose_interval_minutes"
              name="diagnose_interval_minutes"
              type="number"
              min="1"
              max="1440"
              step="1"
              required
              :disabled="!form.diagnose_enabled"
              @input="diagnoseError = ''"
          /></label>
          <label class="si-line"
            >异常时发送通知<input
              v-model="form.diagnose_notify"
              name="diagnose_notify"
              type="checkbox"
              :disabled="!form.diagnose_enabled"
          /></label>
          <p class="si-muted">
            启用后默认每 60 分钟自动检查宿主模块与常用网络服务连通性，可手动填写 1 至 1440
            分钟；仅在发现异常时发送通知。
          </p>
          <p v-if="diagnoseError" role="alert" class="si-neg">{{ diagnoseError }}</p>
        </div>
      </section>
      <section v-show="tab === '异常阈值'" data-settings-tab="thresholds" class="si-card">
        <h2 class="si-heading">异常阈值</h2>
        <p class="si-muted">设为 0 关闭对应检查</p>
        <label v-for="(label, k) in thresholds" :key="k" class="si-line"
          >{{ label
          }}<input
            v-model.number="form[k]"
            required
            type="number"
            min="0"
            :max="k === 'drop_percent' ? 100 : undefined"
            :step="k === 'min_ratio' ? 0.01 : 1"
        /></label>
      </section>
      <button type="submit" class="si-save" :disabled="saving || validating">
        {{ validating ? '正在校验…' : saving ? '正在保存…' : '保存设置' }}
      </button>
    </form>
  </div>
</template>
<style scoped>
.si-settings {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.si-settings-head {
  position: sticky;
  top: var(--si-top);
  z-index: 6;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 12px;
  padding: 12px;
  border-radius: 18px;
  background: var(--card);
  border: 1px solid var(--sep);
}
.si-settings-head strong {
  font-size: 18px;
}
.si-settings-head .si-segment {
  max-width: none;
  overflow-x: auto;
  scrollbar-width: none;
}
.si-settings-head .si-segment::-webkit-scrollbar {
  display: none;
}
.si-settings-head .si-segment button {
  flex: none;
  white-space: nowrap;
  padding-inline: 10px;
  font-size: 13px;
}
.si-settings-close {
  justify-self: end;
}
[data-settings-tab] {
  min-width: 0;
}
.si-signin-config {
  margin-top: 14px;
}
.si-signin-config h3 {
  margin: 0 0 6px;
  font-size: 14px;
  font-weight: 650;
}
.si-signin-site-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 6px 10px;
  max-height: 220px;
  overflow: auto;
  margin-top: 8px;
  padding: 10px;
  border: 1px solid var(--sep);
  border-radius: 12px;
  background: var(--track);
}
.si-signin-site-grid label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  min-width: 0;
  cursor: pointer;
}
.si-signin-site-grid label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.si-signin-site-grid input[type='checkbox'] {
  flex: none;
  appearance: auto;
  width: 15px;
  height: 15px;
  margin: 0;
  border-radius: 3px;
  background: transparent;
  accent-color: var(--blue);
  cursor: pointer;
}
.si-signin-site-grid input[type='checkbox']::before {
  display: none;
}
.si-signin-site-grid input[type='checkbox']:checked {
  background: transparent;
}
.si-signin-site-disabled {
  opacity: 0.55;
}
@container insights (max-width: 770px) {
  .si-settings-head {
    grid-template-columns: minmax(0, 1fr) auto;
  }
  .si-settings-head nav {
    grid-row: 2;
    grid-column: 1/-1;
  }
}
@container insights (max-width: 500px) {
  .si-settings-head .si-segment {
    flex-wrap: wrap;
    overflow-x: visible;
    justify-content: flex-start;
  }
}
</style>
