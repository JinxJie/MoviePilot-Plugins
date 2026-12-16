<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { payload } from '../model';

const props = withDefaults(
  defineProps<{
    api: { get(path: string): Promise<unknown> };
    pluginId: string;
    siteId: string;
    version?: string;
  }>(),
  { version: '' },
);

type LimitSource = { title?: string; url?: string; quotes?: string[] };
type LimitExtract = {
  site_id?: string;
  site_name?: string;
  verified_at?: string;
  sources?: LimitSource[];
};
const entry = ref<LimitExtract | null>(null);
const sources = computed(() =>
  (entry.value?.sources ?? []).filter((source) => (source.quotes ?? []).length > 0),
);

async function load() {
  try {
    const result = payload<{ entries?: LimitExtract[] }>(
      await props.api.get(`plugin/${props.pluginId}/limit-rules`),
    );
    entry.value = (result?.entries ?? []).find((item) => item.site_id === props.siteId) ?? null;
  } catch {
    entry.value = null;
  }
}
onMounted(load);
watch(() => [props.pluginId, props.siteId, props.version], load);
</script>
<template>
  <section class="si-card rule-excerpts">
    <div class="si-row rule-excerpts-head">
      <h2 class="si-heading">站点规则摘录</h2>
      <span v-if="entry?.verified_at" class="si-muted">{{ entry.verified_at }}</span>
    </div>
    <p class="si-muted rule-excerpts-note">
      自动摘自站点规则 / FAQ / Wiki 的盒子与限速条款原文，仅供补充参考，具体以站点原文为准。
    </p>
    <div v-if="sources.length" class="rule-excerpts-list">
      <div v-for="(source, index) in sources" :key="index" class="rule-source">
        <a v-if="source.url" :href="source.url" target="_blank" rel="noopener noreferrer"
          >{{ source.title || '站点规则' }} ↗</a
        >
        <span v-else>{{ source.title || '站点规则' }}</span>
        <ul>
          <li v-for="(quote, quoteIndex) in source.quotes" :key="quoteIndex">{{ quote }}</li>
        </ul>
      </div>
    </div>
    <p v-else class="si-muted rule-excerpts-empty">
      暂未从站点规则中识别到盒子 / 限速条款，重新获取站规后会自动补充。
    </p>
  </section>
</template>
<style scoped>
.rule-excerpts-head {
  align-items: baseline;
  gap: 10px;
}
.rule-excerpts-head .si-muted {
  margin-left: auto;
  font-size: 12px;
}
.rule-excerpts-note {
  margin: 2px 0 10px;
  line-height: 1.6;
}
.rule-excerpts-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.rule-source a {
  color: var(--blue);
  font-size: 13px;
  font-weight: 600;
  text-decoration: none;
}
.rule-source a:hover {
  text-decoration: underline;
}
.rule-source > span {
  font-size: 13px;
  font-weight: 600;
}
.rule-source ul {
  margin: 5px 0 0;
  padding-left: 18px;
  color: var(--muted);
  font-size: 12.5px;
  line-height: 1.7;
}
.rule-source li + li {
  margin-top: 3px;
}
.rule-excerpts-empty {
  margin: 0;
}
</style>
