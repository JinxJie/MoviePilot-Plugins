<script setup lang="ts">
withDefaults(defineProps<{ name?: string }>(), { name: 'overview' });
const paths: Record<string, string> = {
  overview: 'M3 10 12 3l9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1Z',
  statistics: 'M4 20h16M7 16v-5m5 5V4m5 12V8',
  records: 'M8 3H5v18h14V3h-3M9 3h6v4H9ZM8 11h8m-8 4h8',
  settings: 'M4 7h16M4 17h16M8 4v6m8 4v6',
  refresh: 'M20 7v5h-5M4 17v-5h5M19 12a7 7 0 0 0-12-5L4 10m1 2a7 7 0 0 0 12 5l3-3',
  moon: 'M20 14A8 8 0 0 1 10 4a8 8 0 1 0 10 10Z',
  sun: 'M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z',
  close: 'm6 6 12 12M6 18 18 6',
  check: 'm5 12 4 4L19 6',
  calendar: 'M4 5h16v16H4ZM4 10h16M8 3v4m8-4v4m-9 9 3 3 6-6',
  coins:
    'M20 6c0 2-4 3-8 3S4 8 4 6s4-3 8-3 8 1 8 3ZM4 6v6c0 2 4 3 8 3s8-1 8-3V6M4 12v6c0 2 4 3 8 3s8-1 8-3v-6',
  info: 'M12 11v6m0-10v.1M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z',
  play: 'm8 4 12 8-12 8Z',
};
</script>
<template>
  <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="paths[name] || paths.info" /></svg>
</template>
