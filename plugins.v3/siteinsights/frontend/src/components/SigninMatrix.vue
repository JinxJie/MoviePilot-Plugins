<script setup lang="ts">
import { type SigninHistory, type SigninSiteHistory } from '../model';

withDefaults(
  defineProps<{
    history: SigninHistory | null;
    dates?: { date: string; label: string }[];
    scroll?: boolean;
  }>(),
  { dates: () => [], scroll: false },
);
function recordFor(item: SigninSiteHistory, date: string) {
  return (item.signin ?? []).find((record) => record.date === date);
}
function cellClass(item: SigninSiteHistory, date: string) {
  const record = recordFor(item, date);
  if (!record) return 'idle';
  if (record.success) return 'ok';
  if (record.logged_in) return 'login';
  return 'fail';
}
function cellTitle(item: SigninSiteHistory, date: string, label: string) {
  const record = recordFor(item, date);
  return `${item.site} · ${label} · ${record?.status || '未执行'}`;
}
</script>
<template>
  <div class="si-signin-matrix-wrap" :class="{ 'si-signin-scroll': scroll }">
    <table class="si-signin-matrix">
      <thead>
        <tr>
          <th>站点</th>
          <th v-for="day in dates" :key="day.date">{{ day.label }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in history?.sites ?? []" :key="item.site_id">
          <th scope="row">{{ item.site }}</th>
          <td v-for="day in dates" :key="day.date">
            <span
              class="si-signin-cell"
              :class="cellClass(item, day.date)"
              :title="cellTitle(item, day.date, day.label)"
            />
          </td>
        </tr>
      </tbody>
    </table>
    <p v-if="!history?.sites.length" class="si-muted si-signin-empty">暂无签到历史记录</p>
  </div>
</template>
<style scoped>
.si-signin-matrix-wrap {
  overflow: auto;
  border: 1px solid var(--sep);
  border-radius: 10px;
}
.si-signin-scroll {
  max-height: 320px;
}
.si-signin-matrix {
  width: 100%;
  min-width: 520px;
  border-collapse: collapse;
  font-size: 13px;
}
.si-signin-matrix th,
.si-signin-matrix td {
  padding: 9px 10px;
  text-align: center;
  border-top: 1px solid var(--sep);
  white-space: nowrap;
}
.si-signin-matrix thead th {
  border-top: 0;
  color: var(--muted);
  font-size: 12px;
  font-weight: 500;
  background: var(--track);
}
.si-signin-matrix th[scope='row'] {
  text-align: left;
  font-weight: 550;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
}
.si-signin-cell {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--sep);
  vertical-align: middle;
}
.si-signin-cell.ok {
  background: var(--green);
}
.si-signin-cell.login {
  background: var(--orange);
}
.si-signin-cell.fail {
  background: var(--red);
}
.si-signin-empty {
  padding: 18px 0;
  text-align: center;
}
</style>
