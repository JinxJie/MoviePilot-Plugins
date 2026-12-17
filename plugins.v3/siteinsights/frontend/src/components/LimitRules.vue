<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { payload } from '../model';
import { limitRules, siteMatches, type LimitRule } from './limitRules';

const props = withDefaults(
  defineProps<{
    embedded?: boolean;
    api?: { get(path: string): Promise<unknown> };
    pluginId?: string;
    version?: string;
  }>(),
  { embedded: false, api: undefined, pluginId: '', version: '' },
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
type DisplayRule = LimitRule & { auto: boolean };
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
const rows = computed<DisplayRule[]>(() => {
  const base: DisplayRule[] = limitRules.map((row) => ({ ...row, auto: false }));
  const extras: DisplayRule[] = [];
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
    if (!entry.site_name) continue;
    const box = values.box === '黑盒' || values.box === '白盒' ? values.box : '—';
    extras.push({
      site: entry.site_name,
      box,
      user: values.user || '—',
      vip: values.vip || '—',
      limit72h: values.limit72h || '—',
      upload: values.upload || '—',
      home: values.home || '—',
      boxUpload: values.boxUpload || '—',
      note: values.note || '—',
      auto: true,
    });
  }
  extras.sort((a, b) => a.site.localeCompare(b.site, 'zh-CN'));
  return [...base, ...extras];
});

const columns = [
  { key: 'site', label: '站点名称' },
  { key: 'box', label: '是否黑盒' },
  { key: 'user', label: '普通用户刷流限速' },
  { key: 'vip', label: 'VIP刷流限速' },
  { key: 'limit72h', label: '72h上传量限制' },
  { key: 'upload', label: '发种限速' },
  { key: 'home', label: '家宽发种计算上传' },
  { key: 'boxUpload', label: '盒子发种计算上传' },
  { key: 'note', label: '备注' },
] as const;

function tone(value: string) {
  if (value === '无限制') return 'limit-free';
  if (value === '—') return 'limit-none';
  return '';
}
</script>
<template>
  <section :class="embedded ? 'limit-embedded' : 'si-card limit-card'">
    <div v-if="!embedded" class="si-row limit-head">
      <h2 class="si-heading">站点限速规则</h2>
      <button type="button" @click="emit('more')">全部 {{ rows.length }} 站</button>
    </div>
    <p class="si-muted limit-note">
      根据站点自动补充，站点排名不分先后，数据仅供参考，具体以站点规则为准。
    </p>
    <div class="limit-scroll">
      <table class="limit-table">
        <colgroup>
          <col style="width: 9%" />
          <col style="width: 5.8%" />
          <col style="width: 13%" />
          <col style="width: 8.5%" />
          <col style="width: 13.5%" />
          <col style="width: 7%" />
          <col style="width: 9%" />
          <col style="width: 9%" />
          <col style="width: 25.2%" />
        </colgroup>
        <thead>
          <tr>
            <th v-for="col in columns" :key="col.key" scope="col">{{ col.label }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.site">
            <td data-label="站点名称" class="limit-site">
              <b>{{ row.site }}</b>
              <span v-if="row.auto" class="auto-tag" title="部分字段由站点规则自动识别">自动</span>
            </td>
            <td data-label="是否黑盒">
              <span class="box-tag" :class="row.box === '黑盒' ? 'box-black' : 'box-white'">{{
                row.box
              }}</span>
            </td>
            <td data-label="普通用户刷流限速" :class="tone(row.user)">
              <template v-if="row.user.includes(' / ')">
                <span v-for="(part, i) in row.user.split(' / ')" :key="i" class="limit-line">{{
                  part
                }}</span>
              </template>
              <template v-else>{{ row.user }}</template>
            </td>
            <td data-label="VIP刷流限速" :class="tone(row.vip)">{{ row.vip }}</td>
            <td data-label="72h上传量限制" :class="tone(row.limit72h)">{{ row.limit72h }}</td>
            <td data-label="发种限速" :class="tone(row.upload)">{{ row.upload }}</td>
            <td data-label="家宽发种计算上传" :class="tone(row.home)">{{ row.home }}</td>
            <td data-label="盒子发种计算上传" :class="tone(row.boxUpload)">{{ row.boxUpload }}</td>
            <td data-label="备注" class="limit-remark" :class="tone(row.note)">{{ row.note }}</td>
          </tr>
        </tbody>
      </table>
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
  margin-bottom: 6px;
}
.limit-note {
  margin: 0 0 10px;
  line-height: 1.6;
}
.limit-credit {
  margin: 10px 0 0;
  font-size: 12px;
}
.limit-note a,
.limit-credit a {
  color: var(--blue);
  text-decoration: underline;
  text-underline-offset: 2px;
}
.limit-embedded .limit-scroll {
  max-height: 540px;
}
.limit-scroll {
  max-height: 540px;
  overflow: auto;
  border: 1px solid var(--sep);
  border-radius: 14px;
  scrollbar-width: thin;
  scrollbar-color: color-mix(in srgb, var(--muted) 45%, transparent) transparent;
}
.limit-scroll::-webkit-scrollbar,
.limit-scroll::-webkit-scrollbar {
  width: 7px;
  height: 7px;
}
.limit-scroll::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: color-mix(in srgb, var(--muted) 42%, transparent);
}
.limit-table {
  width: 100%;
  min-width: 0;
  table-layout: fixed;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 12px;
  line-height: 1.5;
}
.limit-table th {
  position: sticky;
  top: 0;
  z-index: 2;
  padding: 8px;
  background: var(--track);
  color: var(--muted);
  font-size: 12px;
  font-weight: 600;
  text-align: left;
  white-space: normal;
  line-height: 1.4;
}
.limit-table th:first-child {
  border-top-left-radius: 13px;
}
.limit-table th:last-child {
  border-top-right-radius: 13px;
}
.limit-table td {
  padding: 8px;
  border-top: 1px solid var(--sep);
  color: var(--text);
  vertical-align: top;
  white-space: normal;
  overflow-wrap: anywhere;
}
.limit-line {
  display: block;
}
.limit-table tbody tr:first-child td {
  border-top: 0;
}
.limit-table tbody tr:hover td {
  background: color-mix(in srgb, var(--blue) 5%, transparent);
}
.limit-site {
  white-space: nowrap;
}
.limit-site b {
  font-weight: 650;
}
.box-tag {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 40px;
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}
.box-black {
  background: var(--text);
  color: var(--card);
}
.box-white {
  background: var(--track);
  color: var(--text);
  box-shadow: inset 0 0 0 1px var(--sep);
}
.limit-free {
  color: var(--green);
}
.limit-none {
  color: var(--muted);
}
.limit-remark {
  color: var(--muted);
}
.auto-tag {
  display: inline-block;
  margin-left: 5px;
  padding: 1px 5px;
  border-radius: 999px;
  background: var(--tint);
  color: var(--blue);
  font-size: 10.5px;
  font-weight: 500;
  vertical-align: 1px;
}
@container insights (max-width: 760px) {
  .limit-head {
    flex-wrap: wrap;
  }
  .limit-head button {
    margin-left: auto;
  }
  .limit-scroll {
    max-height: 560px;
    border: 1px solid var(--sep);
    border-radius: 14px;
    overflow: auto;
  }
  .limit-table,
  .limit-table tbody,
  .limit-table tr,
  .limit-table td {
    display: block;
    width: 100%;
    min-width: 0;
  }
  .limit-table thead {
    display: none;
  }
  .limit-table tr {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 7px 12px;
    padding: 12px;
    margin-bottom: 10px;
    border: 1px solid var(--sep);
    border-radius: 14px;
    background: color-mix(in srgb, var(--card) 78%, transparent);
  }
  .limit-table td {
    padding: 0;
    border: 0;
    font-size: 12.5px;
    white-space: normal;
    overflow-wrap: anywhere;
  }
  .limit-table td .limit-line {
    display: inline;
  }
  .limit-table td .limit-line + .limit-line::before {
    content: ' / ';
  }
  .limit-table td::before {
    content: attr(data-label);
    display: block;
    margin-bottom: 1px;
    color: var(--muted);
    font-size: 11px;
  }
  .limit-table td.limit-site,
  .limit-table td[data-label='是否黑盒'] {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .limit-table td.limit-site::before,
  .limit-table td[data-label='是否黑盒']::before {
    display: none;
  }
  .limit-site {
    font-size: 14px;
  }
  .limit-table td.limit-remark {
    grid-column: 1/-1;
    max-width: none;
    padding-top: 7px;
    border-top: 1px dashed var(--sep);
  }
}
</style>
