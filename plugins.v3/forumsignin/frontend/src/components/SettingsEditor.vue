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
const dirty = computed(() => JSON.stringify(draft.value) !== JSON.stringify(props.initialConfig));
watch(
  () => props.initialConfig,
  (value) => {
    draft.value = { ...DEFAULT_CONFIG, ...value };
  },
  { deep: true },
);

const globalNumbers = [
  {
    key: 'jitter_minutes',
    label: '随机延迟上限（分钟）',
    min: 0,
    max: 60,
    help: '0–60 分钟，按论坛任务随机错开。',
  },
  {
    key: 'retry_count',
    label: '失败重试次数',
    min: 0,
    max: 5,
    help: '含首次共 N+1 次，当日封顶。',
  },
  {
    key: 'retry_interval',
    label: '失败重试间隔（分钟）',
    min: 1,
    max: 240,
    help: '任务失败后等待 1–240 分钟。',
  },
  {
    key: 'history_days',
    label: '历史记录保留天数',
    min: 7,
    max: 365,
    help: '首页记录与本地历史保留时长。',
  },
];
const forums = [
  {
    key: 'inv',
    title: '药丸论坛',
    domain: 'invites.fun',
    description: 'Cookie 优先，账号密码作为登录兜底。',
    color: 'invites',
  },
  {
    key: 'fc',
    title: '蜂巢论坛',
    domain: 'fengchao.chat',
    description: '通过论坛提供的专用 API Key 完成鉴权。',
    color: 'fengchao',
  },
  {
    key: 'hb',
    title: '蓝影论坛',
    domain: 'hdblue.cc',
    description: '使用个人设置中的 MoviePilot 签到密钥。',
    color: 'hdblue',
  },
];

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
  <form class="forumsignin-settings-form" autocomplete="off" @submit="submit">
    <fieldset :disabled="saving || !canSave" :aria-busy="saving" class="settings-sections">
      <section class="panel settings-card">
        <div class="section-heading">
          <div>
            <span class="section-kicker">01 · GENERAL</span>
            <h2>全局设置</h2>
            <p>总开关、运行策略与一次性操作</p>
          </div>
          <Icon name="settings" />
        </div>
        <div class="config-grid">
          <label class="setting-row"
            ><span><strong>启用定时签到</strong><small>关闭后所有论坛停止定时签到。</small></span
            ><input v-model="draft.enabled" type="checkbox" role="switch" /><i class="switch"
          /></label>
          <label class="setting-row"
            ><span
              ><strong>使用系统代理</strong
              ><small>对全部论坛使用 MoviePilot 系统代理。</small></span
            ><input v-model="draft.use_proxy" type="checkbox" role="switch" /><i class="switch"
          /></label>
          <label class="setting-row"
            ><span
              ><strong>保存后立即签到一次</strong
              ><small>仅勾选并保存时触发；执行后自动复位。</small></span
            ><input v-model="draft.onlyonce" type="checkbox" role="switch" /><i class="switch"
          /></label>
          <label class="setting-row"
            ><span
              ><strong>保存后刷新论坛信息</strong
              ><small>仅拉取账号与签到缓存，不会签到。</small></span
            ><input v-model="draft.refresh_now" type="checkbox" role="switch" /><i class="switch"
          /></label>
          <div class="form-field config-field">
            <label for="forumsignin-notify-mode">结果通知</label
            ><select id="forumsignin-notify-mode" v-model="draft.notify_mode">
              <option value="failure">仅失败</option>
              <option value="all">全部结果</option>
              <option value="off">关闭</option></select
            ><small>控制签到结果的通知范围。</small>
          </div>
          <div v-for="field in globalNumbers" :key="field.key" class="form-field config-field">
            <label :for="`forumsignin-${field.key}`">{{ field.label }}</label>
            <input
              :id="`forumsignin-${field.key}`"
              v-model.number="draft[field.key]"
              type="number"
              :min="field.min"
              :max="field.max"
              step="1"
            />
            <small>{{ field.help }}</small>
          </div>
        </div>
        <div class="config-alert">
          <Icon name="info" /><span
            >页面展示后端缓存快照。打开页面与刷新数据都不会发起签到或刷新站点。</span
          >
        </div>
      </section>

      <section
        v-for="forum in forums"
        :key="forum.key"
        class="panel settings-card"
        :class="`forum-${forum.color}`"
      >
        <div class="section-heading">
          <div>
            <span class="section-kicker">{{ forum.domain.toUpperCase() }}</span>
            <h2>{{ forum.title }}</h2>
            <p>{{ forum.description }}</p>
          </div>
          <span class="badge badge-forum">论坛任务</span>
        </div>
        <div class="config-grid">
          <label class="setting-row"
            ><span
              ><strong>启用{{ forum.title }}签到</strong
              ><small>独立开关，不影响其他论坛。</small></span
            ><input v-model="draft[`${forum.key}_enabled`]" type="checkbox" role="switch" /><i
              class="switch"
          /></label>
          <div class="form-field config-field">
            <label :for="`forumsignin-${forum.key}-cron`">签到周期</label
            ><input
              :id="`forumsignin-${forum.key}-cron`"
              v-model="draft[`${forum.key}_cron`]"
              type="text"
              spellcheck="false"
              placeholder="0 9 * * *"
            /><small>五段 Cron 表达式。例：每天 09:00。</small>
          </div>
          <template v-if="forum.key === 'inv'">
            <label class="setting-row"
              ><span><strong>浏览器仿真</strong><small>普通请求被验证拦截时尝试启用。</small></span
              ><input v-model="draft.inv_use_browser" type="checkbox" role="switch" /><i
                class="switch"
            /></label>
            <div class="form-field config-field config-wide">
              <label for="forumsignin-inv-cookie">药丸 Cookie</label>
              <div class="password-control">
                <input
                  id="forumsignin-inv-cookie"
                  v-model="draft.inv_cookie"
                  :type="revealed.inv_cookie ? 'text' : 'password'"
                  autocomplete="new-password"
                  placeholder="含 flarum_remember 的 Cookie"
                /><button
                  class="button button-secondary"
                  type="button"
                  @click="revealed.inv_cookie = !revealed.inv_cookie"
                >
                  {{ revealed.inv_cookie ? '隐藏' : '显示' }}
                </button>
              </div>
              <small>Cookie 失效或缺失时可由账号密码登录兜底。</small>
            </div>
            <div class="form-field config-field">
              <label for="forumsignin-inv-username">药丸用户名</label
              ><input
                id="forumsignin-inv-username"
                v-model="draft.inv_username"
                autocomplete="off"
              /><small>可选的登录兜底账号。</small>
            </div>
            <div class="form-field config-field">
              <label for="forumsignin-inv-password">药丸密码</label>
              <div class="password-control">
                <input
                  id="forumsignin-inv-password"
                  v-model="draft.inv_password"
                  :type="revealed.inv_password ? 'text' : 'password'"
                  autocomplete="new-password"
                /><button
                  class="button button-secondary"
                  type="button"
                  @click="revealed.inv_password = !revealed.inv_password"
                >
                  {{ revealed.inv_password ? '隐藏' : '显示' }}
                </button>
              </div>
              <small>与用户名配套使用。</small>
            </div>
          </template>
          <div v-else class="form-field config-field config-wide">
            <label :for="`forumsignin-${forum.key}-key`">{{
              forum.key === 'fc' ? '蜂巢 MP 专用 API Key' : '蓝影签到密钥'
            }}</label>
            <div class="password-control">
              <input
                :id="`forumsignin-${forum.key}-key`"
                v-model="draft[forum.key === 'fc' ? 'fc_api_key' : 'hb_api_key']"
                :type="revealed[forum.key] ? 'text' : 'password'"
                autocomplete="new-password"
                :placeholder="forum.key === 'fc' ? '论坛“隐秘的角落”生成' : 'hdbmp_…'"
              /><button
                class="button button-secondary"
                type="button"
                @click="revealed[forum.key] = !revealed[forum.key]"
              >
                {{ revealed[forum.key] ? '隐藏' : '显示' }}
              </button>
            </div>
            <small>密钥仅保存在插件配置中，不会由工作台接口返回。</small>
          </div>
        </div>
      </section>
    </fieldset>
    <div class="settings-savebar">
      <div class="save-feedback" aria-live="polite">
        <span v-if="error" class="feedback-error">{{ error }}</span
        ><span v-else>{{ feedback || (dirty ? '有尚未保存的更改。' : '配置已载入。') }}</span>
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
