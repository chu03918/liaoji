<script setup lang="ts">
import { CircleHelp, Monitor, Smartphone, Tablet } from "@lucide/vue";

defineProps<{ kind: "mobile" | "tablet" | "desktop" | "unknown"; sync?: boolean }>();
</script>

<template>
  <span
    class="device-info-icon"
    :class="[`is-${kind}`, { 'is-sync': sync }]"
    aria-hidden="true"
  >
    <Smartphone
      v-if="kind === 'mobile'"
      :stroke-width="1.6"
      aria-hidden="true"
    />
    <Tablet
      v-else-if="kind === 'tablet'"
      :stroke-width="1.6"
      aria-hidden="true"
    />
    <Monitor
      v-else-if="kind === 'desktop'"
      :stroke-width="1.6"
      aria-hidden="true"
    />
    <CircleHelp
      v-else
      :stroke-width="1.6"
      aria-hidden="true"
    />
  </span>
</template>
