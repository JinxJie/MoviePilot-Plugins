<script setup lang="ts">
import pandaMark from '../assets/panda-mark.svg';

withDefaults(defineProps<{ size?: number }>(), { size: 48 });
</script>

<template>
  <img class="panda-mark" :src="pandaMark" :width="size" :height="size" alt="PANDA 魔力转盘" />
</template>

<style scoped>
.panda-mark {
  display: block;
  flex: 0 0 auto;
}
</style>
