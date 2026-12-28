<script setup lang="ts">
import { computed, ref } from 'vue';
import SiteIcon from './SiteIcon.vue';
import type { Site } from '../model';

const props = defineProps<{ insight: string; issues: Site[] }>();
const emit = defineEmits<{ open: [id: string]; more: [] }>();
const SEVERE = /分享率|上传无增长|下降|失败|无有效快照/;
const COLLAPSED = 9;
const MAX_GROUPS = 4;
const TOP_GROUPS = 2;

type GroupEntry = { site: Site; label: string };
type BoardGroup = {
  key: string;
  title: string;
  tone: 'neg' | 'warn';
  entries: GroupEntry[];
};

const expanded = ref<Record<string, boolean>>({});

function alertTone(alert: string): 'neg' | 'warn' {
  return SEVERE.test(alert) ? 'neg' : 'warn';
}

/** 带动态数字的告警归为同一类，避免同类问题因百分比/天数不同被拆成多组。 */
function alertKey(alert: string): string {
  if (/^连续\s*\d+\s*天上传无增长$/.test(alert)) return '连续上传无增长';
  if (/^\d+\s*条未读消息$/.test(alert)) return '未读消息';
  const drop = alert.match(/^(.*?)下降\s*\d+%$/);
  if (drop) return `${drop[1]}下降`;
  return alert;
}

function groupIcon(title: string): 'trend' | 'snapshot' | 'mail' | 'alert' {
  if (title.includes('快照')) return 'snapshot';
  if (title.includes('未读')) return 'mail';
  if (/上传|下降|增长/.test(title)) return 'trend';
  return 'alert';
}

/** 同类型告警聚成一组，严重类型排在前面，其余保持出现顺序。 */
const groups = computed<BoardGroup[]>(() => {
  const map = new Map<string, BoardGroup & { labels: Set<string> }>();
  for (const site of props.issues) {
    const seen = new Set<string>();
    for (const alert of site.alerts) {
      const label = alert.trim();
      if (!label) continue;
      const key = alertKey(label);
      if (seen.has(key)) continue;
      seen.add(key);
      let group = map.get(key);
      if (!group) {
        group = {
          key,
          title: key,
          tone: alertTone(label),
          entries: [],
          labels: new Set<string>(),
        };
        map.set(key, group);
      }
      group.labels.add(label);
      group.entries.push({ site, label });
    }
  }
  return [...map.values()]
    .map(({ labels, ...group }) => ({
      ...group,
      title: labels.size === 1 ? ([...labels][0] ?? group.key) : group.key,
    }))
    .sort((a, b) => Number(a.tone === 'warn') - Number(b.tone === 'warn'));
});

/** 超过 4 类告警时只展示最多的两类，其余在底部合并为一行入口，避免大卡片占满总览。 */
const shownGroups = computed(() => {
  if (groups.value.length <= MAX_GROUPS) return groups.value;
  return [...groups.value].sort((a, b) => b.entries.length - a.entries.length).slice(0, TOP_GROUPS);
});
const hiddenGroups = computed(() => {
  if (groups.value.length <= MAX_GROUPS) return [];
  const shown = new Set(shownGroups.value.map((group) => group.key));
  return groups.value.filter((group) => !shown.has(group.key));
});
const hiddenSiteCount = computed(
  () =>
    new Set(hiddenGroups.value.flatMap((group) => group.entries.map((entry) => entry.site.id)))
      .size,
);

function expand(key: string) {
  expanded.value = { ...expanded.value, [key]: true };
}
</script>
<template>
  <section v-if="insight || issues.length" class="si-card insight-card">
    <header class="insight-head">
      <h2 class="si-heading">数据洞察</h2>
      <button v-if="issues.length" type="button" @click="emit('more')">
        全部 {{ issues.length }} 站
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
      </button>
    </header>
    <p v-if="insight" class="insight-summary">{{ insight }}</p>
    <div v-if="shownGroups.length" class="board">
      <section
        v-for="group in shownGroups"
        :key="group.key"
        class="col"
        :class="`tone-${group.tone}`"
        :aria-label="`${group.title}，${group.entries.length} 站`"
      >
        <div class="hero">
          <div class="hero-top">
            <svg v-if="groupIcon(group.title) === 'trend'" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M4 7l6 6 4-4 7 8" />
              <path d="M21 12v5h-5" />
            </svg>
            <svg
              v-else-if="groupIcon(group.title) === 'snapshot'"
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <rect x="3" y="5" width="18" height="14" rx="3" />
              <circle cx="9" cy="10" r="1.4" />
              <path d="M4.5 17l4.5-4 3.5 3 3-2 4 3.5" />
            </svg>
            <svg
              v-else-if="groupIcon(group.title) === 'mail'"
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <rect x="3" y="5" width="18" height="14" rx="3" />
              <path d="m4 8 8 6 8-6" />
            </svg>
            <svg v-else viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 4 3 20h18L12 4Z" />
              <path d="M12 10v4" />
              <path d="M12 17h.01" />
            </svg>
            <span>{{ group.title }}</span>
          </div>
          <div class="hero-num">{{ group.entries.length }}<span>站待关注</span></div>
        </div>
        <div class="sites" :class="{ 'is-open': expanded[group.key] }">
          <div
            v-for="entry in group.entries"
            :key="entry.site.id"
            class="chip"
            :title="`${entry.site.name} · ${entry.label}`"
          >
            <SiteIcon :site="entry.site" small />
            <span class="chip-name">{{ entry.site.name }}</span>
            <button
              type="button"
              class="chip-open"
              :aria-label="`查看${entry.site.name}详情`"
              @click.stop="emit('open', entry.site.id)"
            />
          </div>
          <button
            v-if="group.entries.length > COLLAPSED && !expanded[group.key]"
            type="button"
            class="expand-btn"
            @click="expand(group.key)"
          >
            展开其余 {{ group.entries.length - COLLAPSED }} 站
          </button>
        </div>
      </section>
      <button v-if="hiddenGroups.length" type="button" class="rest" @click="emit('more')">
        <span
          >另有 {{ hiddenGroups.length }} 类告警、{{ hiddenSiteCount }} 站：{{
            hiddenGroups.map((group) => group.key).join('、')
          }}</span
        >
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
      </button>
    </div>
    <p v-else class="si-muted insight-empty">当前没有站点异常或提示。</p>
  </section>
</template>
<style scoped>
.insight-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.insight-head button {
  display: inline-flex;
  align-items: center;
  gap: 1px;
  flex: none;
  padding: 4px 2px;
  border-radius: 8px;
  font-size: 13px;
  font-weight: 550;
  line-height: 1.4;
}
.insight-head button svg {
  width: 15px;
  height: 15px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.9;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.insight-summary {
  margin: 0 0 11px;
  font-size: 13px;
  line-height: 1.55;
}
.insight-empty {
  margin: 0;
}
.board {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  align-items: start;
}
.col {
  --tone: var(--muted);
  --cool: var(--teal);
  min-width: 0;
  padding: 12px;
  border-radius: 18px;
  background: color-mix(
    in srgb,
    var(--cool) 4.5%,
    color-mix(in srgb, var(--card) 54%, transparent)
  );
  border: 1px solid color-mix(in srgb, var(--cool) 13%, var(--glass-line));
  box-shadow: inset 0 1px 0 var(--glass-glint);
}
.col:nth-child(even) {
  --cool: var(--purple);
}
.col.tone-neg {
  --tone: var(--red);
}
.col.tone-warn {
  --tone: var(--orange);
}
.hero {
  position: relative;
  overflow: hidden;
  display: grid;
  gap: 4px;
  padding: 12px 14px 11px;
  border-radius: 14px;
  color: var(--text);
  background: radial-gradient(
      125% 170% at 100% 0%,
      color-mix(in srgb, var(--cool) 15%, transparent),
      transparent 58%
    ),
    linear-gradient(
      122deg,
      color-mix(in srgb, var(--card) 82%, transparent),
      color-mix(in srgb, var(--card) 56%, transparent)
    );
  border: 1px solid color-mix(in srgb, var(--cool) 16%, var(--glass-line));
  box-shadow:
    inset 0 1px 0 var(--glass-glint),
    0 4px 14px color-mix(in srgb, var(--cool) 6%, transparent);
}
.hero::before {
  content: '';
  position: absolute;
  right: -9%;
  top: -34%;
  width: 48%;
  aspect-ratio: 1;
  border-radius: 48% 52% 34% 66%;
  transform: rotate(34deg);
  background: repeating-radial-gradient(
    ellipse at 80% 20%,
    transparent 0 7px,
    color-mix(in srgb, var(--cool) 16%, transparent) 8px,
    transparent 9px 12px
  );
  -webkit-mask-image: linear-gradient(90deg, transparent, #000 55%);
  mask-image: linear-gradient(90deg, transparent, #000 55%);
}
.hero > * {
  position: relative;
}
.hero-top {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 650;
  line-height: 1.4;
}
.hero-top svg {
  flex: none;
  width: 15px;
  height: 15px;
  color: var(--tone);
  fill: none;
  stroke: currentColor;
  stroke-width: 2;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.hero-num {
  display: flex;
  align-items: baseline;
  gap: 4px;
  font-size: 31px;
  font-weight: 700;
  line-height: 1.15;
  letter-spacing: -0.025em;
}
.hero-num span {
  font-size: 12px;
  font-weight: 550;
  letter-spacing: 0;
  color: var(--muted);
}
.sites {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}
.chip {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 10px 0 5px;
  border-radius: 999px;
  color: var(--text);
  background: color-mix(in srgb, var(--card) 70%, transparent);
  border: 1px solid color-mix(in srgb, var(--glass-line) 92%, var(--sep));
  box-shadow:
    inset 0 1px 0 #ffffffb8,
    0 1px 2px #1a2b4a0a;
  font-size: 12px;
  font-weight: 550;
  line-height: 1;
  white-space: nowrap;
  transition:
    border-color 0.18s,
    background 0.18s,
    transform 0.18s;
}
.chip:hover {
  border-color: color-mix(in srgb, var(--blue) 36%, var(--sep));
  background: color-mix(in srgb, var(--card) 88%, transparent);
  transform: translateY(-1px);
}
.chip :deep(.si-icon) {
  width: 21px;
  height: 21px;
  border-radius: 6px;
  font-size: 10px;
}
.chip :deep(a.si-icon) {
  position: relative;
  z-index: 2;
}
.chip-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 132px;
  pointer-events: none;
}
.chip-open {
  position: absolute;
  inset: 0;
  z-index: 1;
  padding: 0;
  border-radius: inherit;
  cursor: pointer;
}
.expand-btn {
  display: none;
  align-items: center;
  height: 30px;
  padding: 0 11px;
  border-radius: 999px;
  border: 1px dashed color-mix(in srgb, var(--blue) 38%, transparent);
  background: color-mix(in srgb, var(--blue) 6%, transparent);
  color: var(--blue);
  font-size: 12px;
  font-weight: 550;
  white-space: nowrap;
}
.rest {
  grid-column: 1 / -1;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  min-height: 38px;
  padding: 7px 12px;
  border-radius: 13px;
  border: 1px dashed color-mix(in srgb, var(--sep) 96%, var(--muted));
  background: color-mix(in srgb, var(--card) 42%, transparent);
  color: var(--muted);
  font-size: 12.5px;
  line-height: 1.5;
  text-align: left;
  transition:
    border-color 0.18s,
    background 0.18s;
}
.rest:hover {
  border-color: color-mix(in srgb, var(--blue) 32%, var(--sep));
  background: color-mix(in srgb, var(--card) 62%, transparent);
  color: var(--text);
}
.rest span {
  min-width: 0;
  overflow-wrap: anywhere;
}
.rest svg {
  flex: none;
  width: 14px;
  height: 14px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.9;
  stroke-linecap: round;
  stroke-linejoin: round;
}
@container insights (max-width: 700px) {
  .board {
    grid-template-columns: minmax(0, 1fr);
    gap: 10px;
  }
}
@container insights (max-width: 520px) {
  .insight-head {
    margin-bottom: 9px;
  }
  .insight-summary {
    margin-bottom: 10px;
    font-size: 12.5px;
  }
  .col {
    padding: 10px;
    border-radius: 16px;
  }
  .hero {
    padding: 10px 12px 9px;
    border-radius: 13px;
    gap: 2px;
  }
  .hero-top {
    font-size: 12px;
  }
  .hero-num {
    font-size: 26px;
  }
  .sites {
    margin-top: 8px;
    gap: 6px;
  }
  .sites:not(.is-open) .chip:nth-child(n + 10) {
    display: none;
  }
  .chip {
    height: 30px;
    padding: 0 9px 0 5px;
    gap: 5px;
  }
  .chip :deep(.si-icon) {
    width: 20px;
    height: 20px;
  }
  .expand-btn {
    display: inline-flex;
  }
  .rest {
    min-height: 36px;
    padding: 7px 10px;
    font-size: 12px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .chip {
    transition: none;
  }
  .chip:hover {
    transform: none;
  }
}
</style>
