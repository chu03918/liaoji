<script setup lang="ts">
import MessageTypeRenderer from "@/components/MessageTypeRenderer.vue";
import type { OfflineConversationMeta, OfflineDisplayRow, OfflineMessageRecord } from "./types";

defineProps<{
  active: boolean;
  title: string;
  subtitle: string;
  conversation: OfflineConversationMeta | null;
  rows: readonly OfflineDisplayRow[];
  memberName: (uid: string) => string | null;
}>();

const assetUrlFor = (record: OfflineMessageRecord) => (attachmentId: string): string | null =>
  record.assets[attachmentId]?.url ?? null;

const assetPathFor = (record: OfflineMessageRecord) => (attachmentId: string): string | null =>
  record.assets[attachmentId]?.path ?? null;

const assetNoteFor = (record: OfflineMessageRecord) => (attachmentId: string): string | null =>
  record.assets[attachmentId]?.note ?? null;
</script>

<template>
  <div
    id="lj-print-root"
    class="lj-print-root"
    :aria-hidden="!active"
  >
    <template v-if="active && conversation !== null">
      <div class="lj-print-header">
        <h1>{{ title }}</h1>
        <p>{{ subtitle }}</p>
      </div>
      <div class="export-doc-body">
        <div
          v-for="row in rows"
          :key="row.message.id"
          class="export-doc-row"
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
            :highlighted="false"
            :load-attachment="undefined"
            :resolve-attachment="undefined"
            :attachment-url="assetUrlFor(row.record)"
            :attachment-path="assetPathFor(row.record)"
            :attachment-note="assetNoteFor(row.record)"
            :static-reply-note="row.record.reply_missing ? '原消息未包含在本次导出' : null"
            :show-sender-name="true"
            :counterpart-name="conversation.is_group ? null : conversation.name"
            :member-name="memberName"
            :sticker-fetch-available="false"
            :eager-media="true"
            inline-record-mode="expanded"
          />
        </div>
      </div>
    </template>
  </div>
</template>
