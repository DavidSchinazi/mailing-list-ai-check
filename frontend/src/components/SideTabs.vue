<script setup>
// The title of the lower-right slot: "Senders" and "Threads" as two tabs, the
// active one styled as the pane title. Switching writes ui.sideTab, which the
// Dashboard reads to choose the pane.
import { useUiStore } from '../stores/ui'

const ui = useUiStore()
const tabs = [
  { id: 'senders', label: 'Senders' },
  { id: 'threads', label: 'Threads' },
]
</script>

<template>
  <span class="side-tabs" role="tablist">
    <button
      v-for="t in tabs"
      :key="t.id"
      type="button"
      role="tab"
      class="side-tab"
      :class="{ active: ui.sideTab === t.id }"
      :aria-selected="ui.sideTab === t.id"
      @click="ui.setSideTab(t.id)"
    >
      {{ t.label }}
    </button>
  </span>
</template>

<style scoped>
.side-tabs {
  display: inline-flex;
  gap: 2px;
  flex: none;
}
.side-tab {
  border: none;
  background: none;
  padding: 1px 6px;
  border-radius: 3px;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.01em;
  color: var(--text-muted);
  cursor: pointer;
}
.side-tab:hover {
  color: var(--accent);
}
.side-tab.active {
  color: var(--text);
  background: var(--tile);
  cursor: default;
}
</style>
