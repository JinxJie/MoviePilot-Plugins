<script setup lang="ts">
import { computed, ref } from 'vue';
import { homepage } from '../model';
const props = defineProps<{
  site: { name: string; icon?: string; url?: string };
  small?: boolean;
}>();
const failed = ref('');
const source = computed(() =>
  props.site.icon && props.site.icon !== failed.value ? props.site.icon : '',
);
const link = computed(() => {
  const href = homepage(props.site.url);
  if (!href) return;
  return {
    href,
    target: '_blank',
    rel: 'noopener noreferrer',
    'aria-label': `打开${props.site.name}站点`,
    title: `打开 ${props.site.name}`,
  };
});
</script>
<template>
  <component
    :is="link ? 'a' : 'span'"
    v-bind="link"
    class="si-icon"
    :class="{ 'si-icon-small': small }"
    :aria-hidden="link ? undefined : true"
    :data-initial="source ? undefined : Array.from(site.name)[0]"
    @click="link && $event.stopPropagation()"
  >
    <img
      v-if="source"
      :key="source"
      :src="source"
      alt=""
      decoding="async"
      referrerpolicy="no-referrer"
      @error="failed = source"
    />
  </component>
</template>
