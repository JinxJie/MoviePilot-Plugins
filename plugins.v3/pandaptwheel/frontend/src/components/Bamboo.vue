<script setup lang="ts">
// 站点同源装饰：熊猫食用的竹枝。只做低饱和背景点缀，不参与信息层级。
withDefaults(defineProps<{ flip?: boolean; size?: number }>(), { flip: false, size: 220 });
</script>

<template>
  <svg
    class="bamboo-sprig"
    :class="{ 'is-flipped': flip }"
    :style="{ width: `${size}px`, height: `${size}px` }"
    viewBox="0 0 220 220"
    aria-hidden="true"
    focusable="false"
  >
    <g fill="none" stroke="currentColor" stroke-linecap="round">
      <path stroke-width="7" d="M40 214c14-44 26-88 30-132" />
      <path stroke-width="5" d="M70 82c14-18 32-31 54-38" />
      <path stroke-width="4.5" d="M92 122c20-14 42-22 64-24" />
      <path stroke-width="3.5" d="M56 168c18-6 36-8 54-6" />
    </g>
    <g fill="currentColor">
      <path d="M126 40c14-16 30-23 46-21-3 16-13 29-30 35-7 2-14-4-16-14Z" opacity="0.9" />
      <path d="M112 66c-16-10-32-12-46-6 6 14 18 24 36 26 7 1 12-7 10-20Z" opacity="0.72" />
      <path d="M158 94c18-8 34-7 47 3-9 13-24 20-42 17-7-1-9-10-5-20Z" opacity="0.78" />
      <path d="M96 116c-14-4-27 0-37 10 9 10 22 13 36 7 6-2 6-11 1-17Z" opacity="0.6" />
      <ellipse cx="72" cy="96" rx="5" ry="10" opacity="0.35" transform="rotate(-18 72 96)" />
      <ellipse cx="64" cy="142" rx="4" ry="8" opacity="0.28" transform="rotate(12 64 142)" />
    </g>
  </svg>
</template>
