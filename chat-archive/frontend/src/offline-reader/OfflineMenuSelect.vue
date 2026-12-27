<script setup lang="ts">
import { Check, ChevronDown } from "@lucide/vue";
import { computed, onBeforeUnmount, onMounted, ref } from "vue";

export interface OfflineSelectOption {
  readonly value: string;
  readonly label: string;
}

const props = withDefaults(
  defineProps<{
    id?: string | undefined;
    modelValue: string;
    options: readonly OfflineSelectOption[];
    label: string;
    placement?: "down" | "up" | undefined;
    triggerClass?: string | undefined;
  }>(),
  {
    id: undefined,
    placement: "down",
    triggerClass: "",
  },
);

const emit = defineEmits<{
  "update:modelValue": [value: string];
}>();

const rootRef = ref<HTMLElement | null>(null);
const triggerRef = ref<HTMLButtonElement | null>(null);
const open = ref(false);

const activeLabel = computed(
  () => props.options.find((opt) => opt.value === props.modelValue)?.label ?? props.modelValue,
);

const choose = (value: string): void => {
  open.value = false;
  if (value !== props.modelValue) {
    emit("update:modelValue", value);
  }
  triggerRef.value?.focus();
};

const stepSelection = (delta: number): void => {
  if (props.options.length === 0) return;
  const idx = props.options.findIndex((opt) => opt.value === props.modelValue);
  const current = idx < 0 ? 0 : idx;
  const next = Math.max(0, Math.min(props.options.length - 1, current + delta));
  const picked = props.options[next];
  if (picked !== undefined && picked.value !== props.modelValue) {
    emit("update:modelValue", picked.value);
  }
};

const onTriggerKeydown = (event: KeyboardEvent): void => {
  if (event.key === "Escape" && open.value) {
    event.preventDefault();
    open.value = false;
  } else if (event.key === "ArrowDown") {
    event.preventDefault();
    if (!open.value) {
      open.value = true;
    } else {
      stepSelection(1);
    }
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    if (!open.value) {
      open.value = true;
    } else {
      stepSelection(-1);
    }
  }
};

const onDocumentPointerDown = (event: PointerEvent): void => {
  if (!open.value) return;
  const target = event.target;
  if (target instanceof Node && rootRef.value !== null && !rootRef.value.contains(target)) {
    open.value = false;
  }
};

const onDocumentKeydown = (event: KeyboardEvent): void => {
  if (event.key === "Escape" && open.value) {
    open.value = false;
    triggerRef.value?.focus();
  }
};

onMounted(() => {
  document.addEventListener("pointerdown", onDocumentPointerDown);
  document.addEventListener("keydown", onDocumentKeydown);
});

onBeforeUnmount(() => {
  document.removeEventListener("pointerdown", onDocumentPointerDown);
  document.removeEventListener("keydown", onDocumentKeydown);
});
</script>

<template>
  <div
    ref="rootRef"
    class="offline-menu-select"
    :class="{ 'is-open': open, 'is-up': placement === 'up' }"
  >
    <button
      :id="id"
      ref="triggerRef"
      type="button"
      class="offline-menu-select-trigger"
      :class="triggerClass"
      role="combobox"
      aria-haspopup="listbox"
      :aria-expanded="open"
      :aria-label="label"
      @click="open = !open"
      @keydown="onTriggerKeydown"
    >
      <span class="offline-menu-select-label">{{ activeLabel }}</span>
      <ChevronDown
        class="offline-menu-select-caret"
        :size="14"
        :stroke-width="1.8"
        aria-hidden="true"
      />
    </button>
    <div
      v-if="open"
      class="offline-menu-select-list"
      role="listbox"
      :aria-label="label"
    >
      <button
        v-for="opt in options"
        :key="opt.value"
        type="button"
        role="option"
        class="offline-menu-select-option"
        :class="{ 'is-selected': opt.value === modelValue }"
        :aria-selected="opt.value === modelValue"
        :data-value="opt.value"
        @click="choose(opt.value)"
      >
        <span>{{ opt.label }}</span>
        <Check
          v-if="opt.value === modelValue"
          :size="14"
          :stroke-width="2"
          aria-hidden="true"
        />
      </button>
    </div>
  </div>
</template>
