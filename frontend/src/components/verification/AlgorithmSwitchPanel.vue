<template>
  <div class="algorithm-switch-panel" role="tablist" aria-label="算法切换">
    <button
      v-for="item in items"
      :key="item.id"
      type="button"
      role="tab"
      class="algorithm-switch-item"
      :class="{ 'is-active': item.id === modelValue }"
      :aria-selected="item.id === modelValue"
      :title="`${item.school} · ${item.name}`"
      @click="$emit('update:modelValue', item.id)"
    >
      <span class="algorithm-school">{{ item.school }}</span>
      <span class="algorithm-name">{{ item.name }}</span>
      <span v-if="item.id === modelValue" class="algorithm-current">当前</span>
    </button>
  </div>
</template>

<script setup lang="ts">
export interface AlgorithmSwitchItem {
  id: string
  school: string
  name: string
}

defineProps<{
  items: AlgorithmSwitchItem[]
  modelValue: string
}>()

defineEmits<{
  'update:modelValue': [id: string]
}>()
</script>

<style scoped>
.algorithm-switch-panel {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(180px, 100%), 1fr));
  gap: 8px;
  width: 100%;
  min-width: 0;
}

.algorithm-switch-item {
  position: relative;
  min-width: 0;
  min-height: 64px;
  padding: 10px 44px 10px 12px;
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #fff;
  color: #334155;
  text-align: left;
  cursor: pointer;
}

.algorithm-switch-item:hover {
  border-color: #93b4e8;
  background: #f8fbff;
}

.algorithm-switch-item:focus-visible {
  outline: 3px solid rgba(37, 99, 235, .28);
  outline-offset: 2px;
}

.algorithm-switch-item.is-active {
  border-color: #2563eb;
  background: #eff6ff;
  color: #0f3f91;
}

.algorithm-school,
.algorithm-name {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.algorithm-school {
  font-size: 13px;
  font-weight: 600;
}

.algorithm-name {
  margin-top: 4px;
  font-size: 12px;
}

.algorithm-current {
  position: absolute;
  top: 10px;
  right: 10px;
  font-size: 12px;
  font-weight: 600;
}
</style>
