<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import { computed, ref } from 'vue';
import {
  type Site,
  type Config,
  type MonitorMeta,
  approx,
  flowDay,
  fmt,
  pageAge,
  monitorAge,
  monitorAnniversary,
  monitorClosedDays,
} from '../model';
import RetentionState from './RetentionState.vue';
import { notExempt, urgentFirst } from './retention';
import { featureFor } from './siteFeatures';
const props = defineProps<{
  sites: Site[];
  config: Config;
  today: string;
  saving: boolean;
  monitor?: MonitorMeta | null;
}>();
const emit = defineEmits<{ open: [id: string]; favorite: [id: string]; level: [id: string] }>();
const query = ref(''),
  filter = ref('全部'),
  sort = ref('默认'),
  order = ref('desc'),
  group = ref('');
function anniversaryDays(s: Site) {
  return monitorAnniversary(s.monitor, props.today)?.days ?? null;
}
function survivalDays(s: Site) {
  const monitor = s.monitor;
  if (!monitor || !monitor.open_time) return null;
  const open = Date.parse(monitor.open_time.slice(0, 10));
  if (!Number.isFinite(open)) return null;
  const endText =
    monitor.status === 'closed' && monitor.close_time ? monitor.close_time : props.today;
  const end = Date.parse(endText.slice(0, 10));
  if (!Number.isFinite(end) || end < open) return null;
  return Math.round((end - open) / 86400000);
}
const groups = computed(() =>
  props.config.privacy ? [] : [...new Set(Object.values(props.config.groups).filter(Boolean))],
);
type Cell = {
  label: string;
  value: string;
  sub?: string;
  pageage?: boolean;
  none?: boolean;
  title?: string;
};
function cells(s: Site): Cell[] {
  const p = s.history.at(-1);
  const age = pageAge(s.joined, props.today);
  return [
    { label: '上传', value: fmt(p?.upload ?? null) },
    { label: '下载', value: fmt(p?.download ?? null) },
    { label: '分享率', value: fmt(p?.ratio ?? null, 'ratio') },
    { label: '做种', value: fmt(p?.seeding ?? null, 'seeding') },
    { label: '做种体积', value: fmt(p?.size ?? null) },
    { label: '积分', value: fmt(p?.bonus ?? null, 'bonus') },
    { label: '下载中', value: String(p?.leeching ?? '—') },
    { label: '未读', value: String(p?.unread ?? '—') },
    {
      label: 'P龄',
      value: age || '—',
      sub: s.joined ? s.joined.slice(0, 10) : '注册时间未知',
      pageage: true,
      none: !age,
      title: s.joined ? `注册于 ${s.joined}` : '未获取到注册时间',
    },
  ];
}
// 监护版卡片：P龄 上移为徽章，指标区只保留 8 项基础数据。
function monitorCells(s: Site): { label: string; value: string; none: boolean }[] {
  const p = s.history.at(-1);
  return [
    { label: '上传', value: fmt(p?.upload ?? null), none: p?.upload == null },
    { label: '下载', value: fmt(p?.download ?? null), none: p?.download == null },
    { label: '分享率', value: fmt(p?.ratio ?? null, 'ratio'), none: p?.ratio == null },
    { label: '做种', value: fmt(p?.seeding ?? null, 'seeding'), none: p?.seeding == null },
    { label: '做种体积', value: fmt(p?.size ?? null), none: p?.size == null },
    { label: '积分', value: fmt(p?.bonus ?? null, 'bonus'), none: p?.bonus == null },
    { label: '下载中', value: String(p?.leeching ?? '—'), none: p?.leeching == null },
    { label: '未读', value: String(p?.unread ?? '—'), none: p?.unread == null },
  ];
}
function pageAgeText(s: Site) {
  return props.config.privacy ? '' : pageAge(s.joined, props.today);
}
function statusTone(s: Site) {
  const status = s.monitor?.status;
  if (status === 'healthy') return 'ok';
  if (status === 'critical') return 'bad';
  return 'muted';
}
function cardTone(s: Site) {
  const status = s.monitor?.status;
  if (status === 'critical') return 'bad';
  if (status === 'closed') return 'closed';
  if (status === 'healthy') return 'ok';
  return 'empty';
}
function statusText(s: Site) {
  if (s.monitor) {
    if (s.monitor.status_text) return s.monitor.status_text;
    return (
      { healthy: '运行中', critical: '故障中', closed: '已关站', unknown: '状态未知' }[
        s.monitor.status
      ] || '状态未知'
    );
  }
  return props.monitor && !props.monitor.fetched_at ? '监护数据获取中' : '监护未收录';
}
function ageText(s: Site) {
  return s.monitor ? monitorAge(s.monitor, props.today) : '';
}
function annivText(s: Site) {
  const monitor = s.monitor;
  if (!monitor) return '';
  if (monitor.status === 'closed') {
    const days = monitorClosedDays(monitor, props.today);
    return days == null ? monitor.anniversary_text || '已关站' : `已关站 ${days} 天`;
  }
  return monitorAnniversary(monitor, props.today)?.text || monitor.anniversary_text || '';
}
function annivToday(s: Site) {
  return !!monitorAnniversary(s.monitor, props.today)?.today;
}
function annivTone(s: Site) {
  if (s.monitor?.status === 'closed') return 'muted';
  return annivToday(s) ? 'anniv si-mpill--today' : 'anniv';
}
function retentionText(s: Site) {
  const r = s.retention;
  if (!r) return '';
  if (r.state === 'exempt') return '已保号';
  if (r.state === 'pending') return '待确认';
  if (r.state === 'disabled' || r.state === 'unconfigured') return r.label || '';
  return (r.label || '').replace('距上次动向', '').trim();
}
function retentionTone(s: Site) {
  const r = s.retention;
  if (!r) return 'muted';
  if (r.state === 'exempt') return 'ok';
  if (r.state === 'overdue') return 'bad';
  if (r.state === 'pending' || r.state === 'ok') return 'ret';
  return 'muted';
}
function updatedShort(s: Site) {
  const value = s.updated || '';
  if (!value) return '';
  const day = value.slice(0, 10);
  const time = value.slice(11, 16);
  if (day === props.today && time) return `${time} 更新`;
  return day ? `${day.slice(5)} 更新` : '';
}
const rows = computed(() =>
  props.sites
    .map((s) => {
      const p = s.history.at(-1),
        favorite = props.config.favorites.includes(s.id);
      const joined = Date.parse(s.joined);
      const stats = {
        上传增量: p?.up,
        下载增量: p?.down,
        累计上传: p?.upload,
        累计下载: p?.download,
        分享率: p?.ratio,
        做种数量: p?.seeding,
        做种体积: p?.size,
        注册时间: Number.isFinite(joined) ? joined : null,
        站庆时间: anniversaryDays(s),
        站点存活时间: survivalDays(s),
      };
      const filters = {
        收藏: favorite,
        未保号: notExempt(s),
        待确认: s.retention?.state === 'pending',
        需关注: s.alerts.length > 0,
        正常: !!p && !s.alerts.length,
        未读: !!p?.unread,
        暂无数据: !p,
        数据过期: s.alerts.some((a) => /过期|未更新/.test(a)),
        低分享率: s.alerts.some((a) => a.includes('分享率')),
        站点异常: s.monitor?.status === 'critical',
        已关站: s.monitor?.status === 'closed',
      };
      const rawRank = stats[sort.value as keyof typeof stats];
      const rank = typeof rawRank === 'number' && Number.isFinite(rawRank) ? rawRank : null;
      const index = props.config.order.indexOf(s.id);
      return {
        s,
        p,
        favorite,
        match: filter.value === '全部' || filters[filter.value as keyof typeof filters],
        rank,
        index: index === -1 ? Infinity : index,
      };
    })
    .filter(
      (r) =>
        r.match &&
        r.s.name.toLowerCase().includes(query.value.trim().toLowerCase()) &&
        (!group.value || props.config.groups[r.s.id] === group.value),
    )
    .sort((a, b) => {
      if (
        sort.value === '保号紧急优先' ||
        (sort.value === '默认' && ['未保号', '待确认'].includes(filter.value))
      )
        return urgentFirst(a.s, b.s);
      if (sort.value === '默认')
        return Number(b.favorite) - Number(a.favorite) || a.index - b.index;
      if (a.rank == null || b.rank == null) {
        if (a.rank == null && b.rank == null) return a.index - b.index;
        return a.rank == null ? 1 : -1;
      }
      const diff = order.value === 'asc' ? a.rank - b.rank : b.rank - a.rank;
      return diff || a.index - b.index;
    }),
);
</script>
<template>
  <div class="si-filters">
    <input v-model="query" type="search" aria-label="搜索站点" placeholder="搜索站点" /><select
      v-model="filter"
      aria-label="筛选"
    >
      <option
        v-for="k in [
          '全部',
          '收藏',
          '需关注',
          '正常',
          ...(config.retention ? ['未保号', '待确认'] : []),
          '数据过期',
          '低分享率',
          '未读',
          '暂无数据',
          ...(config.monitor_enabled ? ['站点异常', '已关站'] : []),
        ]"
        :key="k"
      >
        {{ k }}
      </option></select
    ><select v-if="groups.length" v-model="group" aria-label="分组">
      <option value="">所有组</option>
      <option v-for="g in groups" :key="g">{{ g }}</option></select
    ><select v-model="sort" aria-label="排序">
      <option
        v-for="k in [
          '默认',
          ...(config.retention ? ['保号紧急优先'] : []),
          ...(config.monitor_enabled ? ['站庆时间', '站点存活时间'] : []),
          '上传增量',
          '下载增量',
          '累计上传',
          '累计下载',
          '分享率',
          '做种数量',
          '做种体积',
          '注册时间',
        ]"
        :key="k"
      >
        {{ k }}
      </option></select
    ><select
      v-model="order"
      aria-label="排序方向"
      :disabled="sort === '默认' || sort === '保号紧急优先'"
    >
      <option value="desc">倒序</option>
      <option value="asc">正序</option>
    </select>
  </div>
  <template v-if="config.monitor_enabled">
    <div v-if="!rows.length" class="si-empty">未找到符合条件的站点</div>
    <div class="si-sites si-msites">
      <article
        v-for="{ s, p, favorite } in rows"
        :key="s.id"
        class="si-card si-mcard"
        :class="`si-mcard--${cardTone(s)}`"
        :data-directory-site="s.id"
      >
        <div class="si-mbadges">
          <span v-if="ageText(s)" class="si-mpill si-mpill--age">{{ ageText(s) }}</span>
          <span v-if="annivText(s)" class="si-mpill" :class="`si-mpill--${annivTone(s)}`">{{
            annivText(s)
          }}</span>
          <span v-if="s.monitor?.site_type" class="si-mpill si-mpill--type">{{
            s.monitor.site_type
          }}</span>
          <span class="si-mpill si-mpill--status" :class="`si-mpill--${statusTone(s)}`"
            ><i class="si-mdot"></i>{{ statusText(s) }}</span
          >
        </div>
        <div class="si-mident">
          <SiteIcon :site="s" />
          <div class="si-mmain">
            <div class="si-mname-row">
              <button
                type="button"
                class="si-name-open si-mname"
                :title="`查看 ${s.name} 详情`"
                @click="emit('open', s.id)"
              >
                <b>{{ s.name }}</b>
              </button>
              <span
                v-if="!config.privacy && featureFor(s)"
                class="si-name-feat"
                :title="featureFor(s)"
                >{{ featureFor(s) }}</span
              >
              <button
                :aria-pressed="favorite"
                :aria-label="`${favorite ? '取消收藏' : '收藏'} ${s.name}`"
                class="si-star"
                :disabled="saving"
                @click="emit('favorite', s.id)"
              >
                {{ favorite ? '★' : '☆' }}
              </button>
            </div>
            <div v-if="!config.privacy && (s.level || pageAgeText(s))" class="si-msub si-msub--dim">
              <button
                v-if="s.level"
                type="button"
                class="si-level-link"
                :aria-label="`查看 ${s.name} 等级信息`"
                @click.stop="emit('level', s.id)"
              >
                {{ s.level }}
              </button>
              <template v-if="s.level && pageAgeText(s)"> · </template>
              <template v-if="pageAgeText(s)">P龄 {{ pageAgeText(s) }}</template>
            </div>
          </div>
        </div>
        <button type="button" class="si-site-info si-mmetrics" @click="emit('open', s.id)">
          <span class="si-grid si-mgrid"
            ><span v-for="c in monitorCells(s)" :key="c.label"
              >{{ c.label }}<b :class="{ 'si-mnone': c.none }">{{ c.value }}</b></span
            ></span
          >
          <span class="si-mfoot">
            <span class="si-mflow"
              ><template v-if="p && (p.up != null || p.down != null)"
                ><b>{{ flowDay(p.day, today) }} ↑ {{ approx(p.up ?? null, p.up_approx) }}</b
                ><b>↓ {{ approx(p.down ?? null, p.down_approx) }}</b></template
              ><b v-else>暂无增量</b
              ><small v-if="updatedShort(s)">· {{ updatedShort(s) }}</small></span
            >
            <span v-if="s.alerts.length" class="si-malert" :title="s.alerts.join(' · ')">{{
              s.alerts.join(' · ')
            }}</span>
            <span
              v-if="retentionText(s)"
              class="si-mpill si-mret"
              :class="`si-mpill--${retentionTone(s)}`"
              >{{ retentionText(s) }}</span
            >
          </span>
          <span v-if="!config.privacy && s.retention?.zero_warning" class="si-warn si-mzero"
            >新户提醒 · {{ s.retention.zero_warning }}</span
          >
        </button>
      </article>
    </div>
  </template>
  <template v-else>
    <div v-if="!rows.length" class="si-empty">未找到符合条件的站点</div>
    <div class="si-sites">
      <article
        v-for="{ s, p, favorite } in rows"
        :key="s.id"
        class="si-card"
        :data-directory-site="s.id"
      >
        <div class="si-row">
          <SiteIcon :site="s" />
          <div class="si-flex si-name">
            <span
              ><span class="si-name-line"
                ><button type="button" class="si-name-open" @click="emit('open', s.id)">
                  <b>{{ s.name }}</b></button
                ><span
                  v-if="!config.privacy && featureFor(s)"
                  class="si-name-feat"
                  :title="featureFor(s)"
                  >{{ featureFor(s) }}</span
                ></span
              ><small v-if="!config.privacy" class="si-muted"
                ><template v-if="s.username">{{ s.username }}</template
                ><template v-if="s.username && s.level"> · </template
                ><button
                  v-if="s.level"
                  type="button"
                  class="si-level-link"
                  :aria-label="`查看 ${s.name} 等级信息`"
                  @click.stop="emit('level', s.id)"
                >
                  {{ s.level }}
                </button></small
              ></span
            >
          </div>
          <button
            :aria-pressed="favorite"
            :aria-label="`${favorite ? '取消收藏' : '收藏'} ${s.name}`"
            class="si-star"
            :disabled="saving"
            @click="emit('favorite', s.id)"
          >
            {{ favorite ? '★' : '☆' }}
          </button>
        </div>
        <button class="si-site-info" @click="emit('open', s.id)">
          <span v-if="s.retention" class="si-row retention-line">
            <RetentionState :retention="s.retention" :privacy="config.privacy" />
          </span>
          <span v-if="!config.privacy && s.retention?.zero_warning" class="si-warn">
            新户提醒 · {{ s.retention.zero_warning }}
          </span>
          <span class="si-grid"
            ><span
              v-for="c in cells(s)"
              :key="c.label"
              :class="{ 'si-pageage-cell': c.pageage }"
              :title="c.title"
              >{{ c.label }}<b :class="{ 'si-pageage-none': c.none }">{{ c.value }}</b
              ><small v-if="c.sub">{{ c.sub }}</small></span
            ></span
          ><span class="si-row"
            ><template v-if="p && (p.up != null || p.down != null)"
              ><b>{{ flowDay(p.day, today) }} ↑ {{ approx(p.up ?? null, p.up_approx) }}</b
              ><b>↓ {{ approx(p.down ?? null, p.down_approx) }}</b></template
            ><b v-else>暂无增量</b></span
          ><span class="si-row si-muted"
            ><span :class="s.alerts.length ? 'si-warn' : 'si-pos'">{{
              s.alerts.join(' · ') || '数据正常'
            }}</span
            >{{ s.updated || '暂无数据' }} ›</span
          >
        </button>
      </article>
    </div>
  </template>
</template>
<style scoped>
.retention-line {
  font-size: 13px;
  line-height: 1.45;
}
@container insights (max-width: 500px) {
  .si-filters select {
    padding-inline: 8px;
  }
}
</style>
