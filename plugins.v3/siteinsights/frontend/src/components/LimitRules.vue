<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { payload, type LimitRuleRefreshRequest } from '../model';
import { limitRules, siteMatches, type LimitRule } from './limitRules';

const props = withDefaults(
  defineProps<{
    embedded?: boolean;
    api?: {
      get(path: string): Promise<unknown>;
      post?(path: string, data: LimitRuleRefreshRequest): Promise<unknown>;
    };
    pluginId?: string;
    version?: string;
    sites?: { id?: string; name: string; icon?: string; url?: string }[];
  }>(),
  { embedded: false, api: undefined, pluginId: '', version: '', sites: () => [] },
);
const emit = defineEmits<{ more: [] }>();

type LimitSource = { title?: string; url?: string; quotes?: string[] };
type LimitFields = {
  box?: string;
  user?: string;
  vip?: string;
  limit72h?: string;
  upload?: string;
  home?: string;
  box_upload?: string;
  note?: string;
};
type LimitExtract = {
  site_id?: string;
  site_name?: string;
  domain?: string;
  verified_at?: string;
  sources?: LimitSource[];
  parsed?: LimitFields;
};
type DisplayRule = LimitRule & { auto: boolean; siteId?: string; icon?: string };
type RuleFilter = 'all' | 'black' | 'white' | 'auto';

const extracted = ref<LimitExtract[]>([]);
async function loadExtracted() {
  if (!props.api || !props.pluginId) {
    extracted.value = [];
    return;
  }
  try {
    const result = payload<{ entries?: LimitExtract[] }>(
      await props.api.get(`plugin/${props.pluginId}/limit-rules`),
    );
    extracted.value = result?.entries ?? [];
  } catch {
    extracted.value = [];
  }
}
onMounted(loadExtracted);
watch(() => [props.pluginId, props.version], loadExtracted);

const fieldMap: Record<string, keyof LimitFields> = {
  box: 'box',
  user: 'user',
  vip: 'vip',
  limit72h: 'limit72h',
  upload: 'upload',
  home: 'home',
  boxUpload: 'box_upload',
  note: 'note',
};
const extraKeys = ['box', 'user', 'vip', 'limit72h', 'upload', 'home', 'boxUpload', 'note'];
function hostOf(raw?: string) {
  if (!raw) return '';
  try {
    return new URL(raw).hostname.toLowerCase().replace(/^www\./, '');
  } catch {
    return '';
  }
}
const snapshotIcons = computed(() => {
  const byId = new Map<string, string>();
  const byName = new Map<string, string>();
  const byDomain = new Map<string, string>();
  for (const site of props.sites ?? []) {
    if (!site.icon) continue;
    if (site.id) byId.set(String(site.id), site.icon);
    const name = (site.name || '').trim().toLowerCase();
    if (name) byName.set(name, site.icon);
    const host = hostOf(site.url);
    if (host) byDomain.set(host, site.icon);
  }
  return { byId, byName, byDomain };
});
function iconFor(row: DisplayRule): string {
  const { byId, byName, byDomain } = snapshotIcons.value;
  if (row.siteId) {
    const icon = byId.get(String(row.siteId));
    if (icon) return icon;
  }
  const name = row.site.trim().toLowerCase();
  const direct = byName.get(name);
  if (direct) return direct;
  const match = siteMatches[row.site];
  for (const alias of match?.aliases ?? []) {
    const icon = byName.get(alias.toLowerCase());
    if (icon) return icon;
  }
  for (const domain of match?.domains ?? []) {
    const target = domain.toLowerCase();
    for (const [host, icon] of byDomain) {
      if (host === target || host.endsWith('.' + target)) return icon;
    }
  }
  return '';
}
const rows = computed<DisplayRule[]>(() => {
  const base: DisplayRule[] = limitRules.map((row) => ({ ...row, auto: false }));
  // 同一站点的自动识别条目（如重新添加站点留下的多个 id）按站名合并为一行。
  const extras = new Map<
    string,
    { site: string; siteId?: string; values: Record<string, string>; stamp: string }
  >();
  for (const entry of extracted.value) {
    const parsed = entry.parsed ?? {};
    const values: Record<string, string> = {};
    for (const [key, field] of Object.entries(fieldMap)) {
      values[key] = String(parsed[field] ?? '').trim();
    }
    if (!Object.values(values).some(Boolean)) continue;
    const domain = (entry.domain || '').toLowerCase().replace(/^www\./, '');
    const name = (entry.site_name || '').trim().toLowerCase();
    const target = base.find((row) => {
      const match = siteMatches[row.site];
      const domains = match?.domains ?? [];
      const aliases = [row.site, ...(match?.aliases ?? [])].map((item) => item.toLowerCase());
      return (
        (domain && domains.some((item) => domain === item || domain.endsWith('.' + item))) ||
        (name && aliases.includes(name))
      );
    });
    if (target) {
      if (entry.site_id && !target.siteId) target.siteId = entry.site_id;
      for (const [key, value] of Object.entries(values)) {
        if (!value) continue;
        const current = String(target[key as keyof LimitRule] ?? '');
        if (current === '—' || current === '') {
          (target as unknown as Record<string, unknown>)[key] = value;
          target.auto = true;
        }
      }
      continue;
    }
    const site = (entry.site_name || '').trim();
    if (!site) continue;
    const stamp = String(entry.verified_at ?? '');
    const current = extras.get(site.toLowerCase());
    if (!current) {
      extras.set(site.toLowerCase(), {
        site,
        siteId: entry.site_id || undefined,
        values: { ...values },
        stamp,
      });
      continue;
    }
    if (entry.site_id && (!current.siteId || stamp > current.stamp)) current.siteId = entry.site_id;
    const newer = stamp >= current.stamp;
    for (const key of extraKeys) {
      if (!values[key]) continue;
      if (newer || !current.values[key]) current.values[key] = values[key];
    }
    if (newer) current.stamp = stamp;
  }
  const extraRows: DisplayRule[] = [...extras.values()].map(({ site, siteId, values }) => ({
    site,
    siteId,
    box: values.box === '黑盒' || values.box === '白盒' ? values.box : '—',
    user: values.user || '—',
    vip: values.vip || '—',
    limit72h: values.limit72h || '—',
    upload: values.upload || '—',
    home: values.home || '—',
    boxUpload: values.boxUpload || '—',
    note: values.note || '—',
    auto: true,
  }));
  extraRows.sort((a, b) => a.site.localeCompare(b.site, 'zh-CN'));
  return [...base, ...extraRows].map((row) => ({ ...row, icon: iconFor(row) }));
});

const filters: { key: RuleFilter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'black', label: '黑盒' },
  { key: 'white', label: '白盒' },
  { key: 'auto', label: '自动识别' },
];
const ruleFields = [
  { key: 'limit72h', label: '72h 上传量限制' },
  { key: 'upload', label: '发种限速' },
  { key: 'home', label: '家宽发种计算上传' },
  { key: 'boxUpload', label: '盒子发种计算上传' },
] as const;

const filter = ref<RuleFilter>('all');
const query = ref('');
const selected = ref('');

const filteredRows = computed(() => {
  const keyword = query.value.trim().toLowerCase();
  return rows.value.filter((row) => {
    if (filter.value === 'black' && row.box !== '黑盒') return false;
    if (filter.value === 'white' && row.box !== '白盒') return false;
    if (filter.value === 'auto' && !row.auto) return false;
    if (!keyword) return true;
    return row.site.toLowerCase().includes(keyword) || row.note.toLowerCase().includes(keyword);
  });
});
watch(
  filteredRows,
  (list) => {
    const first = list[0];
    if (!first) return;
    if (!list.some((row) => row.site === selected.value)) selected.value = first.site;
  },
  { immediate: true },
);
const activeRow = computed<DisplayRule | null>(
  () =>
    filteredRows.value.find((row) => row.site === selected.value) ?? filteredRows.value[0] ?? null,
);

type MetricView = {
  num: string;
  unit: string;
  tone: '' | 'none' | 'free' | 'long';
  free?: boolean;
};
function metricView(value: string): MetricView {
  const v = (value || '').trim();
  if (!v || v === '—') return { num: '—', unit: '', tone: 'none' };
  if (v === '无限制') return { num: v, unit: '', tone: 'free' };
  if (v.includes('无限制')) return { num: v, unit: '', tone: 'long', free: true };
  // 「125 MiB/s」这类单值虽含 /，仍按大号数字展示；仅多值、括号说明或超长值改用小字号换行。
  const slashes = (v.match(/\//g) ?? []).length;
  if (v.length > 14 || /[()（）]/.test(v) || slashes > 1) return { num: v, unit: '', tone: 'long' };
  const match = v.match(/^([\d.]+)\s*(.*)$/);
  if (match) return { num: match[1] ?? v, unit: match[2] ?? '', tone: '' };
  // 非数字文案（如「NM及以上无限制」）同样按可换行文本展示，避免大字号单行被裁切。
  return { num: v, unit: '', tone: 'long' };
}
const activeMetrics = computed(() => {
  const row = activeRow.value;
  if (!row) return [];
  return [
    { key: 'user', label: '普通用户刷流限速', cool: 'teal', ...metricView(row.user) },
    { key: 'vip', label: 'VIP刷流限速', cool: 'purple', ...metricView(row.vip) },
  ];
});
const activeRules = computed(() => {
  const row = activeRow.value;
  if (!row) return [];
  return ruleFields.map((field) => {
    const value = String(row[field.key] ?? '').trim() || '—';
    return {
      ...field,
      value,
      free: value === '无限制',
      none: value === '—',
    };
  });
});

function select(row: DisplayRule) {
  selected.value = row.site;
}
function initial(name: string) {
  return Array.from(name.trim())[0]?.toUpperCase() ?? '?';
}
const failedIcons = ref<Record<string, boolean>>({});
function favIcon(row: DisplayRule) {
  const icon = row.icon || '';
  return icon && !failedIcons.value[row.site] ? icon : '';
}
function markIconFailed(site: string) {
  failedIcons.value = { ...failedIcons.value, [site]: true };
}
function favClass(name: string) {
  const index = rows.value.findIndex((row) => row.site === name);
  return `f${(index < 0 ? 0 : index) % 6}`;
}
function isActive(row: DisplayRule) {
  return activeRow.value?.site === row.site;
}
const refreshing = ref(false);
const refreshMessage = ref('');
async function refreshRule(row: DisplayRule | null) {
  if (!row || refreshing.value || !props.api?.post || !props.pluginId) return;
  refreshing.value = true;
  refreshMessage.value = '';
  try {
    const body: LimitRuleRefreshRequest = row.siteId ? { site_id: row.siteId } : { site: row.site };
    const result = payload<{ saved?: boolean; message?: string }>(
      await props.api.post(`plugin/${props.pluginId}/limit-rules/refresh`, body),
    );
    refreshMessage.value =
      result?.message || (result?.saved ? '已更新站点规则摘录。' : '刷新规则失败，请稍后重试。');
    if (result?.saved) await loadExtracted();
  } catch {
    refreshMessage.value = '刷新规则失败，请稍后重试。';
  } finally {
    refreshing.value = false;
  }
}
watch(
  () => selected.value,
  () => {
    refreshMessage.value = '';
  },
);
</script>
<template>
  <section :class="embedded ? 'limit-embedded' : 'si-card limit-card limit-rules'">
    <div v-if="!embedded" class="si-row limit-head">
      <h2 class="si-heading">站点限速规则</h2>
      <button type="button" @click="emit('more')">
        全部 {{ rows.length }} 站
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
      </button>
    </div>

    <!-- 桌面端：左侧站点索引 + 右侧规则详情 -->
    <div class="rule-desktop">
      <aside class="rule-rail" aria-label="站点限速规则索引">
        <label class="rule-search">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="11" cy="11" r="6.5" />
            <path d="m16 16 4 4" />
          </svg>
          <input
            v-model.trim="query"
            type="search"
            placeholder="搜索站点"
            aria-label="搜索限速规则站点"
          />
        </label>
        <div class="rule-filters" role="group" aria-label="筛选站点类型">
          <button
            v-for="item in filters"
            :key="item.key"
            type="button"
            class="filter"
            :class="{ active: filter === item.key }"
            :aria-pressed="filter === item.key"
            @click="filter = item.key"
          >
            {{ item.label }}
          </button>
        </div>
        <div v-if="filteredRows.length" class="rule-list">
          <button
            v-for="row in filteredRows"
            :key="row.site"
            type="button"
            class="rail-row"
            :class="{ active: isActive(row) }"
            :aria-pressed="isActive(row)"
            @click="select(row)"
          >
            <span class="rule-fav" :class="favClass(row.site)">
              <img
                v-if="favIcon(row)"
                :src="favIcon(row)"
                alt=""
                decoding="async"
                referrerpolicy="no-referrer"
                @error="markIconFailed(row.site)"
              />
              <template v-else>{{ initial(row.site) }}</template>
            </span>
            <b>{{ row.site }}</b>
            <span v-if="row.auto" class="tag-auto">自动</span>
            <small :class="{ 'is-free': row.user === '无限制' }" :title="row.user">{{
              row.user
            }}</small>
          </button>
        </div>
        <p v-else class="rule-empty">没有符合条件的站点</p>
      </aside>

      <section v-if="activeRow" class="rule-detail" aria-live="polite">
        <div class="detail-head">
          <span class="rule-fav big" :class="favClass(activeRow.site)">
            <img
              v-if="favIcon(activeRow)"
              :src="favIcon(activeRow)"
              alt=""
              decoding="async"
              referrerpolicy="no-referrer"
              @error="markIconFailed(activeRow.site)"
            />
            <template v-else>{{ initial(activeRow.site) }}</template>
          </span>
          <b>{{ activeRow.site }}</b>
          <span class="detail-tags">
            <span v-if="activeRow.box === '黑盒'" class="box-pill black"><i></i>黑盒</span>
            <span v-else-if="activeRow.box === '白盒'" class="box-pill white"><i></i>白盒</span>
            <span v-else class="cell-none">—</span>
            <span v-if="activeRow.auto" class="tag-auto">自动</span>
            <button
              v-if="api?.post"
              type="button"
              class="rule-refresh"
              :disabled="refreshing"
              :aria-label="`刷新${activeRow.site}规则`"
              @click="refreshRule(activeRow)"
            >
              {{ refreshing ? '刷新中…' : '刷新规则' }}
            </button>
          </span>
        </div>
        <p v-if="refreshMessage" role="status" class="rule-refresh-note si-muted">
          {{ refreshMessage }}
        </p>
        <div class="rule-metrics">
          <div
            v-for="metric in activeMetrics"
            :key="metric.key"
            class="rule-metric"
            :class="metric.cool"
          >
            <small><i></i>{{ metric.label }}</small>
            <strong
              :class="{
                'is-none': metric.tone === 'none',
                'is-free': metric.tone === 'free' || metric.free,
                'is-long': metric.tone === 'long',
              }"
              >{{ metric.num }}<span v-if="metric.unit">{{ metric.unit }}</span></strong
            >
          </div>
        </div>
        <div class="rule-grid">
          <div v-for="rule in activeRules" :key="rule.key" class="rule-tile">
            <small>{{ rule.label }}</small>
            <b :class="{ 'is-free': rule.free, 'is-none': rule.none }">{{ rule.value }}</b>
          </div>
        </div>
        <p class="rule-tip">
          限速值为单种上传速度上限；「无限制」表示该站未设刷流限速，具体以站点规则原文为准。
        </p>
        <div v-if="activeRow.note !== '—' && activeRow.note" class="rule-note">
          <b>备注</b><span>{{ activeRow.note }}</span>
        </div>
      </section>
      <p v-else class="rule-empty detail-empty">没有符合条件的站点</p>
    </div>

    <!-- 移动端：搜索筛选 + 手风琴列表 -->
    <div class="rule-mobile">
      <label class="rule-search">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <circle cx="11" cy="11" r="6.5" />
          <path d="m16 16 4 4" />
        </svg>
        <input
          v-model.trim="query"
          type="search"
          placeholder="搜索站点"
          aria-label="搜索限速规则站点"
        />
      </label>
      <div class="rule-filters" role="group" aria-label="筛选站点类型">
        <button
          v-for="item in filters"
          :key="item.key"
          type="button"
          class="filter"
          :class="{ active: filter === item.key }"
          :aria-pressed="filter === item.key"
          @click="filter = item.key"
        >
          {{ item.label }}
        </button>
      </div>
      <div v-if="filteredRows.length" class="m-list">
        <template v-for="row in filteredRows" :key="row.site">
          <article v-if="isActive(row)" class="m-card open">
            <div class="m-head">
              <span class="rule-fav" :class="favClass(row.site)">
                <img
                  v-if="favIcon(row)"
                  :src="favIcon(row)"
                  alt=""
                  decoding="async"
                  referrerpolicy="no-referrer"
                  @error="markIconFailed(row.site)"
                />
                <template v-else>{{ initial(row.site) }}</template>
              </span>
              <b>{{ row.site }}</b>
              <svg class="m-chev open" viewBox="0 0 24 24" aria-hidden="true">
                <path d="m9 6 6 6-6 6" />
              </svg>
            </div>
            <div class="m-tools">
              <span v-if="row.box === '黑盒'" class="box-pill black"><i></i>黑盒</span>
              <span v-else-if="row.box === '白盒'" class="box-pill white"><i></i>白盒</span>
              <span v-else class="cell-none">—</span>
              <span v-if="row.auto" class="tag-auto">自动</span>
              <button
                v-if="api?.post"
                type="button"
                class="rule-refresh"
                :disabled="refreshing"
                :aria-label="`刷新${row.site}规则`"
                @click="refreshRule(row)"
              >
                {{ refreshing ? '刷新中…' : '刷新规则' }}
              </button>
            </div>
            <p v-if="refreshMessage" role="status" class="rule-refresh-note si-muted">
              {{ refreshMessage }}
            </p>
            <div class="rule-metrics">
              <div
                v-for="metric in activeMetrics"
                :key="metric.key"
                class="rule-metric"
                :class="metric.cool"
              >
                <small><i></i>{{ metric.label }}</small>
                <strong
                  :class="{
                    'is-none': metric.tone === 'none',
                    'is-free': metric.tone === 'free' || metric.free,
                    'is-long': metric.tone === 'long',
                  }"
                  >{{ metric.num }}<span v-if="metric.unit">{{ metric.unit }}</span></strong
                >
              </div>
            </div>
            <div class="rule-grid">
              <div v-for="rule in activeRules" :key="rule.key" class="rule-tile">
                <small>{{ rule.label }}</small>
                <b :class="{ 'is-free': rule.free, 'is-none': rule.none }">{{ rule.value }}</b>
              </div>
            </div>
            <p v-if="row.note !== '—' && row.note" class="m-note"><b>备注</b>{{ row.note }}</p>
          </article>
          <button v-else type="button" class="m-card m-row" @click="select(row)">
            <span class="rule-fav" :class="favClass(row.site)">
              <img
                v-if="favIcon(row)"
                :src="favIcon(row)"
                alt=""
                decoding="async"
                referrerpolicy="no-referrer"
                @error="markIconFailed(row.site)"
              />
              <template v-else>{{ initial(row.site) }}</template>
            </span>
            <b>{{ row.site }}</b>
            <span class="m-meta">
              <span v-if="row.box === '黑盒'" class="box-pill black"><i></i>黑盒</span>
              <span v-else-if="row.box === '白盒'" class="box-pill white"><i></i>白盒</span>
              <span v-else class="cell-none">—</span>
              <small :class="{ 'is-free': row.user === '无限制' }">{{ row.user }}</small>
            </span>
            <svg class="m-chev" viewBox="0 0 24 24" aria-hidden="true">
              <path d="m9 6 6 6-6 6" />
            </svg>
          </button>
        </template>
      </div>
      <p v-else class="rule-empty">没有符合条件的站点</p>
    </div>

    <p class="si-muted limit-credit">
      借鉴 guyuan 大佬博客
      <a href="https://guyuan.de" target="_blank" rel="noopener noreferrer">https://guyuan.de</a>
      ，感谢大佬提供的数据。
    </p>
  </section>
</template>
<style scoped>
.limit-head {
  align-items: center;
  gap: 12px;
  margin-bottom: 10px;
}
.limit-head button {
  display: inline-flex;
  align-items: center;
  gap: 1px;
  flex: none;
  padding: 4px 2px;
  border-radius: 8px;
  color: var(--blue);
  font-size: 13px;
  font-weight: 550;
  line-height: 1.4;
}
.limit-head button svg {
  width: 15px;
  height: 15px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.9;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.limit-credit {
  margin: 10px 0 0;
  font-size: 12px;
}
.limit-credit a {
  color: var(--blue);
  text-decoration: underline;
  text-underline-offset: 2px;
}

/* 桌面端 */
.rule-desktop {
  display: grid;
  grid-template-columns: 256px minmax(0, 1fr);
  gap: 13px;
  align-items: start;
}
.rule-rail {
  display: flex;
  flex-direction: column;
  gap: 8px;
  height: 478px;
  min-width: 0;
  padding: 10px;
  border-radius: 16px;
  background: color-mix(in srgb, var(--track) 42%, transparent);
  border: 1px solid color-mix(in srgb, var(--sep) 70%, transparent);
}
.rule-search {
  display: flex;
  align-items: center;
  gap: 7px;
  height: 34px;
  padding: 0 11px;
  border-radius: 11px;
  background: color-mix(in srgb, var(--card) 66%, transparent);
  border: 1px solid color-mix(in srgb, var(--sep) 76%, var(--glass-line));
  box-shadow: inset 0 1px 0 #ffffffb8;
  color: var(--muted);
  min-width: 0;
  transition:
    border-color 0.16s,
    box-shadow 0.16s;
}
.rule-search:focus-within {
  border-color: color-mix(in srgb, var(--blue) 32%, var(--sep));
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--blue) 12%, transparent);
}
.rule-search svg {
  flex: none;
  width: 14px;
  height: 14px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linecap: round;
}
.rule-search input {
  flex: 1;
  min-width: 0;
  height: 100%;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
  appearance: none;
  color: var(--text);
  font-size: 12px;
}
.rule-search input::placeholder {
  color: var(--muted);
  opacity: 0.82;
}
.rule-filters {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
}
.filter {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 1;
  height: 25px;
  padding: 0 5px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--sep) 86%, transparent);
  background: color-mix(in srgb, var(--card) 48%, transparent);
  color: var(--muted);
  font-size: 11px;
  font-weight: 550;
  line-height: 1;
  white-space: nowrap;
  transition:
    color 0.16s,
    border-color 0.16s,
    background 0.16s;
}
.filter:hover {
  color: var(--text);
  border-color: color-mix(in srgb, var(--sep) 70%, var(--muted));
}
.filter.active {
  color: var(--blue);
  border-color: color-mix(in srgb, var(--blue) 25%, transparent);
  background: color-mix(in srgb, var(--blue) 9%, var(--card));
}
.rule-list {
  display: grid;
  gap: 1px;
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding-right: 2px;
  scrollbar-width: thin;
  scrollbar-color: color-mix(in srgb, var(--muted) 36%, transparent) transparent;
}
.rule-list::-webkit-scrollbar {
  width: 6px;
}
.rule-list::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: color-mix(in srgb, var(--muted) 32%, transparent);
}
.rail-row {
  position: relative;
  display: flex;
  align-items: center;
  gap: 7px;
  flex: none;
  width: 100%;
  min-width: 0;
  height: 36px;
  padding: 0 8px;
  border-radius: 10px;
  color: var(--text);
  text-align: left;
  transition: background 0.16s;
}
.rail-row:hover {
  background: color-mix(in srgb, var(--card) 46%, transparent);
}
.rail-row.active {
  background: color-mix(in srgb, var(--card) 82%, transparent);
  box-shadow:
    inset 0 1px 0 #ffffffc8,
    0 2px 8px #1d355010;
}
.rail-row.active::before {
  content: '';
  position: absolute;
  left: 0;
  top: 9px;
  bottom: 9px;
  width: 3px;
  border-radius: 999px;
  background: var(--teal);
}
.rule-fav {
  display: inline-grid;
  place-items: center;
  flex: none;
  width: 21px;
  height: 21px;
  border-radius: 6px;
  font-size: 10px;
  font-weight: 700;
  line-height: 1;
  overflow: hidden;
  box-shadow: inset 0 1px 0 #ffffffb8;
}
.rule-fav img {
  display: block;
  width: 100%;
  height: 100%;
  border-radius: inherit;
  object-fit: cover;
}
.rule-fav.f0 {
  color: #006d60;
  background: color-mix(in srgb, var(--teal) 13%, var(--card));
}
.rule-fav.f1 {
  color: #6a46a8;
  background: color-mix(in srgb, var(--purple) 14%, var(--card));
}
.rule-fav.f2 {
  color: #2f6fb5;
  background: #e3eefb;
}
.rule-fav.f3 {
  color: #0d7d92;
  background: #dff3f7;
}
.rule-fav.f4 {
  color: #1a7a55;
  background: #e0f3e7;
}
.rule-fav.f5 {
  color: #4b5c7a;
  background: #e8ecf4;
}
.rule-fav.big {
  width: 34px;
  height: 34px;
  border-radius: 11px;
  font-size: 14px;
}
.rail-row b {
  flex: 1;
  min-width: 0;
  font-size: 12.5px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tag-auto {
  display: inline-flex;
  align-items: center;
  flex: none;
  height: 16px;
  padding: 0 5px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--blue) 9%, transparent);
  color: var(--blue);
  font-size: 9.5px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
}
.rail-row small {
  flex: none;
  max-width: 58%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--muted);
  font-size: 10.5px;
  font-weight: 550;
}
.rail-row small.is-free {
  color: var(--green);
}
.rule-detail {
  display: flex;
  flex-direction: column;
  gap: 11px;
  min-width: 0;
  min-height: 478px;
  padding: 14px;
  border-radius: 16px;
  background: color-mix(in srgb, var(--card) 42%, transparent);
  border: 1px solid color-mix(in srgb, var(--sep) 66%, transparent);
}
.detail-head {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}
.detail-head b {
  font-size: 18px;
  font-weight: 680;
  letter-spacing: -0.01em;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.detail-tags {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: none;
  margin-left: auto;
}
.rule-refresh {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 24px;
  padding: 0 9px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--sep) 82%, transparent);
  background: color-mix(in srgb, var(--card) 56%, transparent);
  color: var(--muted);
  font-size: 11px;
  font-weight: 550;
  line-height: 1;
  white-space: nowrap;
  transition:
    color 0.16s,
    border-color 0.16s;
}
.rule-refresh:not(:disabled):hover {
  color: var(--blue);
  border-color: color-mix(in srgb, var(--blue) 28%, var(--sep));
}
.rule-refresh:disabled {
  opacity: 0.6;
}
.rule-refresh-note {
  margin: -4px 0 0;
  font-size: 11.5px;
  line-height: 1.5;
}
.box-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex: none;
  height: 23px;
  padding: 0 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
}
.box-pill i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex: none;
}
.box-pill.black {
  color: var(--text);
  background: color-mix(in srgb, var(--text) 6.5%, transparent);
  border: 1px solid color-mix(in srgb, var(--text) 11%, transparent);
}
.box-pill.black i {
  background: var(--text);
}
.box-pill.white {
  color: var(--muted);
  background: color-mix(in srgb, var(--card) 70%, transparent);
  border: 1px solid color-mix(in srgb, var(--sep) 86%, transparent);
}
.box-pill.white i {
  box-shadow: inset 0 0 0 1.5px color-mix(in srgb, var(--muted) 78%, transparent);
}
.cell-none {
  color: var(--muted);
  opacity: 0.42;
}
.rule-metrics {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.rule-metric {
  --cool: var(--teal);
  position: relative;
  overflow: hidden;
  min-width: 0;
  padding: 11px 13px;
  border-radius: 14px;
  color: var(--text);
  background: radial-gradient(
      125% 170% at 100% 0%,
      color-mix(in srgb, var(--cool) 16%, transparent),
      transparent 58%
    ),
    linear-gradient(
      122deg,
      color-mix(in srgb, var(--card) 84%, transparent),
      color-mix(in srgb, var(--card) 58%, transparent)
    );
  border: 1px solid color-mix(in srgb, var(--cool) 17%, var(--glass-line));
  box-shadow:
    inset 0 1px 0 var(--glass-glint),
    0 4px 14px color-mix(in srgb, var(--cool) 6%, transparent);
}
.rule-metric.purple {
  --cool: var(--purple);
}
.rule-metric small {
  display: flex;
  align-items: center;
  gap: 5px;
  color: var(--muted);
  font-size: 11px;
  line-height: 1.4;
}
.rule-metric small i {
  flex: none;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--cool);
}
.rule-metric strong {
  display: flex;
  align-items: baseline;
  gap: 4px;
  min-width: 0;
  margin-top: 5px;
  font-size: 24px;
  font-weight: 700;
  line-height: 1.2;
  letter-spacing: -0.02em;
  white-space: nowrap;
}
.rule-metric strong span {
  color: var(--muted);
  font-size: 11.5px;
  font-weight: 550;
  letter-spacing: 0;
}
.rule-metric strong.is-free {
  color: var(--green);
  font-size: 21px;
}
.rule-metric strong.is-none {
  color: var(--muted);
  opacity: 0.42;
  font-weight: 500;
}
.rule-metric strong.is-long {
  display: block;
  font-size: 13px;
  font-weight: 650;
  line-height: 1.4;
  letter-spacing: 0;
  white-space: normal;
  overflow-wrap: anywhere;
}
.rule-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.rule-tile {
  min-width: 0;
  padding: 8px 10px;
  border-radius: 11px;
  background: color-mix(in srgb, var(--card) 46%, transparent);
  border: 1px solid color-mix(in srgb, var(--sep) 58%, transparent);
}
.rule-tile small {
  display: block;
  color: var(--muted);
  font-size: 10.5px;
  line-height: 1.4;
}
.rule-tile b {
  display: block;
  margin-top: 2px;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.45;
  overflow-wrap: anywhere;
}
.rule-tile b.is-free {
  color: var(--green);
}
.rule-tile b.is-none {
  color: var(--muted);
  opacity: 0.42;
  font-weight: 500;
}
.rule-tip {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 0;
  color: var(--muted);
  font-size: 11.5px;
  line-height: 1.6;
}
.rule-tip::before {
  content: 'i';
  flex: none;
  display: grid;
  place-items: center;
  width: 15px;
  height: 15px;
  margin-top: 1px;
  border-radius: 50%;
  background: color-mix(in srgb, var(--teal) 12%, transparent);
  color: var(--blue);
  font-size: 9.5px;
  font-weight: 700;
}
.rule-note {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-top: auto;
  padding: 9px 11px;
  border-radius: 12px;
  background: color-mix(in srgb, var(--teal) 5%, color-mix(in srgb, var(--card) 50%, transparent));
  border: 1px solid color-mix(in srgb, var(--teal) 13%, var(--glass-line));
  color: var(--muted);
  font-size: 12px;
  line-height: 1.6;
}
.rule-note b {
  flex: none;
  color: var(--blue);
  font-weight: 600;
}
.rule-empty {
  margin: 0;
  padding: 4px 2px;
  color: var(--muted);
  font-size: 12.5px;
  line-height: 1.6;
}
.detail-empty {
  padding: 16px;
}

/* 移动端（默认隐藏，容器变窄时切换手风琴） */
.rule-mobile {
  display: none;
}
.m-chev {
  flex: none;
  width: 14px;
  height: 14px;
  fill: none;
  stroke: var(--muted);
  stroke-width: 1.9;
  stroke-linecap: round;
  stroke-linejoin: round;
}
@container insights (max-width: 640px) {
  .rule-desktop {
    display: none;
  }
  .rule-mobile {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .rule-mobile .rule-search {
    width: 100%;
    margin-bottom: 7px;
  }
  .rule-mobile .rule-filters {
    flex-wrap: nowrap;
    gap: 6px;
    margin: 0 -2px 9px;
    padding: 2px;
    overflow-x: auto;
    scrollbar-width: none;
  }
  .rule-mobile .rule-filters::-webkit-scrollbar {
    display: none;
  }
  .rule-mobile .filter {
    flex: none;
    height: 28px;
    padding: 0 10px;
    font-size: 12px;
  }
  .m-list {
    display: grid;
    gap: 7px;
    max-height: 492px;
    overflow-y: auto;
    padding-right: 2px;
    scrollbar-width: thin;
    scrollbar-color: color-mix(in srgb, var(--muted) 36%, transparent) transparent;
  }
  .m-list::-webkit-scrollbar {
    width: 6px;
  }
  .m-list::-webkit-scrollbar-thumb {
    border-radius: 999px;
    background: color-mix(in srgb, var(--muted) 32%, transparent);
  }
  .m-card {
    min-width: 0;
    border-radius: 15px;
    background: color-mix(in srgb, var(--card) 52%, transparent);
    border: 1px solid color-mix(in srgb, var(--sep) 66%, transparent);
    overflow: hidden;
  }
  .m-row {
    display: grid;
    grid-template-columns: 23px minmax(0, 1fr) 14px;
    grid-template-areas:
      'fav name chev'
      'meta meta meta';
    align-items: center;
    column-gap: 7px;
    row-gap: 5px;
    width: 100%;
    min-height: 46px;
    padding: 7px 10px;
    color: var(--text);
    text-align: left;
  }
  .m-row .rule-fav {
    grid-area: fav;
    width: 23px;
    height: 23px;
    border-radius: 7px;
    font-size: 10.5px;
  }
  .m-row b {
    grid-area: name;
    min-width: 0;
    font-size: 13px;
    font-weight: 650;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .m-row .m-meta {
    grid-area: meta;
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 4px 7px;
    min-width: 0;
  }
  .m-row .m-chev {
    grid-area: chev;
  }
  .m-row small {
    flex: 0 1 auto;
    min-width: 0;
    max-width: 100%;
    color: var(--muted);
    font-size: 11px;
    line-height: 1.35;
    white-space: normal;
    overflow-wrap: anywhere;
  }
  .m-row small.is-free {
    color: var(--green);
    font-weight: 600;
  }
  .m-card.open {
    padding: 11px;
    background: radial-gradient(
        120% 110% at 100% 0%,
        color-mix(in srgb, var(--teal) 10%, transparent),
        transparent 55%
      ),
      color-mix(in srgb, var(--card) 62%, transparent);
    border-color: color-mix(in srgb, var(--teal) 17%, var(--glass-line));
    box-shadow: inset 0 1px 0 #ffffffb8;
  }
  .m-head {
    display: flex;
    align-items: center;
    gap: 7px;
    margin-bottom: 6px;
    min-width: 0;
  }
  .m-head .rule-fav {
    width: 26px;
    height: 26px;
    border-radius: 8px;
    font-size: 11.5px;
  }
  .m-head b {
    font-size: 14px;
    font-weight: 650;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    flex: 1;
    min-width: 0;
  }
  .m-tools {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
    margin: 0 0 9px;
    min-width: 0;
  }
  .m-tools .rule-refresh {
    height: 24px;
    margin-left: auto;
    padding: 0 9px;
    font-size: 10.5px;
  }
  .m-card.open .rule-refresh-note {
    margin: -3px 0 8px;
  }
  .m-chev.open {
    transform: rotate(90deg);
  }
  .m-card.open .rule-metrics {
    gap: 7px;
    margin-bottom: 8px;
  }
  .m-card.open .rule-metric {
    display: flex;
    flex-direction: column;
    padding: 8px 10px;
    border-radius: 12px;
  }
  .m-card.open .rule-metric small {
    align-items: flex-start;
    min-height: 27px;
    font-size: 10px;
    line-height: 1.35;
  }
  .m-card.open .rule-metric small i {
    margin-top: 4px;
  }
  .m-card.open .rule-metric strong {
    gap: 3px;
    margin-top: auto;
    padding-top: 2px;
    font-size: 18px;
    letter-spacing: -0.015em;
  }
  .m-card.open .rule-metric strong span {
    font-size: 10px;
  }
  .m-card.open .rule-metric strong.is-free {
    font-size: 16px;
  }
  .m-card.open .rule-metric strong.is-long {
    font-size: 11.5px;
  }
  .m-card.open .rule-grid {
    gap: 7px 9px;
  }
  .m-card.open .rule-tile {
    padding: 0;
    border: 0;
    border-radius: 0;
    background: transparent;
  }
  .m-card.open .rule-tile small {
    font-size: 10px;
  }
  .m-card.open .rule-tile b {
    margin-top: 1px;
    font-size: 12px;
  }
  .rule-mobile .rule-tip {
    display: none;
  }
  .m-note {
    margin: 9px 0 0;
    padding-top: 8px;
    border-top: 1px dashed color-mix(in srgb, var(--sep) 84%, transparent);
    color: var(--muted);
    font-size: 11.5px;
    line-height: 1.6;
  }
  .m-note b {
    margin-right: 5px;
    color: var(--blue);
    font-weight: 600;
  }
}
@media (prefers-reduced-motion: reduce) {
  .filter,
  .rail-row,
  .rule-search,
  .m-chev.open {
    transition: none;
  }
}
</style>
