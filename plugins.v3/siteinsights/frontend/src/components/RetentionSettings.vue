<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import {
  type Config,
  type Entry,
  type RetentionRule,
  type SiteAdapter,
  ENGINES,
  ENGINE_LABELS,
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
    return { retention: false, retention_rules: props.config.retention_rules, site_adapters };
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
  <section class="si-card si-retention-settings">
    <h2 class="si-heading">站点保号</h2>
    <label class="si-line"
      >启用保号<input v-model="enabled" name="retention" type="checkbox"
    /></label>
    <p class="si-muted">
      开启后自动监控统计范围内的站点，并从站点帮助或规则页采集保号规则。达到站点保留账号等级即显示已保号；未达到时只按个人中心最近动向时间计算已过天数，签到成功不算登录。
    </p>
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
      <label class="si-line"
        >发送保号提醒<input v-model="notify" name="retention_notify" type="checkbox"
      /></label>
      <p v-if="notify" class="si-muted">
        每天 {{ time }} 检查，推送前刷新站点数据；距上次动向达到
        {{ notifyDays || 20 }} 天时提醒，独立于统计报告。站规与限速规则每站每周一自动读取一次。
      </p>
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
      <details>
        <summary>自定义站点规则</summary>
        <p class="si-muted">只需调整例外站点。保留等级留空时依次参考官方站规和社区建议。</p>
        <p v-if="config.privacy" class="si-muted">隐私模式下隐藏等级及社区建议，原有规则会保留。</p>
        <p v-if="failed" class="si-warn">站点列表读取失败，已有保号规则将保留。</p>
        <details v-for="{ site, name, rule } in rows" :key="site.id">
          <summary>
            <SiteIcon v-if="!config.privacy" :site="site" small /> {{ name }} ·
            {{
              config.excluded.includes(site.id)
                ? '已排除'
                : !rule.enabled
                  ? '已暂停'
                  : rule.exempt
                    ? `保留等级 ${rule.exempt}`
                    : '按站规或社区建议'
            }}
            <small v-if="!config.privacy && site.suggestion?.levels.length"> · 有社区建议</small>
          </summary>
          <label class="si-line"
            >启用该站保号<input v-model="rule.enabled" name="rule_enabled" type="checkbox"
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
                <button v-else type="button" @click="confirming = site.id">一键采用社区建议</button>
              </template>
            </div>
            <label class="si-line"
              >保留账号等级<input
                v-model="rule.exempt"
                name="exempt"
                type="text"
                placeholder="达到这些等级即已保号，用逗号分隔"
            /></label>
          </template>
        </details>
      </details>
    </fieldset>
    <details class="si-adapters">
      <summary>站点解析适配（可选）</summary>
      <p class="si-muted">
        仅接受站内相对路径，例如
        /userdetails.php?id={uid}。可用占位符：{uid}、{username}、{userid}；留空时按引擎预设和自动发现处理。模板或选择器失败会自动回退，不会覆盖原有结果；不会执行登录、退出、封存、删除等操作。
      </p>
      <details v-for="row in rows" :key="row.site.id" class="si-adapter">
        <summary>
          {{ row.name }} ·
          {{ ENGINE_LABELS[adapterOf(row.site.id).engine as keyof typeof ENGINE_LABELS] }}
        </summary>
        <label class="si-line"
          >引擎预设<select
            v-model="adapterOf(row.site.id).engine"
            :disabled="config.privacy"
            aria-label="引擎预设"
          >
            <option v-for="engine in ENGINES" :key="engine" :value="engine">
              {{ ENGINE_LABELS[engine] }}
            </option>
          </select></label
        >
        <label class="si-line"
          >个人中心 URL 模板<input
            v-model.trim="adapterOf(row.site.id).profile_url"
            :disabled="config.privacy"
            type="text"
            maxlength="512"
            placeholder="/userdetails.php?id={uid}"
            aria-label="个人中心 URL 模板"
        /></label>
        <label class="si-line"
          >保号规则页 URL 模板<input
            v-model.trim="adapterOf(row.site.id).rules_url"
            :disabled="config.privacy"
            type="text"
            maxlength="512"
            placeholder="/rules.php"
            aria-label="保号规则页 URL 模板"
        /></label>
        <label class="si-line"
          >等级规则页 URL 模板<input
            v-model.trim="adapterOf(row.site.id).levels_url"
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
          <label class="si-line"
            >等级名称 XPath<textarea
              v-model="adapterOf(row.site.id).level_name_xpath"
              :disabled="config.privacy"
              rows="2"
              aria-label="等级名称 XPath"
            />
          </label>
          <label class="si-line"
            >最近登录 XPath<textarea
              v-model="adapterOf(row.site.id).last_login_xpath"
              :disabled="config.privacy"
              rows="2"
              aria-label="最近登录 XPath"
            />
          </label>
          <label class="si-line"
            >做种积分 XPath<textarea
              v-model="adapterOf(row.site.id).seed_points_xpath"
              :disabled="config.privacy"
              rows="2"
              aria-label="做种积分 XPath"
            />
          </label>
          <label class="si-line"
            >加入日期 XPath<textarea
              v-model="adapterOf(row.site.id).join_time_xpath"
              :disabled="config.privacy"
              rows="2"
              aria-label="加入日期 XPath"
            />
          </label>
          <label class="si-line"
            >每小时魔力 XPath<textarea
              v-model="adapterOf(row.site.id).bonus_per_hour_xpath"
              :disabled="config.privacy"
              rows="2"
              aria-label="每小时魔力 XPath"
            />
          </label>
        </details>
      </details>
    </details>
    <p v-if="error" role="alert" class="si-neg">{{ error }}</p>
  </section>
</template>
<style scoped>
.si-retention-settings fieldset {
  border: 0;
  padding: 0;
  margin: 0;
  min-width: 0;
}
.si-retention-settings details details {
  padding-inline-start: 10px;
  border-inline-start: 2px solid var(--track);
}
.si-retention-settings button {
  min-height: 34px;
}
.si-adapters > p {
  margin-block: 8px;
  font-size: 12px;
  line-height: 1.6;
}
.si-adapter {
  padding-block: 6px;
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
