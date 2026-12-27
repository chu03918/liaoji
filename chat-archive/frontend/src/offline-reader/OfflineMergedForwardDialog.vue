<script setup lang="ts">
import { Check, ChevronLeft, Copy, X } from "@lucide/vue";
import { computed, ref, toRef, watch } from "vue";

import type { AttachmentSummary, MessageSummary } from "@/api/archiveApi";
import MergedForwardItems from "@/components/MergedForwardItems.vue";
import { useModalFocus } from "@/composables/useModalFocus";
import { mergedForwardCopyText, mergedForwardTitle } from "@/lib/mergedForward";
import { copyText } from "@/utils/clipboard";

type AppCard = NonNullable<MessageSummary["app_card"]>;

interface DrillLevel {
  readonly card: AppCard;
  readonly title: string;
}

const props = withDefaults(
  defineProps<{
    open: boolean;
    card: AppCard | null;
    attachments?: AttachmentSummary[];
    attachmentUrl?: ((attachmentId: string) => string | null) | undefined;
  }>(),
  {
    attachments: () => [],
    attachmentUrl: undefined,
  },
);

const emit = defineEmits<{
  close: [];
  "open-media": [attachmentId: string];
}>();

const stack = ref<DrillLevel[]>([]);
const scrollBody = ref<HTMLElement | null>(null);
const copyStatus = ref<string | null>(null);
const openRef = toRef(props, "open");

const currentCard = computed<AppCard | null>(() => stack.value.at(-1)?.card ?? props.card);
const currentTitle = computed(() => {
  const top = stack.value.at(-1);
  if (top !== undefined) return top.title;
  return props.card === null ? "聊天记录" : mergedForwardTitle(props.card);
});
const itemCountLabel = computed(() =>
  currentCard.value === null ? "" : `${String(currentCard.value.item_total)} 条内容`,
);

const goBack = (): void => {
  if (stack.value.length > 0) {
    stack.value = stack.value.slice(0, -1);
    return;
  }
  emit("close");
};

const modal = useModalFocus(openRef, goBack);

const openNestedRecord = (card: AppCard, title: string): void => {
  stack.value = [...stack.value, { card, title }];
  if (scrollBody.value !== null) scrollBody.value.scrollTop = 0;
};

const handleCopy = async (): Promise<void> => {
  if (currentCard.value === null) return;
  try {
    const ok = await copyText(mergedForwardCopyText(currentCard.value, currentTitle.value));
    copyStatus.value = ok ? "已复制" : "复制失败";
    if (ok) {
      window.setTimeout(() => {
        copyStatus.value = null;
      }, 1800);
    }
  } catch {
    copyStatus.value = "复制失败";
  }
};

watch(
  () => [props.open, props.card] as const,
  () => {
    stack.value = [];
    copyStatus.value = null;
  },
);
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open && currentCard !== null"
      :ref="modal.container"
      class="merged-forward-layer"
      role="dialog"
      aria-modal="true"
      aria-label="合并转发详情"
      @click.self="emit('close')"
      @keydown="modal.onKeydown"
    >
      <article class="merged-forward-viewer">
        <header class="merged-forward-viewer-head">
          <button
            :ref="modal.initial"
            type="button"
            class="merged-forward-back"
            :aria-label="stack.length === 0 ? '关闭聊天记录' : '返回上一层'"
            @click="goBack"
          >
            <ChevronLeft
              v-if="stack.length > 0"
              :size="20"
              :stroke-width="1.8"
              aria-hidden="true"
            />
            <X
              v-else
              :size="20"
              :stroke-width="1.8"
              aria-hidden="true"
            />
          </button>
          <div class="merged-forward-viewer-title">
            <strong data-feedback-mask="message-body">{{ currentTitle }}</strong>
            <small>合并转发 · 离线归档</small>
          </div>
          <button
            type="button"
            class="merged-forward-more"
            :aria-label="copyStatus === '已复制' ? '已复制摘要' : '复制摘要'"
            :title="copyStatus ?? '复制摘要'"
            @click="handleCopy"
          >
            <Check
              v-if="copyStatus === '已复制'"
              :size="18"
              :stroke-width="2"
              aria-hidden="true"
            />
            <Copy
              v-else
              :size="18"
              :stroke-width="1.8"
              aria-hidden="true"
            />
          </button>
        </header>

        <div
          ref="scrollBody"
          class="merged-forward-viewer-scroll"
        >
          <p class="merged-forward-count">
            {{ itemCountLabel }} · 保留原发送者与时间
          </p>
          <MergedForwardItems
            :card="currentCard"
            :attachments="attachments"
            :attachment-url="attachmentUrl"
            @open-media="emit('open-media', $event)"
            @open-record="openNestedRecord"
          />
          <p
            v-if="currentCard.items.length < currentCard.item_total"
            class="merged-forward-truncated merged-forward-viewer-truncated"
          >
            归档仅保留前 {{ currentCard.items.length }} 条，原记录共 {{ currentCard.item_total }} 条。
          </p>
        </div>
      </article>
    </div>
  </Teleport>
</template>
