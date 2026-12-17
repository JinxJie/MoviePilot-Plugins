<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import SiteRow from './SiteRow.vue';
import type { Site } from '../model';

defineProps<{ insight: string; issues: Site[] }>();
const emit = defineEmits<{ open: [id: string]; more: [] }>();
const SEVERE = /分享率|上传无增长|下降|失败|无有效快照/;
function alertTone(alert: string) {
  return SEVERE.test(alert) ? 'insight-chip-neg' : 'insight-chip-warn';
}
</script>
<template>
  <section v-if="insight || issues.length" class="si-card insight-card">
    <div class="si-row insight-head">
      <div>
        <h2 class="si-heading">数据洞察</h2>
        <p class="si-muted insight-sub">汇总近期流量变化与需要关注的站点提示。</p>
      </div>
      <button v-if="issues.length" type="button" @click="emit('more')">
        全部 {{ issues.length }} 站
      </button>
    </div>
    <div v-if="insight" class="insight-callout">
      <span class="insight-callout-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24"><path d="m4 16 5-5 4 3 7-8M15 6h5v5" /></svg>
      </span>
      <p>{{ insight }}</p>
    </div>
    <div v-if="issues.length" class="insight-list insight-list-scroll">
      <SiteRow
        v-for="s in issues"
        :key="s.id"
        :name="s.name"
        class="insight-row"
        @open="emit('open', s.id)"
      >
        <span class="insight-site"
          ><SiteIcon :site="s" small /><b>{{ s.name }}</b></span
        >
        <span class="insight-alerts">
          <span
            v-for="alert in s.alerts"
            :key="alert"
            class="insight-chip"
            :class="alertTone(alert)"
            >{{ alert }}</span
          >
        </span>
      </SiteRow>
    </div>
    <p v-if="!issues.length" class="si-muted insight-empty">当前没有站点异常或提示。</p>
  </section>
</template>
<style scoped>
.insight-head {
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 10px;
}
.insight-sub {
  margin: 4px 0 0;
}
.insight-callout {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 11px 13px;
  margin-bottom: 10px;
  border-radius: 14px;
  background: color-mix(in srgb, var(--blue) 9%, var(--track));
  border: 1px solid color-mix(in srgb, var(--blue) 16%, var(--sep));
}
.insight-callout-icon {
  flex: none;
  width: 18px;
  height: 18px;
  color: var(--blue);
  display: inline-flex;
  margin-top: 1px;
}
.insight-callout-icon svg {
  width: 100%;
  height: 100%;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.insight-callout p {
  margin: 0;
  color: var(--text);
  font-size: 13px;
  line-height: 1.6;
}
.insight-list-scroll {
  max-height: 292px;
  overflow: auto;
  scrollbar-width: thin;
  scrollbar-color: color-mix(in srgb, var(--muted) 45%, transparent) transparent;
  padding-right: 4px;
}
.insight-list-scroll::-webkit-scrollbar {
  width: 7px;
  height: 7px;
}
.insight-list-scroll::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: color-mix(in srgb, var(--muted) 42%, transparent);
}
.insight-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 2px;
  border-top: 1px solid var(--sep);
  min-height: 44px;
}
.insight-row:first-child {
  border-top: 0;
}
.insight-row:hover b {
  color: var(--blue);
}
.insight-site {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex: 0 1 auto;
  min-width: 0;
  padding-top: 2px;
}
.insight-site b {
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.insight-alerts {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 5px;
  min-width: 0;
}
.insight-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  line-height: 1.5;
  white-space: nowrap;
}
.insight-chip-neg {
  color: var(--red);
  background: color-mix(in srgb, var(--red) 10%, transparent);
}
.insight-chip-warn {
  color: var(--orange);
  background: color-mix(in srgb, var(--orange) 12%, transparent);
}
.insight-empty {
  margin: 0;
}
@container insights (min-width: 620px) {
  .insight-list-scroll {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 9px;
    align-content: start;
    max-height: 302px;
    padding: 1px 6px 1px 1px;
  }
  .insight-row {
    flex-direction: column;
    align-items: flex-start;
    justify-content: flex-start;
    gap: 7px;
    min-height: 0;
    padding: 10px 12px;
    border: 1px solid color-mix(in srgb, var(--sep) 80%, transparent);
    border-radius: 14px;
    background: color-mix(in srgb, var(--track) 42%, transparent);
    transition:
      border-color 0.18s,
      background 0.18s;
  }
  .insight-row:first-child {
    border-top: 1px solid color-mix(in srgb, var(--sep) 80%, transparent);
  }
  .insight-row:hover {
    border-color: color-mix(in srgb, var(--blue) 35%, var(--sep));
    background: color-mix(in srgb, var(--blue) 5%, var(--track));
  }
  .insight-site {
    width: 100%;
    padding-top: 0;
  }
  .insight-site b {
    font-size: 13.5px;
  }
  .insight-alerts {
    justify-content: flex-start;
    width: 100%;
    gap: 4px;
  }
  .insight-chip {
    padding: 1px 7px;
    font-size: 11.5px;
  }
}
@container insights (min-width: 960px) {
  .insight-list-scroll {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@container insights (max-width: 520px) {
  .insight-head {
    flex-wrap: wrap;
  }
  .insight-head button {
    margin-left: auto;
  }
  .insight-row {
    flex-direction: column;
    gap: 6px;
  }
  .insight-alerts {
    justify-content: flex-start;
    padding-left: 28px;
  }
}
</style>
