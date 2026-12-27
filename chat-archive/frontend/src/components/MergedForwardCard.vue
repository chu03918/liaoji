<script setup lang="ts">
import { computed } from "vue";
import { ChevronRight } from "@lucide/vue";
import type { MessageSummary } from "@/api/archiveApi";
import EmoticonText from "@/components/EmoticonText.vue";
import ExportRecordBlock from "@/components/ExportRecordBlock.vue";
import {
  mergedForwardItemSummary,
  mergedForwardTitle,
} from "@/lib/mergedForward";

type AppCard = NonNullable<MessageSummary["app_card"]>;
export type InlineRecordMode = "none" | "collapsible" | "expanded";

const props = withDefaults(
  defineProps<{
    card: AppCard;
    /**
     * 静态导出（多选 HTML / 长图 / 打印）时把明细收进本卡片内部就地折叠或展开，
     * 避免在气泡外再画一条重复的全宽明细条。
     */
    inlineMode?: InlineRecordMode;
  }>(),
  { inlineMode: "none" },
);
const emit = defineEmits<{ open: [] }>();

const titleText = computed(() => mergedForwardTitle(props.card));
const footerCountLabel = computed(() =>
  props.card.item_total > 0 ? `聊天记录 · 共 ${String(props.card.item_total)} 条` : "聊天记录",
);
</script>

<template>
  <button
    v-if="inlineMode === 'none'"
    class="merged-forward-card"
    type="button"
    aria-label="打开合并转发聊天记录"
    @click="emit('open')"
  >
    <strong
      data-feedback-mask="message-body"
      class="merged-forward-title"
    >{{ titleText }}</strong>
    <ol
      data-feedback-mask="message-body"
      class="merged-forward-preview"
    >
      <li
        v-for="(item, index) in props.card.items.slice(0, 3)"
        :key="`${String(index)}:${item.kind}`"
      >
        <EmoticonText :text="mergedForwardItemSummary(item)" />
      </li>
    </ol>
    <small
      v-if="props.card.truncated"
      class="merged-forward-truncated"
    >
      部分内容未完整保存
    </small>
    <span class="merged-forward-footer">
      <span>聊天记录</span>
      <ChevronRight
        :size="16"
        :stroke-width="1.8"
        aria-hidden="true"
      />
    </span>
  </button>

  <details
    v-else-if="inlineMode === 'collapsible'"
    class="merged-forward-card is-inline-details"
  >
    <summary class="merged-forward-summary">
      <strong
        data-feedback-mask="message-body"
        class="merged-forward-title"
      >{{ titleText }}</strong>
      <ol
        data-feedback-mask="message-body"
        class="merged-forward-preview"
      >
        <li
          v-for="(item, index) in props.card.items.slice(0, 3)"
          :key="`${String(index)}:${item.kind}`"
        >
          <EmoticonText :text="mergedForwardItemSummary(item)" />
        </li>
      </ol>
      <small
        v-if="props.card.truncated"
        class="merged-forward-truncated"
      >
        部分内容未完整保存
      </small>
      <span class="merged-forward-footer">
        <span>{{ footerCountLabel }}</span>
        <ChevronRight
          class="merged-forward-chevron"
          :size="16"
          :stroke-width="1.8"
          aria-hidden="true"
        />
      </span>
    </summary>
    <div class="merged-forward-inline-body">
      <template
        v-for="(item, index) in props.card.items"
        :key="`${String(index)}:${item.kind}`"
      >
        <ExportRecordBlock
          v-if="item.nested !== null"
          :card="item.nested"
          :expanded="false"
          :depth="0"
        />
        <div
          v-else
          class="merged-forward-inline-entry"
        >
          <p
            data-feedback-mask="message-body"
            class="merged-forward-inline-line"
          >
            <EmoticonText :text="mergedForwardItemSummary(item)" />
          </p>
          <p
            v-if="item.reply?.subtitle"
            data-feedback-mask="message-body"
            class="merged-forward-inline-reply"
          >
            引用：<EmoticonText :text="item.reply.subtitle" />
          </p>
        </div>
      </template>
      <p
        v-if="props.card.items.length < props.card.item_total"
        class="merged-forward-inline-more"
      >
        档案里只留下了前 {{ props.card.items.length }} 条，原记录共 {{ props.card.item_total }} 条
      </p>
      <p
        v-else-if="props.card.items.length === 0"
        class="merged-forward-inline-more"
      >
        档案里没有留下这份记录的条目
      </p>
    </div>
  </details>

  <div
    v-else
    class="merged-forward-card is-inline-expanded"
  >
    <strong
      data-feedback-mask="message-body"
      class="merged-forward-title"
    >{{ titleText }}</strong>
    <div class="merged-forward-inline-body is-expanded">
      <template
        v-for="(item, index) in props.card.items"
        :key="`${String(index)}:${item.kind}`"
      >
        <ExportRecordBlock
          v-if="item.nested !== null"
          :card="item.nested"
          :expanded="true"
          :depth="0"
        />
        <div
          v-else
          class="merged-forward-inline-entry"
        >
          <p
            data-feedback-mask="message-body"
            class="merged-forward-inline-line"
          >
            <EmoticonText :text="mergedForwardItemSummary(item)" />
          </p>
          <p
            v-if="item.reply?.subtitle"
            data-feedback-mask="message-body"
            class="merged-forward-inline-reply"
          >
            引用：<EmoticonText :text="item.reply.subtitle" />
          </p>
        </div>
      </template>
      <p
        v-if="props.card.items.length < props.card.item_total"
        class="merged-forward-inline-more"
      >
        档案里只留下了前 {{ props.card.items.length }} 条，原记录共 {{ props.card.item_total }} 条
      </p>
      <p
        v-else-if="props.card.items.length === 0"
        class="merged-forward-inline-more"
      >
        档案里没有留下这份记录的条目
      </p>
    </div>
    <small
      v-if="props.card.truncated"
      class="merged-forward-truncated"
    >
      部分内容未完整保存
    </small>
    <span class="merged-forward-footer is-static">
      <span>{{ footerCountLabel }}</span>
    </span>
  </div>
</template>
