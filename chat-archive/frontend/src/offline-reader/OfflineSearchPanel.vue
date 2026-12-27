<script setup lang="ts">
import { buildSnippetParts, formatOfflineDate } from "./chunkLoader";
import type { OfflineConversationMeta, OfflineSearchEntry } from "./types";

const props = defineProps<{
  query: string;
  isMulti: boolean;
  conversations: readonly OfflineConversationMeta[];
  scope: "current" | "all";
  panelOpen: boolean;
  busy: boolean;
  error: boolean;
  hits: readonly OfflineSearchEntry[];
  cursor: number;
}>();

const emit = defineEmits<{
  "switch-scope": [scope: "current" | "all"];
  "jump-hit": [index: number];
  "step-hit": [delta: number];
  "open-panel": [];
  "close-panel": [];
  clear: [];
}>();

const convNameOf = (idx: number): string => props.conversations[idx]?.name ?? "聊天记录";
</script>

<template>
  <div
    v-if="hits.length > 0 && !panelOpen"
    id="search-nav-bar"
    class="offline-search-nav-bar"
  >
    <span id="search-nav-text">
      “{{ query }}”：第 {{ Math.max(1, cursor + 1) }} / {{ hits.length }} 条命中
    </span>
    <div class="offline-search-nav-actions">
      <button
        id="search-nav-prev"
        class="offline-pill-btn"
        type="button"
        @click="emit('step-hit', -1)"
      >
        上一条
      </button>
      <button
        id="search-nav-next"
        class="offline-pill-btn"
        type="button"
        @click="emit('step-hit', 1)"
      >
        下一条
      </button>
      <button
        id="search-nav-list"
        class="offline-pill-btn"
        type="button"
        @click="emit('open-panel')"
      >
        结果列表
      </button>
      <button
        id="search-nav-clear"
        class="offline-pill-btn"
        type="button"
        @click="emit('clear')"
      >
        清除
      </button>
    </div>
  </div>

  <section
    v-if="panelOpen"
    id="search-panel"
    class="offline-search-panel"
    aria-label="搜索结果"
  >
    <div class="offline-search-panel-head">
      <div
        v-if="isMulti"
        class="offline-search-scopes"
      >
        <button
          type="button"
          class="offline-pill-btn"
          :class="{ 'is-active': scope === 'current' }"
          :aria-pressed="scope === 'current'"
          @click="emit('switch-scope', 'current')"
        >
          当前会话
        </button>
        <button
          type="button"
          class="offline-pill-btn"
          :class="{ 'is-active': scope === 'all' }"
          :aria-pressed="scope === 'all'"
          @click="emit('switch-scope', 'all')"
        >
          全部会话
        </button>
      </div>
      <span
        id="search-status"
        class="offline-search-status"
      >
        {{
          busy
            ? "正在检索…"
            : error
              ? "检索索引加载失败"
              : `找到 ${String(hits.length)} 条结果${hits.length > 200 ? "（显示前 200 条）" : ""}`
        }}
      </span>
      <button
        id="search-panel-close"
        class="offline-pill-btn"
        type="button"
        @click="emit('close-panel')"
      >
        收起
      </button>
    </div>
    <div
      id="search-results"
      class="offline-search-results"
    >
      <p
        v-if="error"
        class="offline-search-empty"
      >
        无法加载检索索引，请确认已将压缩包完整解压到同一目录。
      </p>
      <p
        v-else-if="!busy && hits.length === 0"
        class="offline-search-empty"
      >
        没有找到包含“{{ query }}”的记录。
      </p>
      <button
        v-for="(hit, idx) in hits.slice(0, 200)"
        :key="`${hit[0]}-${hit[1]}-${hit[2]}-${idx}`"
        type="button"
        class="offline-search-hit"
        @click="emit('jump-hit', idx)"
      >
        <div class="offline-search-hit-meta">
          <span
            v-if="isMulti && scope === 'all'"
            class="offline-search-hit-conv"
          >{{ convNameOf(hit[0]) }}</span>
          <strong>{{ hit[3] }}</strong>
          <span>{{ formatOfflineDate(hit[5], true) }}</span>
        </div>
        <p class="offline-search-hit-snippet">
          <template
            v-for="(part, pIdx) in buildSnippetParts(hit[4], query)"
            :key="pIdx"
          >
            <mark v-if="part.hit">{{ part.text }}</mark>
            <template v-else>{{ part.text }}</template>
          </template>
        </p>
      </button>
    </div>
  </section>
</template>
