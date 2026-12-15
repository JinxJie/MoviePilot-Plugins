<script setup lang="ts">
import { computed, onBeforeUnmount, onDeactivated, ref, watch } from 'vue';
import { useForeground } from '../dayRefresh';
import type { Config, Host, Site } from '../model';
import { payload, homepage } from '../model';
import { retentionLabel, retentionTone, ruleLink } from './retention';

const props = defineProps<
  Pick<Host, 'api' | 'pluginId'> & { site: Site; config: Config; today: string; busy: boolean }
>();
const emit = defineEmits<{ refresh: [] }>();
const selected = ref(props.today),
  confirming = ref(false),
  saving = ref(false),
  checking = ref<'login' | 'rules' | null>(null),
  message = ref(''),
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
const revision = computed(() => retention.value?.revision ?? '');
const foreground = useForeground();
const working = computed(() => !!checking.value || saving.value);
defineExpose({ working });
const locked = computed(() => working.value || props.busy || !foreground.value);
const allowed = computed(
  () =>
    !!revision.value &&
    !!props.api.post &&
    !locked.value &&
    selected.value.length === 10 &&
    selected.value <= props.today,
);
const canReadProfile = computed(
  () =>
    monitored.value &&
    !!revision.value &&
    !['exempt', 'unconfigured'].includes(retention.value?.state ?? ''),
);
const identity = computed(() => JSON.stringify([props.pluginId, props.site.id, revision.value]));
const lastStamp = computed(() => {
  const value = retention.value?.last_at || retention.value?.last || '';
  return value ? value.slice(0, 16).replace('T', ' ') : '—';
});
const checkedStamp = computed(() => {
  const value = retention.value?.profile_checked_at || '';
  return value ? value.slice(0, 16).replace('T', ' ') : '';
});
const progress = computed(() => {
  const r = retention.value;
  if (!r || !r.days || !r.last || !r.due) return null;
  const start = Date.parse(r.last),
    end = Date.parse(r.due),
    today = Date.parse(props.today);
  if (![start, end, today].every(Number.isFinite) || end <= start) return null;
  return Math.max(0, Math.min(100, Math.round(((today - start) / (end - start)) * 100)));
});
const headline = computed(() => {
  const r = retention.value;
  if (!r) return '';
  if (r.state === 'pending') return '尚未读取到最近登录或最近动向，可重新读取个人中心或手动补录。';
  if (r.state === 'exempt') return '当前等级符合免登录条件，无需定期登录。';
  if (r.due) return `最近动向 ${lastStamp.value} · 应在此前登录 ${r.due}`;
  return '';
});
let generation = 0;
function resetReads() {
  generation += 1;
  checking.value = null;
  saving.value = false;
  profileMessage.value = rulesMessage.value = '';
}
async function read(kind: 'login' | 'rules', automatic = false) {
  const login = kind === 'login';
  if (locked.value || !props.api.post || !(login ? canReadProfile.value : monitored.value)) return;
  const epoch = ++generation;
  const feedback = login ? profileMessage : rulesMessage;
  const failure = login ? '未能读取个人中心，请稍后重试或手动补录。' : '未能获取站规，请稍后重试。';
  checking.value = kind;
  feedback.value = '';
  try {
    const raw = await props.api.post(`plugin/${props.pluginId}/refresh-${kind}`, {
      site_id: props.site.id,
      ...(automatic ? { automatic: true } : {}),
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
// 日期变化只排队，不重置正在读取或提交的手动操作。先消费再请求，避免回读快照时重入。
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
    else if (retention.value?.verified_at?.slice(0, 10) !== props.today) void read('rules', true);
  },
  { immediate: true },
);
onBeforeUnmount(resetReads);
onDeactivated(resetReads);
watch(
  () => props.config.privacy,
  () => {
    message.value = profileMessage.value = rulesMessage.value = '';
    confirming.value = false;
  },
);
watch([identity, selected], () => {
  confirming.value = false;
  message.value = '';
});
watch([() => props.site.id, () => props.pluginId, () => props.today], () => {
  if (!saving.value) selected.value = props.today;
});
async function confirmLogin() {
  if (!confirming.value || !allowed.value || !props.api.post) return;
  const epoch = ++generation;
  const submitted = identity.value;
  saving.value = true;
  message.value = '';
  try {
    const raw = await props.api.post(`plugin/${props.pluginId}/confirm-login`, {
      site_id: props.site.id,
      day: selected.value,
      revision: revision.value,
    });
    if (epoch !== generation || submitted !== identity.value) return;
    const result = payload<{ saved: boolean; message: string }>(raw);
    if (result?.saved !== true) {
      message.value = props.config.privacy
        ? '请刷新后重试'
        : result?.message || '提交未成功，请刷新后重试。';
      return;
    }
    message.value = props.config.privacy
      ? '已记录登录日期。'
      : result.message || '已记录登录日期，正在刷新。';
    confirming.value = false;
    profileMessage.value = '';
    emit('refresh');
  } catch {
    if (epoch === generation && submitted === identity.value)
      message.value = '提交未成功，请刷新后重试。';
  } finally {
    if (epoch === generation) saving.value = false;
  }
}
</script>
<template>
  <section class="si-card si-retention-detail">
    <header class="ret-head">
      <div class="ret-head-main">
        <span class="ret-eyebrow">保号状态</span>
        <h2 class="ret-state" :class="retention ? retentionTone(retention.state) : ''">
          {{ retention ? retentionLabel(retention, config.privacy) : '—' }}
        </h2>
        <p v-if="headline && !config.privacy" class="si-muted ret-headline">{{ headline }}</p>
      </div>
      <div v-if="progress != null && !config.privacy" class="ret-meter">
        <span class="ret-meter-value">{{ progress }}%</span>
        <div
          class="ret-meter-bar"
          role="progressbar"
          :aria-valuenow="progress"
          aria-valuemin="0"
          aria-valuemax="100"
          aria-label="保号周期进度"
        >
          <i
            :class="retention ? retentionTone(retention.state) : ''"
            :style="{ width: progress + '%' }"
          />
        </div>
        <span class="si-muted">周期进度</span>
      </div>
    </header>
    <p v-if="retention?.reason && !config.privacy" class="si-muted ret-reason">
      {{ retention.reason }}
    </p>
    <p v-if="retention?.zero_warning && !config.privacy" class="si-warn ret-zero">
      新户提醒 · {{ retention.zero_warning }}
    </p>
    <div v-if="!config.privacy" class="retention-facts">
      <span
        >最近动向<b>{{ lastStamp }}</b></span
      >
      <span
        >应在此前登录<b>{{ retention?.due || '—' }}</b></span
      >
      <span v-if="retention?.remaining != null"
        >剩余天数<b :class="retention ? retentionTone(retention.state) : ''">{{
          retention.remaining
        }}</b></span
      >
      <span v-if="retention?.source"
        >登录记录来源<b>{{ retention.source }}</b></span
      >
      <span v-if="retention?.days != null"
        >实际周期<b>{{ retention.days }} 天</b></span
      >
      <span v-if="retention?.policy_source"
        >规则依据<b>{{ retention.policy_source }}</b></span
      >
      <span v-if="monitored"
        >封存状态<b>{{
          retention?.parked == null ? '未知' : retention.parked ? '已封存' : '未封存'
        }}</b></span
      >
      <span v-if="rule?.exempt.length"
        >免登录等级<b>{{ rule.exempt.join('、') }}</b></span
      >
    </div>
    <div v-if="rule && !config.privacy" class="retention-rule">
      <b>单站设置</b>
      <span>{{ rule.enabled ? '已启用' : '未启用' }}</span>
      <span v-if="rule.days != null">本站周期 {{ rule.days }} 天</span>
      <span v-else>未指定本站周期</span>
      <span v-if="rule.exempt.length">已配置豁免等级</span>
    </div>
    <div v-if="api.post && canReadProfile" class="retention-profile">
      <div class="ret-section-head">
        <div>
          <h3>站点个人中心</h3>
          <p class="si-muted">读取个人中心的「最近动向/最近登录」与封存状态，只读访问。</p>
        </div>
        <button type="button" :disabled="locked" @click="read('login')">
          {{ checking === 'login' ? '正在读取个人中心…' : '重新读取个人中心' }}
        </button>
      </div>
      <p v-if="profileMessage" role="status" class="si-muted ret-feedback">{{ profileMessage }}</p>
      <p v-else-if="checkedStamp && !config.privacy" class="si-muted ret-feedback">
        最近核验 · {{ checkedStamp }}
      </p>
    </div>
    <section v-if="monitored" class="retention-official">
      <div class="ret-section-head">
        <div>
          <h3>官方站规</h3>
          <p v-if="retention?.verified_at && !config.privacy" class="si-muted">
            核验日期 · {{ retention.verified_at.slice(0, 10) }}
          </p>
        </div>
        <button v-if="api.post" type="button" :disabled="locked" @click="read('rules')">
          {{ checking === 'rules' ? '正在获取规则…' : '重新获取规则' }}
        </button>
      </div>
      <p v-if="config.privacy" class="si-muted">隐私模式下已隐藏站规和核验信息。</p>
      <template v-else>
        <p v-if="official?.conflict && !retention?.policy_note?.includes('冲突')" class="si-warn">
          站规条款存在冲突，请核对原文。
        </p>
        <p v-if="retention?.policy_note" class="si-warn">{{ retention.policy_note }}</p>
        <template v-if="official">
          <div class="retention-facts ret-official-facts">
            <span
              >普通周期<b>{{
                official.normal_days == null ? '未明确' : `${official.normal_days} 天`
              }}</b></span
            >
            <span
              >封存周期<b>{{
                official.parked_days == null ? '未明确' : `${official.parked_days} 天`
              }}</b></span
            >
            <span v-if="official.exempt_min_level"
              >普通免登录门槛<b>{{ official.exempt_min_level }}</b></span
            >
            <span v-if="official.parked_exempt_min_level"
              >封存免登录门槛<b>{{ official.parked_exempt_min_level }}</b></span
            >
            <span v-if="official.zero_days != null"
              >新户期限<b>{{ official.zero_days }} 天</b></span
            >
            <span v-if="official.action"
              >逾期处理<b>{{ official.action }}</b></span
            >
          </div>
          <p v-if="official.browser_only" class="si-warn">仅浏览器登录有效。</p>
          <details v-if="sources.length">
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
    <details v-if="retention?.revision" class="retention-confirm ret-manual">
      <summary>手动补录登录日期</summary>
      <p class="si-muted">
        个人中心无法读取时，可手动确认实际登录日期。签到成功、打开站点链接均不会重置周期。
      </p>
      <label class="si-line"
        >登录日期<input v-model="selected" type="date" :max="today" :disabled="locked"
      /></label>
      <p v-if="selected > today" class="si-neg" role="alert">登录日期不能晚于今天。</p>
      <template v-if="confirming">
        <p>确认已在 {{ selected }} 登录该站？</p>
        <div class="si-row">
          <button type="button" :disabled="!allowed" @click="confirmLogin">
            {{ saving ? '提交中…' : '确认并刷新' }}
          </button>
          <button type="button" :disabled="saving" @click="confirming = false">取消</button>
        </div>
      </template>
      <button v-else type="button" :disabled="!allowed" @click="confirming = true">
        确认这一天已登录
      </button>
    </details>
    <p v-if="message" role="status" class="si-muted">{{ message }}</p>
    <div class="ret-foot">
      <a v-if="home" class="retention-home" :href="home" target="_blank" rel="noopener noreferrer"
        >前往站点 ↗</a
      >
      <p v-if="retention?.state === 'pending' && !retention.revision" class="si-muted">
        当前快照无法提交手动确认，请等待下一次数据刷新。
      </p>
    </div>
  </section>
</template>
<style scoped>
.si-retention-detail {
  display: grid;
  gap: 14px;
}
.ret-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px 20px;
}
.ret-head-main {
  min-width: 0;
}
.ret-eyebrow {
  display: block;
  font-size: 12px;
  font-weight: 650;
  letter-spacing: 0.08em;
  color: var(--muted);
}
.ret-state {
  margin: 2px 0 0;
  font-size: 26px;
  line-height: 1.2;
  font-weight: 750;
}
.ret-headline {
  margin: 6px 0 0;
}
.ret-meter {
  display: grid;
  gap: 4px;
  justify-items: end;
  min-width: 140px;
  font-size: 12px;
}
.ret-meter-value {
  font-size: 18px;
  font-weight: 700;
  line-height: 1;
}
.ret-meter-bar {
  width: 140px;
  height: 7px;
  border-radius: 999px;
  background: var(--track);
  overflow: hidden;
}
.ret-meter-bar i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: currentColor;
  transition: width 0.25s;
}
.ret-reason,
.ret-zero {
  margin: 0;
}
.retention-facts {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(132px, 1fr));
  gap: 8px;
  margin: 0;
}
.retention-facts span {
  min-width: 0;
  padding: 10px 12px;
  border-radius: 13px;
  background: var(--track);
  font-size: 12px;
  color: var(--muted);
}
.retention-facts b {
  display: block;
  margin-top: 2px;
  color: var(--text);
  font-size: 14px;
  font-weight: 650;
  overflow-wrap: anywhere;
}
.ret-official-facts {
  margin-block: 10px;
}
.retention-rule {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--muted);
}
.retention-rule b {
  color: var(--text);
}
.retention-rule span {
  padding: 4px 9px;
  border-radius: 999px;
  background: var(--tint);
  color: var(--text);
}
.retention-profile,
.retention-official {
  padding-top: 14px;
  border-top: 1px solid var(--sep);
}
.ret-section-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 14px;
}
.ret-section-head h3 {
  margin: 0;
  font-size: 15px;
}
.ret-section-head p {
  margin: 2px 0 0;
}
.ret-section-head button,
.retention-official :is(button, summary, a),
.retention-profile button {
  min-height: 36px;
  color: var(--blue);
  font-weight: 600;
}
.ret-section-head button:disabled {
  opacity: 0.55;
}
.ret-feedback {
  margin: 8px 0 0;
}
.retention-official summary {
  padding-block: 8px;
}
.rule-source {
  padding: 10px 12px;
  margin-block: 6px;
  background: var(--track);
  border-radius: 10px;
  font-size: 14px;
  overflow-wrap: anywhere;
}
.rule-source a {
  display: inline-flex;
  align-items: center;
  max-height: none;
  overflow-wrap: anywhere;
}
.rule-source blockquote {
  margin: 6px 0;
  padding-inline-start: 10px;
  border-inline-start: 2px solid var(--sep);
  white-space: pre-wrap;
}
.ret-manual {
  padding-top: 12px;
  border-top: 1px solid var(--sep);
}
.ret-manual summary {
  color: var(--blue);
  font-weight: 600;
  min-height: 36px;
  display: flex;
  align-items: center;
}
.ret-manual p {
  margin: 6px 0 10px;
}
.ret-manual label {
  margin-bottom: 8px;
}
.ret-manual .si-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.ret-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 14px;
}
.retention-home {
  color: var(--blue);
  font-weight: 600;
}
.ret-foot p {
  margin: 0;
}
</style>
