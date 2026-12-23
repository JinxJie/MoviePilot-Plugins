<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import SiteRow from './SiteRow.vue';
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useForeground } from '../dayRefresh';
import {
  type Host,
  type Site,
  type Retention,
  type ProfileInfo,
  type RefreshStatus,
  activityLabel,
  fmt,
  payload,
} from '../model';
import RetentionState from './RetentionState.vue';
import { needsLogin, notExempt, urgentFirst } from './retention';
const props = withDefaults(
  defineProps<
    Pick<Host, 'api' | 'pluginId'> & {
      sites: Site[];
      today: string;
      privacy?: boolean;
      busy?: boolean;
      mode?: 'card' | 'dialog';
      paused?: boolean;
    }
  >(),
  { mode: 'card', paused: false },
);
const emit = defineEmits<{ open: [id: string]; level: [id: string]; more: []; refresh: [] }>();
const dialog = computed(() => props.mode === 'dialog');
const query = ref('');
type Filter = Retention['state'] | 'all' | 'urgent' | 'not_exempt';
const filter = ref<Filter>('all');
function toggleFilter(key: Filter) {
  filter.value = filter.value === key ? 'all' : key;
}
const counts = computed(() => {
  const result = new Map<Retention['state'], number>();
  for (const { retention } of props.sites) {
    if (retention) result.set(retention.state, (result.get(retention.state) ?? 0) + 1);
  }
  return result;
});
function count(state: Retention['state']) {
  return counts.value.get(state) ?? 0;
}
const notExemptCount = computed(() => count('overdue') + count('ok'));
const urgentCount = computed(() => count('overdue'));
const summary = [
  { key: 'not_exempt', label: '未保号', tone: 'si-neg' },
  { key: 'pending', label: '待确认', tone: 'si-warn' },
  { key: 'exempt', label: '已保号', tone: 'si-pos' },
  { key: 'unconfigured', label: '未配置', tone: 'si-muted' },
  { key: 'disabled', label: '已停用', tone: 'si-muted' },
] as const;
function summaryCount(key: (typeof summary)[number]['key']) {
  return key === 'not_exempt' ? notExemptCount.value : count(key);
}
const filtered = computed(() => {
  let list = props.sites;
  if (dialog.value && query.value) {
    const keyword = query.value.toLowerCase();
    list = list.filter(
      (site) =>
        site.name.toLowerCase().includes(keyword) ||
        (!props.privacy && site.username.toLowerCase().includes(keyword)),
    );
  }
  if (!counts.value.size) return list;
  return list
    .filter((site) => {
      const state = site.retention?.state;
      if (filter.value === 'urgent') return needsLogin(site);
      if (filter.value === 'not_exempt') return notExempt(site);
      return filter.value === 'all' || state === filter.value;
    })
    .sort(urgentFirst);
});
const visible = computed(() => filtered.value);
const foreground = useForeground();
const active = computed(() => foreground.value && !props.busy && !props.paused);
const recheck = ref(0);
const recheckAll = ref(false);
// 卡片内列表较长，先展示快照，再仅对滚动到可见区域的站点补读签到与最近动向。
const lazy = typeof IntersectionObserver !== 'undefined';
const listEl = ref<HTMLElement>();
const observed = ref<Set<string>>(new Set());
let observer: IntersectionObserver | undefined;
function markObserved(id: string) {
  if (observed.value.has(id)) return;
  const next = new Set(observed.value);
  next.add(id);
  observed.value = next;
}
function bindObserver() {
  observer?.disconnect();
  observer = undefined;
  if (!lazy || !listEl.value) return;
  observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        const id = (entry.target as HTMLElement).dataset.siteId;
        if (id) markObserved(id);
      }
    },
    { root: listEl.value, rootMargin: '160px 0px' },
  );
  for (const el of listEl.value.querySelectorAll<HTMLElement>('.status-row[data-site-id]')) {
    observer.observe(el);
  }
}
onMounted(() => {
  void nextTick(bindObserver);
});
watch(
  () => [visible.value.map((s) => s.id).join(','), dialog.value],
  () => {
    if (lazy) void nextTick(bindObserver);
  },
);
onBeforeUnmount(() => observer?.disconnect());
const targets = computed(() => {
  if (recheckAll.value) return props.sites;
  if (!lazy) return visible.value;
  return visible.value.filter((site) => observed.value.has(site.id));
});
const targetIds = computed(() => new Set(targets.value.map((site) => site.id)));
function recheckShown() {
  recheckAll.value = false;
  recheck.value += 1;
}
function recheckAllSites() {
  recheckAll.value = true;
  recheck.value += 1;
}
const checking = ref(false);
const direct = ref<Record<string, boolean | null>>({});
const directMessage = ref<Record<string, string>>({});
const directState = ref<Record<string, string>>({});
type Attendance = {
  site_id: string;
  today: string;
  signed_today: boolean | null;
  state?: string;
  message?: string;
};
const signLabels: Record<string, string> = {
  logged_out: '登录失效',
  no_cookie: '未配置',
  unsupported: '不支持',
  unreachable: '访问失败',
  api_error: 'API 异常',
};
watch(counts, (states) => {
  if (!states.size) filter.value = 'all';
});
// 同一快照里切换筛选时复用请求；全站核验按队列并发读取。
const attendance = new Map<string, Promise<unknown>>();
watch(
  [targets, () => props.pluginId, () => props.today, active, recheck, () => props.sites],
  async ([sites, id, today, enabled, serial, snapshot], old, cleanup) => {
    if (id !== old?.[1] || today !== old?.[2] || snapshot !== old?.[5]) {
      attendance.clear();
    }
    let stale = false;
    cleanup(() => (stale = true));
    direct.value = {};
    directMessage.value = {};
    directState.value = {};
    checking.value = !!enabled && sites.length > 0;
    if (!checking.value) return;
    const force = serial > 0 && serial !== old?.[4];
    const queue = [...sites];
    async function worker(list: Site[]) {
      while (!stale && active.value && list.length) {
        const site = list.shift()!;
        try {
          let request = attendance.get(site.id);
          if (force || !request) {
            const path = `plugin/${id}/attendance?site_id=${encodeURIComponent(site.id)}${force ? '&refresh=true' : ''}`;
            request = props.api.get(path);
            attendance.set(site.id, request);
          }
          const result = payload<Attendance>(await request);
          if (!stale && result?.site_id === site.id && result.today === today) {
            direct.value[site.id] =
              typeof result.signed_today === 'boolean' ? result.signed_today : null;
            directMessage.value[site.id] = result.message || '';
            directState.value[site.id] = result.state || '';
          }
        } catch {
          // 单站不可用时保留当日已确认的本地结果。
        } finally {
          if (!stale) direct.value[site.id] ??= null;
        }
      }
    }
    await Promise.all([worker(queue), worker(queue), worker(queue), worker(queue)]);
    if (!stale) checking.value = false;
  },
  { immediate: true },
);
const profiles = ref<Record<string, ProfileInfo | null>>({});
const checkingProfile = ref(false);
const profileChecks = new Map<string, Promise<unknown>>();
watch(
  [targets, () => props.pluginId, () => props.today, active, recheck, () => props.sites],
  async ([sites, id, today, enabled, serial, snapshot], old, cleanup) => {
    if (id !== old?.[1] || today !== old?.[2] || snapshot !== old?.[5]) {
      profileChecks.clear();
    }
    let stale = false;
    cleanup(() => (stale = true));
    profiles.value = {};
    checkingProfile.value = !!enabled && sites.length > 0;
    if (!checkingProfile.value) return;
    const force = serial > 0 && serial !== old?.[4];
    let updated = false;
    const queue = [...sites];
    async function worker(list: Site[]) {
      while (!stale && active.value && list.length) {
        const site = list.shift()!;
        try {
          let request = profileChecks.get(site.id);
          if (force || !request) {
            const path = `plugin/${id}/profile?site_id=${encodeURIComponent(site.id)}${force ? '&refresh=true' : ''}`;
            request = props.api.get(path);
            profileChecks.set(site.id, request);
          }
          const result = payload<ProfileInfo>(await request);
          if (
            !stale &&
            result?.site_id === site.id &&
            result.today === today &&
            typeof result.ok === 'boolean'
          ) {
            profiles.value[site.id] = result;
            if (result.updated) updated = true;
          }
        } catch {
          // 单站读取失败时保留快照里的最近动向。
        } finally {
          if (!stale) profiles.value[site.id] ??= null;
        }
      }
    }
    await Promise.all([worker(queue), worker(queue), worker(queue), worker(queue)]);
    if (!stale) {
      checkingProfile.value = false;
      if (updated) emit('refresh');
    }
  },
  { immediate: true },
);
function profileReason(message?: string) {
  if (!message) return '读取失败';
  if (/过期/.test(message)) return 'Key 过期';
  if (/仅支持\s*API/i.test(message)) return 'API 无活跃';
  if (/未提供/.test(message)) return '接口无数据';
  if (/API Key/.test(message)) return 'Key 异常';
  if (/失效/.test(message)) return '登录失效';
  if (/cookie/i.test(message)) return '未配置';
  if (/https/i.test(message)) return '需 HTTPS';
  if (/缺少/.test(message)) return '无账号';
  if (/动态渲染/.test(message)) return '动态页面';
  if (/未显示/.test(message)) return '无日期';
  if (/无法核实/.test(message)) return '账号不符';
  return '读取失败';
}
const refreshing = ref<Record<string, boolean>>({});
const refreshNote = ref('');
let alive = true;
onBeforeUnmount(() => {
  alive = false;
});
async function refreshSite(site: Site) {
  if (!props.api.post || refreshing.value[site.id]) return;
  refreshing.value = { ...refreshing.value, [site.id]: true };
  refreshNote.value = '';
  try {
    const path = `plugin/${props.pluginId}/refresh`;
    const first = payload<RefreshStatus>(
      await props.api.post(path, { site_id: site.id, force: true }),
    );
    if (first?.started || first?.running) {
      let finished = false;
      for (let i = 0; i < 240 && alive; i++) {
        await new Promise((resolve) => window.setTimeout(resolve, 500));
        const status = payload<RefreshStatus>(await props.api.get(path));
        if (!status?.running) {
          finished = true;
          if (status?.failed) refreshNote.value = `${site.name} 刷新失败，请稍后重试。`;
          break;
        }
      }
      if (!finished && alive) {
        refreshNote.value = `${site.name} 仍在后台刷新，请稍后查看。`;
      }
      return finished;
    } else if (first?.message) {
      refreshNote.value = first.message;
    }
  } catch {
    if (alive) refreshNote.value = `${site.name} 刷新失败，请稍后重试。`;
    return false;
  } finally {
    if (alive) {
      refreshing.value = { ...refreshing.value, [site.id]: false };
    }
  }
  return false;
}
function onRefreshSite(site: Site) {
  void refreshSite(site).then((finished) => {
    if (finished) emit('refresh');
  });
}
const rows = computed(() =>
  visible.value.map((site) => {
    const p = site.history.at(-1);
    const targeted = targetIds.value.has(site.id);
    const pending = targeted && checking.value && direct.value[site.id] === undefined;
    const profile = profiles.value[site.id];
    const pendingProfile = targeted && checkingProfile.value && profile === undefined;
    const fallback = site.retention?.last_at || site.retention?.last || '';
    const profileActivity = profile?.ok ? profile.last_at || profile.last_login : '';
    const activity = profileActivity || fallback;
    const activityTitle = profile
      ? profileActivity || (profile.ok ? '' : profile.message) || fallback
      : fallback;
    const label = activityLabel(activity, props.today);
    const apiOnly =
      !!profile && !profile.ok && !fallback && /仅支持\s*API/i.test(profile.message ?? '');
    const failed = !!profile && !profile.ok && !fallback && !apiOnly;
    const activityText =
      label ||
      (pendingProfile
        ? '核验中'
        : failed
          ? profileReason(profile.message)
          : apiOnly
            ? 'API 无活跃'
            : profile
              ? '未读取'
              : '—');
    const activityTone =
      label && activity.slice(0, 10) === props.today ? 'si-pos' : failed ? 'si-warn' : 'si-muted';
    const signed = pending ? null : (direct.value[site.id] ?? site.signed_today);
    const state = directState.value[site.id] || '';
    const message = directMessage.value[site.id] || '';
    const unknown = state === 'logged_out' || state === 'unreachable';
    return {
      site,
      pending,
      profile,
      signed,
      signText: pending
        ? '核验中'
        : signed == null
          ? (signLabels[state] ?? '未确认')
          : signed
            ? '已签到'
            : '未签到',
      signTone: pending
        ? 'si-muted'
        : signed == null
          ? unknown
            ? 'si-warn'
            : 'si-muted'
          : signed
            ? 'si-pos'
            : 'si-neg',
      source: pending
        ? '核验中'
        : direct.value[site.id] != null
          ? '站点首页'
          : site.signed_today != null
            ? 'AutoSignIn 当日记录'
            : message || '无可靠记录',
      p,
      activityText,
      activityTitle,
      activityTone,
    };
  }),
);
</script>
<template>
  <section :class="dialog ? 'si-status si-status-dialog' : 'si-card si-status'">
    <div v-if="!dialog" class="si-row">
      <h2 class="si-heading">站点状态</h2>
      <button type="button" @click="emit('more')">全部 {{ sites.length }} 站</button>
    </div>
    <p v-if="!dialog" class="si-muted">
      最近动向读取自站点个人中心的「最近动向/最近登录」。今日签到只读核验站点状态，不执行签到；签到不算登录。距上次动向达到阈值后发送提醒。
    </p>
    <div v-if="counts.size" class="si-row retention-filter">
      <button type="button" :aria-pressed="filter === 'urgent'" @click="toggleFilter('urgent')">
        超过阈值 {{ urgentCount }} 站
      </button>
      <div class="retention-summary" role="group" aria-label="保号概览">
        <button
          v-for="{ key, label, tone } in summary"
          :key="key"
          type="button"
          :aria-pressed="filter === key"
          @click="toggleFilter(key)"
        >
          {{ label }}
          <b :class="tone">{{ summaryCount(key) }}</b>
        </button>
      </div>
      <select v-model="filter" aria-label="保号筛选">
        <option value="all">全部 {{ sites.length }} · 未保号优先</option>
        <option value="urgent">超过阈值 {{ urgentCount }}</option>
        <option value="not_exempt">未保号 {{ notExemptCount }}</option>
        <option value="pending">待确认 {{ count('pending') }}</option>
        <option value="exempt">已保号 {{ count('exempt') }}</option>
        <option value="unconfigured">未配置 {{ count('unconfigured') }}</option>
        <option value="disabled">已停用 {{ count('disabled') }}</option>
      </select>
    </div>
    <div class="si-row status-actions">
      <input
        v-if="dialog"
        v-model.trim="query"
        type="search"
        class="status-search"
        placeholder="搜索站点"
        aria-label="搜索站点"
      />
      <button type="button" :disabled="checking || !visible.length" @click="recheckShown">
        {{ checking ? '核验中…' : '重新核验' }}
      </button>
      <button type="button" :disabled="checking || !props.sites.length" @click="recheckAllSites">
        {{ recheckAll && checking ? '全站核验中…' : '核验全部站点' }}
      </button>
      <span v-if="dialog" class="si-muted status-count"
        >显示 {{ visible.length }} / {{ filtered.length }} 站</span
      >
    </div>
    <p v-if="refreshNote" role="status" class="si-muted status-note">{{ refreshNote }}</p>
    <p v-if="!visible.length" class="si-muted">没有符合条件的站点</p>
    <div v-else ref="listEl" class="status-list status-list-scroll">
      <div class="status-row status-head" aria-hidden="true">
        <span>站点名称</span><span>最近动向</span><span>今日签到</span
        ><span>{{ counts.size ? (privacy ? '保号' : '等级 / 保号') : '账号等级' }}</span
        ><span>累计上传</span><span>累计下载</span><span>分享率</span>
      </div>
      <SiteRow
        v-for="{
          site,
          p,
          activityText,
          activityTitle,
          activityTone,
          signText,
          signTone,
          source,
        } in rows"
        :key="site.id"
        :name="site.name"
        :data-site-id="site.id"
        class="status-row"
        @open="emit('open', site.id)"
      >
        <span class="status-site"
          ><SiteIcon :site="privacy ? { name: site.name } : site" /><b>{{ site.name }}</b
          ><button
            v-if="api.post"
            type="button"
            class="status-refresh"
            :disabled="refreshing[site.id] || busy"
            :aria-label="`刷新 ${site.name} 数据`"
            :title="`刷新 ${site.name} 数据`"
            @click.stop="onRefreshSite(site)"
          >
            {{ refreshing[site.id] ? '刷新中…' : '刷新' }}
          </button></span
        >
        <span class="status-badge" :class="activityTone" :title="activityTitle"
          ><span>{{ activityText }}</span></span
        >
        <span class="status-sign" :title="source" :class="signTone">
          {{ signText }}
        </span>
        <span class="status-level">
          <template v-if="!privacy"
            ><button
              v-if="site.level"
              type="button"
              class="si-level-link"
              :aria-label="`查看 ${site.name} 等级信息`"
              @click.stop="emit('level', site.id)"
            >
              {{ site.level }}</button
            ><template v-else>—</template></template
          >
          <span
            v-if="site.retention"
            class="status-retention"
            :title="privacy ? undefined : site.retention.policy_note || site.retention.reason"
            ><RetentionState :retention="site.retention" :privacy="privacy"
          /></span>
        </span>
        <span><small>上传</small>{{ fmt(p?.upload ?? null) }}</span
        ><span><small>下载</small>{{ fmt(p?.download ?? null) }}</span
        ><span><small>分享率</small>{{ fmt(p?.ratio ?? null, 'ratio') }}</span>
      </SiteRow>
    </div>
  </section>
</template>
<style scoped>
.retention-filter {
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
  font-size: 13px;
}
.retention-filter button {
  padding: 8px 10px;
  border-radius: 10px;
  background: var(--tint);
}
.retention-summary {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  flex: 1 1 440px;
  gap: 4px;
}
.retention-summary button {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: 5px;
  padding: 7px 2px;
  background: var(--glass);
  color: var(--text);
}
.retention-summary b {
  font-size: 15px;
}
.retention-filter button[aria-pressed='true'] {
  box-shadow: inset 0 0 0 1px currentColor;
  background: var(--tint);
}
@container insights (max-width:880px) {
  .retention-summary {
    order: 1;
    flex-basis: 100%;
  }
}
@container insights (max-width:520px) {
  .retention-summary button {
    flex-direction: column;
    gap: 0;
    font-size: 12px;
  }
}
.status-level {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 1px;
  min-width: 0;
  line-height: 1.4;
}
.status-retention {
  display: block;
  font-size: 12.5px;
  line-height: 1.45;
}
.status-actions {
  flex-wrap: wrap;
  font-size: 13px;
  margin-bottom: 8px;
}
.status-actions button:disabled {
  opacity: 0.55;
}
.status-search {
  width: min(210px, 100%);
}
.status-count {
  margin-left: auto;
  font-size: 12px;
}
.si-status-dialog {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  gap: 8px;
  min-height: 0;
  min-width: 0;
}
.status-list {
  min-width: 0;
}
.status-list-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  scrollbar-width: thin;
  scrollbar-color: color-mix(in srgb, var(--muted) 45%, transparent) transparent;
  padding-right: 4px;
}
.status-list-scroll::-webkit-scrollbar {
  width: 7px;
  height: 7px;
}
.status-list-scroll::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: color-mix(in srgb, var(--muted) 42%, transparent);
}
.si-status:not(.si-status-dialog) .status-list-scroll {
  max-height: 430px;
}
.status-head {
  position: sticky;
  top: 0;
  z-index: 2;
  background: var(--card);
}
.status-row {
  display: grid;
  grid-template-columns: 1.25fr 0.95fr 0.75fr 1.55fr 1fr 1fr 0.6fr;
  gap: 10px;
  align-items: center;
  width: 100%;
  padding: 11px 0;
  border-top: 1px solid var(--sep);
  text-align: left;
  font-size: 14px;
  color: var(--text);
}
.status-head {
  font-size: 12px;
  color: var(--muted);
  border: 0;
}
.status-site,
.status-badge {
  display: flex;
  align-items: center;
  gap: 8px;
}
.status-refresh {
  position: relative;
  z-index: 2;
  min-height: 26px;
  padding: 2px 8px;
  border-radius: 8px;
  background: var(--tint);
  color: var(--blue);
  font-size: 12px;
  white-space: nowrap;
}
.status-refresh:disabled {
  opacity: 0.55;
}
.status-note {
  margin: 0 0 8px;
  font-size: 12px;
}
.status-badge {
  font-size: 12px;
}
.status-sign {
  font-size: 13px;
  font-weight: 650;
  white-space: nowrap;
}
.status-badge time {
  display: block;
  font-size: 11px;
  color: var(--muted);
}
.status-badge::before {
  content: '';
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
}
.status-row small {
  display: none;
}
.status-row:hover b {
  color: var(--blue);
}
@container insights (max-width:760px) {
  .status-head {
    display: none;
  }
  .status-row {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 9px 6px;
    font-size: 13px;
  }
  .status-site {
    grid-column: 1/3;
  }
  .status-badge {
    justify-self: end;
    text-align: end;
  }
  .status-sign {
    grid-area: 2 / 3;
    justify-self: end;
  }
  .status-level {
    grid-column: 1/3;
    font-size: 12px;
    color: var(--muted);
  }
  .status-row small {
    display: block;
    color: var(--muted);
  }
}
</style>
