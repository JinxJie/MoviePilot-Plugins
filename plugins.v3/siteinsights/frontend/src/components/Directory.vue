<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import { computed, ref } from 'vue';
import { type Site, type Config, approx, flowDay, fmt, pageAge } from '../model';
import RetentionState from './RetentionState.vue';
import { notExempt, urgentFirst } from './retention';
import { featureFor } from './siteFeatures';
const props = defineProps<{ sites: Site[]; config: Config; today: string; saving: boolean }>();
const emit = defineEmits<{ open: [id: string]; favorite: [id: string]; level: [id: string] }>();
const query = ref(''),
  filter = ref('全部'),
  sort = ref('默认'),
  group = ref(''),
  view = ref(props.config.view);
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
const rows = computed(() =>
  props.sites
    .map((s) => {
      const p = s.history.at(-1),
        favorite = props.config.favorites.includes(s.id);
      const stats = {
        上传增量: p?.up,
        下载增量: p?.down,
        累计上传: p?.upload,
        累计下载: p?.download,
        分享率: p?.ratio,
        做种数量: p?.seeding,
        做种体积: p?.size,
        注册时间: Date.parse(s.joined),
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
      };
      const rank = stats[sort.value as keyof typeof stats];
      const index = props.config.order.indexOf(s.id);
      return {
        s,
        p,
        favorite,
        match: filter.value === '全部' || filters[filter.value as keyof typeof filters],
        rank: rank == null || !Number.isFinite(rank) ? -Infinity : rank,
        index: index === -1 ? Infinity : index,
      };
    })
    .filter(
      (r) =>
        r.match &&
        r.s.name.toLowerCase().includes(query.value.trim().toLowerCase()) &&
        (!group.value || props.config.groups[r.s.id] === group.value),
    )
    .sort((a, b) =>
      sort.value === '保号紧急优先' ||
      (sort.value === '默认' && ['未保号', '待确认'].includes(filter.value))
        ? urgentFirst(a.s, b.s)
        : sort.value === '默认'
          ? Number(b.favorite) - Number(a.favorite) || a.index - b.index
          : b.rank - a.rank,
    ),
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
    ><button @click="view = view === 'cards' ? 'list' : 'cards'">
      {{ view === 'cards' ? '列表' : '卡片' }}
    </button>
  </div>
  <div v-if="!rows.length" class="si-empty">未找到符合条件的站点</div>
  <div :class="view === 'cards' ? 'si-sites' : 'si-list'">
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
        <span v-if="view === 'cards'" class="si-grid"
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
<style scoped>
.retention-line {
  font-size: 13px;
  line-height: 1.45;
}
</style>
