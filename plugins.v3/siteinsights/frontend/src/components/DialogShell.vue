<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, type ComputedRef } from 'vue';
import { hostEnvironment, resolveTheme } from '../hostEnv';

let nextId = 0;
const titleId = `si-dialog-title-${++nextId}`;
withDefaults(
  defineProps<{
    title: string;
    subtitle?: string;
    closeLabel: string;
    wide?: boolean;
    scroll?: boolean;
  }>(),
  { subtitle: '', wide: false, scroll: true },
);
const emit = defineEmits<{ close: [] }>();
const closeButton = ref<HTMLButtonElement>();
const injectedTheme = inject<ComputedRef<'light' | 'dark'> | null>('si-theme', null);
const theme = computed(
  () => injectedTheme?.value ?? resolveTheme('auto', hostEnvironment.value.theme),
);
let previousOverflow = '';
function onKey(event: KeyboardEvent) {
  if (event.key === 'Escape') emit('close');
}
onMounted(() => {
  window.addEventListener('keydown', onKey);
  previousOverflow = document.body.style.overflow;
  document.body.style.overflow = 'hidden';
  closeButton.value?.focus();
});
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey);
  document.body.style.overflow = previousOverflow;
});
</script>
<template>
  <Teleport to="body">
    <div class="si-root si-modal-backdrop" :data-theme="theme" @click.self="emit('close')">
      <section
        class="si-card si-modal"
        :class="{ 'si-modal-wide': wide }"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="titleId"
      >
        <header class="si-row si-modal-head">
          <div class="si-modal-titles">
            <h2 :id="titleId" class="si-heading">{{ title }}</h2>
            <p v-if="subtitle || $slots.subtitle" class="si-muted">
              <slot name="subtitle">{{ subtitle }}</slot>
            </p>
          </div>
          <span v-if="$slots.badge" class="si-modal-badge"><slot name="badge" /></span>
          <button
            ref="closeButton"
            type="button"
            class="si-modal-close"
            :aria-label="closeLabel"
            @click="emit('close')"
          >
            ×
          </button>
        </header>
        <div class="si-modal-body" :class="{ 'si-modal-scroll': scroll }">
          <slot />
        </div>
      </section>
    </div>
  </Teleport>
</template>
<style scoped>
.si-modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 2400;
  display: flex;
  align-items: center;
  justify-content: center;
  width: auto;
  border-radius: 0;
  padding: 24px;
  overscroll-behavior: contain;
  background: color-mix(in srgb, var(--bg) 72%, transparent);
}
.si-modal {
  width: min(100%, 880px);
  max-height: min(760px, calc(100vh - 48px));
  max-height: min(760px, calc(100dvh - 48px));
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 20px;
  overflow: hidden;
}
.si-modal-wide {
  width: min(100%, 1120px);
}
.si-modal-head {
  align-items: start;
  flex: none;
}
.si-modal-head p {
  margin: 4px 0 0;
}
.si-modal-titles {
  min-width: 0;
}
.si-modal-badge {
  flex: none;
  margin-left: auto;
}
.si-modal-close {
  flex: none;
  width: 36px;
  height: 36px;
  border-radius: 50%;
  font-size: 20px;
  line-height: 1;
}
.si-modal-body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  container: insights / inline-size;
}
.si-modal-scroll {
  overflow: auto;
  scrollbar-width: thin;
}
@media (max-width: 760px) {
  .si-modal-backdrop {
    padding: 12px;
  }
  .si-modal {
    max-height: calc(100vh - 24px);
    max-height: calc(100dvh - 24px);
    padding: 14px;
    gap: 10px;
  }
}
</style>
