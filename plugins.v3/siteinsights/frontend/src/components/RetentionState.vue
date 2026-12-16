<script setup lang="ts">
import { computed } from 'vue';
import type { Retention } from '../model';
import { stateLabels } from './retention';

const props = defineProps<{ retention: Retention; privacy?: boolean }>();
const label = computed(
  () =>
    (props.privacy ? stateLabels[props.retention.state] : props.retention.label) ||
    stateLabels[props.retention.state],
);
const parts = computed(() => {
  if (props.privacy || (props.retention.state !== 'ok' && props.retention.state !== 'overdue'))
    return null;
  const match = label.value.match(/^(.*?)(\d+)(.*)$/);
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
    }"
  >
    <template v-if="parts"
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
.ret-days {
  font-variant-numeric: tabular-nums;
}
.ret-days.ret-over {
  color: var(--red);
}
</style>
