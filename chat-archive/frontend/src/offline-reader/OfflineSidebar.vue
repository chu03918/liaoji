<script setup lang="ts">
import { computed, ref } from "vue";

import AvatarBadge from "@/components/AvatarBadge.vue";
import type { OfflineConversationMeta } from "./types";

const props = defineProps<{
  title: string;
  totalMessages: number;
  conversations: readonly OfflineConversationMeta[];
  activeIdx: number;
}>();

const emit = defineEmits<{
  select: [convIdx: number];
}>();

const filter = ref("");

const filteredConversations = computed(() => {
  const needle = filter.value.trim().toLowerCase();
  if (needle === "") return props.conversations;
  return props.conversations.filter((conv) => conv.name.toLowerCase().includes(needle));
});
</script>

<template>
  <aside
    class="offline-reader-sidebar"
    aria-label="会话列表"
  >
    <div class="offline-sidebar-head">
      <h1>{{ title }}</h1>
      <p>{{ conversations.length }} 个会话 · {{ totalMessages.toLocaleString() }} 条消息</p>
    </div>
    <div class="offline-sidebar-filter-wrap">
      <input
        id="conv-filter"
        v-model="filter"
        class="offline-sidebar-filter"
        type="search"
        aria-label="筛选会话"
        placeholder="筛选会话…"
      >
    </div>
    <nav
      class="offline-conv-list"
      aria-label="已导出会话"
    >
      <button
        v-for="conv in filteredConversations"
        :key="conv.idx"
        type="button"
        class="offline-conv-item"
        :class="{ 'is-active': conv.idx === activeIdx }"
        :aria-current="conv.idx === activeIdx ? 'true' : 'false'"
        :title="conv.name"
        @click="emit('select', conv.idx)"
      >
        <AvatarBadge
          :name="conv.name"
          size="sm"
        />
        <span class="offline-conv-item-meta">
          <span class="offline-conv-item-name">{{ conv.name }}</span>
          <span class="offline-conv-item-sub">{{ conv.count.toLocaleString() }} 条消息</span>
        </span>
      </button>
    </nav>
  </aside>
</template>
