<script setup lang="ts">
defineProps<{ label: string; selected: boolean }>();
</script>

<template>
  <button type="button" class="vp-card-tag" :aria-pressed="selected" :aria-label="'筛选标签：' + label"
    :title="selected ? '取消标签筛选' : '只看' + label">
    {{ label }}
  </button>
</template>
