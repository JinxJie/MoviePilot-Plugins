<script setup lang="ts">
import { computed, onBeforeUnmount, onDeactivated, ref, watch } from 'vue';
import { useForeground } from '../dayRefresh';
import type { Config, Host, Site } from '../model';
import { payload, homepage } from '../model';
import RetentionState from './RetentionState.vue';
import { ruleLink } from './retention';

const props = defineProps<
  Pick<Host, 'api' | 'pluginId'> & { site: Site; config: Config; today: string; busy: boolean }
>();
const emit = defineEmits<{ refresh: [] }>();
const checking = ref<'login' | 'rules' | null>(null),
  profileMessage = ref(''),
  rulesMessage = ref('');
const home = computed(() => (props.config.privacy ? undefined : homepage(props.site.url)));
const rule = computed(() => props.config.retention_rules[props.site.id]);
const retention = computed(() => props.site.retention);
const official = computed(() => (props.config.privacy ? null : retention.value?.official));
const sources = computed(() =>
  (official.value?.sources ?? []).map(({ title, url, quotes }) => ({
    title: title || '站点规则',
    href: ruleLink(url),
    quotes,
  })),
);
const monitored = computed(
  () =>
    props.config.retention &&
    rule.value?.enabled !== false &&
    retention.value?.state !== 'disabled',
);
const foreground = useForeground();
const working = computed(() => !!checking.value);
defineExpose({ working });
const locked = computed(() => working.value || props.busy || !foreground.value);
const canReadProfile = computed(
  () =>
    monitored.value &&
    !['exempt', 'unconfigured', 'disabled'].includes(retention.value?.state ?? ''),
);
const sideVisible = computed(
  () => !!(props.api.post && (canReadProfile.value || monitored.value)) || !!home.value,
);
const lastStamp = computed(() => {
  const value = retention.value?.last_at || retention.value?.last || '';
  return value ? value.slice(0, 16).replace('T', ' ') : '—';
});
const checkedStamp = computed(() => {
  const value = retention.value?.profile_checked_at || '';
  return value ? value.slice(0, 16).replace('T', ' ') : '';
});
const headline = computed(() => {
  const r = retention.value;
  if (!r) return '';
  if (r.state === 'exempt')
    return r.reason && r.reason.includes('已保号')
      ? r.reason
      : '当前等级达到站点保留账号等级，账号已保号。';
  if (r.state === 'pending') return r.reason || '尚未读取到最近动向时间，请刷新站点数据。';
  if (r.state === 'overdue')
    return `距上次动向已过 ${r.elapsed} 天，已达到 ${r.threshold} 天提醒阈值，建议尽快登录站点保持账号活跃。`;
  if (r.state === 'ok') {
    const reason = r.reason && r.reason.includes('保留账号等级') ? r.reason : '';
    return `尚未达到提醒阈值（${r.threshold} 天）。${reason}`;
  }
  return r.reason || '';
});
let generation = 0;
function resetReads() {
  generation += 1;
  checking.value = null;
  profileMessage.value = rulesMessage.value = '';
}
async function read(kind: 'login' | 'rules') {
  const login = kind === 'login';
  if (locked.value || !props.api.post || !(login ? canReadProfile.value : monitored.value)) return;
  const epoch = ++generation;
  const feedback = login ? profileMessage : rulesMessage;
  const failure = login ? '未能读取个人中心，请稍后重试。' : '未能获取站规，请稍后重试。';
  checking.value = kind;
  feedback.value = '';
  try {
    const raw = await props.api.post(`plugin/${props.pluginId}/refresh-${kind}`, {
      site_id: props.site.id,
    });
    if (epoch !== generation) return;
    const result = payload<{ saved: boolean; message: string }>(raw);
    const success = login ? '已读取站点个人中心。' : '已更新站规。';
    feedback.value =
      (!props.config.privacy && result?.message) || (result?.saved === true ? success : failure);
  } catch {
    if (epoch === generation) feedback.value = failure;
  } finally {
    if (epoch === generation) {
      checking.value = null;
      // 登录日期和站规分别采集，读取失败时快照也可能已有新站规或失败说明。
      emit('refresh');
    }
  }
}
// 日期变化只排队，不重置正在读取的手动操作。先消费再请求，避免回读快照时重入。
let checkedDay = '';
watch([() => props.pluginId, () => props.site.id], () => {
  resetReads();
  checkedDay = '';
});
watch(
  [() => props.pluginId, () => props.site.id, () => props.today, locked],
  () => {
    if (locked.value || !props.today || checkedDay === props.today) return;
    checkedDay = props.today;
    if (canReadProfile.value) void read('login');
  },
  { immediate: true },
);
onBeforeUnmount(resetReads);
onDeactivated(resetReads);
watch(
  () => props.config.privacy,
  () => {
    profileMessage.value = rulesMessage.value = '';
  },
);
</script>
<template>
  <section class="si-card si-retention-detail">
    <div class="ret-main">
      <div class="ret-top">
        <span class="ret-eyebrow">保号状态</span>
        <h2 class="ret-state">
          <RetentionState v-if="retention" :retention="retention" :privacy="config.privacy" />
          <template v-else>—</template>
        </h2>
        <span v-if="retention?.elapsed != null && retention?.threshold != null" class="ret-ratio">
          已过
          <b :class="{ 'si-neg': retention?.state === 'overdue' }">{{ retention.elapsed }}</b>
          / 阈值 {{ retention.threshold }} 天
        </span>
      </div>
      <p v-if="headline && !config.privacy" class="si-muted ret-headline">{{ headline }}</p>
      <p v-if="retention?.zero_warning && !config.privacy" class="si-warn ret-zero">
        新户提醒 · {{ retention.zero_warning }}
      </p>
      <div v-if="!config.privacy" class="retention-facts ret-minis">
        <span class="ret-mini"
          >最近动向<b>{{ lastStamp }}</b></span
        >
        <span v-if="retention?.elapsed != null" class="ret-mini"
          >已过天数<b :class="retention?.state === 'overdue' ? 'si-neg' : ''"
            >{{ retention.elapsed }} 天</b
          ></span
        >
        <span v-if="retention?.threshold != null" class="ret-mini"
          >提醒阈值<b>{{ retention.threshold }} 天</b></span
        >
        <span v-if="retention?.source" class="ret-mini"
          >记录来源<b>{{ retention.source }}</b></span
        >
        <span v-if="retention?.policy_source" class="ret-mini"
          >规则依据<b>{{ retention.policy_source }}</b></span
        >
        <span v-if="rule?.exempt.length" class="ret-mini"
          >保留等级<b>{{ rule.exempt.join('、') }}</b></span
        >
      </div>
      <div v-if="rule && !config.privacy" class="retention-rule">
        <span class="ret-chip ret-chip--blue">单站设置</span>
        <span class="ret-chip">{{ rule.enabled ? '已启用' : '未启用' }}</span>
        <span class="ret-chip">{{
          rule.exempt.length ? `保留等级 ${rule.exempt.join('、')}` : '按站规判定'
        }}</span>
      </div>
      <div v-if="api.post && canReadProfile" class="retention-profile ret-block">
        <div class="ret-block-head">
          <h3>站点个人中心</h3>
          <p class="si-muted">
            只读读取个人中心的「最近动向/最近登录」，不会执行签到或修改账号状态。
          </p>
        </div>
        <p v-if="profileMessage" role="status" class="si-muted ret-feedback">
          {{ profileMessage }}
        </p>
        <p v-else-if="checkedStamp && !config.privacy" class="si-muted ret-feedback">
          最近核验 · {{ checkedStamp }}
        </p>
      </div>
      <section v-if="monitored" class="retention-official ret-block">
        <div class="ret-block-head">
          <h3>官方站规</h3>
          <p v-if="retention?.verified_at && !config.privacy" class="si-muted">
            核验日期 · {{ retention.verified_at.slice(0, 10) }} · 每周一自动读取
          </p>
        </div>
        <p v-if="config.privacy" class="si-muted">隐私模式下已隐藏站规和核验信息。</p>
        <template v-else>
          <p v-if="official?.conflict && !retention?.policy_note?.includes('冲突')" class="si-warn">
            站规条款存在冲突，请核对原文。
          </p>
          <p v-if="retention?.policy_note" class="si-warn">{{ retention.policy_note }}</p>
          <template v-if="official">
            <div class="retention-facts ret-official-facts">
              <span class="ret-chip"
                >普通周期
                <b>{{
                  official.normal_days == null ? '未明确' : `${official.normal_days} 天`
                }}</b></span
              >
              <span v-if="official.exempt_min_level" class="ret-chip"
                >保留门槛<b>{{ official.exempt_min_level }}</b></span
              >
              <span v-if="official.levels.length" class="ret-chip"
                >等级顺序<b>{{ official.levels.join('、') }}</b></span
              >
              <span v-if="official.zero_days != null" class="ret-chip"
                >新户期限<b>{{ official.zero_days }} 天</b></span
              >
              <span v-if="official.action" class="ret-chip"
                >逾期处理<b>{{ official.action }}</b></span
              >
              <span v-if="official.browser_only" class="ret-chip ret-chip--warn"
                >仅浏览器登录有效</span
              >
            </div>
            <details v-if="sources.length" class="ret-sources">
              <summary>查看站规原文（{{ sources.length }}）</summary>
              <div v-for="(source, i) in sources" :key="i" class="rule-source">
                <a v-if="source.href" :href="source.href" target="_blank" rel="noopener noreferrer"
                  >{{ source.title }} ↗</a
                >
                <b v-else>{{ source.title }}</b>
                <blockquote v-for="(quote, j) in source.quotes" :key="j">{{ quote }}</blockquote>
              </div>
            </details>
          </template>
          <p v-else-if="!retention?.policy_note" class="si-muted">
            {{ checking ? '正在核验站规…' : '暂无站规，可重新获取。' }}
          </p>
        </template>
        <p v-if="rulesMessage" role="status" class="si-muted ret-feedback">{{ rulesMessage }}</p>
      </section>
      <p v-if="retention?.state === 'pending'" class="si-muted ret-pending">
        刷新站点数据后会重新读取最近动向。
      </p>
    </div>
    <aside v-if="sideVisible" class="ret-side">
      <button
        v-if="api.post && canReadProfile"
        type="button"
        class="ret-action ret-refresh-profile"
        :disabled="locked"
        @click="read('login')"
      >
        {{ checking === 'login' ? '正在读取个人中心…' : '重新读取个人中心' }}
      </button>
      <button
        v-if="api.post && monitored"
        type="button"
        class="ret-action ret-refresh-rules"
        :disabled="locked"
        @click="read('rules')"
      >
        {{ checking === 'rules' ? '正在获取规则…' : '重新获取规则' }}
      </button>
      <a
        v-if="home"
        class="retention-home ret-home-link"
        :href="home"
        target="_blank"
        rel="noopener noreferrer"
        >前往站点 ↗</a
      >
    </aside>
  </section>
</template>
<style scoped>
.si-retention-detail {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 0;
  padding: 13px 16px;
}
.ret-main {
  display: grid;
  gap: 8px;
  min-width: 0;
  padding-right: 14px;
}
.ret-side {
  display: grid;
  align-content: center;
  gap: 6px;
  min-width: 132px;
  padding-left: 14px;
  border-left: 1px solid color-mix(in srgb, var(--sep) 75%, transparent);
}
.ret-side .ret-action {
  min-height: 30px;
  padding: 4px 10px;
  border: 1px solid var(--sep);
  border-radius: 10px;
  color: var(--blue);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}
.ret-side .ret-action:disabled {
  opacity: 0.55;
}
.ret-home-link {
  color: var(--blue);
  font-size: 12px;
  font-weight: 600;
  text-align: center;
  text-decoration: none;
}
.ret-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.ret-eyebrow {
  font-size: 11.5px;
  font-weight: 650;
  letter-spacing: 0.08em;
  color: var(--muted);
}
.ret-state {
  margin: 0;
  font-size: 17px;
  line-height: 1.35;
  font-weight: 650;
  letter-spacing: -0.01em;
}
.ret-ratio {
  display: inline-flex;
  align-items: baseline;
  gap: 3px;
  padding: 2px 8px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--track) 78%, transparent);
  font-size: 11.5px;
  color: var(--muted);
  white-space: nowrap;
}
.ret-ratio b {
  color: var(--text);
  font-weight: 600;
}
.ret-headline,
.ret-zero {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
}
.retention-facts.ret-minis {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(96px, 1fr));
  gap: 6px;
}
.ret-mini {
  min-width: 0;
  padding: 6px 9px;
  border-radius: 10px;
  background: var(--track);
  font-size: 11px;
  line-height: 1.35;
  color: var(--muted);
}
.ret-mini b {
  display: block;
  margin-top: 2px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.retention-rule {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  color: var(--muted);
}
.ret-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--track) 78%, transparent);
  font-size: 11.5px;
  color: var(--muted);
  white-space: nowrap;
}
.ret-chip b {
  color: var(--text);
  font-weight: 600;
}
.ret-chip--blue {
  background: color-mix(in srgb, var(--teal) 11%, transparent);
  color: var(--blue);
}
.ret-chip--warn {
  background: color-mix(in srgb, var(--orange) 13%, transparent);
  color: var(--orange);
}
.ret-block {
  display: grid;
  gap: 5px;
  padding-top: 8px;
  border-top: 1px solid color-mix(in srgb, var(--sep) 70%, transparent);
}
.ret-block-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
}
.ret-block-head h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 650;
}
.ret-block-head p {
  margin: 0;
  font-size: 11.5px;
}
.ret-feedback {
  margin: 0;
  font-size: 12px;
}
.retention-official .ret-official-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin: 0;
}
.ret-sources summary {
  padding-block: 2px;
  color: var(--blue);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.rule-source {
  margin-block: 6px;
  padding: 8px 10px;
  background: var(--track);
  border-radius: 10px;
  font-size: 13px;
  overflow-wrap: anywhere;
}
.rule-source a {
  color: var(--blue);
  font-weight: 600;
}
.rule-source blockquote {
  margin: 5px 0;
  padding-inline-start: 9px;
  border-inline-start: 2px solid var(--sep);
  white-space: pre-wrap;
}
.ret-pending {
  margin: 0;
  font-size: 11.5px;
}
@container insights (max-width: 640px) {
  .si-retention-detail {
    grid-template-columns: minmax(0, 1fr);
    padding: 12px 13px;
  }
  .ret-main {
    padding-right: 0;
  }
  .ret-state {
    font-size: 15px;
  }
  .retention-facts.ret-minis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .ret-side {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    min-width: 0;
    margin-top: 8px;
    padding: 8px 0 0;
    border-top: 1px solid color-mix(in srgb, var(--sep) 75%, transparent);
    border-left: 0;
  }
}
</style>
