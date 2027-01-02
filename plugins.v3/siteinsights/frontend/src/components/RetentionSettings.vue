<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import {
  type Config,
  type Entry,
  type RetentionNotifyItem,
  type RetentionRule,
  type SiteAdapter,
  ENGINES,
  ENGINE_LABELS,
  normalizeItemIds,
  retentionNotifyItemIds,
} from '../model';
import SiteIcon from './SiteIcon.vue';

const props = defineProps<{ config: Config; sites: Entry[]; failed: boolean }>();
type Draft = {
  enabled: boolean;
  no_community: boolean;
  exempt: string;
};
function adapterDraft(value?: SiteAdapter): SiteAdapter {
  return {
    engine: value?.engine ?? '',
    profile_url: value?.profile_url ?? '',
    rules_url: value?.rules_url ?? '',
    levels_url: value?.levels_url ?? '',
    level_name_xpath: value?.level_name_xpath ?? '',
    last_login_xpath: value?.last_login_xpath ?? '',
    seed_points_xpath: value?.seed_points_xpath ?? '',
    join_time_xpath: value?.join_time_xpath ?? '',
    bonus_per_hour_xpath: value?.bonus_per_hour_xpath ?? '',
  };
}
function draft(rule?: RetentionRule): Draft {
  return {
    enabled: rule?.enabled ?? true,
    no_community: rule?.no_community ?? false,
    exempt: rule?.exempt.join('，') ?? '',
  };
}
const enabled = ref(false),
  notifyDays = ref<number | ''>(20),
  community = ref(false),
  notify = ref(false),
  time = ref('');
const notifyItems = ref<RetentionNotifyItem[]>([...retentionNotifyItemIds]);
const notifyOpen = ref(false);
const rulesOpen = ref(false);
const rulesSearch = ref('');
const rulesFilter = ref<'all' | 'custom' | 'paused' | 'excluded'>('all');
const rulesExpanded = ref('');
const adaptersOpen = ref(false);
const adaptersSearch = ref('');
const adaptersExpanded = ref('');
const ruleFilters = [
  { value: 'all', label: '全部' },
  { value: 'custom', label: '自定义' },
  { value: 'paused', label: '已暂停' },
  { value: 'excluded', label: '已排除' },
] as const;
const notifyMeta = [
  {
    id: 'overdue',
    name: '未保号站点',
    short: '未保号站点',
    desc: '达到提醒阈值且未达保留等级的站点，附已过天数',
  },
  {
    id: 'zero',
    name: '新户零流量提醒',
    short: '新户零流量',
    desc: '新户尚未产生流量时提醒，附核实截止日期',
  },
] as const;
const rules = ref(new Map<string, Draft>());
const adapters = ref(new Map<string, SiteAdapter>());
const confirming = ref('');
const error = ref('');
watch(
  () => props.config,
  (cfg) => {
    enabled.value = cfg.retention;
    notifyDays.value = cfg.retention_notify_days;
    community.value = cfg.retention_community;
    notify.value = cfg.retention_notify;
    time.value = cfg.retention_time;
    notifyItems.value = normalizeItemIds(cfg.retention_notify_items, retentionNotifyItemIds);
    notifyOpen.value = false;
    rulesOpen.value = false;
    rulesSearch.value = '';
    rulesFilter.value = 'all';
    rulesExpanded.value = '';
    adaptersOpen.value = false;
    adaptersSearch.value = '';
    adaptersExpanded.value = '';
    rules.value.clear();
    adapters.value = new Map(
      Object.entries(cfg.site_adapters ?? {}).map(([id, value]) => [id, adapterDraft(value)]),
    );
    confirming.value = error.value = '';
  },
  { immediate: true },
);
watch(
  [() => props.sites, () => props.config],
  ([sites, cfg]) => {
    for (const site of sites) {
      if (!rules.value.has(site.id)) rules.value.set(site.id, draft(cfg.retention_rules[site.id]));
      if (!adapters.value.has(site.id))
        adapters.value.set(site.id, adapterDraft(cfg.site_adapters?.[site.id]));
    }
  },
  { immediate: true },
);
watch(
  () => props.config.privacy,
  () => {
    confirming.value = error.value = '';
  },
);
const rows = computed(() =>
  props.sites.map((site, i) => ({
    site,
    name: props.config.privacy ? `站点 ${i + 1}` : site.name,
    rule: rules.value.get(site.id)!,
  })),
);
const filteredRules = computed(() => {
  const q = rulesSearch.value.trim().toLowerCase();
  return rows.value.filter(({ site, name, rule }) => {
    if (q && !name.toLowerCase().includes(q) && !site.id.toLowerCase().includes(q)) return false;
    if (rulesFilter.value === 'paused') return !rule.enabled;
    if (rulesFilter.value === 'excluded') return props.config.excluded.includes(site.id);
    if (rulesFilter.value === 'custom') {
      return !rule.enabled || !!String(rule.exempt || '').trim();
    }
    return true;
  });
});
const ruleSummary = computed(() => {
  const paused = rows.value.filter((row) => !row.rule.enabled).length;
  const custom = rows.value.filter(
    (row) => !row.rule.enabled || !!String(row.rule.exempt || '').trim(),
  ).length;
  return `已暂停 ${paused} · 自定义 ${custom} · 其余按站规或社区建议`;
});
function ruleMeta(siteId: string, rule: Draft) {
  if (props.config.excluded.includes(siteId)) return '已排除';
  if (!rule.enabled) return '已暂停';
  if (String(rule.exempt || '').trim()) return `保留等级 ${rule.exempt}`;
  return '按站规或社区建议';
}
const filteredAdapters = computed(() => {
  const q = adaptersSearch.value.trim().toLowerCase();
  return rows.value.filter(
    ({ site, name }) => !q || name.toLowerCase().includes(q) || site.id.toLowerCase().includes(q),
  );
});
function adapterConfigured(id: string) {
  return Object.values(adapterOf(id)).some((value) => String(value || '').trim() !== '');
}
const adapterConfiguredCount = computed(
  () => rows.value.filter(({ site }) => adapterConfigured(site.id)).length,
);
function adapterMeta(id: string) {
  if (!adapterConfigured(id)) return '按引擎预设与自动发现';
  const adapter = adapterOf(id);
  const engine = ENGINE_LABELS[adapter.engine as keyof typeof ENGINE_LABELS];
  return `已配置 · ${engine || '自动识别'}`;
}
function toggleNotifyItem(id: RetentionNotifyItem, event: Event) {
  const checked = (event.target as HTMLInputElement).checked;
  const selected = new Set(notifyItems.value);
  if (checked) selected.add(id);
  else selected.delete(id);
  notifyItems.value = retentionNotifyItemIds.filter((item) => selected.has(item));
}
function setNotifyItems(all: boolean) {
  notifyItems.value = all ? [...retentionNotifyItemIds] : [];
}
function resetRules() {
  for (const { site } of rows.value) rules.value.set(site.id, draft(undefined));
  rulesSearch.value = '';
  rulesFilter.value = 'all';
  rulesExpanded.value = '';
  confirming.value = '';
}
function resetAdapters() {
  for (const { site } of rows.value) adapters.value.set(site.id, adapterDraft());
  adaptersSearch.value = '';
  adaptersExpanded.value = '';
}
function levels(text: string) {
  return [
    ...new Set(
      text
        .split(/[,，、;；\n]/)
        .map((v) => v.trim())
        .filter(Boolean),
    ),
  ];
}
function adopt(rule: Draft, suggestions: string[]) {
  rule.exempt = [...new Set([...levels(rule.exempt), ...suggestions])].join('，');
  confirming.value = '';
}
function validDays(n: number | '') {
  return n !== '' && Number.isInteger(n) && n >= 1 && n <= 3650;
}
function validTemplate(text: string) {
  if (!text) return true;
  if (!text.startsWith('/') || text.startsWith('//') || text.length > 512) return false;
  if (/[\s\\\x00-\x1f\x7f#]/.test(text) || /%2f|%5c|%00/i.test(text)) return false;
  if (text.split('?')[0].split('/').includes('..')) return false;
  const unknown = [...text.matchAll(/\{([^{}]*)\}/g)].some(
    (match) => !['uid', 'userid', 'username'].includes(match[1]),
  );
  return !unknown;
}
function xpathLines(text: string) {
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}
function collectSiteAdapters(): Record<string, SiteAdapter> | undefined {
  const result: Record<string, SiteAdapter> = {};
  for (const [id, source] of adapters.value) {
    const item = adapterDraft(source);
    for (const key of ['profile_url', 'rules_url', 'levels_url'] as const) {
      item[key] = item[key].trim();
      if (!validTemplate(item[key])) {
        error.value = `${rows.value.find((row) => row.site.id === id)?.name ?? id} 的 URL 模板不合法。`;
        return;
      }
    }
    for (const key of [
      'level_name_xpath',
      'last_login_xpath',
      'seed_points_xpath',
      'join_time_xpath',
      'bonus_per_hour_xpath',
    ] as const) {
      const lines = xpathLines(item[key]);
      if (
        lines.length > 5 ||
        lines.some((line) => line.length > 512 || /[\x00-\x1f\x7f]/.test(line))
      ) {
        error.value = 'XPath 最多 5 行，每行最长 512 字符，且不能包含控制字符。';
        return;
      }
      item[key] = lines.join('\n');
    }
    if (!(ENGINES as readonly string[]).includes(item.engine)) item.engine = '';
    if (Object.values(item).some((value) => value !== '')) result[id] = item;
  }
  return result;
}
function collect() {
  error.value = '';
  const site_adapters = collectSiteAdapters();
  if (!site_adapters) return;
  if (!enabled.value) {
    return {
      retention: false,
      retention_notify_items: notifyItems.value,
      retention_rules: props.config.retention_rules,
      site_adapters,
    };
  }
  if (notify.value && !notifyItems.value.length) {
    error.value = '保号提醒至少保留 1 项提醒项目。';
    notifyOpen.value = true;
    return;
  }
  if (notifyDays.value === '' || !validDays(notifyDays.value)) {
    error.value = '提醒阈值请填写 1 至 3650 的整数。';
    return;
  }
  if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(time.value)) {
    error.value = '请填写有效的提醒时间。';
    return;
  }
  const result = { ...props.config.retention_rules };
  for (const { site, rule } of rows.value) {
    const original = result[site.id];
    if (JSON.stringify(rule) === JSON.stringify(draft(original))) continue;
    result[site.id] = {
      ...original,
      enabled: rule.enabled,
      exempt: levels(rule.exempt),
      no_community: rule.no_community,
    };
  }
  return {
    retention: enabled.value,
    retention_community: community.value,
    retention_notify: notify.value,
    retention_notify_items: notifyItems.value,
    retention_notify_days: notifyDays.value,
    retention_time: time.value,
    retention_rules: result,
    site_adapters,
  };
}
function adapterOf(id: string): SiteAdapter {
  return adapters.value.get(id) ?? adapterDraft();
}
defineExpose({ collect });
</script>

<template>
  <section class="si-card si-bcard si-retention-settings">
    <div class="si-card-head">
      <div class="si-icon-tile">
        <svg viewBox="0 0 24 24">
          <path d="M12 3 4 6v6c0 4.5 3.4 7.7 8 9 4.6-1.3 8-4.5 8-9V6l-8-3Z" />
          <path d="m9 12 2 2 4-4" />
        </svg>
      </div>
      <div>
        <h2>站点保号</h2>
        <p>配置保号监控、提醒阈值与逐站规则；保号提醒独立于统计报告。</p>
      </div>
    </div>
    <label class="si-line"
      >启用保号<input v-model="enabled" name="retention" type="checkbox"
    /></label>
    <p class="si-muted">
      开启后自动监控统计范围内的站点，并从站点帮助或规则页采集保号规则。达到站点保留账号等级即显示已保号；未达到时只按个人中心最近动向时间计算已过天数，签到成功不算登录。
    </p>
    <p class="si-muted">只需调整例外站点；保留等级留空时依次参考官方站规和社区建议。</p>
    <fieldset v-show="enabled" :disabled="!enabled">
      <label class="si-line"
        >提醒阈值（天）<input
          v-model="notifyDays"
          name="retention_notify_days"
          type="number"
          min="1"
          max="3650"
      /></label>
      <p class="si-muted">
        距上次动向达到该天数后发送保号提醒，默认 20
        天。是否已保号以站点保留账号等级为准，优先采用本站保留等级，其次官方站规的保留账号等级，未读到站规时参考已启用的社区建议。
      </p>
      <div
        class="si-rkind"
        :class="{
          'is-open': notifyOpen,
          'is-off': !notify,
          'is-invalid': notify && !notifyItems.length,
        }"
      >
        <div class="si-rkind-head">
          <div class="si-rkind-id">
            <span class="si-rkind-ico" aria-hidden="true">
              <svg viewBox="0 0 24 24">
                <path d="M12 3 4 6v6c0 4.5 3.4 7.7 8 9 4.6-1.3 8-4.5 8-9V6l-8-3Z" />
                <path d="m9 12 2 2 4-4" />
              </svg>
            </span>
            <div class="si-rkind-title">
              <div class="si-rkind-title-row">
                <b>发送保号提醒</b><span class="si-rkind-badge">独立通知</span>
              </div>
              <small>每天 {{ time }} 检查，达到提醒阈值时推送</small>
            </div>
          </div>
          <input
            v-model="notify"
            name="retention_notify"
            type="checkbox"
            aria-label="发送保号提醒"
          />
        </div>
        <button
          type="button"
          class="si-rkind-trigger"
          :aria-expanded="notifyOpen"
          @click="notifyOpen = !notifyOpen"
        >
          <span class="si-rkind-trigger-key">提醒项目</span>
          <span class="si-rkind-trigger-sum">{{
            notifyItems.length
              ? notifyMeta
                  .filter((item) => notifyItems.includes(item.id))
                  .map((item) => item.short)
                  .join(' · ')
              : '未选择项目'
          }}</span>
          <span class="si-rkind-trigger-count" :class="{ 'is-zero': !notifyItems.length }"
            >{{ notifyItems.length }}/{{ retentionNotifyItemIds.length }}</span
          >
          <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
            <path d="m6 9 6 6 6-6" />
          </svg>
        </button>
        <div class="si-rkind-panel">
          <div class="si-rkind-panel-in">
            <div class="si-ir-menu" role="group" aria-label="保号提醒项目">
              <div class="si-ir-head">
                <span class="si-ir-title">保号提醒项目</span>
                <span class="si-ir-tools">
                  <button
                    type="button"
                    :disabled="notifyItems.length === retentionNotifyItemIds.length"
                    @click="setNotifyItems(true)"
                  >
                    全选
                  </button>
                  <button
                    type="button"
                    :disabled="!notifyItems.length"
                    @click="setNotifyItems(false)"
                  >
                    清空
                  </button>
                </span>
              </div>
              <label
                v-for="item in notifyMeta"
                :key="item.id"
                class="si-ir-item"
                :class="{ 'is-picked': notifyItems.includes(item.id) }"
              >
                <input
                  type="checkbox"
                  :checked="notifyItems.includes(item.id)"
                  @change="toggleNotifyItem(item.id, $event)"
                />
                <span class="si-ir-text">
                  <b>{{ item.name }}</b>
                  <small>{{ item.desc }}</small>
                </span>
              </label>
              <p v-if="notify && !notifyItems.length" class="si-ir-err" role="alert">
                至少保留 1 项，否则保号提醒不会发送
              </p>
              <p
                class="si-ir-foot"
                :class="{
                  'is-off': !notify,
                  'is-warn': notify && !notifyItems.length,
                }"
              >
                {{
                  !notify
                    ? '提醒已关闭，达到阈值时不再推送。'
                    : !notifyItems.length
                      ? '至少勾选 1 项后才能保存；也可关闭此提醒。'
                      : '未勾选的项目不会写入保号提醒；两类内容默认全选。'
                }}
              </p>
            </div>
          </div>
        </div>
      </div>
      <label class="si-line"
        >采用社区保留等级建议<input v-model="community" name="retention_community" type="checkbox"
      /></label>
      <p class="si-muted">覆盖 57 个主域名，仅供参考。请核对站规后勾选。</p>
      <p class="si-muted">
        填写本站保留等级后，只有列表中的等级判定为已保号，列表会覆盖官方和社区的自动判定。留空时依次参考官方站规和已启用的社区建议；本站禁用社区建议后不再参考。
      </p>
      <details>
        <summary>高级设置 · 提醒时间</summary>
        <label class="si-line"
          >提醒时间<input v-model="time" type="time" name="retention_time" required
        /></label>
      </details>

      <div class="si-rkind" :class="{ 'is-open': rulesOpen }">
        <div class="si-rkind-head">
          <div class="si-rkind-id">
            <span class="si-rkind-ico" aria-hidden="true">
              <svg viewBox="0 0 24 24">
                <path d="M12 3 4 6v6c0 4.5 3.4 7.7 8 9 4.6-1.3 8-4.5 8-9V6l-8-3Z" />
                <path d="m9 12 2 2 4-4" />
              </svg>
            </span>
            <div class="si-rkind-title">
              <div class="si-rkind-title-row">
                <b>逐站保号规则</b>
                <span class="si-rkind-badge">{{ rows.length }} 站</span>
              </div>
              <small>只需调整例外站点；保留等级留空沿用站规或社区建议</small>
            </div>
          </div>
        </div>
        <button
          type="button"
          class="si-rkind-trigger"
          :aria-expanded="rulesOpen"
          @click="rulesOpen = !rulesOpen"
        >
          <span class="si-rkind-trigger-key">站点规则</span>
          <span class="si-rkind-trigger-sum">{{ ruleSummary }}</span>
          <span class="si-rkind-trigger-count">{{ rows.length }} 站</span>
          <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
            <path d="m6 9 6 6 6-6" />
          </svg>
        </button>
        <div class="si-rkind-panel">
          <div class="si-rkind-panel-in">
            <div class="si-ir-menu" role="group" aria-label="逐站保号规则">
              <div class="si-ir-head">
                <span class="si-ir-title">逐站保号规则</span>
                <span class="si-ir-tools">
                  <button type="button" @click="resetRules">恢复默认</button>
                </span>
              </div>
              <p v-if="config.privacy" class="si-muted">
                隐私模式下隐藏等级及社区建议，原有规则会保留。
              </p>
              <p v-if="failed" class="si-warn">站点列表读取失败，已有保号规则将保留。</p>
              <div class="si-picker-tools">
                <input
                  v-model="rulesSearch"
                  class="si-picker-search"
                  placeholder="搜索站点"
                  aria-label="搜索保号规则站点"
                />
                <div class="si-filter-chips">
                  <button
                    v-for="item in ruleFilters"
                    :key="item.value"
                    type="button"
                    class="si-chip-btn"
                    :class="{ 'is-on': rulesFilter === item.value }"
                    @click="rulesFilter = item.value"
                  >
                    {{ item.label }}
                  </button>
                </div>
              </div>
              <div class="si-rule-list">
                <div
                  v-for="{ site, name, rule } in filteredRules"
                  :key="site.id"
                  class="si-rule-row"
                  :class="{ 'is-open': rulesExpanded === site.id }"
                >
                  <button
                    type="button"
                    class="si-rule-head"
                    :aria-expanded="rulesExpanded === site.id"
                    @click="rulesExpanded = rulesExpanded === site.id ? '' : site.id"
                  >
                    <SiteIcon v-if="!config.privacy" :site="site" small />
                    <span v-else class="si-site-ico">{{
                      rows.findIndex((row) => row.site.id === site.id) + 1
                    }}</span>
                    <span class="si-rule-name">{{ name }}</span>
                    <span class="si-rule-meta">{{ ruleMeta(site.id, rule) }}</span>
                    <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
                      <path d="m6 9 6 6 6-6" />
                    </svg>
                  </button>
                  <div v-if="rulesExpanded === site.id" class="si-rule-body">
                    <label class="si-line si-rule-line"
                      >启用该站保号<input
                        v-model="rule.enabled"
                        name="rule_enabled"
                        type="checkbox"
                    /></label>
                    <template v-if="!config.privacy">
                      <div v-if="site.suggestion" class="suggestion">
                        <b>社区建议 · 仅供参考</b>
                        <label v-if="community && !rule.exempt.trim()" class="si-line"
                          >本站不采用社区建议<input
                            v-model="rule.no_community"
                            type="checkbox"
                            name="no_community"
                        /></label>
                        <template v-if="site.suggestion.levels.length">
                          <p>建议保留等级 {{ site.suggestion.levels.join('、') }}</p>
                          <template v-if="confirming === site.id">
                            <p>已核对站规，确认将建议加入现有保留等级？</p>
                            <div class="si-row">
                              <button type="button" @click="adopt(rule, site.suggestion.levels)">
                                确认采用
                              </button>
                              <button type="button" @click="confirming = ''">取消</button>
                            </div>
                          </template>
                          <button v-else type="button" @click="confirming = site.id">
                            一键采用社区建议
                          </button>
                        </template>
                      </div>
                      <label class="si-line si-rule-line"
                        >保留账号等级<input
                          v-model="rule.exempt"
                          name="exempt"
                          type="text"
                          placeholder="达到这些等级即已保号，用逗号分隔"
                      /></label>
                    </template>
                  </div>
                </div>
                <p v-if="!filteredRules.length" class="si-empty">没有符合条件的站点</p>
              </div>
              <p class="si-ir-foot">
                搜索与筛选只过滤展示；「一键采用」仅填入保留等级，可再手动修改。
              </p>
            </div>
          </div>
        </div>
      </div>

      <div class="si-rkind" :class="{ 'is-open': adaptersOpen }">
        <div class="si-rkind-head">
          <div class="si-rkind-id">
            <span class="si-rkind-ico" aria-hidden="true">
              <svg viewBox="0 0 24 24">
                <rect x="4" y="5" width="16" height="15" rx="3" />
                <path d="M8 3v4M16 3v4M4 10h16M9 15h6" />
              </svg>
            </span>
            <div class="si-rkind-title">
              <div class="si-rkind-title-row">
                <b>站点解析适配（可选）</b>
                <span class="si-rkind-badge">{{ rows.length }} 站</span>
              </div>
              <small>仅调整例外站点；模板或选择器失败会自动回退</small>
            </div>
          </div>
        </div>
        <button
          type="button"
          class="si-rkind-trigger"
          :aria-expanded="adaptersOpen"
          @click="adaptersOpen = !adaptersOpen"
        >
          <span class="si-rkind-trigger-key">解析配置</span>
          <span class="si-rkind-trigger-sum"
            >已配置 {{ adapterConfiguredCount }} 站 · 其余按引擎预设与自动发现</span
          >
          <span class="si-rkind-trigger-count">{{ rows.length }} 站</span>
          <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
            <path d="m6 9 6 6 6-6" />
          </svg>
        </button>
        <div class="si-rkind-panel">
          <div class="si-rkind-panel-in">
            <div class="si-ir-menu" role="group" aria-label="站点解析适配">
              <div class="si-ir-head">
                <span class="si-ir-title">站点解析适配</span>
                <span class="si-ir-tools">
                  <button type="button" @click="resetAdapters">恢复默认</button>
                </span>
              </div>
              <p class="si-muted">
                仅接受站内相对路径，例如
                /userdetails.php?id={uid}。可用占位符：{uid}、{username}、{userid}；留空时按引擎预设和自动发现处理。模板或选择器失败会自动回退，不会覆盖原有结果；不会执行登录、退出、封存、删除等操作。
              </p>
              <div class="si-picker-tools">
                <input
                  v-model="adaptersSearch"
                  class="si-picker-search"
                  placeholder="搜索站点"
                  aria-label="搜索解析适配站点"
                />
              </div>
              <div class="si-rule-list">
                <div
                  v-for="{ site, name } in filteredAdapters"
                  :key="site.id"
                  class="si-rule-row"
                  :class="{ 'is-open': adaptersExpanded === site.id }"
                >
                  <button
                    type="button"
                    class="si-rule-head"
                    :aria-expanded="adaptersExpanded === site.id"
                    @click="adaptersExpanded = adaptersExpanded === site.id ? '' : site.id"
                  >
                    <SiteIcon v-if="!config.privacy" :site="site" small />
                    <span v-else class="si-site-ico">{{
                      rows.findIndex((row) => row.site.id === site.id) + 1
                    }}</span>
                    <span class="si-rule-name">{{ name }}</span>
                    <span class="si-rule-meta">{{ adapterMeta(site.id) }}</span>
                    <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
                      <path d="m6 9 6 6 6-6" />
                    </svg>
                  </button>
                  <div v-if="adaptersExpanded === site.id" class="si-rule-body">
                    <label class="si-line si-rule-line"
                      >引擎预设<select
                        v-model="adapterOf(site.id).engine"
                        :disabled="config.privacy"
                        aria-label="引擎预设"
                      >
                        <option v-for="engine in ENGINES" :key="engine" :value="engine">
                          {{ ENGINE_LABELS[engine] }}
                        </option>
                      </select></label
                    >
                    <label class="si-line si-rule-line"
                      >个人中心 URL 模板<input
                        v-model.trim="adapterOf(site.id).profile_url"
                        :disabled="config.privacy"
                        type="text"
                        maxlength="512"
                        placeholder="/userdetails.php?id={uid}"
                        aria-label="个人中心 URL 模板"
                    /></label>
                    <label class="si-line si-rule-line"
                      >保号规则页 URL 模板<input
                        v-model.trim="adapterOf(site.id).rules_url"
                        :disabled="config.privacy"
                        type="text"
                        maxlength="512"
                        placeholder="/rules.php"
                        aria-label="保号规则页 URL 模板"
                    /></label>
                    <label class="si-line si-rule-line"
                      >等级规则页 URL 模板<input
                        v-model.trim="adapterOf(site.id).levels_url"
                        :disabled="config.privacy"
                        type="text"
                        maxlength="512"
                        placeholder="/faq.php"
                        aria-label="等级规则页 URL 模板"
                    /></label>
                    <details class="si-xpaths">
                      <summary>字段 XPath 覆盖（高级）</summary>
                      <p class="si-muted">
                        每行一条 XPath，按从上到下顺序尝试；最多 5 行，每行最长 512
                        字符。留空使用内置引擎预设和通用解析；只能提取页面字段，不支持脚本或动作路径。
                      </p>
                      <label class="si-line si-rule-line"
                        >等级名称 XPath<textarea
                          v-model="adapterOf(site.id).level_name_xpath"
                          :disabled="config.privacy"
                          rows="2"
                          aria-label="等级名称 XPath"
                        />
                      </label>
                      <label class="si-line si-rule-line"
                        >最近登录 XPath<textarea
                          v-model="adapterOf(site.id).last_login_xpath"
                          :disabled="config.privacy"
                          rows="2"
                          aria-label="最近登录 XPath"
                        />
                      </label>
                      <label class="si-line si-rule-line"
                        >做种积分 XPath<textarea
                          v-model="adapterOf(site.id).seed_points_xpath"
                          :disabled="config.privacy"
                          rows="2"
                          aria-label="做种积分 XPath"
                        />
                      </label>
                      <label class="si-line si-rule-line"
                        >加入日期 XPath<textarea
                          v-model="adapterOf(site.id).join_time_xpath"
                          :disabled="config.privacy"
                          rows="2"
                          aria-label="加入日期 XPath"
                        />
                      </label>
                      <label class="si-line si-rule-line"
                        >每小时魔力 XPath<textarea
                          v-model="adapterOf(site.id).bonus_per_hour_xpath"
                          :disabled="config.privacy"
                          rows="2"
                          aria-label="每小时魔力 XPath"
                        />
                      </label>
                    </details>
                  </div>
                </div>
                <p v-if="!filteredAdapters.length" class="si-empty">没有符合条件的站点</p>
              </div>
              <p class="si-ir-foot">
                搜索只过滤展示；仅接受站内相对路径，可用占位符 {uid}、{username}、{userid}。
              </p>
            </div>
          </div>
        </div>
      </div>
    </fieldset>
    <p v-if="error" role="alert" class="si-neg">{{ error }}</p>
  </section>
</template>

<style scoped>
.si-retention-settings fieldset {
  border: 0;
  padding: 0;
  margin: 0;
  min-width: 0;
  display: grid;
  gap: 7px;
}
.si-retention-settings details details {
  padding-inline-start: 10px;
  border-inline-start: 2px solid var(--track);
}
.si-retention-settings button {
  min-height: 34px;
}
.si-retention-settings .si-rkind-trigger,
.si-retention-settings .si-ir-menu button,
.si-retention-settings .si-rule-head {
  min-height: 0;
}
.si-retention-settings .suggestion button {
  min-height: 34px;
}
.si-retention-settings .si-rule-line {
  min-height: 0;
  padding: 5px 0;
  font-size: 12px;
  border-top-color: color-mix(in srgb, var(--sep) 55%, transparent);
}
.si-retention-settings .si-rule-body .suggestion .si-line {
  min-height: 0;
  padding: 5px 0;
  font-size: 12px;
}
.si-xpaths textarea {
  width: min(100%, 420px);
  min-height: 42px;
  font-family: ui-monospace, monospace;
  font-size: 12px;
  resize: vertical;
  text-align: start;
}
.si-retention-settings input[type='checkbox'] {
  flex-shrink: 0;
}
.suggestion {
  padding: 12px;
  background: var(--tint);
  border-radius: 12px;
  font-size: 14px;
}
.suggestion b {
  display: block;
  margin-bottom: 4px;
}
@container insights (max-width: 460px) {
  .si-retention-settings .si-line {
    flex-wrap: wrap;
  }
  .si-retention-settings input[name='exempt'] {
    width: 100%;
    text-align: start;
  }
}
</style>
