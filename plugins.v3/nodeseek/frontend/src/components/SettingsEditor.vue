<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Icon from './Icon.vue';
import { DEFAULT_CONFIG } from '../lib/api';
import type { Config } from '../types';

const props = withDefaults(
  defineProps<{
    initialConfig?: Config;
    saving?: boolean;
    canSave?: boolean;
    feedback?: string;
    error?: string;
  }>(),
  { initialConfig: () => ({}), saving: false, canSave: false, feedback: '', error: '' },
);
const emit = defineEmits<{ save: [config: Config]; reload: []; cancel: [] }>();
const draft = ref<Config>({ ...DEFAULT_CONFIG, ...props.initialConfig });
const revealed = ref<Record<string, boolean>>({});
const accounts = computed<string>({
  get: () => String(draft.value.accounts ?? ''),
  set: (value) => {
    draft.value.accounts = value;
  },
});
const dirty = computed(() => JSON.stringify(draft.value) !== JSON.stringify(props.initialConfig));
watch(
  () => props.initialConfig,
  (value) => {
    draft.value = { ...DEFAULT_CONFIG, ...value };
  },
  { deep: true },
);

function submit(event: Event): void {
  event.preventDefault();
  if (!props.canSave || props.saving) return;
  emit('save', { ...props.initialConfig, ...draft.value });
}
function reset(): void {
  draft.value = { ...DEFAULT_CONFIG, ...props.initialConfig };
  emit('cancel');
}
</script>

<template>
  <form class="nodeseek-settings-form" autocomplete="off" @submit="submit">
    <fieldset :disabled="saving || !canSave" :aria-busy="saving" class="settings-sections">
      <section class="panel settings-card forum-nodeseek">
        <div class="section-heading">
          <div>
            <span class="section-kicker">NODESEEK · AUTOMATION</span>
            <h2>签到任务</h2>
            <p>配置定时任务、签到方式与结果通知。</p>
          </div>
          <span class="badge badge-forum">NodeSeek</span>
        </div>
        <div class="config-grid">
          <label class="setting-row">
            <span
              ><strong>启用定时签到</strong
              ><small>关闭后停止后台自动签到，仍可通过手动命令触发。</small></span
            >
            <input v-model="draft.enabled" type="checkbox" role="switch" /><i class="switch" />
          </label>
          <label class="setting-row">
            <span
              ><strong>保存后立即签到一次</strong
              ><small>只在勾选并保存时提交一次任务，之后自动复位。</small></span
            >
            <input v-model="draft.onlyonce" type="checkbox" role="switch" /><i class="switch" />
          </label>
          <label class="setting-row">
            <span
              ><strong>发送签到通知</strong
              ><small>把成功、已签到或失败结果发送到 MoviePilot 通知渠道。</small></span
            >
            <input v-model="draft.notify" type="checkbox" role="switch" /><i class="switch" />
          </label>
          <label class="setting-row">
            <span
              ><strong>使用系统代理</strong
              ><small>通过 MoviePilot 当前配置的系统代理访问 NodeSeek。</small></span
            >
            <input v-model="draft.use_proxy" type="checkbox" role="switch" /><i class="switch" />
          </label>
          <div class="form-field config-field">
            <label for="nodeseek-cron">签到时间</label>
            <input
              id="nodeseek-cron"
              v-model="draft.cron"
              type="text"
              spellcheck="false"
              placeholder="30 0 * * *"
            />
            <small>五段 Cron 表达式。默认每天 00:30；任务触发后会随机等待约 1 分钟。</small>
          </div>
          <label class="setting-row">
            <span
              ><strong>浮动收益模式</strong
              ><small>开启后请求随机 1–11 鸡腿；关闭时按默认 5 鸡腿签到。</small></span
            >
            <input v-model="draft.ns_random" type="checkbox" role="switch" /><i class="switch" />
          </label>
          <label class="setting-row">
            <span
              ><strong>优先使用现有 Cookie</strong
              ><small>Cookie 无效时才尝试备用账号登录。</small></span
            >
            <input v-model="draft.cookie_first" type="checkbox" role="switch" /><i class="switch" />
          </label>
          <div class="form-field config-field config-wide">
            <label for="nodeseek-cookie">NodeSeek Cookie</label>
            <div class="password-control">
              <input
                id="nodeseek-cookie"
                v-model="draft.cookie"
                :type="revealed.cookie ? 'text' : 'password'"
                autocomplete="new-password"
                placeholder="粘贴 nodeseek.com 的 Cookie 或值"
              />
              <button
                class="button button-secondary"
                type="button"
                @click="revealed.cookie = !revealed.cookie"
              >
                {{ revealed.cookie ? '隐藏' : '显示' }}
              </button>
            </div>
            <small
              >支持整段 Cookie 或仅 Cookie 值；Cookie
              只存在插件配置中，不会由工作台接口返回。</small
            >
          </div>
        </div>
      </section>

      <section class="panel settings-card">
        <div class="section-heading">
          <div>
            <span class="section-kicker">FALLBACK LOGIN · OPTIONAL</span>
            <h2>备用登录方案</h2>
            <p>仅当现有 Cookie 无法使用时，通过账号密码重新取得会话。</p>
          </div>
          <Icon name="settings" />
        </div>
        <div class="config-grid">
          <div class="form-field config-field config-wide">
            <label for="nodeseek-accounts">登录账号</label>
            <textarea
              id="nodeseek-accounts"
              v-model="accounts"
              rows="3"
              placeholder="每行一组：用户名----密码"
            />
            <small>仅在备用登录流程中使用；不要在日志或公开渠道分享。</small>
          </div>
          <div class="form-field config-field">
            <label for="nodeseek-solver">验证码服务</label>
            <select id="nodeseek-solver" v-model="draft.solver_type">
              <option value="yescaptcha">YesCaptcha</option>
              <option value="2captcha">2Captcha</option>
            </select>
            <small>备用登录所需的 Turnstile 验证服务。</small>
          </div>
          <div class="form-field config-field">
            <label for="nodeseek-api-base">服务地址（可选）</label>
            <input
              id="nodeseek-api-base"
              v-model="draft.api_base_url"
              type="url"
              placeholder="不确定时留空"
            />
            <small>仅使用兼容的自定义验证码节点时填写。</small>
          </div>
          <div class="form-field config-field config-wide">
            <label for="nodeseek-client-key">验证码服务密钥</label>
            <div class="password-control">
              <input
                id="nodeseek-client-key"
                v-model="draft.client_key"
                :type="revealed.client_key ? 'text' : 'password'"
                autocomplete="new-password"
              />
              <button
                class="button button-secondary"
                type="button"
                @click="revealed.client_key = !revealed.client_key"
              >
                {{ revealed.client_key ? '隐藏' : '显示' }}
              </button>
            </div>
            <small>密钥只保存在插件配置中，不会出现在状态页或工作台响应中。</small>
          </div>
          <label class="setting-row config-wide">
            <span
              ><strong>自动保存新 Cookie</strong
              ><small>备用登录成功后更新插件配置，减少后续重复验证。</small></span
            >
            <input v-model="draft.auto_save_cookie" type="checkbox" role="switch" /><i
              class="switch"
            />
          </label>
        </div>
        <div class="config-alert">
          <Icon name="info" /><span
            >打开页面和刷新状态只读取本地记录，不会访问 NodeSeek 或触发签到。</span
          >
        </div>
      </section>
    </fieldset>
    <div class="settings-savebar">
      <div class="save-feedback" aria-live="polite">
        <span v-if="error" class="feedback-error">{{ error }}</span>
        <span v-else>{{ feedback || (dirty ? '有尚未保存的更改。' : '配置已载入。') }}</span>
      </div>
      <div class="save-actions">
        <button
          class="button button-secondary"
          type="button"
          :disabled="saving"
          @click="emit('reload')"
        >
          重新读取
        </button>
        <button
          class="button button-secondary"
          type="button"
          :disabled="saving || !canSave"
          @click="reset"
        >
          撤销修改
        </button>
        <button class="button button-primary" type="submit" :disabled="saving || !canSave">
          <Icon name="check" /><span>{{ saving ? '正在保存…' : '保存配置' }}</span>
        </button>
      </div>
    </div>
  </form>
</template>
