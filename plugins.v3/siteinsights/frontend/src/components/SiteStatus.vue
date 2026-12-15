<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import SiteRow from './SiteRow.vue';
import { computed, onActivated, onDeactivated, ref, watch } from 'vue';
import { type Host, type Site, type Retention, fmt, payload } from '../model';
import { needsLogin, urgentFirst, stateLabels, retentionLabel, retentionTone } from './retention';
const props = defineProps<
  Pick<Host, 'api' | 'pluginId'> & { sites: Site[]; today: string; privacy?: boolean }
>();
const emit = defineEmits<{ open: [id: string]; more: [] }>();
const page = ref(0);
type Filter = Retention['state'] | 'all' | 'urgent' | 'near';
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
const nearCount = computed(() => count('today') + count('soon'));
const urgentCount = computed(() => nearCount.value + count('overdue'));
const summary = [
  { key: 'near', label: '临期' },
  { key: 'overdue', label: '超期' },
  { key: 'pending', label: '待确认' },
  { key: 'ok', label: '正常' },
  { key: 'exempt', label: '免登录' },
] as const;
const filtered = computed(() => {
  if (!counts.value.size) return props.sites;
  return props.sites
    .filter((site) => {
      const state = site.retention?.state;
      if (filter.value === 'near') return state === 'today' || state === 'soon';
      if (filter.value === 'urgent') return needsLogin(site);
      return filter.value === 'all' || state === filter.value;
    })
    .sort(urgentFirst);
});
const visible = computed(() => filtered.value.slice(page.value * 6, page.value * 6 + 6));
const active = ref(true);
const recheck = ref(0);
const checking = ref(false);
const direct = ref<Record<string, boolean | null>>({});
type Attendance = { site_id: string; today: string; signed_today: boolean | null };
onDeactivated(() => (active.value = false));
onActivated(() => (active.value = true));
watch([() => props.sites, filter], () => (page.value = 0));
watch(counts, (states) => {
  if (!states.size) filter.value = 'all';
});
// 同一快照里切换保号筛选时，复用已发出的签到核验，包括仍在等待的请求。
const attendance = new Map<string, Promise<unknown>>();
watch(
  [visible, () => props.pluginId, () => props.today, active, recheck, () => props.sites],
  async ([sites, id, today, enabled, serial, snapshot], old, cleanup) => {
    if (
      !counts.value.size ||
      !enabled ||
      id !== old[1] ||
      today !== old[2] ||
      snapshot !== old[5]
    ) {
      attendance.clear();
    }
    let stale = false;
    cleanup(() => (stale = true));
    direct.value = {};
    checking.value = !!enabled && sites.length > 0;
    if (!checking.value) return;
    const force = serial > 0 && serial !== old[4];
    const queue = [...sites];
    async function worker() {
      while (!stale && queue.length) {
        const site = queue.shift()!;
        try {
          let request = attendance.get(site.id);
          if (force || !request) {
            const path = `plugin/${id}/attendance?site_id=${encodeURIComponent(site.id)}${force ? '&refresh=true' : ''}`;
            request = props.api.get(path);
            attendance.set(site.id, request);
          }
          const result = payload<Attendance>(await request);
          if (
            !stale &&
            result?.site_id === site.id &&
            result.today === today &&
            typeof result.signed_today === 'boolean'
          ) {
            direct.value[site.id] = result.signed_today;
          }
        } catch {
          // 单站不可用时保留当日已确认的本地结果。
        } finally {
          if (!stale) direct.value[site.id] ??= null;
        }
      }
    }
    await Promise.all([worker(), worker(), worker()]);
    if (!stale) checking.value = false;
  },
  { immediate: true },
);
const rows = computed(() =>
  visible.value.map((site) => {
    const p = site.history.at(-1);
    const time = site.checked_at || '';
    const known = !!time && site.reachable != null;
    const recent = time.startsWith(props.today);
    const status = !known ? '未知' : site.reachable ? '访问成功' : '访问失败';
    const tone = !known || !recent ? 'si-muted' : site.reachable ? 'si-pos' : 'si-neg';
    const pending = checking.value && direct.value[site.id] === undefined;
    return {
      site,
      pending,
      signed: pending ? null : (direct.value[site.id] ?? site.signed_today),
      source: pending
        ? '核验中'
        : direct.value[site.id] != null
          ? '站点首页'
          : site.signed_today != null
            ? 'AutoSignIn 当日记录'
            : '无可靠记录',
      p,
      status,
      tone,
      time: !known ? '' : recent ? time.slice(11, 16) : time.slice(0, 10),
    };
  }),
);
</script>
<template>
  <section class="si-card si-status">
    <div class="si-row">
      <h2 class="si-heading">站点状态</h2>
      <button @click="emit('more')">全部 {{ sites.length }} 站 ↗</button>
    </div>
    <p class="si-muted">
      今日签到以站点为准，无法确认时参考 AutoSignIn 当日记录。<template v-if="counts.size"
        >签到不算登录，临期含今日到期。</template
      >
    </p>
    <div v-if="counts.size" class="si-row retention-filter">
      <button type="button" :aria-pressed="filter === 'urgent'" @click="toggleFilter('urgent')">
        保号需关注 {{ urgentCount }} 站
      </button>
      <div class="retention-summary" role="group" aria-label="保号概览">
        <button
          v-for="{ key, label } in summary"
          :key="key"
          type="button"
          :aria-pressed="filter === key"
          @click="toggleFilter(key)"
        >
          {{ label }}
          <b :class="retentionTone(key === 'near' ? 'soon' : key)">{{
            key === 'near' ? nearCount : count(key)
          }}</b>
        </button>
      </div>
      <select v-model="filter" aria-label="保号筛选">
        <option value="all">全部 {{ sites.length }} · 紧急优先</option>
        <option value="urgent">到期及临期 {{ urgentCount }}</option>
        <option value="near">临期（含今日） {{ nearCount }}</option>
        <option v-for="(label, key) in stateLabels" :key="key" :value="key">
          {{ label }} {{ count(key) }}
        </option>
      </select>
    </div>
    <div class="si-row status-actions">
      <button :disabled="checking || !visible.length" @click="recheck++">
        {{ checking ? '核验中…' : '重新核验' }}
      </button>
      <template v-if="filtered.length > 6">
        <button :disabled="page === 0" @click="page--">上一页</button>
        <span>{{ page + 1 }} / {{ Math.ceil(filtered.length / 6) }}</span>
        <button :disabled="(page + 1) * 6 >= filtered.length" @click="page++">下一页</button>
      </template>
    </div>
    <p v-if="!visible.length" class="si-muted">没有符合条件的站点</p>
    <div v-else class="status-row status-head" aria-hidden="true">
      <span>站点名称</span><span>最近访问</span><span>今日签到</span
      ><span>{{ counts.size ? (privacy ? '保号' : '等级 / 保号') : '账号等级' }}</span
      ><span>累计上传</span><span>累计下载</span><span>分享率</span>
    </div>
    <SiteRow
      v-for="{ site, p, status, tone, time, signed, source, pending } in rows"
      :key="site.id"
      :name="site.name"
      class="status-row"
      @open="emit('open', site.id)"
    >
      <span class="status-site"
        ><SiteIcon :site="privacy ? { name: site.name } : site" /><b>{{ site.name }}</b></span
      >
      <span class="status-badge" :class="tone" :title="site.checked_at"
        ><span
          >{{ status }}<time v-if="time">{{ time }}</time></span
        ></span
      >
      <span
        class="status-sign"
        :title="source"
        :class="signed == null ? 'si-muted' : signed ? 'si-pos' : 'si-neg'"
      >
        {{ pending ? '核验中' : signed == null ? '未确认' : signed ? '已签到' : '未签到' }}
      </span>
      <span class="status-level">
        {{ privacy ? '' : site.level || '—' }}
        <b v-if="site.retention" :class="retentionTone(site.retention.state)">{{
          retentionLabel(site.retention, privacy)
        }}</b>
      </span>
      <span><small>上传</small>{{ fmt(p?.upload ?? null) }}</span
      ><span><small>下载</small>{{ fmt(p?.download ?? null) }}</span
      ><span><small>分享率</small>{{ fmt(p?.ratio ?? null, 'ratio') }}</span>
    </SiteRow>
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
.status-level b {
  display: block;
  font-size: 13px;
}
.status-actions {
  flex-wrap: wrap;
  font-size: 13px;
  margin-bottom: 8px;
}
.status-actions button:disabled {
  opacity: 0.55;
}
.status-row {
  display: grid;
  grid-template-columns: 1.4fr 1fr 0.8fr 1.15fr 1fr 1fr 0.65fr;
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
