<script setup lang="ts">
import { X } from "@lucide/vue";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";

import type { AttachmentSummary, MessageSummary } from "@/api/archiveApi";
import MessageTypeRenderer from "@/components/MessageTypeRenderer.vue";
import {
  THEME_DEFINITIONS,
  getThemeDefinition,
  isThemeId,
  type ThemeId,
} from "@/lib/theme";
import { senderNameLookup } from "@/lib/transcript";
import { createOfflineChunkStore, formatOfflineDate } from "./chunkLoader";
import {
  OFFLINE_THEME_STORAGE_KEY,
  collectOfflineLightboxItems,
  prefersReducedMotion,
  resolveInitialOfflineTheme,
  toOfflineDisplayRows,
} from "./offlineHelpers";
import { useOfflinePrint } from "./useOfflinePrint";
import OfflineLightbox from "./OfflineLightbox.vue";
import OfflineMenuSelect from "./OfflineMenuSelect.vue";
import OfflineMergedForwardDialog from "./OfflineMergedForwardDialog.vue";
import OfflinePrintRoot from "./OfflinePrintRoot.vue";
import OfflineSearchPanel from "./OfflineSearchPanel.vue";
import OfflineSidebar from "./OfflineSidebar.vue";
import type {
  OfflineConversationMeta,
  OfflineExportGlobals,
  OfflineExportMeta,
  OfflineLightboxItem,
  OfflineMessageRecord,
  OfflineSearchEntry,
} from "./types";

type AppCard = NonNullable<MessageSummary["app_card"]>;

const props = defineProps<{
  meta?: OfflineExportMeta | undefined;
  initialPage?: readonly OfflineMessageRecord[] | undefined;
}>();

const winGlobals = (): OfflineExportGlobals => window as unknown as OfflineExportGlobals;

const resolvedMeta = computed<OfflineExportMeta>(
  () =>
    props.meta ??
    winGlobals().__LJ_EXPORT__ ?? {
      schema: "offline-html.v3",
      title: "聊天记录",
      pageSize: 500,
      totalMessages: 0,
      searchParts: 0,
      conversations: [],
      inlineSearch: [],
    },
);

const initialRecords = props.initialPage ?? winGlobals().__LJ_INITIAL_PAGE__ ?? [];
const unzipHintVisible = ref(false);
const chunkStore = createOfflineChunkStore(resolvedMeta.value, initialRecords, () => {
  unzipHintVisible.value = true;
});

const activeTheme = ref<ThemeId>(resolveInitialOfflineTheme(resolvedMeta.value));

watch(
  activeTheme,
  (themeId) => {
    const def = getThemeDefinition(themeId);
    document.documentElement.dataset.theme = def.id;
    document.documentElement.dataset.colorScheme = def.scheme;
    try {
      window.localStorage.setItem(OFFLINE_THEME_STORAGE_KEY, def.id);
    } catch {
      // 忽略受限存储
    }
  },
  { immediate: true },
);

const conversations = computed(() => resolvedMeta.value.conversations);
const isMulti = computed(() => conversations.value.length > 1);
const currentConvIdx = ref(0);
const currentPage = ref(1);
const currentRecords = shallowRef<readonly OfflineMessageRecord[]>(initialRecords);
const loadingPage = ref(false);
const pageLoadError = ref(false);
const drawerOpen = ref(false);
const scrollAreaRef = ref<HTMLElement | null>(null);
const themeOptions = THEME_DEFINITIONS.map((def) => ({ value: def.id, label: def.name }));

const currentConv = computed<OfflineConversationMeta | null>(
  () => conversations.value[currentConvIdx.value] ?? null,
);

const headerTitle = computed(() => currentConv.value?.name ?? resolvedMeta.value.title);
const headerSubtitle = computed(() => {
  const conv = currentConv.value;
  if (conv === null) return `${resolvedMeta.value.totalMessages.toLocaleString()} 条消息 · UTC+8`;
  const start = formatOfflineDate(conv.first_at);
  const end = formatOfflineDate(conv.last_at);
  const span = start && end ? (start === end ? start : `${start} ～ ${end}`) : "";
  return `${conv.count.toLocaleString()} 条消息${span ? ` · ${span}` : ""} · UTC+8`;
});

const rows = computed(() => toOfflineDisplayRows(currentRecords.value));
const memberName = computed(() =>
  senderNameLookup(currentRecords.value.map((rec) => rec.message)),
);
const pageOptions = computed(() =>
  Array.from({ length: Math.max(1, currentConv.value?.pages ?? 1) }, (_, idx) => {
    const num = String(idx + 1);
    return { value: num, label: num };
  }),
);

const highlightedMessageId = ref<string | null>(null);
const highlightQuery = ref<string | undefined>(undefined);
const activeZoom = ref<string | null>(null);
let flashTimer: number | null = null;
let navVersion = 0;

const flashMessage = (messageId: string, query?: string): void => {
  if (flashTimer !== null) window.clearTimeout(flashTimer);
  highlightedMessageId.value = messageId;
  highlightQuery.value = query;
  flashTimer = window.setTimeout(() => {
    highlightedMessageId.value = null;
    flashTimer = null;
  }, 2600);
};

const focusMessageInStream = (focusDomId?: string, matchedQuery?: string): void => {
  if (focusDomId !== undefined) {
    const target = document.getElementById(focusDomId);
    if (target !== null) {
      target.scrollIntoView({
        behavior: prefersReducedMotion() ? "auto" : "smooth",
        block: "center",
      });
      const matched = currentRecords.value.find((rec) => rec.dom_id === focusDomId);
      if (matched !== undefined) flashMessage(matched.message.id, matchedQuery);
    }
  } else if (scrollAreaRef.value !== null) {
    scrollAreaRef.value.scrollTop = 0;
  }
};

const showPage = async (
  convIdx: number,
  page: number,
  focusDomId?: string,
  matchedQuery?: string,
): Promise<void> => {
  const conv = conversations.value[convIdx];
  if (conv === undefined) return;
  const bounded = Math.max(1, Math.min(page, Math.max(1, conv.pages)));
  const prevConvIdx = currentConvIdx.value;
  const prevPage = currentPage.value;
  const sameLoadedPage =
    convIdx === prevConvIdx &&
    bounded === prevPage &&
    !pageLoadError.value &&
    currentRecords.value.length > 0;

  const token = ++navVersion;
  currentConvIdx.value = convIdx;
  currentPage.value = bounded;
  drawerOpen.value = false;
  activeZoom.value = null;
  activeRecordDialog.value = null;
  lightboxOpen.value = false;

  if (convIdx !== prevConvIdx && searchScope.value === "current" && searchInput.value.trim() !== "") {
    void executeSearch();
  }

  if (sameLoadedPage) {
    await nextTick();
    if (token !== navVersion) return;
    focusMessageInStream(focusDomId, matchedQuery);
    return;
  }

  pageLoadError.value = false;
  loadingPage.value = true;
  try {
    const records = await chunkStore.loadPage(conv, bounded);
    if (token !== navVersion) return;
    currentRecords.value = records;
  } catch {
    if (token !== navVersion) return;
    pageLoadError.value = true;
    currentRecords.value = [];
  } finally {
    if (token === navVersion) {
      loadingPage.value = false;
    }
  }
  if (token !== navVersion) return;
  await nextTick();
  if (token !== navVersion) return;
  focusMessageInStream(focusDomId, matchedQuery);
};

// --- 检索 ---
const searchInput = ref("");
const searchScope = ref<"current" | "all">("current");
const searchPanelOpen = ref(false);
const searchBusy = ref(false);
const searchError = ref(false);
const searchHits = shallowRef<readonly OfflineSearchEntry[]>([]);
const searchCursor = ref(-1);
let searchDebounce: number | null = null;
let searchRun = 0;

const executeSearch = async (): Promise<void> => {
  const run = ++searchRun;
  const query = searchInput.value.trim();
  if (query === "") {
    searchPanelOpen.value = false;
    searchBusy.value = false;
    searchError.value = false;
    searchHits.value = [];
    searchCursor.value = -1;
    highlightQuery.value = undefined;
    return;
  }
  searchPanelOpen.value = true;
  searchBusy.value = true;
  searchError.value = false;
  try {
    const entries = await chunkStore.loadSearchAll();
    if (run !== searchRun) return;
    const needle = query.toLowerCase();
    const matched: OfflineSearchEntry[] = [];
    for (const item of entries) {
      if (isMulti.value && searchScope.value === "current" && item[0] !== currentConvIdx.value) {
        continue;
      }
      if (item[4].toLowerCase().includes(needle) || item[3].toLowerCase().includes(needle)) {
        matched.push(item);
      }
    }
    searchHits.value = matched;
    searchCursor.value = matched.length > 0 ? 0 : -1;
  } catch {
    if (run !== searchRun) return;
    searchError.value = true;
    searchHits.value = [];
    searchCursor.value = -1;
  } finally {
    if (run === searchRun) {
      searchBusy.value = false;
    }
  }
};

watch(searchInput, (val) => {
  if (searchDebounce !== null) window.clearTimeout(searchDebounce);
  if (val.trim() === "") {
    void executeSearch();
    return;
  }
  searchDebounce = window.setTimeout(() => {
    void executeSearch();
  }, 160);
});

const switchSearchScope = (scope: "current" | "all"): void => {
  searchScope.value = scope;
  if (searchInput.value.trim() !== "") void executeSearch();
};

const clearSearch = (): void => {
  searchRun += 1;
  if (searchDebounce !== null) {
    window.clearTimeout(searchDebounce);
    searchDebounce = null;
  }
  searchInput.value = "";
  searchPanelOpen.value = false;
  searchBusy.value = false;
  searchError.value = false;
  searchHits.value = [];
  searchCursor.value = -1;
  highlightQuery.value = undefined;
};

const jumpToHit = async (index: number): Promise<void> => {
  const hit = searchHits.value[index];
  if (hit === undefined) return;
  searchCursor.value = index;
  searchPanelOpen.value = false;
  await showPage(hit[0], hit[1], hit[2], searchInput.value.trim());
};

const stepHit = (delta: number): void => {
  if (searchHits.value.length === 0) return;
  const next = (searchCursor.value + delta + searchHits.value.length) % searchHits.value.length;
  void jumpToHit(next);
};

// --- 附件与交互 ---
const assetUrlFor = (record: OfflineMessageRecord) => (attachmentId: string): string | null =>
  record.assets[attachmentId]?.url ?? null;

const assetPathFor = (record: OfflineMessageRecord) => (attachmentId: string): string | null =>
  record.assets[attachmentId]?.path ?? null;

const assetNoteFor = (record: OfflineMessageRecord) => (attachmentId: string): string | null =>
  record.assets[attachmentId]?.note ?? null;

const handleJumpToReply = (record: OfflineMessageRecord): void => {
  const jump = record.reply_jump;
  if (jump === null) return;
  void showPage(jump.conv_idx, jump.page, jump.dom_id);
};

const activeRecordDialog = ref<{
  card: AppCard;
  attachments: AttachmentSummary[];
  record: OfflineMessageRecord;
} | null>(null);

const openMergedForward = (record: OfflineMessageRecord): void => {
  const card = record.message.app_card;
  if (card === null || card.kind !== "merged_forward") return;
  activeRecordDialog.value = { card, attachments: [...record.message.attachments], record };
};

const lightboxOpen = ref(false);
const lightboxItems = ref<OfflineLightboxItem[]>([]);
const lightboxIndex = ref(0);

const openLightbox = (attachmentId: string, scopeRecords?: readonly OfflineMessageRecord[]): void => {
  const items = collectOfflineLightboxItems(scopeRecords ?? currentRecords.value);
  const idx = items.findIndex((item) => item.id === attachmentId);
  if (idx < 0) return;
  lightboxItems.value = items;
  lightboxIndex.value = idx;
  lightboxOpen.value = true;
};

// --- 打印 / 存 PDF ---
const { printing, printRows, printMemberName, handlePrint } = useOfflinePrint(
  currentConv,
  chunkStore,
);

const onSelectTheme = (value: string): void => {
  if (isThemeId(value)) activeTheme.value = value;
};

const onSelectPage = (value: string): void => {
  const num = Number(value);
  if (Number.isFinite(num) && num >= 1) void showPage(currentConvIdx.value, num);
};

const onGlobalKeydown = (event: KeyboardEvent): void => {
  if (event.key === "Escape" && searchPanelOpen.value) searchPanelOpen.value = false;
};

onMounted(() => {
  document.addEventListener("keydown", onGlobalKeydown);
});

onBeforeUnmount(() => {
  if (flashTimer !== null) window.clearTimeout(flashTimer);
  if (searchDebounce !== null) window.clearTimeout(searchDebounce);
  document.removeEventListener("keydown", onGlobalKeydown);
});
</script>

<template>
  <div
    id="unzip-banner"
    class="offline-unzip-banner"
    :hidden="!unzipHintVisible"
    role="alert"
  >
    部分图片、附件或分页数据未能加载。请先将压缩包完整解压到同一文件夹后再打开。
  </div>

  <div
    id="reader-app"
    class="offline-reader-app"
    :class="{ 'is-single': !isMulti, 'is-drawer-open': drawerOpen }"
  >
    <div
      v-if="isMulti && drawerOpen"
      id="sidebar-backdrop"
      class="offline-sidebar-backdrop"
      @click="drawerOpen = false"
    />

    <OfflineSidebar
      v-if="isMulti"
      :title="resolvedMeta.title"
      :total-messages="resolvedMeta.totalMessages"
      :conversations="conversations"
      :active-idx="currentConvIdx"
      @select="showPage($event, 1)"
    />

    <main class="offline-reader-main">
      <header class="offline-reader-topbar">
        <div class="offline-topbar-title-group">
          <button
            v-if="isMulti"
            id="drawer-toggle"
            class="offline-drawer-toggle"
            type="button"
            :aria-expanded="drawerOpen"
            @click="drawerOpen = !drawerOpen"
          >
            会话 ({{ conversations.length }})
          </button>
          <div class="offline-topbar-titles">
            <h2 id="chat-title">
              {{ headerTitle }}
            </h2>
            <small id="chat-subtitle">{{ headerSubtitle }}</small>
          </div>
        </div>

        <div class="offline-topbar-tools">
          <div class="offline-search-box">
            <input
              id="chat-search"
              v-model="searchInput"
              type="search"
              aria-label="搜索聊天记录"
              placeholder="搜索聊天记录…"
            >
            <button
              v-if="searchInput !== ''"
              id="search-clear"
              class="offline-search-clear"
              type="button"
              aria-label="清除搜索"
              @click="clearSearch"
            >
              <X :size="15" :stroke-width="1.8" aria-hidden="true" />
            </button>
          </div>

          <OfflineMenuSelect
            id="theme-select"
            :model-value="activeTheme"
            :options="themeOptions"
            label="切换主题"
            trigger-class="offline-theme-select"
            @update:model-value="onSelectTheme"
          />

          <button
            id="print-btn"
            class="offline-pill-btn offline-print-btn"
            type="button"
            :disabled="printing || currentConv === null"
            aria-label="打印或另存为 PDF"
            @click="handlePrint"
          >
            {{ printing ? "准备打印…" : "打印 / 存 PDF" }}
          </button>
        </div>
      </header>

      <OfflineSearchPanel
        :query="searchInput.trim()"
        :is-multi="isMulti"
        :conversations="conversations"
        :scope="searchScope"
        :panel-open="searchPanelOpen"
        :busy="searchBusy"
        :error="searchError"
        :hits="searchHits"
        :cursor="searchCursor"
        @switch-scope="switchSearchScope"
        @jump-hit="jumpToHit"
        @step-hit="stepHit"
        @open-panel="searchPanelOpen = true"
        @close-panel="searchPanelOpen = false"
        @clear="clearSearch"
      />

      <div
        id="reader-scroll"
        ref="scrollAreaRef"
        class="offline-reader-scroll"
      >
        <div
          id="chat-stream"
          class="export-doc-body"
        >
          <p
            v-if="loadingPage"
            class="offline-reader-empty"
            role="status"
          >
            正在加载第 {{ currentPage }} 页…
          </p>
          <p
            v-else-if="pageLoadError"
            class="offline-reader-empty"
            role="alert"
          >
            无法加载这一页的数据，请先将压缩包完整解压到同一文件夹后再打开。
          </p>
          <p
            v-else-if="rows.length === 0"
            class="offline-reader-empty"
          >
            本次导出范围内没有聊天记录。
          </p>
          <div
            v-for="row in rows"
            v-else
            :id="row.record.dom_id"
            :key="row.message.id"
            class="export-doc-row"
            :data-message-id="row.message.id"
          >
            <div
              v-if="row.dateLabel !== null"
              class="date-chip"
            >
              {{ row.dateLabel }}
            </div>
            <MessageTypeRenderer
              :message="row.message"
              :reply-preview="row.record.reply_preview"
              :highlighted="highlightedMessageId === row.message.id"
              :highlight-query="highlightedMessageId === row.message.id ? highlightQuery : undefined"
              :load-attachment="undefined"
              :resolve-attachment="undefined"
              :attachment-url="assetUrlFor(row.record)"
              :attachment-path="assetPathFor(row.record)"
              :attachment-note="assetNoteFor(row.record)"
              :static-reply-note="row.record.reply_missing ? '原消息未包含在本次导出' : null"
              :show-sender-name="true"
              :counterpart-name="currentConv?.is_group ? null : currentConv?.name ?? null"
              :member-name="memberName"
              :zoom="activeZoom"
              :sticker-fetch-available="false"
              :eager-media="false"
              @jump-to-reply="handleJumpToReply(row.record)"
              @open-record="openMergedForward(row.record)"
              @open-media="openLightbox($event)"
              @open-zoom="activeZoom = $event"
              @close-zoom="activeZoom = null"
              @media-error="unzipHintVisible = true"
            />
          </div>
        </div>
      </div>

      <footer
        v-if="(currentConv?.pages ?? 0) > 1"
        id="reader-pager"
        class="offline-reader-pager"
      >
        <button
          id="page-prev"
          class="offline-pill-btn"
          type="button"
          :disabled="currentPage <= 1"
          @click="showPage(currentConvIdx, currentPage - 1)"
        >
          上一页
        </button>
        <div class="offline-pager-label">
          <span>第</span>
          <OfflineMenuSelect
            id="page-select"
            :model-value="String(currentPage)"
            :options="pageOptions"
            label="选择页码"
            placement="up"
            trigger-class="offline-page-select"
            @update:model-value="onSelectPage"
          />
          <span>/ <span id="page-total">{{ currentConv?.pages ?? 1 }}</span> 页</span>
        </div>
        <button
          id="page-next"
          class="offline-pill-btn"
          type="button"
          :disabled="currentPage >= (currentConv?.pages ?? 1)"
          @click="showPage(currentConvIdx, currentPage + 1)"
        >
          下一页
        </button>
      </footer>
    </main>
  </div>

  <OfflineMergedForwardDialog
    :open="activeRecordDialog !== null"
    :card="activeRecordDialog?.card ?? null"
    :attachments="activeRecordDialog?.attachments ?? []"
    :attachment-url="activeRecordDialog !== null ? assetUrlFor(activeRecordDialog.record) : undefined"
    @close="activeRecordDialog = null"
    @open-media="openLightbox($event, activeRecordDialog !== null ? [activeRecordDialog.record] : undefined)"
  />

  <OfflineLightbox
    :open="lightboxOpen"
    :items="lightboxItems"
    :index="lightboxIndex"
    @close="lightboxOpen = false"
    @update:index="lightboxIndex = $event"
  />

  <OfflinePrintRoot
    :active="printing"
    :title="headerTitle"
    :subtitle="headerSubtitle"
    :conversation="currentConv"
    :rows="printRows"
    :member-name="printMemberName"
  />
</template>
