<script setup lang="ts">
import {
  computed,
  inject,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
  type ComputedRef,
} from 'vue';
import { hostEnvironment, resolveTheme } from '../hostEnv';
import {
  type Identities,
  type Identity,
  type LowPrivacySite,
  type NativeBridge,
  type NativeDevice,
  type NativeSaveResult,
  type Profile,
  type Site,
  profileSummary,
} from '../model';
import logoUrl from '../siteinsights.svg';

const props = defineProps<{
  sites: Site[];
  today: string;
  profile: Profile | null;
  identities?: Identities | null;
  lowPrivacy?: LowPrivacySite[];
  native?: NativeBridge | null;
  generated: string;
  closeLabel: string;
}>();
const emit = defineEmits<{ close: []; 'update:lowPrivacy': [sites: LowPrivacySite[]] }>();
const injectedTheme = inject<ComputedRef<'light' | 'dark'> | null>('si-theme', null);
const injectedNative = inject<NativeBridge | null>('moviepilot:native', null);
const nativeDevice = computed<NativeDevice | null>(
  () => props.native?.device ?? injectedNative?.device ?? null,
);
const theme = computed(
  () => injectedTheme?.value ?? resolveTheme('auto', hostEnvironment.value.theme),
);
const closeButton = ref<HTMLButtonElement>();
const searchInput = ref<HTMLInputElement>();
const showAliases = ref(false);
const metrics = computed(() => profileSummary(props.sites, props.today));
const byKey = computed(() => Object.fromEntries(metrics.value.map((m) => [m.key, m])));
// 标题身份优先取各站实际账号名与邮箱（按使用站数排序），没有站点记录时回退到宿主账号。
const usernames = computed<Identity[]>(() => {
  const list = props.identities?.usernames ?? [];
  if (list.length) return list;
  const fallback = props.profile?.name?.trim();
  return fallback ? [{ value: fallback, count: 0 }] : [];
});
const emails = computed<Identity[]>(() => {
  const list = props.identities?.emails ?? [];
  if (list.length) return list;
  const fallback = props.profile?.email?.trim();
  return fallback ? [{ value: fallback, count: 0 }] : [];
});
const primaryName = computed(() => usernames.value[0]?.value || 'PT 用户');
const primaryNameCount = computed(() => usernames.value[0]?.count ?? 0);
const primaryEmail = computed(() => emails.value[0]?.value || '');
const primaryEmailCount = computed(() => emails.value[0]?.count ?? 0);
const otherNames = computed(() => usernames.value.slice(1));
const otherEmails = computed(() => emails.value.slice(1));
const otherCount = computed(() => otherNames.value.length + otherEmails.value.length);
const moreLabel = computed(() => {
  const parts: string[] = [];
  if (otherNames.value.length) parts.push(`${otherNames.value.length} 个其他用户名`);
  if (otherEmails.value.length) parts.push(`${otherEmails.value.length} 个其他邮箱`);
  return parts.join(' · ');
});
const posterRef = ref<HTMLElement>();
const exporting = ref(false);
const idCopied = ref(false);
let idCopiedTimer = 0;
// 一键复制只包含主用户名与主邮箱，折叠的其他身份不复制。
const identityCopyText = computed(() => {
  const lines: string[] = [];
  if (primaryName.value && primaryName.value !== 'PT 用户')
    lines.push(`用户名：${primaryName.value}`);
  if (primaryEmail.value) lines.push(`邮箱：${primaryEmail.value}`);
  return lines.join('\n');
});
const siteCount = computed(() => byKey.value.sites?.value ?? '0');
const ageLabel = computed(() => byKey.value.pageage?.value ?? '—');
const stamp = computed(() => (props.generated || props.today).replace('T', ' ').slice(0, 16));

// ---------- 低隐私站点（最多 3 个，存插件配置） ----------
const MAX_LOW_PRIVACY = 3;
const TINTS = [
  '#2d6fd6',
  '#2f8f6f',
  '#c2452d',
  '#c98a2b',
  '#8f6bd6',
  '#b04a7a',
  '#3d7fc1',
  '#1f9e8a',
  '#c96b2b',
  '#4a8f3a',
];
type Candidate = {
  id: string;
  name: string;
  uid: string;
  link: string;
  icon: string;
  disabled: boolean;
};
const selectedLowPrivacy = computed<LowPrivacySite[]>(() => props.lowPrivacy ?? []);
const lowPrivacyFull = computed(() => selectedLowPrivacy.value.length >= MAX_LOW_PRIVACY);
const pickerOpen = ref(false);
const query = ref('');
const activeIndex = ref(0);
const copiedId = ref('');
const toast = ref('');
let toastTimer = 0;
let copiedTimer = 0;
const candidates = computed<Candidate[]>(() => {
  const list = props.sites.map((site) => {
    const uid = String(site.uid ?? '').trim();
    const link = String(site.low_privacy ?? '').trim();
    return {
      id: site.id,
      name: site.name,
      uid,
      link,
      icon: site.icon || '',
      disabled: !uid || !link,
    };
  });
  // 有 UID 的排前面，未读到 UID 的置灰排在后面。
  return [...list.filter((item) => !item.disabled), ...list.filter((item) => item.disabled)];
});
const filteredSites = computed(() => {
  const keyword = query.value.trim().toLowerCase();
  if (!keyword) return candidates.value;
  return candidates.value.filter((item) =>
    [item.name, item.uid, item.link].some((text) => text.toLowerCase().includes(keyword)),
  );
});
const isLowPrivacyAdded = (id: string) => selectedLowPrivacy.value.some((item) => item.id === id);
const pickableSites = computed(() =>
  filteredSites.value.filter((item) => !item.disabled && !isLowPrivacyAdded(item.id)),
);
const activeSiteId = computed(() => pickableSites.value[activeIndex.value]?.id ?? '');
function tint(name: string) {
  let hash = 0;
  for (const char of name) hash = (hash * 31 + (char.codePointAt(0) ?? 0)) % 997;
  return TINTS[hash % TINTS.length];
}
function siteIcon(id: string) {
  return props.sites.find((site) => site.id === id)?.icon || '';
}
function togglePicker() {
  if (lowPrivacyFull.value) return;
  pickerOpen.value = !pickerOpen.value;
}
function addLowPrivacy(site: Candidate) {
  if (site.disabled || lowPrivacyFull.value || isLowPrivacyAdded(site.id)) return;
  emit('update:lowPrivacy', [
    ...selectedLowPrivacy.value,
    { id: site.id, name: site.name, uid: site.uid, link: site.link },
  ]);
  query.value = '';
  activeIndex.value = 0;
  if (selectedLowPrivacy.value.length + 1 >= MAX_LOW_PRIVACY) pickerOpen.value = false;
}
function removeLowPrivacy(id: string) {
  emit(
    'update:lowPrivacy',
    selectedLowPrivacy.value.filter((item) => item.id !== id),
  );
  if (copiedId.value === id) copiedId.value = '';
}
function showToast(text: string, duration = 1600) {
  toast.value = text;
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => (toast.value = ''), duration);
}
function writeClipboard(text: string, done: () => void) {
  const fallback = () => {
    try {
      const area = document.createElement('textarea');
      area.value = text;
      area.setAttribute('readonly', '');
      area.style.position = 'fixed';
      area.style.opacity = '0';
      document.body.appendChild(area);
      area.select();
      document.execCommand('copy');
      area.remove();
    } catch {
      // 复制失败时仍给出提示，避免交互无反馈。
    }
    done();
  };
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(done, fallback);
  } else {
    fallback();
  }
}
function copyIdentity() {
  const text = identityCopyText.value;
  if (!text) return;
  writeClipboard(text, () => {
    idCopied.value = true;
    window.clearTimeout(idCopiedTimer);
    idCopiedTimer = window.setTimeout(() => (idCopied.value = false), 1500);
    showToast(primaryEmail.value ? '已复制用户名与邮箱' : '已复制用户名', 1500);
  });
}
function copyLowPrivacy(site: LowPrivacySite) {
  writeClipboard(site.link, () => {
    copiedId.value = site.id;
    window.clearTimeout(copiedTimer);
    copiedTimer = window.setTimeout(() => (copiedId.value = ''), 1500);
    showToast(`已复制低隐私链接 · ${site.name} ${site.uid}`, 1500);
  });
}
// 导出时按当前窗口状态展开 @media 规则（不匹配的丢弃），避免 SVG 图片内视口差异导致样式错位。
function collectRules(rules: ArrayLike<CSSRule>, out: string[]) {
  for (const rule of Array.from(rules)) {
    const group = rule as unknown as { media?: MediaList; cssRules?: CSSRuleList };
    if (group.media && group.cssRules) {
      const query = group.media.mediaText;
      const matches =
        typeof window.matchMedia === 'function' ? window.matchMedia(query).matches : true;
      if (matches) collectRules(group.cssRules, out);
      continue;
    }
    out.push(rule.cssText);
  }
}
function collectStyles() {
  const out: string[] = [];
  for (const sheet of Array.from(document.styleSheets)) {
    try {
      const rules = sheet.cssRules;
      if (!rules) continue;
      collectRules(rules, out);
    } catch {
      // 跨域样式表无法读取时跳过；插件样式为内联样式，不受影响。
    }
  }
  return out.join('\n').replace(/&/g, '&amp;').replace(/</g, '&lt;');
}
function loadImage(src: string) {
  return new Promise<HTMLImageElement>((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error('image'));
    image.src = src;
  });
}
function blobToBase64(blob: Blob) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const text = String(reader.result || '');
      const comma = text.indexOf(',');
      resolve(comma >= 0 ? text.slice(comma + 1) : text);
    };
    reader.onerror = () => reject(new Error('reader'));
    reader.readAsDataURL(blob);
  });
}
type NativeSaveOutcome = 'saved' | 'shared' | 'cancelled' | 'denied' | 'failed';
// App 原生桥保存图片：优先相册（saveMedia，需相册权限），不支持时回退系统分享（share）。
async function saveViaNative(
  device: NativeDevice,
  base64: string,
  fileName: string,
): Promise<NativeSaveOutcome> {
  if (typeof device.checkPermission === 'function') {
    try {
      const permission = await device.checkPermission('photos', { request: true });
      const status = permission?.status ?? '';
      if (status && status !== 'granted' && status !== 'limited') return 'denied';
    } catch {
      // 部分平台没有权限查询，继续尝试保存。
    }
  }
  if (typeof device.saveMedia === 'function') {
    try {
      const result: NativeSaveResult | null = await device.saveMedia({
        base64,
        mimeType: 'image/png',
        fileName,
      });
      if (result?.saved) return 'saved';
      if (result?.cancelled) return 'cancelled';
      return 'failed';
    } catch (error) {
      if ((error as { code?: string } | null)?.code === 'PERMISSION_DENIED') return 'denied';
      // saveMedia 不可用或被拒绝时尝试系统分享。
    }
  }
  if (typeof device.share === 'function') {
    try {
      const result = await device.share({
        title: 'PT 档案',
        base64,
        mimeType: 'image/png',
        fileName,
      });
      if (String(result?.outcome ?? '') === 'cancelled') return 'cancelled';
      return 'shared';
    } catch (error) {
      if ((error as { code?: string } | null)?.code === 'PERMISSION_DENIED') return 'denied';
      return 'failed';
    }
  }
  return 'failed';
}
const NATIVE_SAVE_MESSAGES: Record<NativeSaveOutcome, string> = {
  saved: '已保存到相册',
  shared: '已打开系统分享',
  cancelled: '已取消保存',
  denied: '未获得相册权限，无法保存图片',
  failed: '保存图片失败，请重试',
};
// 一键截图：把海报序列化为 SVG foreignObject 再绘制到 Canvas 导出 PNG。
async function exportPoster() {
  if (exporting.value) return;
  const poster = posterRef.value;
  if (!poster) return;
  exporting.value = true;
  pickerOpen.value = false;
  try {
    await nextTick();
    const clone = poster.cloneNode(true) as HTMLElement;
    clone
      .querySelectorAll(
        '.sp-close, .sp-shot, .sp-toast, .sp-slot-add, .sp-chip-x, .sp-lp-hint, .sp-copy-id',
      )
      .forEach((node) => node.remove());
    if (!clone.querySelector('.sp-chip')) clone.querySelector('.sp-row--lp')?.remove();
    clone.style.maxHeight = 'none';
    clone.style.overflow = 'visible';
    clone.style.margin = '0';
    const width = poster.offsetWidth || poster.scrollWidth;
    const height = poster.scrollHeight;
    clone.style.width = `${width}px`;
    const wrapper = document.createElementNS('http://www.w3.org/1999/xhtml', 'div') as HTMLElement;
    wrapper.setAttribute('class', 'si-root');
    wrapper.setAttribute('data-theme', theme.value);
    wrapper.setAttribute('style', `display:block;width:${width}px;background:transparent;`);
    wrapper.appendChild(clone);
    // foreignObject 内是 XHTML，必须用 XMLSerializer 生成闭合规范的标记。
    const markup = new XMLSerializer().serializeToString(wrapper);
    // 以 3 倍像素栅格化：SVG 按 3 倍像素输出，内部用 CSS transform 放大布局（不用 viewBox 缩放，
    // 部分 App WebView 的 SVG 图片不会按 viewBox 缩放 foreignObject，会缩在左上角）。
    const ratio = 3;
    const svg =
      `<svg xmlns="http://www.w3.org/2000/svg" width="${width * ratio}" height="${height * ratio}">` +
      `<foreignObject x="0" y="0" width="${width * ratio}" height="${height * ratio}">` +
      `<div xmlns="http://www.w3.org/1999/xhtml" style="width:${width}px;height:${height}px;background:transparent;transform:scale(${ratio});transform-origin:0 0">` +
      `<style>${collectStyles()}</style>${markup}</div></foreignObject></svg>`;
    const image = await loadImage(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`);
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('canvas');
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/png'));
    if (!blob) throw new Error('blob');
    const name = (stamp.value || props.today).replace(/[^0-9]/g, '').slice(0, 12) || 'profile';
    const fileName = `siteinsights-profile-${name}.png`;
    // App 端走宿主原生桥保存到相册（或系统分享），浏览器端走下载。
    const device = nativeDevice.value;
    if (device && (device.saveMedia || device.share)) {
      const outcome = await saveViaNative(device, await blobToBase64(blob), fileName);
      showToast(NATIVE_SAVE_MESSAGES[outcome]);
      return;
    }
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = fileName;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 5000);
    showToast('已导出 PT 档案图片');
  } catch {
    showToast('导出图片失败，请手动截屏');
  } finally {
    exporting.value = false;
  }
}
function onSearchKey(event: KeyboardEvent) {
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    const count = pickableSites.value.length;
    if (!count) return;
    activeIndex.value =
      event.key === 'ArrowDown'
        ? (activeIndex.value + 1) % count
        : (activeIndex.value - 1 + count) % count;
    return;
  }
  if (event.key === 'Enter') {
    event.preventDefault();
    const pick = pickableSites.value[activeIndex.value % Math.max(pickableSites.value.length, 1)];
    if (pick) addLowPrivacy(pick);
  }
}
watch(pickerOpen, (open) => {
  if (!open) return;
  query.value = '';
  activeIndex.value = 0;
  void nextTick(() => searchInput.value?.focus());
});
watch(lowPrivacyFull, (full) => {
  if (full) pickerOpen.value = false;
});
function onDocumentClick(event: MouseEvent) {
  if (!pickerOpen.value) return;
  const target = event.target as HTMLElement | null;
  if (target?.closest('.sp-row--lp')) return;
  pickerOpen.value = false;
}

let previousOverflow = '';
function onKey(event: KeyboardEvent) {
  if (event.key !== 'Escape') return;
  // 筛选框展开时 Esc 先收起筛选框，不关闭整个弹窗。
  if (pickerOpen.value) {
    pickerOpen.value = false;
    return;
  }
  emit('close');
}
onMounted(() => {
  window.addEventListener('keydown', onKey);
  document.addEventListener('click', onDocumentClick);
  previousOverflow = document.body.style.overflow;
  document.body.style.overflow = 'hidden';
  closeButton.value?.focus();
});
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey);
  document.removeEventListener('click', onDocumentClick);
  document.body.style.overflow = previousOverflow;
  window.clearTimeout(toastTimer);
  window.clearTimeout(copiedTimer);
  window.clearTimeout(idCopiedTimer);
});
</script>
<template>
  <Teleport to="body">
    <div class="si-root sp-backdrop" :data-theme="theme" @click.self="emit('close')">
      <article
        ref="posterRef"
        class="sp-poster"
        role="dialog"
        aria-modal="true"
        aria-labelledby="sp-title"
      >
        <div class="sp-top">
          <span class="sp-brand">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <path d="M4 19V9l8-5 8 5v10" />
              <path d="M4 19h16" />
              <path d="M9 19v-5h6v5" />
            </svg>
            PT PROFILE <span>FOR INVITE</span>
          </span>
          <span class="sp-top-right">
            <span class="sp-time">{{ stamp }}</span>
            <button
              type="button"
              class="sp-shot"
              :disabled="exporting"
              :aria-label="exporting ? '正在生成图片' : '一键截图导出 PT 档案图片'"
              :title="exporting ? '正在生成图片…' : '一键截图（导出 PNG）'"
              @click.stop="exportPoster"
            >
              <svg
                v-if="!exporting"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
              >
                <path d="M4 8h3l1.5-2h7L17 8h3v11H4z" />
                <circle cx="12" cy="13" r="3.2" />
              </svg>
              <svg
                v-else
                class="sp-shot-spin"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2.2"
                stroke-linecap="round"
                aria-hidden="true"
              >
                <path d="M12 3a9 9 0 1 0 9 9" />
              </svg>
            </button>
          </span>
        </div>
        <div class="sp-id">
          <span class="sp-avatar" aria-hidden="true">
            <img :src="logoUrl" alt="" />
          </span>
          <div class="sp-who">
            <h2 id="sp-title">
              <span class="sp-name">{{ primaryName }}</span
              ><span v-if="primaryNameCount > 1" class="sp-count">{{ primaryNameCount }} 站</span>
              <button
                v-if="identityCopyText"
                type="button"
                class="sp-copy-id"
                :class="{ 'is-copied': idCopied }"
                :aria-label="idCopied ? '已复制用户名与邮箱' : '复制用户名与邮箱'"
                :title="
                  idCopied
                    ? '已复制'
                    : `复制用户名与邮箱：${identityCopyText.replace(/\n/g, ' / ')}`
                "
                @click.stop="copyIdentity"
              >
                <svg
                  v-if="!idCopied"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  aria-hidden="true"
                >
                  <rect x="9" y="9" width="11" height="11" rx="2.5" />
                  <path d="M5 15V6.5A2.5 2.5 0 0 1 7.5 4H15" />
                </svg>
                <svg
                  v-else
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2.4"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  aria-hidden="true"
                >
                  <path d="m5 12 4.5 4.5L19 7" />
                </svg>
              </button>
            </h2>
            <p v-if="primaryEmail">
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
              >
                <rect x="3" y="5" width="18" height="14" rx="3" />
                <path d="M4 7l8 6 8-6" />
              </svg>
              <span class="sp-mail">{{ primaryEmail }}</span>
              <span v-if="primaryEmailCount > 1" class="sp-count">{{ primaryEmailCount }} 站</span>
            </p>
            <button
              v-if="otherCount"
              type="button"
              class="sp-more"
              :aria-expanded="showAliases"
              @click="showAliases = !showAliases"
            >
              {{ moreLabel }}
              <svg
                class="sp-more-chev"
                :class="{ 'sp-more-open': showAliases }"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2.4"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
              >
                <path d="m6 9 6 6 6-6" />
              </svg>
            </button>
            <div v-if="showAliases && otherCount" class="sp-aliases">
              <span v-for="item in otherNames" :key="`u-${item.value}`" class="sp-alias">
                <i aria-hidden="true">@</i>{{ item.value
                }}<em v-if="item.count">{{ item.count }} 站</em>
              </span>
              <span
                v-for="item in otherEmails"
                :key="`e-${item.value}`"
                class="sp-alias sp-alias-mail"
              >
                {{ item.value }}<em v-if="item.count">{{ item.count }} 站</em>
              </span>
            </div>
          </div>
          <div class="sp-stamp">
            <b>{{ siteCount }} 站</b>总P龄 {{ ageLabel }}
          </div>
          <button
            ref="closeButton"
            type="button"
            class="sp-close"
            :aria-label="closeLabel"
            @click="emit('close')"
          >
            ×
          </button>
        </div>
        <div class="sp-table">
          <div class="sp-thead" aria-hidden="true">
            <span>指标 / 汇总值</span>
            <span class="sp-rank"><i class="sp-medal m1"></i>TOP 1</span>
            <span class="sp-rank"><i class="sp-medal m2"></i>TOP 2</span>
            <span class="sp-rank"><i class="sp-medal m3"></i>TOP 3</span>
          </div>
          <div v-for="m in metrics" :key="m.key" class="sp-row" :data-metric="m.key">
            <div class="sp-main">
              <span class="sp-label">{{ m.label }}</span>
              <span class="sp-val"
                >{{ m.value }}<small v-if="m.unit">{{ m.unit }}</small></span
              >
            </div>
            <template v-if="m.top.length">
              <span
                v-for="item in m.top"
                :key="item.id"
                class="sp-t3"
                :title="`${item.name} · 图标已模糊`"
              >
                <span class="sp-icon">
                  <img v-if="item.icon" :src="item.icon" alt="" />
                  <i v-else>{{ item.name.slice(0, 1) }}</i>
                </span>
                <b>{{ item.value }}</b>
              </span>
            </template>
            <span v-else class="sp-none">{{ m.note }}</span>
          </div>
          <div class="sp-row sp-row--lp" data-metric="lowprivacy">
            <div class="sp-main sp-lp-main">
              <span class="sp-label">低隐私站点</span>
              <span class="sp-lp-count" :class="{ 'is-full': lowPrivacyFull }">
                {{ selectedLowPrivacy.length }}/{{ MAX_LOW_PRIVACY }}
              </span>
            </div>
            <div v-for="slot in MAX_LOW_PRIVACY" :key="slot" class="sp-slot">
              <span
                v-if="selectedLowPrivacy[slot - 1]"
                class="sp-chip"
                :class="{ 'is-copied': copiedId === selectedLowPrivacy[slot - 1].id }"
                role="button"
                tabindex="0"
                :title="`点击复制低隐私链接：${selectedLowPrivacy[slot - 1].link}`"
                :aria-label="`复制 ${selectedLowPrivacy[slot - 1].name} 低隐私链接`"
                @click.stop="copyLowPrivacy(selectedLowPrivacy[slot - 1])"
                @keydown.enter.prevent="copyLowPrivacy(selectedLowPrivacy[slot - 1])"
                @keydown.space.prevent="copyLowPrivacy(selectedLowPrivacy[slot - 1])"
              >
                <span
                  class="sp-chip-ico"
                  :style="
                    siteIcon(selectedLowPrivacy[slot - 1].id)
                      ? undefined
                      : { background: tint(selectedLowPrivacy[slot - 1].name) }
                  "
                >
                  <img
                    v-if="siteIcon(selectedLowPrivacy[slot - 1].id)"
                    :src="siteIcon(selectedLowPrivacy[slot - 1].id)"
                    alt=""
                  />
                  <template v-else>{{ selectedLowPrivacy[slot - 1].name.slice(0, 1) }}</template>
                </span>
                <span class="sp-chip-name">{{ selectedLowPrivacy[slot - 1].name }}</span>
                <em>·</em>
                <span class="sp-chip-uid">{{ selectedLowPrivacy[slot - 1].uid }}</span>
                <button
                  type="button"
                  class="sp-chip-x"
                  :aria-label="`移除 ${selectedLowPrivacy[slot - 1].name}`"
                  title="移除"
                  @click.stop="removeLowPrivacy(selectedLowPrivacy[slot - 1].id)"
                >
                  ×
                </button>
              </span>
              <button
                v-else-if="slot - 1 === selectedLowPrivacy.length && !lowPrivacyFull"
                type="button"
                class="sp-slot-add"
                :aria-expanded="pickerOpen"
                title="添加低隐私站点 UID"
                @click.stop="togglePicker"
              >
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2.6"
                  stroke-linecap="round"
                  aria-hidden="true"
                >
                  <path d="M12 5v14M5 12h14" />
                </svg>
                添加
              </button>
            </div>
            <div v-if="!selectedLowPrivacy.length && !pickerOpen" class="sp-lp-hint">
              点击「+ 添加」选择站点与 UID（最多 <b>3</b> 个）；点击标签复制低隐私链接。
            </div>
            <div v-if="pickerOpen && !lowPrivacyFull" class="sp-picker">
              <label class="sp-search">
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2.2"
                  stroke-linecap="round"
                  aria-hidden="true"
                >
                  <circle cx="11" cy="11" r="7" />
                  <path d="m20 20-3.5-3.5" />
                </svg>
                <input
                  ref="searchInput"
                  v-model="query"
                  type="text"
                  placeholder="筛选站点名或 UID…"
                  aria-label="筛选低隐私站点"
                  autocomplete="off"
                  @input="activeIndex = 0"
                  @keydown="onSearchKey"
                />
                <kbd>Esc</kbd>
              </label>
              <div class="sp-picker-meta">
                <span
                  >已添加 <b>{{ selectedLowPrivacy.length }}/{{ MAX_LOW_PRIVACY }}</b> · ↑↓ 选择 ·
                  Enter 加入</span
                >
                <span>{{ filteredSites.length }} 个站点</span>
              </div>
              <div class="sp-options">
                <button
                  v-for="c in filteredSites"
                  :key="c.id"
                  type="button"
                  class="sp-option"
                  :class="{
                    'is-added': isLowPrivacyAdded(c.id),
                    'is-active': activeSiteId === c.id,
                  }"
                  :disabled="c.disabled || isLowPrivacyAdded(c.id)"
                  @click.stop="addLowPrivacy(c)"
                >
                  <span
                    class="sp-option-ico"
                    :class="{ 'is-empty': c.disabled }"
                    :style="
                      c.disabled ? undefined : { background: c.icon ? 'transparent' : tint(c.name) }
                    "
                  >
                    <img v-if="c.icon" :src="c.icon" alt="" />
                    <template v-else>{{ c.name.slice(0, 1) }}</template>
                  </span>
                  <span class="sp-option-text">
                    <b>{{ c.name }}</b>
                    <template v-if="!c.disabled"
                      ><i>·</i><em>{{ c.uid }}</em></template
                    >
                  </span>
                  <span v-if="c.disabled" class="sp-option-note">未读到 UID</span>
                  <span v-else-if="isLowPrivacyAdded(c.id)" class="sp-option-note is-added"
                    >已添加</span
                  >
                </button>
                <div v-if="!filteredSites.length" class="sp-options-empty">
                  没有匹配的站点或 UID
                </div>
              </div>
            </div>
          </div>
        </div>
        <footer class="sp-foot">
          <span
            >Created by <b>SiteInsights</b> · {{ stamp }} ·
            <span class="sp-foot-long">{{ siteCount }} 站最新快照 · 图标已模糊处理</span
            ><span class="sp-foot-short">图标已模糊处理</span></span
          >
        </footer>
        <div class="sp-toast" :class="{ 'is-show': !!toast }" role="status">{{ toast }}</div>
      </article>
    </div>
  </Teleport>
</template>
<style scoped>
.sp-backdrop {
  position: fixed;
  inset: 0;
  z-index: 2400;
  display: flex;
  align-items: center;
  justify-content: center;
  width: auto;
  border-radius: 0;
  padding: 24px;
  overflow: auto;
  overscroll-behavior: contain;
  background: color-mix(in srgb, var(--bg) 72%, transparent);
  backdrop-filter: blur(6px);
}
.sp-poster {
  position: relative;
  width: min(100%, 800px);
  max-height: calc(100vh - 48px);
  max-height: calc(100dvh - 48px);
  margin: auto;
  overflow: auto;
  border-radius: 24px;
  padding: 26px 30px 18px;
  color: var(--text);
  background: radial-gradient(
      ellipse 70% 80% at 100% 0%,
      color-mix(in srgb, var(--purple) 20%, transparent),
      transparent 60%
    ),
    radial-gradient(
      ellipse 60% 70% at 0% 100%,
      color-mix(in srgb, var(--teal) 15%, transparent),
      transparent 60%
    ),
    linear-gradient(160deg, color-mix(in srgb, var(--blue) 9%, var(--card)), var(--card) 58%);
  border: 1px solid color-mix(in srgb, var(--sep) 72%, transparent);
  box-shadow:
    var(--glass-shadow),
    0 22px 60px color-mix(in srgb, var(--blue) 14%, transparent);
  scrollbar-width: thin;
}
.sp-poster::before {
  content: '';
  position: absolute;
  inset: 0;
  background-image: linear-gradient(
      color-mix(in srgb, var(--text) 4%, transparent) 1px,
      transparent 1px
    ),
    linear-gradient(90deg, color-mix(in srgb, var(--text) 4%, transparent) 1px, transparent 1px);
  background-size: 28px 28px;
  pointer-events: none;
}
.sp-poster > * {
  position: relative;
}
.sp-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 11.5px;
  letter-spacing: 0.12em;
  color: var(--muted);
  text-transform: uppercase;
}
.sp-top-right {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex: none;
}
.sp-shot {
  display: inline-grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  color: var(--muted);
  border: 1px solid color-mix(in srgb, var(--sep) 82%, transparent);
  background: color-mix(in srgb, var(--card) 70%, transparent);
  transition:
    color 0.16s ease,
    border-color 0.16s ease,
    background 0.16s ease;
}
.sp-shot svg {
  width: 15px;
  height: 15px;
  display: block;
}
.sp-shot:hover:not(:disabled) {
  color: var(--blue);
  border-color: color-mix(in srgb, var(--blue) 42%, transparent);
  background: color-mix(in srgb, var(--blue) 9%, transparent);
}
.sp-shot:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 2px;
}
.sp-shot:disabled {
  cursor: progress;
  opacity: 0.7;
}
.sp-shot-spin {
  animation: sp-spin 0.9s linear infinite;
}
@keyframes sp-spin {
  to {
    transform: rotate(360deg);
  }
}
.sp-brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-weight: 700;
  white-space: nowrap;
}
.sp-brand svg {
  width: 18px;
  height: 18px;
  flex: none;
  color: var(--blue);
}
.sp-brand span {
  color: var(--blue);
  border: 1px solid color-mix(in srgb, var(--blue) 36%, transparent);
  border-radius: 999px;
  padding: 1px 8px;
  letter-spacing: 0.08em;
}
.sp-id {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 16px 0 18px;
  border-bottom: 1px solid color-mix(in srgb, var(--sep) 72%, transparent);
}
.sp-avatar {
  width: 48px;
  height: 48px;
  border-radius: 14px;
  flex: none;
  display: grid;
  place-items: center;
  overflow: hidden;
  background: var(--card);
  box-shadow:
    0 0 0 1px color-mix(in srgb, var(--sep) 80%, transparent),
    0 6px 16px color-mix(in srgb, var(--blue) 16%, transparent);
}
.sp-avatar img {
  width: 100%;
  height: 100%;
  display: block;
  object-fit: contain;
}
.sp-who {
  min-width: 0;
}
.sp-who h2 {
  margin: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 24px;
  line-height: 1.25;
  letter-spacing: -0.01em;
  color: var(--text);
}
.sp-who h2 .sp-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sp-who h2 .sp-count {
  margin-left: 0;
}
.sp-copy-id {
  flex: none;
  display: inline-grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  color: var(--muted);
  border: 1px solid color-mix(in srgb, var(--sep) 78%, transparent);
  background: color-mix(in srgb, var(--card) 65%, transparent);
  cursor: pointer;
  transition:
    color 0.16s ease,
    border-color 0.16s ease,
    background 0.16s ease;
}
.sp-copy-id svg {
  width: 12px;
  height: 12px;
  display: block;
}
.sp-copy-id:hover {
  color: var(--blue);
  border-color: color-mix(in srgb, var(--blue) 42%, transparent);
  background: color-mix(in srgb, var(--blue) 10%, transparent);
}
.sp-copy-id:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 2px;
}
.sp-copy-id.is-copied {
  color: var(--blue);
  border-color: color-mix(in srgb, var(--blue) 48%, transparent);
  background: color-mix(in srgb, var(--blue) 14%, transparent);
}
.sp-who p {
  margin: 2px 0 0;
  font-size: 13px;
  color: var(--muted);
  display: flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}
.sp-who p svg {
  width: 14px;
  height: 14px;
  flex: none;
}
.sp-who p span.sp-mail {
  overflow: hidden;
  text-overflow: ellipsis;
}
.sp-count {
  flex: none;
  margin-left: 6px;
  padding: 0 6px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--blue) 30%, transparent);
  background: color-mix(in srgb, var(--blue) 10%, transparent);
  font-size: 10px;
  font-weight: 650;
  line-height: 1.6;
  letter-spacing: 0.02em;
  color: var(--blue);
  vertical-align: 1px;
}
.sp-who p .sp-count {
  margin-left: 2px;
  font-size: 9.5px;
}
.sp-more {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  margin-top: 3px;
  padding: 0;
  font-size: 10.5px;
  font-weight: 600;
  color: var(--muted);
  cursor: pointer;
  transition: color 0.16s ease;
}
.sp-more:hover {
  color: var(--blue);
}
.sp-more:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 2px;
  border-radius: 4px;
}
.sp-more-chev {
  width: 11px;
  height: 11px;
  transition: transform 0.16s ease;
}
.sp-more-open {
  transform: rotate(180deg);
}
.sp-aliases {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 5px;
}
.sp-alias {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 1px 7px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--track) 78%, transparent);
  border: 1px solid color-mix(in srgb, var(--sep) 80%, transparent);
  font-size: 10px;
  line-height: 1.6;
  color: var(--text);
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sp-alias i {
  font-style: normal;
  color: var(--muted);
}
.sp-alias em {
  font-style: normal;
  margin-left: 2px;
  color: var(--blue);
  font-weight: 650;
}
.sp-stamp {
  margin-left: auto;
  flex: none;
  text-align: right;
  font-size: 11px;
  line-height: 1.5;
  color: var(--muted);
}
.sp-stamp b {
  display: block;
  font-size: 15px;
  color: var(--blue);
  letter-spacing: 0.02em;
}
.sp-close {
  flex: none;
  width: 30px;
  height: 30px;
  margin-left: 4px;
  border-radius: 50%;
  font-size: 20px;
  line-height: 1;
  color: var(--muted);
  display: grid;
  place-items: center;
}
.sp-close:hover {
  background: color-mix(in srgb, var(--muted) 14%, transparent);
  color: var(--text);
}
.sp-close:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 2px;
}
.sp-table {
  padding: 2px 0 4px;
}
.sp-thead {
  display: grid;
  grid-template-columns: minmax(0, 0.98fr) repeat(3, minmax(0, 1fr));
  gap: 10px;
  align-items: center;
  padding: 8px 0 6px;
  font-size: 11px;
  font-weight: 650;
  letter-spacing: 0.08em;
  color: var(--muted);
  border-bottom: 1px solid color-mix(in srgb, var(--sep) 72%, transparent);
}
.sp-rank {
  display: flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}
.sp-medal {
  width: 14px;
  height: 14px;
  border-radius: 50%;
  flex: none;
  box-shadow: inset 0 0 0 1px rgb(0 0 0 / 8%);
}
.sp-medal.m1 {
  background: #c9962b;
}
.sp-medal.m2 {
  background: #7f8a9c;
}
.sp-medal.m3 {
  background: #a8673d;
}
.sp-row {
  display: grid;
  grid-template-columns: minmax(0, 0.98fr) repeat(3, minmax(0, 1fr));
  gap: 10px;
  align-items: center;
  padding: 7px 0;
  border-bottom: 1px solid color-mix(in srgb, var(--sep) 62%, transparent);
}
.sp-row:last-child {
  border-bottom: 0;
}
.sp-main {
  display: flex;
  align-items: baseline;
  gap: 9px;
  min-width: 0;
}
.sp-label {
  width: 74px;
  flex: none;
  font-size: 13px;
  font-weight: 550;
  color: var(--muted);
}
.sp-val {
  font-size: 18px;
  font-weight: 750;
  letter-spacing: -0.01em;
  color: var(--text);
  white-space: nowrap;
}
.sp-val small {
  margin-left: 3px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--muted);
}
.sp-t3 {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}
.sp-icon {
  width: 22px;
  height: 22px;
  flex: none;
  border-radius: 6px;
  overflow: hidden;
  display: inline-grid;
  place-items: center;
  background: color-mix(in srgb, var(--track) 85%, transparent);
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--sep) 90%, transparent);
  font-size: 11px;
  font-weight: 700;
  color: var(--muted);
}
.sp-icon img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
  filter: blur(1.5px) saturate(0.92);
  transform: scale(1.22);
  opacity: 0.94;
}
.sp-t3 b {
  font-size: 13.5px;
  font-weight: 650;
  color: color-mix(in srgb, var(--text) 88%, var(--muted));
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.sp-none {
  grid-column: 2 / -1;
  font-size: 12px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.sp-foot {
  margin-top: 8px;
  padding-top: 12px;
  border-top: 1px solid color-mix(in srgb, var(--sep) 72%, transparent);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 11px;
  color: var(--muted);
  letter-spacing: 0.02em;
}
.sp-foot b {
  color: var(--blue);
  font-weight: 650;
}
.sp-foot-short {
  display: none;
}
@media (max-width: 760px) {
  .sp-backdrop {
    padding: 10px;
  }
  .sp-poster {
    max-height: calc(100vh - 20px);
    max-height: calc(100dvh - 20px);
    border-radius: 20px;
    padding: 14px 12px 11px;
  }
  .sp-top {
    font-size: 9.5px;
    flex-wrap: nowrap;
    white-space: nowrap;
    gap: 6px;
    letter-spacing: 0.1em;
  }
  .sp-top-right {
    gap: 6px;
  }
  .sp-shot {
    width: 24px;
    height: 24px;
  }
  .sp-shot svg {
    width: 13px;
    height: 13px;
  }
  .sp-brand {
    gap: 5px;
  }
  .sp-brand svg {
    width: 14px;
    height: 14px;
  }
  .sp-id {
    gap: 9px;
    padding: 8px 0 9px;
  }
  .sp-avatar {
    width: 34px;
    height: 34px;
    border-radius: 10px;
  }
  .sp-who h2 {
    gap: 4px;
    font-size: 17px;
  }
  .sp-who h2 .sp-count {
    margin-left: 0;
  }
  .sp-copy-id {
    width: 20px;
    height: 20px;
  }
  .sp-copy-id svg {
    width: 11px;
    height: 11px;
  }
  .sp-who p {
    margin-top: 2px;
    font-size: 10.5px;
  }
  .sp-who p svg {
    width: 12px;
    height: 12px;
  }
  .sp-count {
    margin-left: 4px;
    padding: 0 4px;
    font-size: 8.5px;
  }
  .sp-who p .sp-count {
    font-size: 8.5px;
  }
  .sp-more {
    margin-top: 3px;
    font-size: 9.5px;
  }
  .sp-more-chev {
    width: 9px;
    height: 9px;
  }
  .sp-aliases {
    gap: 3px;
    margin-top: 5px;
  }
  .sp-alias {
    font-size: 9px;
    padding: 0 6px;
  }
  .sp-stamp {
    font-size: 8.5px;
    line-height: 1.45;
  }
  .sp-stamp b {
    font-size: 12px;
    line-height: 1.25;
  }
  .sp-close {
    width: 24px;
    height: 24px;
    margin-left: 0;
    font-size: 15px;
  }
  .sp-table {
    padding: 0;
  }
  .sp-thead {
    display: none;
  }
  .sp-row {
    grid-template-columns: 82px repeat(3, minmax(0, 1fr));
    column-gap: 6px;
    row-gap: 0;
    padding: 6.5px 0;
  }
  .sp-main {
    flex-direction: column;
    align-items: flex-start;
    gap: 1px;
  }
  .sp-label {
    width: auto;
    font-size: 11px;
    line-height: 1.3;
    font-weight: 500;
  }
  .sp-val {
    font-size: 14.5px;
    line-height: 1.25;
  }
  .sp-val small {
    margin-left: 2px;
    font-size: 9.5px;
  }
  .sp-t3 {
    gap: 3px;
    overflow: hidden;
  }
  .sp-icon {
    width: 14px;
    height: 14px;
    border-radius: 4px;
    font-size: 8px;
  }
  .sp-t3 b {
    font-size: 10px;
    font-weight: 600;
    color: color-mix(in srgb, var(--text) 85%, var(--muted));
  }
  .sp-none {
    font-size: 10.5px;
    text-align: right;
  }
  .sp-foot {
    margin-top: 4px;
    padding-top: 8px;
    font-size: 9.5px;
    gap: 4px;
  }
  .sp-foot-long {
    display: none;
  }
  .sp-foot-short {
    display: inline;
  }
}

/* ===== 低隐私站点行（对齐 TOP 三列） ===== */
.sp-row--lp {
  align-items: center;
  padding: 9px 0 8px;
  row-gap: 8px;
}
.sp-lp-main {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.sp-lp-main .sp-label {
  width: auto;
}
.sp-lp-count {
  font-size: 11px;
  font-weight: 650;
  color: var(--muted);
  padding: 0 5px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--sep) 85%, transparent);
  background: color-mix(in srgb, var(--track) 55%, transparent);
  line-height: 1.55;
  white-space: nowrap;
}
.sp-lp-count.is-full {
  color: var(--blue);
  border-color: color-mix(in srgb, var(--blue) 30%, transparent);
  background: color-mix(in srgb, var(--blue) 9%, transparent);
}
.sp-slot {
  min-width: 0;
  display: flex;
  align-items: center;
  min-height: 26px;
}
.sp-slot-add {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 10px 0 7px;
  border-radius: 999px;
  border: 1px dashed color-mix(in srgb, var(--blue) 46%, transparent);
  background: color-mix(in srgb, var(--blue) 7%, transparent);
  color: var(--blue);
  font-size: 12px;
  font-weight: 650;
  white-space: nowrap;
  transition:
    background 0.16s ease,
    border-color 0.16s ease,
    transform 0.16s ease;
}
.sp-slot-add svg {
  width: 12px;
  height: 12px;
  flex: none;
}
.sp-slot-add:hover {
  background: color-mix(in srgb, var(--blue) 15%, transparent);
  border-style: solid;
  transform: translateY(-1px);
}
.sp-slot-add:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 2px;
}
.sp-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  max-width: 100%;
  padding: 0 3px 0 6px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--track) 72%, transparent);
  border: 1px solid color-mix(in srgb, var(--sep) 88%, transparent);
  font-size: 12px;
  font-weight: 600;
  color: var(--text);
  white-space: nowrap;
  cursor: pointer;
  transition:
    border-color 0.16s ease,
    background 0.16s ease;
}
.sp-chip:hover {
  border-color: color-mix(in srgb, var(--blue) 46%, transparent);
  background: color-mix(in srgb, var(--blue) 9%, transparent);
}
.sp-chip:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 2px;
}
.sp-chip.is-copied {
  border-color: color-mix(in srgb, var(--blue) 56%, transparent);
  background: color-mix(in srgb, var(--blue) 14%, transparent);
}
.sp-chip-ico {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  flex: none;
  display: grid;
  place-items: center;
  overflow: hidden;
  color: #fff;
  font-size: 9px;
  font-weight: 750;
}
.sp-chip-ico img,
.sp-option-ico img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.sp-chip-name {
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
}
.sp-chip em {
  font-style: normal;
  font-weight: 500;
  color: var(--muted);
}
.sp-chip-uid {
  font-weight: 650;
  color: var(--blue);
  letter-spacing: 0.01em;
}
.sp-chip-x {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  flex: none;
  display: grid;
  place-items: center;
  color: var(--muted);
  font-size: 13px;
  line-height: 1;
  margin-left: 1px;
  cursor: pointer;
}
.sp-chip-x:hover {
  background: color-mix(in srgb, var(--muted) 16%, transparent);
  color: var(--text);
}
.sp-lp-hint {
  grid-column: 2 / -1;
  font-size: 11px;
  color: var(--muted);
  line-height: 1.4;
  margin-top: -2px;
}
.sp-lp-hint b {
  color: var(--blue);
  font-weight: 650;
}
.sp-picker {
  grid-column: 2 / -1;
  border-radius: 14px;
  border: 1px solid color-mix(in srgb, var(--sep) 80%, transparent);
  background: color-mix(in srgb, var(--card) 88%, transparent);
  box-shadow: 0 10px 26px color-mix(in srgb, var(--blue) 10%, transparent);
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.sp-search {
  display: flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 9px;
  border-radius: 9px;
  background: color-mix(in srgb, var(--track) 62%, transparent);
  border: 1px solid color-mix(in srgb, var(--sep) 70%, transparent);
  color: var(--muted);
}
.sp-search:focus-within {
  border-color: color-mix(in srgb, var(--blue) 52%, transparent);
}
.sp-search svg {
  width: 13px;
  height: 13px;
  flex: none;
}
.sp-search input {
  flex: 1;
  min-width: 0;
  border: 0;
  outline: 0;
  background: none;
  color: var(--text);
  font-size: 12px;
  font-family: inherit;
}
.sp-search input::placeholder {
  color: color-mix(in srgb, var(--muted) 78%, transparent);
}
.sp-search kbd {
  flex: none;
  font: inherit;
  font-size: 9.5px;
  color: var(--muted);
  border: 1px solid color-mix(in srgb, var(--sep) 90%, transparent);
  border-radius: 5px;
  padding: 0 4px;
  line-height: 1.5;
  background: color-mix(in srgb, var(--card) 70%, transparent);
}
.sp-picker-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 10.5px;
  color: var(--muted);
  padding: 0 2px;
}
.sp-picker-meta b {
  color: var(--blue);
  font-weight: 650;
}
.sp-options {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 3px;
  max-height: 158px;
  overflow: auto;
  scrollbar-width: thin;
  padding-right: 2px;
}
.sp-option {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 5px 7px;
  border-radius: 9px;
  text-align: left;
  border: 1px solid transparent;
  min-width: 0;
}
.sp-option:hover:not(:disabled),
.sp-option.is-active:not(:disabled) {
  background: color-mix(in srgb, var(--blue) 10%, transparent);
  border-color: color-mix(in srgb, var(--blue) 24%, transparent);
}
.sp-option:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}
.sp-option.is-added {
  opacity: 0.72;
  cursor: default;
}
.sp-option-ico {
  width: 20px;
  height: 20px;
  border-radius: 6px;
  flex: none;
  display: grid;
  place-items: center;
  overflow: hidden;
  color: #fff;
  font-size: 10px;
  font-weight: 750;
}
.sp-option-ico.is-empty {
  background: color-mix(in srgb, var(--track) 85%, transparent);
  color: var(--muted);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--sep) 90%, transparent);
}
.sp-option-text {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 4px;
  font-size: 12px;
  line-height: 1.35;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.sp-option-text b {
  font-weight: 600;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
}
.sp-option-text i {
  font-style: normal;
  color: var(--muted);
}
.sp-option-text em {
  font-style: normal;
  font-weight: 650;
  color: var(--blue);
}
.sp-option-note {
  margin-left: auto;
  flex: none;
  font-size: 9.5px;
  font-weight: 650;
  color: var(--muted);
  padding: 0 5px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--sep) 85%, transparent);
  line-height: 1.55;
}
.sp-option-note.is-added {
  color: var(--blue);
  border-color: color-mix(in srgb, var(--blue) 30%, transparent);
  background: color-mix(in srgb, var(--blue) 8%, transparent);
}
.sp-options-empty {
  grid-column: 1 / -1;
  padding: 12px 6px;
  text-align: center;
  font-size: 11.5px;
  color: var(--muted);
}
.sp-toast {
  position: absolute;
  left: 50%;
  bottom: 46px;
  transform: translate(-50%, 6px);
  opacity: 0;
  pointer-events: none;
  padding: 5px 12px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  color: var(--bg);
  background: color-mix(in srgb, var(--text) 88%, transparent);
  box-shadow: 0 6px 18px rgb(0 0 0 / 18%);
  transition:
    opacity 0.18s ease,
    transform 0.18s ease;
  white-space: nowrap;
  z-index: 2;
}
.sp-toast.is-show {
  opacity: 1;
  transform: translate(-50%, 0);
}
/* 平板（761–960）：列宽收窄，标签与低隐私条目字号略降，保持 TOP 列对齐 */
@media (max-width: 960px) and (min-width: 761px) {
  .sp-poster {
    padding: 22px 22px 16px;
  }
  .sp-avatar {
    width: 44px;
    height: 44px;
    border-radius: 13px;
  }
  .sp-row,
  .sp-thead {
    gap: 8px;
  }
  .sp-label {
    width: 68px;
    font-size: 12.5px;
  }
  .sp-t3 b {
    font-size: 12.5px;
  }
  .sp-chip {
    font-size: 11px;
    padding: 0 2px 0 5px;
    gap: 4px;
  }
  .sp-chip-ico {
    width: 14px;
    height: 14px;
    font-size: 8px;
  }
  .sp-chip-x {
    width: 16px;
    height: 16px;
    font-size: 12px;
  }
  .sp-slot-add {
    font-size: 11px;
    padding: 0 8px 0 6px;
  }
}
@media (max-width: 760px) {
  .sp-row--lp {
    grid-template-columns: 82px repeat(3, minmax(0, 1fr));
    column-gap: 6px;
    row-gap: 6px;
    padding: 8px 0 7px;
    align-items: start;
  }
  .sp-lp-main {
    flex-direction: column;
    align-items: flex-start;
    gap: 3px;
  }
  .sp-lp-main .sp-label {
    font-size: 11px;
    line-height: 1.3;
  }
  .sp-lp-count {
    font-size: 9.5px;
    padding: 0 5px;
    line-height: 1.5;
  }
  .sp-slot {
    min-height: 0;
    max-width: none;
  }
  .sp-slot-add {
    width: 100%;
    height: 38px;
    justify-content: center;
    border-radius: 11px;
    font-size: 10px;
    padding: 0 4px;
    gap: 4px;
  }
  .sp-slot-add svg {
    width: 11px;
    height: 11px;
  }
  .sp-chip {
    display: grid;
    grid-template-columns: 14px minmax(0, 1fr) 12px;
    grid-template-rows: auto auto;
    grid-template-areas:
      'ico name x'
      'uid uid x';
    align-items: center;
    column-gap: 2px;
    row-gap: 1px;
    width: 100%;
    height: auto;
    padding: 5px 1px 5px 4px;
    border-radius: 11px;
    font-size: 10px;
    white-space: nowrap;
  }
  .sp-chip-ico {
    grid-area: ico;
    width: 14px;
    height: 14px;
    font-size: 8px;
  }
  .sp-chip-name {
    grid-area: name;
    overflow: hidden;
    text-overflow: ellipsis;
    font-weight: 600;
    line-height: 1.3;
  }
  .sp-chip em {
    display: none;
  }
  .sp-chip-uid {
    grid-area: uid;
    font-size: 9.5px;
    line-height: 1.3;
  }
  .sp-chip-x {
    grid-area: x;
    width: 12px;
    height: 15px;
    font-size: 12px;
    margin-left: 0;
    justify-self: end;
    align-self: center;
  }
  .sp-lp-hint {
    grid-column: 1 / -1;
    font-size: 10px;
    line-height: 1.5;
    margin-top: 0;
  }
  .sp-picker {
    grid-column: 1 / -1;
    padding: 8px;
    gap: 6px;
  }
  .sp-search {
    height: 30px;
  }
  .sp-search input {
    font-size: 11.5px;
  }
  .sp-search kbd {
    display: none;
  }
  .sp-picker-meta {
    font-size: 10px;
  }
  .sp-options {
    grid-template-columns: 1fr;
    gap: 4px;
    max-height: 96px;
  }
  .sp-option {
    padding: 6px 7px;
  }
  .sp-option-ico {
    width: 20px;
    height: 20px;
    font-size: 10px;
  }
  .sp-option-text {
    font-size: 11.5px;
  }
  .sp-option-note {
    font-size: 9.5px;
  }
  .sp-toast {
    bottom: 40px;
    font-size: 10.5px;
  }
}
</style>
