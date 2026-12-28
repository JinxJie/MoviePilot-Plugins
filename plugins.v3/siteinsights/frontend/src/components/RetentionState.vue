<script setup lang="ts">
import { computed } from 'vue';
import type { Retention } from '../model';
import { stateLabels } from './retention';

const props = withDefaults(
  defineProps<{ retention: Retention; privacy?: boolean; stacked?: boolean }>(),
  { privacy: false, stacked: false },
);
const label = computed(
  () =>
    (props.privacy ? stateLabels[props.retention.state] : props.retention.label) ||
    stateLabels[props.retention.state],
);
const head = computed(() => stateLabels[props.retention.state]);
const detail = computed(() => {
  if (!props.stacked || props.privacy) return '';
  if (props.retention.state !== 'ok' && props.retention.state !== 'overdue') return '';
  const text = label.value;
  const index = text.indexOf('·');
  return index >= 0 ? text.slice(index + 1).trim() : '';
});
const parts = computed(() => {
  if (
    !props.stacked &&
    (props.privacy || (props.retention.state !== 'ok' && props.retention.state !== 'overdue'))
  )
    return null;
  const text = props.stacked ? detail.value : label.value;
  if (!text) return null;
  const match = text.match(/^(.*?)(\d+)(.*)$/);
  return match ? { before: match[1], days: match[2], after: match[3] } : null;
});
const over = computed(() => (props.retention.elapsed ?? 0) >= props.retention.threshold);
</script>
<template>
  <span
    class="ret-state-text"
    :class="{
      'ret-exempt': retention.state === 'exempt',
      'ret-muted': retention.state === 'unconfigured' || retention.state === 'disabled',
      'ret-tone-warn': stacked && retention.state === 'pending',
      'is-stacked': stacked,
    }"
  >
    <template v-if="stacked">
      <b class="ret-head">{{ head }}</b>
      <small v-if="detail" class="ret-detail"
        ><template v-if="parts"
          >{{ parts.before
          }}<span class="ret-days" :class="{ 'ret-over': over }">{{ parts.days }}</span
          >{{ parts.after }}</template
        ><template v-else>{{ detail }}</template></small
      >
    </template>
    <template v-else-if="parts"
      >{{ parts.before }}<span class="ret-days" :class="{ 'ret-over': over }">{{ parts.days }}</span
      >{{ parts.after }}</template
    >
    <template v-else>{{ label }}</template>
  </span>
</template>
<style scoped>
.ret-state-text {
  display: inline;
  font-weight: 400;
  color: var(--text);
}
.ret-state-text.ret-exempt {
  color: var(--green);
  font-weight: 700;
}
.ret-state-text.ret-muted {
  color: var(--muted);
}
.ret-state-text.is-stacked {
  display: grid;
  gap: 1px;
  min-width: 0;
  max-width: 100%;
}
.ret-head {
  display: block;
  color: var(--red);
  font-size: 12.5px;
  font-weight: 650;
  line-height: 1.35;
}
.ret-state-text.is-stacked.ret-exempt .ret-head {
  color: var(--green);
}
.ret-state-text.is-stacked.ret-muted .ret-head {
  color: var(--muted);
}
.ret-state-text.is-stacked.ret-tone-warn .ret-head {
  color: var(--orange);
}
.ret-detail {
  display: block;
  overflow: hidden;
  color: var(--muted);
  font-size: 11px;
  font-weight: 400;
  line-height: 1.35;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ret-days {
  font-variant-numeric: tabular-nums;
}
.ret-days.ret-over {
  color: var(--red);
}
</style>
