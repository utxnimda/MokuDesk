<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import type { LimitedHost } from '../../../framework/module-sdk/src/index';
import type { BehaviorsState } from './types';

const props = defineProps<{ host: LimitedHost; behaviors: BehaviorsState; desktop?: boolean }>();
const emit = defineEmits<{ update: [BehaviorsState]; started: [string]; failure: [string]; visibility: [boolean] }>();

const marker = ref<HTMLElement>();
let timer: ReturnType<typeof setTimeout> | undefined;
let observer: IntersectionObserver | undefined;
let visible = false;
let alive = false;
let pending = false;
let retryAt = 0;

const active = computed(() => !props.desktop && props.behaviors.activeAutoCount > 0);
const nextAt = computed(() => props.behaviors.nextAt);

function plan() {
  clearTimeout(timer);
  if (!alive || pending || !visible || document.hidden || !active.value) return;
  const due = Math.max(nextAt.value ?? 0, retryAt);
  timer = setTimeout(tick, Math.min(2_147_483_647, Math.max(0, due - Date.now())));
}

async function tick() {
  if (!alive || pending || !visible || document.hidden || !active.value) return;
  pending = true;
  try {
    const res = await props.host.callWorker<{
      behaviors: BehaviorsState;
      startedId: string | null;
      startedBehaviorId: string | null;
    }>('partner.behaviors.tick', {});
    if (!alive) return;
    emit('update', res.behaviors);
    if (res.startedId) emit('started', res.startedBehaviorId ?? '');
  } catch (cause) {
    if (alive) emit('failure', '自动心跳触发失败：' + (cause instanceof Error ? cause.message : String(cause)));
  } finally {
    pending = false;
    retryAt = Date.now() + 60_000;
    plan();
  }
}

function updateVisibility() {
  emit('visibility', visible && !document.hidden);
  plan();
}

onMounted(() => {
  alive = true;
  const parent = marker.value?.parentElement;
  if (parent && typeof IntersectionObserver !== 'undefined') {
    observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      updateVisibility();
    });
    observer.observe(parent);
  } else {
    visible = true;
    updateVisibility();
  }
  document.addEventListener('visibilitychange', updateVisibility);
});
watch([nextAt, active], plan);
onBeforeUnmount(() => {
  alive = false;
  clearTimeout(timer);
  observer?.disconnect();
  document.removeEventListener('visibilitychange', updateVisibility);
});
</script>

<template><span ref="marker" hidden aria-hidden="true"></span></template>
