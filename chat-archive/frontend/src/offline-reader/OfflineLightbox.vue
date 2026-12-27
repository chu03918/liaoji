<script setup lang="ts">
import { ChevronLeft, ChevronRight } from "@lucide/vue";
import { computed, toRef } from "vue";

import { useModalFocus } from "@/composables/useModalFocus";
import type { OfflineLightboxItem } from "./types";

const props = defineProps<{
  open: boolean;
  items: readonly OfflineLightboxItem[];
  index: number;
}>();

const emit = defineEmits<{
  close: [];
  "update:index": [value: number];
}>();

const openRef = toRef(props, "open");
const modal = useModalFocus(openRef, () => emit("close"));

const current = computed<OfflineLightboxItem | null>(() => props.items[props.index] ?? null);
const hasMultiple = computed(() => props.items.length > 1);

const step = (delta: number): void => {
  if (props.items.length <= 1) return;
  const next = (props.index + delta + props.items.length) % props.items.length;
  emit("update:index", next);
};

const onKeydown = (event: KeyboardEvent): void => {
  modal.onKeydown(event);
  if (event.key === "ArrowLeft") {
    event.preventDefault();
    step(-1);
  } else if (event.key === "ArrowRight") {
    event.preventDefault();
    step(1);
  }
};
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open && current !== null"
      id="lj-lightbox"
      class="offline-lightbox"
      role="dialog"
      aria-modal="true"
      aria-label="查看媒体"
      @click.self="emit('close')"
    >
      <div
        :ref="modal.container"
        class="offline-lightbox-stage"
        tabindex="-1"
        @keydown="onKeydown"
      >
        <video
          v-if="current.kind === 'video'"
          :key="current.url"
          class="offline-lightbox-media"
          :src="current.url"
          controls
          autoplay
          playsinline
        />
        <img
          v-else
          id="lj-lightbox-img"
          class="offline-lightbox-media"
          :src="current.url"
          :alt="current.label"
        >
        <div class="offline-lightbox-bar">
          <button
            v-if="hasMultiple"
            type="button"
            class="offline-lightbox-btn"
            @click="step(-1)"
          >
            <ChevronLeft
              :size="15"
              :stroke-width="1.8"
              aria-hidden="true"
            />
            <span>上一张</span>
          </button>
          <span
            v-if="hasMultiple"
            class="offline-lightbox-count"
          >
            {{ index + 1 }} / {{ items.length }}
          </span>
          <button
            v-if="hasMultiple"
            type="button"
            class="offline-lightbox-btn"
            @click="step(1)"
          >
            <span>下一张</span>
            <ChevronRight
              :size="15"
              :stroke-width="1.8"
              aria-hidden="true"
            />
          </button>
          <a
            id="lj-lightbox-open"
            class="media-viewer-download offline-lightbox-btn"
            :href="current.url"
            target="_blank"
            rel="noopener noreferrer"
          >
            在新窗口打开
          </a>
          <button
            id="lj-lightbox-close"
            type="button"
            class="offline-lightbox-btn"
            @click="emit('close')"
          >
            关闭
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>
