<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue';
defineProps<{ title: string; message: string; confirmLabel?: string }>();
const emit = defineEmits<{ confirm: []; cancel: [] }>();
const panel = ref<HTMLElement>();
const cancel = ref<HTMLButtonElement>();
let previous: HTMLElement | null = null;
onMounted(async () => {
  previous = document.activeElement as HTMLElement | null;
  await nextTick();
  cancel.value?.focus();
});
onBeforeUnmount(() => previous?.focus());
function keydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault();
    emit('cancel');
  }
  if (event.key !== 'Tab') return;
  const buttons = panel.value?.querySelectorAll<HTMLButtonElement>('button');
  if (!buttons?.length) return;
  const first = buttons[0];
  const last = buttons[buttons.length - 1];
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}
</script>
<template>
  <div class="confirmation-backdrop">
    <section
      ref="panel"
      class="confirmation-panel"
      role="alertdialog"
      aria-modal="true"
      :aria-label="title"
      tabindex="-1"
      @keydown="keydown"
    >
      <span class="section-kicker">请确认操作</span>
      <h2>{{ title }}</h2>
      <p>{{ message }}</p>
      <div class="save-actions">
        <button ref="cancel" type="button" class="button button-secondary" @click="emit('cancel')">
          取消
        </button>
        <button
          type="button"
          class="button button-primary"
          data-action="confirm"
          @click="emit('confirm')"
        >
          {{ confirmLabel || '确认继续' }}
        </button>
      </div>
    </section>
  </div>
</template>
