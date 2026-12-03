<script setup lang="ts">
import { useId } from 'vue';

withDefaults(defineProps<{ size?: number }>(), { size: 118 });

// 同一页面可能出现多个实例，渐变与裁剪 id 需要唯一。
const uid = useId().replace(/[^A-Za-z0-9_-]/g, '');
</script>

<template>
  <svg
    class="pokeball"
    :width="size"
    :height="size"
    viewBox="0 0 100 100"
    role="img"
    aria-label="精灵球"
  >
    <defs>
      <clipPath :id="`pb-clip-${uid}`">
        <circle cx="50" cy="50" r="45" />
      </clipPath>
      <linearGradient :id="`pb-top-${uid}`" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#ff7a6b" />
        <stop offset="52%" stop-color="#ef3b2d" />
        <stop offset="100%" stop-color="#bd2318" />
      </linearGradient>
      <linearGradient :id="`pb-bottom-${uid}`" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#f4f6fa" />
        <stop offset="100%" stop-color="#c9d1dd" />
      </linearGradient>
      <radialGradient :id="`pb-shine-${uid}`" cx="30%" cy="20%" r="58%">
        <stop offset="0%" stop-color="#ffffff" stop-opacity="0.55" />
        <stop offset="60%" stop-color="#ffffff" stop-opacity="0.08" />
        <stop offset="100%" stop-color="#ffffff" stop-opacity="0" />
      </radialGradient>
    </defs>

    <g :clip-path="`url(#pb-clip-${uid})`">
      <rect x="0" y="0" width="100" height="50" :fill="`url(#pb-top-${uid})`" />
      <rect x="0" y="50" width="100" height="50" :fill="`url(#pb-bottom-${uid})`" />
      <rect x="0" y="45.4" width="100" height="9.2" fill="#20222b" />
      <ellipse cx="50" cy="33" rx="46" ry="31" :fill="`url(#pb-shine-${uid})`" />
    </g>

    <circle cx="50" cy="50" r="45" fill="none" stroke="#20222b" stroke-width="3.4" />
    <circle cx="50" cy="50" r="13.2" fill="#20222b" />
    <circle cx="50" cy="50" r="9.2" fill="#f8fafc" />
    <circle cx="50" cy="50" r="5.6" fill="#dfe6f0" />
    <circle cx="47" cy="46.8" r="2.4" fill="#ffffff" opacity="0.95" />
  </svg>
</template>
