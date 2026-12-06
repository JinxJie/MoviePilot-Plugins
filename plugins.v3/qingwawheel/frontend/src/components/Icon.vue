<script setup lang="ts">
withDefaults(defineProps<{ name: string; size?: number }>(), { size: 18 });
</script>

<template>
  <svg :width="size" :height="size" viewBox="0 0 24 24" aria-hidden="true">
    <path v-if="name === 'grid'" d="M4 4h6v6H4zm10 0h6v6h-6zM4 14h6v6H4zm10 0h6v6h-6z" />
    <path v-else-if="name === 'chart'" d="M4 19V5m0 14h16M8 15v-3m4 3V8m4 7V5" />
    <path v-else-if="name === 'record'" d="M6 3h12v18H6zM9 8h6m-6 4h6m-6 4h4" />
    <path
      v-else-if="name === 'settings'"
      d="m12 3 2 2 3-.2 1 2.8 2 2-1 2.8 1 2.8-2 2-1 2.8-3-.2-2 2-2-2-3 .2-1-2.8-2-2 1-2.8-1-2.8 2-2 1-2.8 3 .2z"
    />
    <path v-else-if="name === 'play'" d="m8 5 11 7-11 7z" />
    <path v-else-if="name === 'stop'" d="M6 6h12v12H6z" />
    <path v-else-if="name === 'refresh'" d="M20 8a8 8 0 1 0 1 5M20 3v5h-5" />
    <path
      v-else-if="name === 'sun'"
      d="M12 3v2m0 14v2M3 12h2m14 0h2M5.6 5.6 7 7m10 10 1.4 1.4m0-12.8L17 7M7 17l-1.4 1.4M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0z"
    />
    <path v-else-if="name === 'moon'" d="M20 15.5A8.5 8.5 0 0 1 8.5 4 8.5 8.5 0 1 0 20 15.5z" />
    <path
      v-else-if="name === 'coin'"
      d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm3 5H11a2 2 0 0 0 0 4h2a2 2 0 0 1 0 4H9m3-11v12"
    />
    <path
      v-else-if="name === 'search'"
      d="M10.5 17a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13zM16 16l5 5"
    />
    <path v-else-if="name === 'clock'" d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm0 4v5l3 2" />
    <path v-else-if="name === 'check'" d="m5 12 4 4L19 6" />
    <path v-else-if="name === 'close'" d="m6 6 12 12M18 6 6 18" />
    <path v-else-if="name === 'info'" d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm0 8v5m0-9v.1" />
    <path
      v-else-if="name === 'globe'"
      d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm0 0c2 2.2 3 5.2 3 9s-1 6.8-3 9m0-18c-2 2.2-3 5.2-3 9s1 6.8 3 9M3 12h18"
    />
    <path v-else d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5z" />
  </svg>
</template>
