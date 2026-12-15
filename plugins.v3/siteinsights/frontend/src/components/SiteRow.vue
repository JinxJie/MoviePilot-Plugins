<script setup lang="ts">
// 详情按钮覆盖整行，站点链接位于按钮上层，两个操作可独立聚焦。
defineProps<{ name: string; disabled?: boolean }>();
const emit = defineEmits<{ open: [] }>();
</script>
<template>
  <div class="si-site-row">
    <slot />
    <button
      v-if="!disabled"
      type="button"
      class="si-detail-action"
      :aria-label="`查看${name}详情`"
      @click="emit('open')"
    />
  </div>
</template>
