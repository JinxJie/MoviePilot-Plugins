<script setup lang="ts">
import qingwaLogo from '../assets/qingwa-logo.png';

withDefaults(defineProps<{ size?: number }>(), { size: 48 });
</script>

<template>
  <img class="qingwa-mark" :src="qingwaLogo" :width="size" :height="size" alt="青蛙幸运大转盘" />
</template>

<style scoped>
.qingwa-mark {
  display: block;
  flex: 0 0 auto;
  object-fit: contain;
}
</style>
