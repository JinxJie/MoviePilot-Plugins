<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import SiteRow from './SiteRow.vue';
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref } from 'vue';
import { pageAge, type Profile, type Site } from '../model';
import { featureFor } from './siteFeatures';
const props = defineProps<{
  sites: Site[];
  site?: Site;
  today?: string;
  profile?: Profile | null;
  active: string;
  busy: boolean;
  refreshing?: boolean;
  ready: boolean;
  canClose: boolean;
}>();
const siteAge = computed(() => (props.site ? pageAge(props.site.joined, props.today || '') : ''));
const siteFeature = computed(() => (props.site ? featureFor(props.site) : ''));
const emit = defineEmits<{
  navigate: [tab: string];
  open: [id: string];
  level: [id: string];
  refresh: [];
  settings: [];
  close: [];
}>();
const now = ref(new Date());
const date = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: 'long',
  day: 'numeric',
  weekday: 'long',
});
const greeting = computed(() => {
  const h = now.value.getHours();
  return h < 6 ? '夜深了' : h < 12 ? '早上好' : h < 14 ? '中午好' : h < 18 ? '下午好' : '晚上好';
});
let timer: ReturnType<typeof setInterval> | undefined;
function stop() {
  clearInterval(timer);
  timer = undefined;
}
function start() {
  if (timer !== undefined) return;
  now.value = new Date();
  timer = setInterval(() => (now.value = new Date()), 30000);
}
onMounted(start);
onActivated(start);
onDeactivated(stop);
onBeforeUnmount(stop);
const query = ref('');
const results = computed(() => {
  const q = query.value.trim().toLocaleLowerCase();
  return q
    ? props.sites.filter((s) =>
        [s.name, s.username, s.level].some((t) => t?.toLocaleLowerCase().includes(q)),
      )
    : [];
});
function choose(s?: Site) {
  if (!s) return;
  query.value = '';
  emit('open', s.id);
}
function blur(event: FocusEvent) {
  if (!(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null))
    query.value = '';
}
</script>
<template>
  <header class="si-mast">
    <div class="si-brand">
      <img src="../siteinsights.svg" alt="" />
      SiteInsights
    </div>
    <nav class="si-segment" aria-label="工作台">
      <button
        v-for="tab in ['总览', '站点', '签到']"
        :key="tab"
        :aria-pressed="active === tab && !site"
        @click="emit('navigate', tab)"
      >
        {{ tab }}
      </button>
    </nav>
    <div class="si-tools">
      <button
        :aria-label="refreshing ? '正在刷新站点数据' : '刷新全部站点数据'"
        :title="refreshing ? '正在刷新站点数据' : '刷新全部站点数据'"
        :aria-busy="refreshing"
        :disabled="busy || refreshing"
        @click="emit('refresh')"
      >
        <svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2 6M20 4v7h-7" /></svg>
      </button>
      <button aria-label="设置" :disabled="!ready || busy" @click="emit('settings')">
        <svg viewBox="0 0 24 24">
          <path d="M3 6h6m4 0h8M3 12h11m4 0h3M3 18h3m4 0h11" />
          <circle cx="11" cy="6" r="2" />
          <circle cx="16" cy="12" r="2" />
          <circle cx="8" cy="18" r="2" />
        </svg>
      </button>
      <button v-if="canClose" type="button" aria-label="关闭" title="关闭" @click="emit('close')">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
      </button>
    </div>
  </header>
  <div class="si-context">
    <div class="si-hello">
      <button v-if="site" class="si-back" @click="emit('navigate', active)">
        ‹ 返回{{ active }}
      </button>
      <h1 class="si-site-label">
        <SiteIcon v-if="site" :site="site" />{{
          site?.name ?? (profile?.name ? `${greeting}，${profile.name}` : '欢迎回来')
        }}
      </h1>
      <div class="si-muted">
        <template v-if="site"
          ><template v-if="site.username">{{ site.username }}</template
          ><template v-if="site.username && site.level"> · </template
          ><button
            v-if="site.level"
            type="button"
            class="si-level-link"
            :aria-label="`查看 ${site.name} 等级信息`"
            @click="emit('level', site.id)"
          >
            {{ site.level }}</button
          ><template v-if="site.level"> · </template
          ><template v-if="site.joined"
            >加入于 {{ site.joined.slice(0, 10)
            }}<template v-if="siteAge">
              · <span class="si-pageage-inline">P龄 {{ siteAge }}</span></template
            ></template
          ><span v-else class="si-muted">P龄 —</span></template
        ><template v-else>{{ date.format(now) }} · {{ sites.length }} 个站点</template>
      </div>
      <p v-if="site && siteFeature" class="si-site-feature si-site-feature-detail">
        <span class="tag">站点特色</span><span class="txt">{{ siteFeature }}</span>
      </p>
    </div>
    <div class="si-search" @focusout="blur" @keydown.esc.stop="query = ''">
      <svg aria-hidden="true" viewBox="0 0 24 24">
        <circle cx="10" cy="10" r="7" />
        <path d="m15 15 6 6" />
      </svg>
      <input
        v-model="query"
        aria-label="全局搜索"
        type="search"
        placeholder="搜索站点、账号或等级"
        autocomplete="off"
        @keydown.enter.prevent="!$event.isComposing && choose(results[0])"
      />
      <div v-if="query.trim()" class="si-results">
        <SiteRow
          v-for="s in results"
          :key="s.id"
          :name="s.name"
          @mousedown.prevent
          @open="choose(s)"
        >
          <span class="si-site-label"><SiteIcon :site="s" small />{{ s.name }}</span>
          <small>{{ s.level }}</small></SiteRow
        ><span v-if="!results.length" role="status">没有匹配的站点</span>
      </div>
    </div>
  </div>
</template>
<style scoped>
.si-mast {
  position: sticky;
  top: var(--si-top);
  z-index: 5;
  background: var(--card);
}
.si-context {
  position: relative;
  z-index: 3;
  padding-inline: 12px;
}
.si-mast,
.si-context {
  display: grid;
  grid-template-columns: 1fr minmax(255px, 30%) 1fr;
  align-items: center;
  gap: 22px 12px;
}
.si-brand,
.si-search,
.si-results .si-site-row {
  display: flex;
  align-items: center;
  gap: 9px;
}
.si-brand {
  font-size: 19px;
  font-weight: 740;
  letter-spacing: -0.04em;
}
.si-brand img {
  width: 30px;
  height: auto;
  flex: none;
}
.si-mast .si-segment {
  border-radius: 30px;
}
.si-mast .si-segment button {
  border-radius: 24px;
}
.si-mast .si-segment button[aria-pressed='true'] {
  background: var(--text);
  color: var(--bg);
}
.si-tools {
  justify-self: end;
}
.si-hello {
  grid-column: 1/3;
  min-width: 0;
}
.si-search {
  position: relative;
  min-width: 0;
  width: min(100%, 330px);
  justify-self: end;
}
.si-search svg {
  position: absolute;
  left: 15px;
  width: 18px;
  fill: none;
  stroke: var(--muted);
  stroke-width: 2;
  pointer-events: none;
}
.si-search input[type='search'] {
  width: 100%;
  padding: 11px 16px 11px 42px;
  border-radius: 40px;
  background: var(--card);
  border: 1px solid var(--sep);
}
.si-search input::placeholder {
  color: var(--muted);
}
.si-results {
  position: absolute;
  z-index: 4;
  top: calc(100% + 5px);
  width: 100%;
  max-height: 245px;
  overflow: auto;
  background: var(--card);
  border: 1px solid var(--sep);
  border-radius: 18px;
  padding: 8px;
  box-shadow: 0 18px 35px #0003;
}
.si-results .si-site-row,
.si-results > span {
  width: 100%;
  color: var(--text);
  justify-content: space-between;
  padding: 11px;
  text-align: left;
  border-radius: 12px;
}
.si-results small {
  color: var(--muted);
}
.si-results .si-site-row:hover,
.si-results .si-site-row:focus-within {
  background: var(--track);
}
@container insights (max-width:770px) {
  .si-mast,
  .si-context {
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 12px 5px;
  }
  .si-context {
    padding-inline: 0;
  }
  .si-mast nav {
    grid-row: 2;
    grid-column: 1/-1;
  }
  .si-brand {
    font-size: 16px;
    gap: 5px;
  }
  .si-brand img {
    width: 22px;
  }
  .si-search {
    grid-column: 1/-1;
    width: 100%;
  }
  .si-tools {
    gap: 5px;
  }
  .si-search input[type='search'] {
    font-size: 16px;
  }
}
.si-tools button[aria-busy='true'] svg {
  animation: si-tool-spin 0.9s linear infinite;
}
@keyframes si-tool-spin {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .si-tools button[aria-busy='true'] svg {
    animation: none;
  }
}
</style>
