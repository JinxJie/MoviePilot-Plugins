<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import type { Config, Host, Site } from '../model';
import { payload, homepage } from '../model';
import { retentionLabel, retentionTone } from './retention';

const props = defineProps<
  Pick<Host, 'api' | 'pluginId'> & { site: Site; config: Config; today: string; busy: boolean }
>();
const emit = defineEmits<{ refresh: [] }>();
const selected = ref(props.today),
  confirming = ref(false),
  saving = ref(false),
  checkingProfile = ref(false),
  message = ref(''),
  profileMessage = ref('');
const home = computed(() => (props.config.privacy ? undefined : homepage(props.site.url)));
const rule = computed(() => props.config.retention_rules[props.site.id]);
const retention = computed(() => props.site.retention);
const revision = computed(() => retention.value?.revision ?? '');
const allowed = computed(
  () =>
    !!revision.value &&
    !!props.api.post &&
    !checkingProfile.value &&
    selected.value.length === 10 &&
    selected.value <= props.today,
);
const profileKey = computed(() => JSON.stringify([props.pluginId, props.site.id]));
const canReadProfile = computed(
  () =>
    props.config.retention &&
    !!props.api.post &&
    !!revision.value &&
    !['disabled', 'exempt', 'unconfigured'].includes(retention.value?.state ?? ''),
);
const identity = computed(() => JSON.stringify([props.pluginId, props.site.id, revision.value]));
let profileGeneration = 0;
function resetProfile() {
  profileGeneration += 1;
  checkingProfile.value = false;
  profileMessage.value = '';
}
async function readProfile() {
  if (
    checkingProfile.value ||
    saving.value ||
    props.busy ||
    !canReadProfile.value ||
    !props.api.post
  )
    return;
  const epoch = ++profileGeneration;
  const key = profileKey.value;
  checkingProfile.value = true;
  profileMessage.value = '';
  try {
    const raw = await props.api.post(`plugin/${props.pluginId}/refresh-login`, {
      site_id: props.site.id,
    });
    if (epoch !== profileGeneration || key !== profileKey.value) return;
    const result = payload<{ saved: boolean; last_login?: string; message?: string }>(raw);
    if (result?.saved === true) {
      profileMessage.value = props.config.privacy
        ? '已读取站点个人中心。'
        : result.message || '已读取站点个人中心的最近登录日期。';
      emit('refresh');
    } else {
      profileMessage.value = props.config.privacy
        ? '未能读取个人中心，可手动补录登录日期。'
        : result?.message || '未能读取个人中心，请手动补录实际登录日期。';
    }
  } catch {
    if (epoch === profileGeneration && key === profileKey.value) {
      profileMessage.value = '未能读取个人中心，请稍后重试或手动补录。';
    }
  } finally {
    if (epoch === profileGeneration) checkingProfile.value = false;
  }
}
watch(
  [() => props.pluginId, () => props.site.id],
  () => {
    resetProfile();
    if (canReadProfile.value) void readProfile();
  },
  { immediate: true },
);
onBeforeUnmount(() => {
  profileGeneration += 1;
});
watch([identity, selected], () => {
  confirming.value = false;
  message.value = '';
});
watch([() => props.site.id, () => props.pluginId, () => props.today], () => {
  selected.value = props.today;
});
async function confirmLogin() {
  if (
    !confirming.value ||
    !allowed.value ||
    saving.value ||
    checkingProfile.value ||
    props.busy ||
    !props.api.post
  )
    return;
  const submitted = identity.value;
  saving.value = true;
  message.value = '';
  try {
    const raw = await props.api.post(`plugin/${props.pluginId}/confirm-login`, {
      site_id: props.site.id,
      day: selected.value,
      revision: revision.value,
    });
    if (submitted !== identity.value) return;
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
    if (submitted === identity.value) message.value = '提交未成功，请刷新后重试。';
  } finally {
    saving.value = false;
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
    <div class="retention-facts">
      <span
        >上次登录<b>{{ retention?.last || '—' }}</b></span
      >
      <span
        >应在此前登录<b>{{ retention?.due || '—' }}</b></span
      >
      <span v-if="retention?.remaining != null"
        >剩余天数<b>{{ retention.remaining }}</b></span
      >
      <span v-if="retention?.days != null && !config.privacy"
        >实际周期<b>{{ retention.days }} 天</b></span
      >
      <span v-if="!config.privacy && retention?.source"
        >依据<b>{{ retention.source }}</b></span
      >
      <span v-if="!config.privacy && rule?.exempt.length"
        >免登录等级<b>{{ rule.exempt.join('、') }}</b></span
      >
    </div>
    <div v-if="rule" class="retention-rule">
      <b>当前规则</b>
      <span>{{ rule.enabled ? '已启用' : '未启用' }}</span>
      <span v-if="rule.days != null">本站周期 {{ rule.days }} 天</span>
      <span v-else>跟随全局 {{ config.retention_period }} 天</span>
      <span v-if="!config.privacy && rule.exempt.length">已配置豁免等级</span>
    </div>
    <div v-if="api.post && retention?.revision" class="retention-profile">
      <h3>站点个人中心</h3>
      <p class="si-muted">优先读取个人中心显示的最近登录日期，只读访问；无法读取时可手动补录。</p>
      <div class="si-row">
        <button type="button" :disabled="checkingProfile || saving || busy" @click="readProfile">
          {{ checkingProfile ? '正在读取个人中心…' : '重新读取个人中心' }}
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
        >登录日期<input
          v-model="selected"
          type="date"
          :max="today"
          :disabled="saving || busy || checkingProfile"
      /></label>
      <p v-if="selected > today" class="si-neg" role="alert">登录日期不能晚于今天。</p>
      <template v-if="confirming">
        <p>确认已在 {{ selected }} 登录该站？</p>
        <div class="si-row">
          <button type="button" :disabled="!allowed || saving || busy" @click="confirmLogin">
            {{ saving ? '提交中…' : '确认并刷新' }}
          </button>
          <button type="button" :disabled="saving" @click="confirming = false">取消</button>
        </div>
      </template>
      <button
        v-else
        type="button"
        :disabled="!allowed || busy || checkingProfile"
        @click="confirming = true"
      >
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
.retention-rule {
  padding-top: 12px;
  border-top: 1px solid var(--sep);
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
