<script setup lang="ts">
import { computed, ref, useId } from "vue";
import { Check, FileText, Globe, Image as ImageIcon, X } from "@lucide/vue";
import ButtonProgress from "@/components/ui/ButtonProgress.vue";

import type { BundleKind, BundlePlan } from "@/lib/exportDocument/bundle";
import type { ExportFormat } from "@/lib/exportDocument/format";
import { formatBytes } from "@/utils/format";

/**
 * 选导出成什么（PSU-2.169；PSU-2.179 起「HTML」换成「网页（压缩包）」；PSU-2.342 重构弹窗信息架构）。
 *
 * 三选一横向卡片 + 单行动态说明 + 统一收口附件概览与开关卡 + 右对齐双操作底栏：
 * 减少说明文字墙，让格式差异、附件体量与原图/视频开关一眼看清。
 */
const props = defineProps<{
  count: number;
  /** 这批里能带上的图片张数。 */
  imageCount: number;
  conversationName: string;
  format: ExportFormat;
  useOriginals: boolean;
  /** 压缩包的清单；格式不是压缩包时不用。 */
  plan: BundlePlan | null;
  includeVideos: boolean;
  /** 本机语音转成 mp3；远端原样是 wav（PSU-2.178 的 profile 差异）。 */
  voiceAsMp3: boolean;
  /** 导出过程中的那句进度，比如「正在取附件 3/9」。 */
  progress: string | null;
  busy: boolean;
  error?: string | null;
}>();

const emit = defineEmits<{
  "update:format": [format: ExportFormat];
  "update:use-originals": [value: boolean];
  "update:include-videos": [value: boolean];
  confirm: [];
  close: [];
}>();

/** 超过这么大加一句黄色提醒，但不拦（用户在原型上没有反对这条）。 */
const LARGE_BUNDLE_BYTES = 200 * 1024 * 1024;

const formatGroupRef = ref<HTMLElement | null>(null);
const bundleDescId = useId();
const markdownDescId = useId();
const imageDescId = useId();

interface FormatOption {
  id: ExportFormat;
  name: string;
  tag: string;
  descId: string;
  hint: string;
}

const FORMAT_OPTIONS: readonly FormatOption[] = [
  {
    id: "bundle",
    name: "网页压缩包",
    tag: "离线浏览",
    descId: bundleDescId,
    hint: "解压后双击网页就能看，支持看图、播音视频与打开文件，断网可用。",
  },
  {
    id: "markdown",
    name: "Markdown",
    tag: "AI / Obsidian",
    descId: markdownDescId,
    hint: "结构化纯文本，适合直接发给 AI 分析或存入 Obsidian 知识库。",
  },
  {
    id: "image",
    name: "图片长图",
    tag: "便于转发",
    descId: imageDescId,
    hint: "长图直出，超长会按消息空隙自动分段打包，聊天记录就地展开。",
  },
];

const FORMAT_ORDER: readonly ExportFormat[] = ["bundle", "markdown", "image"];
const needsBundlePlan = computed(
  () => props.format === "bundle" || props.format === "markdown",
);

const activeFormatHint = computed(
  () => FORMAT_OPTIONS.find((item) => item.id === props.format)?.hint ?? "",
);

const onFormatKeydown = (event: KeyboardEvent, current: ExportFormat): void => {
  if (props.busy) return;
  if (!["ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight"].includes(event.key)) return;
  event.preventDefault();
  const delta = event.key === "ArrowUp" || event.key === "ArrowLeft" ? -1 : 1;
  const nextIndex =
    (FORMAT_ORDER.indexOf(current) + delta + FORMAT_ORDER.length) % FORMAT_ORDER.length;
  const next = FORMAT_ORDER[nextIndex];
  if (next === undefined) return;
  emit("update:format", next);
  formatGroupRef.value?.querySelectorAll<HTMLButtonElement>(".export-format")[nextIndex]?.focus();
};

const originalsHint = computed(() =>
  props.imageCount === 0
    ? "这批消息里没有图片"
    : `共 ${String(props.imageCount)} 张图 · 默认缩略图更轻巧，开启将保留原图`,
);

const confirmLabel = computed(() => {
  if (props.format === "image") return "存为图片";
  if (props.format === "bundle") return "导出压缩包";
  return props.plan === null || props.plan.entries.length === 0
    ? "导出 Markdown"
    : "导出 Markdown 压缩包";
});

interface ContentRow {
  kind: BundleKind;
  label: string;
  size: string;
}

const UNIT: Record<BundleKind, [string, string]> = {
  image: ["张", "图片"],
  audio: ["条", "语音"],
  video: ["段", "视频"],
  file: ["个", "文件"],
};

/**
 * 一类的大小怎么说：全都知道＝「约 X」；有几条不知道＝「至少 X」；
 * 一条都不知道＝「大小未知」（远端的文件常常如此）——绝不写成「约 0 B」。
 */
const sizeWords = (bytes: number, unknown: number, included: number): string => {
  if (included === 0) return "都拿不到了";
  if (unknown >= included) return "大小未知";
  return unknown > 0 ? `至少 ${formatBytes(bytes)}` : `约 ${formatBytes(bytes)}`;
};

const rows = computed<ContentRow[]>(() => {
  const plan = props.plan;
  if (plan === null) return [];
  return (["image", "audio", "video", "file"] as const)
    .filter((kind) => plan.counts[kind] > 0)
    .map((kind) => {
      const [unit, word] = UNIT[kind];
      const suffix = kind === "audio" && props.voiceAsMp3 ? "（转成 mp3）" : "";
      const size =
        kind === "video" && !props.includeVideos
          ? (props.format === "markdown" ? "不包含" : "只留封面")
          : sizeWords(plan.bytes[kind], plan.unknownByKind[kind], plan.included[kind]);
      return { kind, label: `${word} ${String(plan.counts[kind])} ${unit}${suffix}`, size };
    });
});

const videoRow = computed(() => rows.value.find((row) => row.kind === "video") ?? null);

const showContents = computed(
  () => needsBundlePlan.value && props.plan !== null && rows.value.length > 0,
);

const totalLabel = computed(() => {
  const plan = props.plan;
  if (plan === null) return "";
  const size = formatBytes(plan.totalBytes);
  return plan.unknownSizes > 0 ? `至少 ${size}` : `约 ${size}`;
});

const unavailableNote = computed(() => {
  const plan = props.plan;
  if (plan === null) return null;
  const parts = (["image", "audio", "video", "file"] as const)
    .filter((kind) => plan.unavailable[kind] > 0)
    .map((kind) => `${String(plan.unavailable[kind])} ${UNIT[kind][0]}${UNIT[kind][1]}`);
  return parts.length === 0
    ? null
    : props.format === "markdown"
      ? `${parts.join("、")}本机和微信里都已经没有了，Markdown 里会标成「未能获取」。`
      : `${parts.join("、")}本机和微信里都已经没有了，网页里会标成「没能带上」。`;
});
</script>

<template>
  <section
    class="export-sheet"
    role="region"
    aria-label="选择导出格式"
  >
    <header class="export-sheet-head">
      <div class="export-sheet-heading">
        <strong>导出 {{ count }} 条</strong>
        <span
          class="export-sheet-conv"
          data-feedback-mask="conversation-name"
        >{{ conversationName }}</span>
      </div>
      <button
        type="button"
        class="export-sheet-close"
        aria-label="取消导出"
        :disabled="busy"
        @click="emit('close')"
      >
        <X :size="18" :stroke-width="1.8" aria-hidden="true" />
      </button>
    </header>

    <div
      ref="formatGroupRef"
      class="export-sheet-formats"
      role="group"
      aria-label="导出格式"
    >
      <button
        v-for="option in FORMAT_OPTIONS"
        :key="option.id"
        type="button"
        class="export-format"
        :class="{ 'is-on': format === option.id }"
        :disabled="busy"
        :aria-pressed="format === option.id"
        :aria-describedby="option.descId"
        @click="emit('update:format', option.id)"
        @keydown="onFormatKeydown($event, option.id)"
      >
        <span class="export-format-top">
          <span class="export-format-icon" aria-hidden="true">
            <Globe v-if="option.id === 'bundle'" :size="17" :stroke-width="1.8" />
            <FileText v-else-if="option.id === 'markdown'" :size="17" :stroke-width="1.8" />
            <ImageIcon v-else :size="17" :stroke-width="1.8" />
          </span>
          <span v-if="format === option.id" class="export-format-check" aria-hidden="true">
            <Check :size="13" :stroke-width="2.4" />
          </span>
        </span>
        <span class="export-format-copy">
          <span class="export-format-name">{{ option.name }}</span>
          <span class="export-format-tag">{{ option.tag }}</span>
        </span>
        <span :id="option.descId" class="export-sr-only">{{ option.hint }}</span>
      </button>
    </div>

    <div class="export-format-hint" aria-live="polite">
      {{ activeFormatHint }}
    </div>

    <div class="export-options-card">
      <div v-if="showContents" class="export-contents" aria-label="压缩包里会有什么">
        <div class="export-contents-summary">
          <div class="export-contents-chips">
            <span v-for="row in rows" :key="row.kind" class="export-content-chip export-contents-row">
              <span>{{ row.label }}</span>
              <span class="export-content-chip-size">{{ row.size }}</span>
            </span>
          </div>
          <div class="export-contents-total">
            <span>预计</span>
            <strong>{{ totalLabel }}</strong>
          </div>
        </div>
        <div v-if="videoRow !== null" class="export-option-row">
          <span class="export-option-copy">
            <strong>包含视频</strong>
            <small>{{ videoRow.label }} · {{ videoRow.size }}</small>
          </span>
          <button
            type="button"
            role="switch"
            class="export-switch"
            :class="{ 'is-on': includeVideos }"
            :aria-checked="includeVideos"
            :disabled="busy"
            aria-label="带上视频"
            @click="emit('update:include-videos', !includeVideos)"
          />
        </div>
      </div>

      <div class="export-option-row" :class="{ 'has-divider': showContents }">
        <span class="export-option-copy">
          <strong>用原图</strong>
          <small>{{ originalsHint }}</small>
        </span>
        <button
          type="button"
          role="switch"
          class="export-switch"
          :class="{ 'is-on': useOriginals }"
          :aria-checked="useOriginals"
          :disabled="busy || imageCount === 0"
          aria-label="用原图"
          @click="emit('update:use-originals', !useOriginals)"
        />
      </div>
    </div>

    <template v-if="needsBundlePlan && plan !== null">
      <p v-if="plan.refetchCount > 0" class="export-sheet-warn">
        有 {{ plan.refetchCount }} 个附件本机已经清掉了。导出时会先去微信的文件里重新取，要多花一点时间。
      </p>
      <p v-if="unavailableNote !== null" class="export-sheet-warn">
        {{ unavailableNote }}
      </p>
      <p v-if="plan.totalBytes > LARGE_BUNDLE_BYTES" class="export-sheet-warn">
        压缩包比较大（{{ totalLabel }}），打包要一会儿；不需要视频的话可以把「包含视频」关掉。
      </p>
    </template>

    <p v-if="error" class="export-sheet-error" role="alert">
      {{ error }}
    </p>

    <footer class="export-sheet-actions">
      <button
        type="button"
        class="export-sheet-cancel"
        :disabled="busy"
        @click="emit('close')"
      >
        取消
      </button>
      <button
        type="button"
        class="export-sheet-go"
        :disabled="busy"
        :aria-busy="busy"
        :aria-label="busy ? (progress ?? '正在生成导出') : undefined"
        @click="emit('confirm')"
      >
        <ButtonProgress :busy="busy">
          {{ confirmLabel }}
        </ButtonProgress>
      </button>
    </footer>
  </section>
</template>

<style scoped>
/* 与分享面板同一个取法：底色贴满，内容收在中间 560px 一列。 */
.export-sheet {
  padding: 20px max(20px, calc((100% - 560px) / 2));
  border-top: 1px solid var(--rule-soft);
  background: var(--surface);
}

.export-sheet-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.export-sheet-heading {
  display: flex;
  min-width: 0;
  flex: 1;
  align-items: baseline;
  gap: 8px;
}

.export-sheet-heading strong {
  flex-shrink: 0;
  color: var(--ink-strong);
  font-size: 16px;
  font-weight: 600;
}

.export-sheet-conv {
  min-width: 0;
  overflow: hidden;
  color: var(--ink-soft);
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.export-sheet-close {
  display: grid;
  width: 36px;
  height: 36px;
  flex: none;
  padding: 0;
  border: 0;
  border-radius: var(--radius-btn);
  background: transparent;
  color: var(--ink-soft);
  cursor: pointer;
  place-items: center;
  transition: background-color 140ms ease, color 140ms ease;
}

.export-sheet-close:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.export-sheet-close:disabled { cursor: not-allowed; opacity: 0.48; }
.export-sheet-close:hover:not(:disabled) { background: var(--hover-tint); color: var(--ink-strong); }

.export-sheet-formats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.export-format {
  display: flex;
  min-width: 0;
  flex-direction: column;
  align-items: flex-start;
  gap: 10px;
  padding: 12px;
  border: 1.5px solid var(--rule-soft);
  border-radius: var(--radius-card);
  background: var(--surface-pop);
  color: var(--ink);
  cursor: pointer;
  font: inherit;
  text-align: left;
  transition: border-color 140ms ease, background-color 140ms ease;
}

.export-format:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.export-format:disabled { cursor: not-allowed; opacity: 0.58; }
.export-format.is-on { border-color: var(--accent-solid); background: var(--safe-bg); }
.export-format:hover:not(:disabled, .is-on) { border-color: var(--rule-strong); }

.export-format-top {
  display: flex;
  width: 100%;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.export-format-icon {
  display: grid;
  width: 32px;
  height: 32px;
  border-radius: var(--radius-btn);
  background: var(--surface-sunken);
  color: var(--ink-soft);
  place-items: center;
}

.export-format.is-on .export-format-icon { background: var(--accent-solid); color: var(--on-accent); }

.export-format-check {
  display: grid;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--accent-solid);
  color: var(--on-accent);
  place-items: center;
}

.export-format-copy,
.export-option-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
}

.export-option-copy { flex: 1; }

.export-format-name {
  display: block;
  color: var(--ink-strong);
  font-size: 14px;
  font-weight: 600;
  line-height: 1.3;
}

.export-format.is-on .export-format-name { color: var(--accent-ink); }

.export-format-tag,
.export-option-copy small { color: var(--ink-soft); font-size: 12px; line-height: 1.35; }

.export-sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

.export-format-hint { margin-top: 8px; color: var(--ink-soft); font-size: 12.5px; line-height: 1.45; }

.export-options-card {
  margin-top: 12px;
  border: 1px solid var(--rule-soft);
  border-radius: var(--radius-card);
  background: var(--surface-pop);
  overflow: hidden;
}

.export-contents-summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  padding: 11px 13px;
  background: var(--surface-sunken);
}

.export-contents-chips { display: flex; min-width: 0; flex: 1; flex-wrap: wrap; gap: 6px; }

.export-content-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px;
  border: 1px solid var(--rule-soft);
  border-radius: var(--radius-pill);
  background: var(--surface-pop);
  color: var(--ink);
  font-size: 12px;
  line-height: 1.35;
}

.export-content-chip-size { color: var(--ink-soft); font-variant-numeric: tabular-nums; }

.export-contents-total { display: flex; flex: none; align-items: baseline; gap: 4px; white-space: nowrap; }

.export-contents-total span { color: var(--ink-soft); font-size: 12px; }

.export-contents-total strong { color: var(--ink-strong); font-size: 13.5px; font-variant-numeric: tabular-nums; }

.export-option-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 13px;
}

.export-contents .export-option-row,
.export-option-row.has-divider { border-top: 1px solid var(--rule-soft); }

.export-option-copy strong { color: var(--ink-strong); font-size: 13.5px; font-weight: 500; line-height: 1.35; }

.export-switch {
  position: relative;
  width: 44px;
  height: 36px;
  flex: none;
  padding: 0;
  border: 0;
  border-radius: var(--radius-pill);
  background: transparent;
  cursor: pointer;
}

.export-switch::before {
  position: absolute;
  top: 7px;
  right: 2px;
  left: 2px;
  height: 22px;
  border: 1px solid var(--rule);
  border-radius: var(--radius-pill);
  background: var(--track);
  content: "";
  transition: background-color 0.15s, border-color 0.15s;
}

.export-switch::after {
  position: absolute;
  top: 10px;
  left: 5px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: var(--on-accent);
  box-shadow: var(--shadow-sm);
  content: "";
  transition: transform 0.15s;
}

.export-switch.is-on::before { border-color: var(--accent-solid); background: var(--accent-solid); }

.export-switch.is-on::after { transform: translateX(18px); }

.export-switch:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.export-switch:disabled { cursor: not-allowed; opacity: 0.42; }

.export-switch:disabled::before { border-style: dashed; background: var(--surface-sunken); }

.export-sheet-warn {
  margin: 10px 0 0;
  padding: 8px 11px;
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-btn);
  background: var(--warn-bg);
  color: var(--warn);
  font-size: 12.5px;
  line-height: 1.45;
}

.export-sheet-error { margin: 10px 0 0; color: var(--danger); font-size: 13px; }

.export-sheet-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 16px;
}

.export-sheet-cancel {
  min-height: 40px;
  padding: 0 16px;
  border: 1px solid var(--rule);
  border-radius: var(--radius-btn);
  background: var(--surface-pop);
  color: var(--ink);
  cursor: pointer;
  font: inherit;
  font-size: 14px;
  font-weight: 500;
  transition: background-color 140ms ease, border-color 140ms ease;
}

.export-sheet-cancel:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.export-sheet-cancel:disabled { cursor: not-allowed; opacity: 0.48; }
.export-sheet-cancel:hover:not(:disabled) { border-color: var(--rule-strong); background: var(--hover-tint); }

.export-sheet-go {
  min-width: 148px;
  min-height: 40px;
  padding: 0 20px;
  border: 0;
  border-radius: var(--radius-btn);
  background: var(--accent-solid);
  color: var(--on-accent);
  cursor: pointer;
  font: inherit;
  font-size: 14px;
  font-weight: 600;
  transition: opacity 140ms ease, filter 140ms ease;
}

.export-sheet-go:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.export-sheet-go:disabled { cursor: progress; opacity: 0.6; }
.export-sheet-go:hover:not(:disabled) { filter: brightness(1.04); }

@media (max-width: 520px) {
  .export-sheet { padding: 16px 14px 18px; }
  .export-sheet-formats { grid-template-columns: 1fr; gap: 8px; }
  .export-format { flex-direction: row; align-items: center; padding: 10px 12px; }
  .export-format-top { width: auto; }
  .export-format-copy { flex: 1; }
  .export-format-check { display: none; }
  .export-contents-summary { flex-direction: column; align-items: flex-start; }
  .export-sheet-actions { margin-top: 14px; }
  .export-sheet-go { flex: 1; }
}

@media (prefers-reduced-motion: reduce) {
  .export-format,
  .export-sheet-close,
  .export-switch::before,
  .export-switch::after { transition: none; }
}
</style>
