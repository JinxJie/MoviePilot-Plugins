<script setup lang="ts">
import { computed } from 'vue';
import SiteIcon from './SiteIcon.vue';
import { type SigninRowView, type Site } from '../model';

const props = withDefaults(
  defineProps<{
    rows: SigninRowView[];
    sites?: Site[];
    privacy?: boolean;
    scroll?: boolean;
  }>(),
  { sites: () => [], privacy: false, scroll: false },
);
const siteMap = computed(() => new Map(props.sites.map((site) => [site.id, site])));
function extraLogin(row: SigninRowView): string {
  const status = row.login?.status?.trim() ?? '';
  if (!row.signin || !status || row.message.includes(status)) return '';
  return status;
}
</script>
<template>
  <div class="si-signin-list" :class="{ 'si-signin-scroll': scroll }">
    <div v-for="row in rows" :key="row.site_id" class="si-signin-row">
      <span class="si-signin-site">
        <SiteIcon
          v-if="!privacy && siteMap.has(row.site_id)"
          :site="siteMap.get(row.site_id)!"
          small
        />
        <span class="si-signin-name">{{ row.site }}</span>
      </span>
      <span class="si-signin-result" :class="row.state">
        <i class="si-signin-dot" />
        <span class="si-signin-result-text" :title="row.message">{{ row.message }}</span>
      </span>
      <span v-if="extraLogin(row)" class="si-signin-sub" :title="`登录：${extraLogin(row)}`">
        登录：{{ extraLogin(row) }}
      </span>
    </div>
    <p v-if="!rows.length" class="si-muted si-signin-empty">暂无签到结果</p>
  </div>
</template>
<style scoped>
.si-signin-list {
  min-width: 0;
}
.si-signin-scroll {
  max-height: 340px;
  overflow-y: auto;
  scrollbar-width: thin;
}
.si-signin-row {
  display: flex;
  align-items: center;
  gap: 8px 14px;
  min-width: 0;
  padding: 7px 0;
  border-top: 1px solid var(--sep);
}
.si-signin-row:first-child {
  border-top: 0;
}
.si-signin-site {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 170px;
  min-width: 0;
}
.si-signin-name {
  font-size: 14px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.si-signin-result {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  flex: 1 1 auto;
  min-width: 0;
  font-size: 13px;
  color: var(--muted);
}
.si-signin-result.ok {
  color: var(--green);
}
.si-signin-result.login {
  color: var(--orange);
}
.si-signin-result.fail {
  color: var(--red);
}
.si-signin-result-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.si-signin-sub {
  flex: 0 1 220px;
  min-width: 0;
  font-size: 12px;
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.si-signin-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--muted);
  flex: none;
}
.si-signin-dot.ok {
  background: var(--green);
}
.si-signin-dot.login {
  background: var(--orange);
}
.si-signin-dot.fail {
  background: var(--red);
}
.si-signin-empty {
  padding: 18px 0;
  text-align: center;
}
@container insights (max-width: 700px) {
  .si-signin-row {
    flex-wrap: wrap;
    gap: 3px 8px;
    padding: 8px 0;
  }
  .si-signin-site {
    flex: 1 1 100%;
  }
  .si-signin-result {
    align-items: flex-start;
  }
  .si-signin-dot {
    margin-top: 5px;
  }
  .si-signin-result-text {
    white-space: normal;
    overflow: visible;
    text-overflow: clip;
    line-height: 1.45;
  }
  .si-signin-sub {
    flex: 1 1 100%;
    white-space: normal;
    overflow: visible;
    text-overflow: clip;
    line-height: 1.45;
  }
}
</style>
