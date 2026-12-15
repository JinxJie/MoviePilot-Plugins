<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { type Config, type Entry, type RetentionRule } from '../model';
import SiteIcon from './SiteIcon.vue';

const props = defineProps<{ config: Config; sites: Entry[]; failed: boolean }>();
type Draft = {
  enabled: boolean;
  days: number | '';
  no_community: boolean;
  exempt: string;
  periods: { level: string; days: number | '' }[];
};
function draft(rule?: RetentionRule): Draft {
  return {
    enabled: rule?.enabled ?? true,
    days: rule?.days ?? '',
    no_community: rule?.no_community ?? false,
    exempt: rule?.exempt.join('，') ?? '',
    periods: Object.entries(rule?.periods ?? {}).map(([level, days]) => ({ level, days })),
  };
}
const enabled = ref(false),
  period = ref<number | ''>(30),
  community = ref(false),
  notify = ref(false),
  time = ref(''),
  reminders = ref('');
const rules = ref(new Map<string, Draft>());
const confirming = ref('');
const error = ref('');
watch(
  () => props.config,
  (cfg) => {
    enabled.value = cfg.retention;
    period.value = cfg.retention_period;
    community.value = cfg.retention_community;
    notify.value = cfg.retention_notify;
    time.value = cfg.retention_time;
    reminders.value = cfg.retention_days.join('，');
    rules.value.clear();
    confirming.value = error.value = '';
  },
  { immediate: true },
);
watch(
  [() => props.sites, () => props.config],
  ([sites, cfg]) => {
    for (const site of sites) {
      if (!rules.value.has(site.id)) rules.value.set(site.id, draft(cfg.retention_rules[site.id]));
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
function validPeriod(n: number | '') {
  return n !== '' && Number.isInteger(n) && n >= 1 && n <= 3650;
}
function collect() {
  error.value = '';
  if (!enabled.value) return { retention: false, retention_rules: props.config.retention_rules };
  if (period.value === '' || !validPeriod(period.value)) {
    error.value = '默认保号周期请填写 1 至 3650 的整数。';
    return;
  }
  const tokens = reminders.value.trim().split(/[,，、/\s]+/);
  if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(time.value)) {
    error.value = '请填写有效的提醒时间。';
    return;
  }
  if (tokens.some((s) => !/^\d+$/.test(s) || Number(s) < 1 || Number(s) > 365)) {
    error.value = '请填写至少一个提前提醒天数，范围为 1 至 365 的整数。';
    return;
  }
  const result = { ...props.config.retention_rules };
  for (const { site, name, rule } of rows.value) {
    const original = result[site.id];
    if (JSON.stringify(rule) === JSON.stringify(draft(original))) continue;
    if (rule.days !== '' && !validPeriod(rule.days)) {
      error.value = `${name} 的默认周期应留空或填写 1 至 3650 的整数。`;
      return;
    }
    const periods = new Map<string, number>();
    const names = new Set<string>();
    for (const row of rule.periods) {
      const key = row.level.trim().replace(/\s+/g, ' ');
      const nameKey = key.toLowerCase();
      if (!key || names.has(nameKey) || row.days === '' || !validPeriod(row.days)) {
        error.value = `${name} 的分级周期需要唯一的等级名称和 1 至 3650 的整数天数。`;
        return;
      }
      names.add(nameKey);
      periods.set(key, row.days);
    }
    result[site.id] = {
      ...original,
      enabled: rule.enabled,
      days: rule.days === '' ? null : rule.days,
      exempt: levels(rule.exempt),
      periods: Object.fromEntries(periods),
      no_community: rule.no_community,
    };
  }
  return {
    retention: enabled.value,
    retention_period: period.value,
    retention_community: community.value,
    retention_notify: notify.value,
    retention_time: time.value,
    retention_days: [...new Set(tokens.map(Number))].sort((a, b) => b - a),
    retention_rules: result,
  };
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
      开启后自动监控统计范围内的站点，并从站点帮助或规则页采集保号规则。登录日期以个人中心记录或手动补录为准，签到成功不算登录。
    </p>
    <fieldset v-show="enabled" :disabled="!enabled">
      <label class="si-line"
        >默认保号周期（天）<input
          v-model="period"
          name="retention_period"
          type="number"
          min="1"
          max="3650"
      /></label>
      <p class="si-muted">
        分等级周期和单站自定义规则优先，其次采用官方站规。未获取到适用规则时，按已启用的社区建议判断豁免，周期跟随全局设置。默认
        30 天仅供提醒。
      </p>
      <label class="si-line"
        >发送保号提醒<input v-model="notify" name="retention_notify" type="checkbox"
      /></label>
      <p v-if="notify" class="si-muted">
        每天 {{ time }} 检查，提前 {{ reminders }} 天提醒，独立于统计报告。
      </p>
      <label class="si-line"
        >采用社区免登录等级<input v-model="community" name="retention_community" type="checkbox"
      /></label>
      <p class="si-muted">覆盖 57 个主域名，仅供参考。请核对站规后勾选。</p>
      <p class="si-muted">
        填写本站豁免等级后，只有列表中的等级可豁免，列表会覆盖官方和社区的自动豁免规则。留空时，若已设置本站周期或命中分等级周期，仍不会自动豁免。社区建议还需全局开启且本站未禁用。
      </p>
      <details>
        <summary>高级设置 · 提醒时间和天数</summary>
        <label class="si-line"
          >提醒时间<input v-model="time" type="time" name="retention_time" required
        /></label>
        <label class="si-line"
          >提前提醒（天）<input
            v-model="reminders"
            type="text"
            name="retention_days"
            required
            placeholder="7，3，1"
        /></label>
        <p class="si-muted">
          可填多个 1 至 365 的整数，用逗号分隔。<button
            type="button"
            @click="reminders = '7，3，1'"
          >
            恢复 7 / 3 / 1 天
          </button>
        </p>
      </details>
      <details>
        <summary>自定义站点规则</summary>
        <p class="si-muted">
          只需调整例外站点。分等级周期优先于本站周期，留空则依次参考站规和全局周期。
        </p>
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
                  : rule.days
                    ? `${rule.days} 天`
                    : '按站规或全局周期'
            }}
            <small v-if="!config.privacy && site.suggestion?.levels.length"> · 有社区建议</small>
          </summary>
          <label class="si-line"
            >启用该站保号<input v-model="rule.enabled" name="rule_enabled" type="checkbox"
          /></label>
          <label class="si-line"
            >本站周期（天）<input
              v-model="rule.days"
              type="number"
              name="rule_days"
              min="1"
              max="3650"
              placeholder="按站规或全局周期"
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
                <p>建议豁免 {{ site.suggestion.levels.join('、') }}</p>
                <template v-if="confirming === site.id">
                  <p>已核对站规，确认将建议加入现有豁免等级？</p>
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
              >豁免等级<input
                v-model="rule.exempt"
                name="exempt"
                type="text"
                placeholder="用逗号分隔"
            /></label>
            <details>
              <summary>分等级周期</summary>
              <div class="si-line">
                <b>等级例外</b
                ><button type="button" @click="rule.periods.push({ level: '', days: '' })">
                  添加等级
                </button>
              </div>
              <div v-for="(item, i) in rule.periods" :key="i" class="period-inputs">
                <input
                  v-model="item.level"
                  aria-label="等级名称"
                  placeholder="等级名称"
                  type="text"
                />
                <input
                  v-model="item.days"
                  aria-label="等级周期（天）"
                  placeholder="天数"
                  min="1"
                  max="3650"
                  type="number"
                />
                <button type="button" @click="rule.periods.splice(i, 1)">移除</button>
              </div>
              <p class="si-muted">
                周期为 1 至 3650
                天。等级名称请按站点填写，未单独设置的等级依次参考本站周期、站规和全局周期。
              </p>
            </details>
          </template>
        </details>
      </details>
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
}
.si-retention-settings details details {
  padding-inline-start: 10px;
  border-inline-start: 2px solid var(--track);
}
.si-retention-settings button {
  min-height: 34px;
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
.period-inputs {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(78px, 32%) auto;
  gap: 8px;
  margin-block: 8px;
}
.si-retention-settings .period-inputs input {
  width: 100%;
  text-align: start;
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
