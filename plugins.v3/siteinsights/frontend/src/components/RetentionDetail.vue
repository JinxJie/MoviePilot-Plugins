<script setup lang="ts">
import { computed, onBeforeUnmount, onDeactivated, ref, watch } from 'vue';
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
const locked = computed(() => !!checking.value || saving.value || props.busy);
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
// 只在进入站点时自动读取，快照回读导致的 revision 或规则变化不再次触发。
watch(
  [() => props.pluginId, () => props.site.id],
  () => {
    resetReads();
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
  selected.value = props.today;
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
    <div class="si-row">
      <h2 class="si-heading">保号状态</h2>
      <span v-if="retention" :class="retentionTone(retention.state)">{{
        retentionLabel(retention, config.privacy)
      }}</span>
    </div>
    <p v-if="retention?.reason && !config.privacy" class="si-muted">{{ retention.reason }}</p>
    <p v-if="retention?.zero_warning && !config.privacy" class="si-warn">
      新户提醒 · {{ retention.zero_warning }}
    </p>
    <div v-if="!config.privacy" class="retention-facts">
      <span
        >上次登录<b>{{ retention?.last || '—' }}</b></span
      >
      <span
        >应在此前登录<b>{{ retention?.due || '—' }}</b></span
      >
      <span v-if="retention?.remaining != null"
        >剩余天数<b>{{ retention.remaining }}</b></span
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
    <section v-if="monitored" class="retention-official">
      <div class="si-row">
        <h3>官方站规</h3>
        <button v-if="api.post" type="button" :disabled="locked" @click="read('rules')">
          {{ checking === 'rules' ? '正在获取规则…' : '重新获取规则' }}
        </button>
      </div>
      <p v-if="config.privacy" class="si-muted">隐私模式下已隐藏站规和核验信息。</p>
      <template v-else>
        <p v-if="retention?.verified_at" class="si-muted">
          核验日期 · {{ retention.verified_at.slice(0, 10) }}
        </p>
        <p v-if="official?.conflict && !retention?.policy_note?.includes('冲突')" class="si-warn">
          站规条款存在冲突，请核对原文。
        </p>
        <p v-if="retention?.policy_note" class="si-warn">{{ retention.policy_note }}</p>
        <template v-if="official">
          <div class="retention-facts">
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
      <p v-if="rulesMessage" role="status" class="si-muted">{{ rulesMessage }}</p>
    </section>
    <div v-if="api.post && canReadProfile" class="retention-profile">
      <h3>站点个人中心</h3>
      <p class="si-muted">优先读取个人中心显示的最近登录日期，只读访问；无法读取时可手动补录。</p>
      <div class="si-row">
        <button type="button" :disabled="locked" @click="read('login')">
          {{ checking === 'login' ? '正在读取个人中心…' : '重新读取个人中心' }}
        </button>
      </div>
      <p v-if="profileMessage" role="status" class="si-muted">{{ profileMessage }}</p>
    </div>
    <div v-if="retention?.revision" class="retention-confirm">
      <h3>手动补录登录日期</h3>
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
    </div>
    <p v-if="message" role="status" class="si-muted">{{ message }}</p>
    <a v-if="home" class="retention-home" :href="home" target="_blank" rel="noopener noreferrer"
      >前往站点 ↗</a
    >
    <p v-if="retention?.state === 'pending' && !retention.revision" class="si-muted">
      当前快照无法提交手动确认，请等待下一次数据刷新。
    </p>
  </section>
</template>
<style scoped>
.si-retention-detail h3 {
  margin: 18px 0 4px;
  font-size: 16px;
}
.retention-facts,
.retention-rule {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin: 14px 0;
}
.retention-facts span,
.retention-rule span {
  min-width: 0;
  padding: 8px 10px;
  border-radius: 10px;
  background: var(--track);
  font-size: 13px;
}
.retention-facts b {
  display: block;
  color: var(--text);
  font-size: 14px;
}
.retention-rule,
.retention-official {
  padding-top: 12px;
  border-top: 1px solid var(--sep);
}
.retention-official .si-row {
  flex-wrap: wrap;
}
.retention-official h3 {
  margin: 0;
}
.retention-official :is(button, summary, a) {
  min-height: 42px;
  line-height: 1.5;
  color: var(--blue);
}
.retention-official summary {
  padding-block: 10px;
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
  max-width: 100%;
}
.rule-source blockquote {
  margin: 6px 0;
  padding-inline-start: 10px;
  border-inline-start: 2px solid var(--sep);
  white-space: pre-wrap;
}
.retention-profile,
.retention-confirm {
  padding-top: 4px;
}
.retention-profile {
  margin-top: 12px;
}
.retention-home {
  display: inline-block;
  margin-top: 14px;
  color: var(--blue);
}
</style>
