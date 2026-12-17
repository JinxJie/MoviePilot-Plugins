<script setup lang="ts">
import DialogShell from './DialogShell.vue';
import { computed, onMounted, ref } from 'vue';
import { type LevelEntry, type LevelInfo, type Site, fmt, payload } from '../model';

const GAP_LABELS: Record<string, string> = {
  weeks: '注册时长',
  upload: '上传量',
  download: '下载量',
  seeding_size: '做种体积',
  seeding: '做种数',
  seeding_time: '做种时间',
  average_seeding_time: '平均做种时间',
  ratio: '分享率',
  required_upload: '所需上传量',
  seed_points: '做种积分',
  bonus: '魔力值',
  bonus_per_hour: '每小时魔力',
  uploads: '发布数',
  leeching: '下载中数量',
  snatches: '完成数',
  posts: '帖子数',
  adoptions: '认领数',
  hnr_unsatisfied: '未满足 H&R',
};

const props = defineProps<{
  api: { get(path: string): Promise<unknown> };
  pluginId: string;
  site: Site;
  today: string;
}>();
const emit = defineEmits<{ close: [] }>();
const loading = ref(false);
const error = ref('');
const info = ref<LevelInfo | null>(null);
const opened = ref<number[]>([]);

type MetricRow = {
  key: string;
  label: string;
  actual: string;
  required: string;
  pct: number;
  state: 'ok' | 'bad' | 'unknown';
};

const latest = computed(() => props.site.history.at(-1));
const progress = computed(() => info.value?.progress ?? null);

function gapText(key: string, value: number | string | null) {
  if (value === 'unknown' || value == null) return '未知';
  if (typeof value !== 'number') return String(value);
  if (key === 'weeks') return `${value} 周`;
  if (key === 'ratio') return value.toFixed(2);
  if (['upload', 'download', 'seeding_size', 'required_upload'].includes(key)) return fmt(value);
  if (key === 'seeding_time' || key === 'average_seeding_time')
    return `${(value / 86400).toFixed(1)} 天`;
  return value.toLocaleString('zh-CN', { maximumFractionDigits: 1 });
}
function gapList(gaps: Record<string, number | string | null>) {
  return Object.entries(gaps).map(
    ([key, value]) => `${GAP_LABELS[key] ?? key} ${gapText(key, value)}`,
  );
}
const levels = computed(() => info.value?.levels ?? []);
const currentIndex = computed(() => info.value?.current_index ?? null);
const nextIndex = computed(() => {
  const current = currentIndex.value;
  return current != null && current + 1 < levels.value.length ? current + 1 : null;
});
const currentLevel = computed(() =>
  currentIndex.value != null ? levels.value[currentIndex.value]?.name : info.value?.current_level,
);
const shown = computed(() => {
  const rows = levels.value.map((level, index) => ({ level, index }));
  const visible =
    currentIndex.value == null ? rows : rows.filter((row) => row.index >= currentIndex.value!);
  return visible.reverse();
});
const sourceLink = computed(() => {
  const raw = info.value?.source_url ?? '';
  try {
    const url = new URL(raw);
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : '';
  } catch {
    return '';
  }
});

function registeredDays() {
  const joined = Date.parse(props.site.joined?.slice(0, 10) ?? '');
  const today = Date.parse(props.today);
  if (!Number.isFinite(joined) || !Number.isFinite(today) || today < joined) return null;
  return Math.round((today - joined) / 86400000);
}
function weeksText(value: number | null) {
  if (value == null) return '—';
  const days = Math.floor(value * 7 + 1e-6);
  const weeks = Math.floor(days / 7);
  const rest = days % 7;
  return rest ? `${weeks}周${rest}天` : `${weeks}周`;
}
function pointsText(value: number | null) {
  return value == null ? '—' : value.toLocaleString('zh-CN', { maximumFractionDigits: 1 });
}
function ratioRequired(value: number | null) {
  return value == null ? '—' : String(Number(value));
}
function stateTag(index: number) {
  if (index === currentIndex.value) return '当前';
  if (index === nextIndex.value) return '下一个';
  return '未解锁';
}
function isOpen(index: number) {
  return opened.value.includes(index);
}
function toggle(index: number) {
  opened.value = isOpen(index)
    ? opened.value.filter((item) => item !== index)
    : [...opened.value, index];
}
function summary(level: LevelEntry) {
  const parts: string[] = [];
  if (level.weeks != null) parts.push(`${level.weeks}周`);
  if (level.upload != null) parts.push(`↑${fmt(level.upload)}`);
  if (level.download != null) parts.push(`↓${fmt(level.download)}`);
  if (level.ratio != null) parts.push(`分享率 ${ratioRequired(level.ratio)}`);
  if (level.seed_points != null) parts.push(`做种积分 ${pointsText(level.seed_points)}`);
  return parts.join(' · ');
}
function metric(
  key: string,
  label: string,
  actual: number | null,
  required: number,
  actualText: string,
  requiredText: string,
): MetricRow {
  if (actual == null || !Number.isFinite(actual)) {
    return { key, label, actual: actualText, required: requiredText, pct: 0, state: 'unknown' };
  }
  const ok = required > 0 ? actual >= required : true;
  const pct = required > 0 ? Math.max(0, Math.min(100, (actual / required) * 100)) : 100;
  return { key, label, actual: actualText, required: requiredText, pct, state: ok ? 'ok' : 'bad' };
}
function rowsFor(level: LevelEntry): MetricRow[] {
  const rows: MetricRow[] = [];
  const days = registeredDays();
  const weeks = days == null ? null : days / 7;
  if (level.weeks != null) {
    rows.push(
      metric('weeks', '注册时长', weeks, level.weeks, weeksText(weeks), weeksText(level.weeks)),
    );
  }
  if (level.upload != null) {
    const actual = latest.value?.upload ?? null;
    rows.push(metric('upload', '上传量', actual, level.upload, fmt(actual), fmt(level.upload)));
  }
  if (level.download != null) {
    const actual = latest.value?.download ?? null;
    rows.push(
      metric('download', '下载量', actual, level.download, fmt(actual), fmt(level.download)),
    );
  }
  if (level.ratio != null) {
    const actual = latest.value?.ratio ?? null;
    rows.push(
      metric(
        'ratio',
        '分享率',
        actual,
        level.ratio,
        actual == null ? '—' : fmt(actual, 'ratio'),
        ratioRequired(level.ratio),
      ),
    );
  }
  if (level.seed_points != null) {
    const actual = info.value?.seed_points ?? null;
    rows.push(
      metric(
        'seed_points',
        '做种积分',
        actual,
        level.seed_points,
        pointsText(actual),
        pointsText(level.seed_points),
      ),
    );
  }
  return rows;
}
function privilegeTitle(index: number) {
  if (index === currentIndex.value) return '已享权利';
  if (index === nextIndex.value) return '即将获得新权限';
  return '等级权益';
}

async function load(refresh = false) {
  if (loading.value) return;
  loading.value = true;
  error.value = '';
  try {
    const path = `plugin/${props.pluginId}/level?site_id=${encodeURIComponent(props.site.id)}${refresh ? '&refresh=true' : ''}`;
    info.value = payload<LevelInfo>(await props.api.get(path));
    const defaults = [info.value?.current_index, nextIndex.value].filter(
      (value): value is number => value != null,
    );
    opened.value = [...new Set(defaults)];
  } catch {
    error.value = '读取等级信息失败，请稍后重试。';
  } finally {
    loading.value = false;
  }
}
onMounted(() => load());
</script>
<template>
  <DialogShell
    :title="`等级信息 · ${props.site.name}`"
    close-label="关闭等级信息"
    @close="emit('close')"
  >
    <template #subtitle>{{ currentLevel ? `当前等级 ${currentLevel}` : '站点等级信息' }}</template>
    <template #badge>
      <span v-if="currentLevel" class="si-level-badge">{{ currentLevel }}</span>
    </template>
    <div v-if="loading && !info" class="si-empty" role="status">正在读取等级信息…</div>
    <div v-else-if="error" class="si-empty" role="alert">
      {{ error }}
      <button type="button" class="si-level-retry" @click="load(true)">重试</button>
    </div>
    <template v-else-if="info">
      <div v-if="!info.parsed" class="si-level-fallback">
        <p class="si-muted">
          {{ info.message || '未能解析本站等级规则，请查看站点原文。' }}
        </p>
        <p>
          当前等级 <b>{{ info.current_level || props.site.level || '—' }}</b>
        </p>
        <p v-if="sourceLink">
          <a :href="sourceLink" target="_blank" rel="noopener noreferrer">查看站点等级规则原文</a>
        </p>
        <p v-else-if="!info.message" class="si-muted">
          未找到本站等级规则页，可在站点内查看等级说明。
        </p>
      </div>
      <template v-else>
        <div v-if="progress" class="si-level-progress">
          <b>下一等级 · {{ progress.next_level || '—' }}</b>
          <p v-if="progress.met" class="si-pos">已满足下一等级条件</p>
          <template v-else>
            <ul v-if="gapList(progress.unmet).length" class="si-level-gaps">
              <li v-for="item in gapList(progress.unmet)" :key="item">{{ item }}</li>
            </ul>
            <div
              v-for="(gaps, index) in progress.alternative_unmet"
              :key="index"
              class="si-level-alternative"
            >
              <span>方案 {{ index + 1 }}</span>
              <span>{{ gapList(gaps).join('；') }}</span>
            </div>
            <p v-if="progress.estimated_days != null" class="si-estimate">
              预计还需约 {{ progress.estimated_days }} 天（按当前每小时收益估算）
            </p>
          </template>
          <p v-if="progress.message" class="si-muted">{{ progress.message }}</p>
        </div>
        <div class="si-level-list">
          <article
            v-for="{ level, index } in shown"
            :key="index"
            class="si-level-card"
            :class="{
              'si-level-current': index === currentIndex,
              'si-level-next': index === nextIndex,
            }"
          >
            <button
              type="button"
              class="si-level-head"
              :aria-expanded="isOpen(index)"
              @click="toggle(index)"
            >
              <span class="si-level-name">{{ level.name }}</span>
              <span
                class="si-level-tag"
                :class="{
                  'si-level-tag-current': index === currentIndex,
                  'si-level-tag-next': index === nextIndex,
                }"
                >{{ stateTag(index) }}</span
              >
              <span class="si-level-chevron" aria-hidden="true">{{
                isOpen(index) ? '▾' : '▸'
              }}</span>
              <small v-if="summary(level)" class="si-level-sum">{{ summary(level) }}</small>
            </button>
            <div v-if="isOpen(index)" class="si-level-body">
              <div v-if="rowsFor(level).length" class="si-level-metrics">
                <div v-for="row in rowsFor(level)" :key="row.key" class="si-level-metric">
                  <span class="si-level-metric-label">{{ row.label }}</span>
                  <span class="si-level-metric-num">{{ row.actual }} / {{ row.required }}</span>
                  <span class="si-bar">
                    <i
                      :class="
                        row.state === 'ok'
                          ? 'si-level-fill-ok'
                          : row.state === 'bad'
                            ? 'si-level-fill-bad'
                            : ''
                      "
                      :style="{ width: row.pct + '%' }"
                    />
                  </span>
                  <span
                    class="si-level-metric-state"
                    :class="
                      row.state === 'ok' ? 'si-pos' : row.state === 'bad' ? 'si-neg' : 'si-muted'
                    "
                    >{{ row.state === 'ok' ? '✓' : row.state === 'bad' ? '未达标' : '—' }}</span
                  >
                </div>
              </div>
              <p v-if="level.downgrade_ratio != null" class="si-level-down si-muted">
                分享率低于 {{ ratioRequired(level.downgrade_ratio) }} 将自动降级
              </p>
              <div v-if="level.privileges.length" class="si-level-priv">
                <b>{{ privilegeTitle(index) }}</b>
                <ul>
                  <li v-for="item in level.privileges" :key="item">{{ item }}</li>
                </ul>
              </div>
            </div>
          </article>
        </div>
        <footer class="si-level-foot">
          <span class="si-muted">
            数据来源：
            <a v-if="sourceLink" :href="sourceLink" target="_blank" rel="noopener noreferrer">{{
              info.source_title || '站点等级规则'
            }}</a>
            <template v-else>{{ info.source_title || '—' }}</template>
            <template v-if="info.fetched_at">
              · 核验 {{ info.fetched_at.slice(0, 16).replace('T', ' ') }}</template
            >
          </span>
          <button type="button" class="si-level-refresh" :disabled="loading" @click="load(true)">
            {{ loading ? '读取中…' : '重新获取' }}
          </button>
        </footer>
        <p v-if="info.message" class="si-level-message si-muted">{{ info.message }}</p>
      </template>
    </template>
  </DialogShell>
</template>
<style scoped>
.si-level-badge {
  flex: none;
  padding: 4px 10px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--blue) 22%, transparent);
  color: var(--blue);
  font-size: 12px;
  font-weight: 650;
  white-space: nowrap;
}
.si-level-fallback {
  display: grid;
  gap: 10px;
  padding: 8px 0;
}
.si-level-fallback p {
  margin: 0;
}
.si-level-fallback a,
.si-level-foot a {
  color: var(--blue);
  text-decoration: underline;
  text-underline-offset: 3px;
}
.si-level-progress {
  padding: 10px 12px;
  border-radius: 12px;
  background: color-mix(in srgb, var(--tint) 70%, transparent);
  font-size: 12px;
  line-height: 1.6;
}
.si-level-progress b {
  font-size: 13px;
}
.si-level-progress p {
  margin: 4px 0 0;
}
.si-level-gaps {
  margin: 6px 0 0;
  padding-left: 18px;
  display: grid;
  gap: 2px;
}
.si-level-alternative {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 4px;
}
.si-level-alternative span:first-child {
  color: var(--muted);
}
.si-estimate {
  color: var(--blue);
  font-weight: 600;
}
.si-level-list {
  display: grid;
  gap: 10px;
}
.si-level-card {
  border: 1px solid color-mix(in srgb, var(--sep) 72%, transparent);
  border-radius: 14px;
  background: color-mix(in srgb, var(--tint) 55%, transparent);
  overflow: hidden;
}
.si-level-current {
  border-color: color-mix(in srgb, var(--blue) 55%, var(--sep));
  background: color-mix(in srgb, var(--blue) 9%, transparent);
}
.si-level-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 12px 14px;
  text-align: left;
  color: var(--text);
}
.si-level-name {
  font-size: 15px;
  font-weight: 650;
}
.si-level-tag {
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--track);
  color: var(--muted);
  font-size: 11px;
  font-weight: 600;
}
.si-level-tag-current {
  background: color-mix(in srgb, var(--blue) 26%, transparent);
  color: var(--blue);
}
.si-level-tag-next {
  background: color-mix(in srgb, var(--orange) 22%, transparent);
  color: var(--orange);
}
.si-level-chevron {
  margin-left: auto;
  color: var(--muted);
  font-size: 12px;
}
.si-level-sum {
  flex-basis: 100%;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.si-level-body {
  display: grid;
  gap: 10px;
  padding: 0 14px 12px;
}
.si-level-metrics {
  display: grid;
  gap: 8px;
}
.si-level-metric {
  display: grid;
  grid-template-columns: 64px auto minmax(80px, 1fr) 48px;
  align-items: center;
  gap: 6px 12px;
  font-size: 12px;
}
.si-level-metric-label {
  color: var(--muted);
  white-space: nowrap;
}
.si-level-metric-num {
  min-width: 0;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.si-level-metric .si-bar {
  height: 6px;
}
.si-level-fill-ok {
  background: var(--green, #23a55a) !important;
}
.si-level-fill-bad {
  background: var(--orange, #e58a2e) !important;
}
.si-level-metric-state {
  text-align: right;
  font-size: 11px;
  white-space: nowrap;
}
.si-level-down {
  margin: 0;
  font-size: 12px;
}
.si-level-priv b {
  font-size: 13px;
}
.si-level-priv ul {
  margin: 6px 0 0;
  padding-left: 18px;
  display: grid;
  gap: 4px;
  font-size: 13px;
  line-height: 1.55;
}
.si-level-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 14px;
  font-size: 12px;
}
.si-level-refresh,
.si-level-retry {
  padding: 6px 12px;
  border-radius: 10px;
  background: var(--tint);
  color: var(--blue);
  font-size: 12px;
  font-weight: 600;
}
.si-level-message {
  margin: 8px 0 0;
  font-size: 12px;
}
@container insights (max-width: 480px) {
  .si-level-metric {
    grid-template-columns: 58px minmax(0, 1fr) auto;
    gap: 4px 8px;
  }
  .si-level-metric-label {
    grid-column: 1;
    grid-row: 1;
  }
  .si-level-metric-num {
    grid-column: 2;
    grid-row: 1;
    white-space: normal;
    overflow-wrap: anywhere;
  }
  .si-level-metric .si-bar {
    grid-column: 1 / -1;
    grid-row: 2;
  }
  .si-level-metric-state {
    grid-column: 3;
    grid-row: 1;
  }
}
</style>
