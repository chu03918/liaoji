import { nextTick, onBeforeUnmount, onMounted, ref, shallowRef, type Ref } from "vue";

import { senderNameLookup } from "@/lib/transcript";
import type { OfflineChunkStore } from "./chunkLoader";
import { toOfflineDisplayRows } from "./offlineHelpers";
import type { OfflineConversationMeta, OfflineDisplayRow, OfflineMessageRecord } from "./types";

export const useOfflinePrint = (
  currentConv: Ref<OfflineConversationMeta | null>,
  chunkStore: OfflineChunkStore,
) => {
  const printing = ref(false);
  const printRows = shallowRef<OfflineDisplayRow[]>([]);
  const printMemberName = shallowRef<(uid: string) => string | null>(() => null);
  let printFallbackTimer: number | null = null;

  const cleanupPrint = (): void => {
    if (printFallbackTimer !== null) {
      window.clearTimeout(printFallbackTimer);
      printFallbackTimer = null;
    }
    document.body.classList.remove("is-printing");
    printing.value = false;
    printRows.value = [];
    printMemberName.value = () => null;
  };

  const handlePrint = async (): Promise<void> => {
    const conv = currentConv.value;
    if (conv === null || printing.value) return;
    if (
      conv.count > 3000 &&
      typeof window.confirm === "function" &&
      !window.confirm(
        `本会话共 ${conv.count.toLocaleString()} 条消息，展开打印会加载全部页面，可能需要较长时间。是否继续？`,
      )
    ) {
      return;
    }
    printing.value = true;
    try {
      const allRecords: OfflineMessageRecord[] = [];
      for (let page = 1; page <= Math.max(1, conv.pages); page += 1) {
        const pageRecs = await chunkStore.loadPage(conv, page, { cache: false });
        for (const rec of pageRecs) allRecords.push(rec);
      }
      printRows.value = toOfflineDisplayRows(allRecords);
      printMemberName.value = senderNameLookup(allRecords.map((rec) => rec.message));
      document.body.classList.add("is-printing");
      await nextTick();
      const images = [...document.querySelectorAll<HTMLImageElement>("#lj-print-root img")];
      await Promise.race([
        Promise.all(
          images.map((img) =>
            typeof img.decode === "function" ? img.decode().catch(() => undefined) : Promise.resolve(),
          ),
        ),
        new Promise<void>((resolve) => {
          window.setTimeout(resolve, 6000);
        }),
      ]);
      window.print();
      // 部分 WebView / 浏览器取消打印不派发 afterprint，兜底释放打印态与大数组内存。
      printFallbackTimer = window.setTimeout(() => {
        cleanupPrint();
      }, 30_000);
    } catch {
      cleanupPrint();
    }
  };

  onMounted(() => {
    window.addEventListener("afterprint", cleanupPrint);
  });

  onBeforeUnmount(() => {
    window.removeEventListener("afterprint", cleanupPrint);
    cleanupPrint();
  });

  return { printing, printRows, printMemberName, handlePrint };
};
