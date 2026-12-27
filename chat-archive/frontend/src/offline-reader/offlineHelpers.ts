import {
  DEFAULT_THEME_ID,
  isThemeId,
  type ThemeId,
} from "@/lib/theme";
import { buildTranscriptRows } from "@/lib/transcript";
import type {
  OfflineDisplayRow,
  OfflineExportMeta,
  OfflineLightboxItem,
  OfflineMessageRecord,
} from "./types";

export const OFFLINE_THEME_STORAGE_KEY = "liaoji:offline-reader-theme";

export const resolveInitialOfflineTheme = (meta: OfflineExportMeta): ThemeId => {
  try {
    const saved = window.localStorage.getItem(OFFLINE_THEME_STORAGE_KEY);
    if (isThemeId(saved)) return saved;
  } catch {
    // 隐私模式或受限 file:// 环境下回退导出默认主题
  }
  const fromMeta = meta.defaultTheme;
  return isThemeId(fromMeta) ? fromMeta : DEFAULT_THEME_ID;
};

export const toOfflineDisplayRows = (
  records: readonly OfflineMessageRecord[],
): OfflineDisplayRow[] => {
  const byId = new Map<string, OfflineMessageRecord>();
  for (const rec of records) byId.set(rec.message.id, rec);
  const out: OfflineDisplayRow[] = [];
  for (const row of buildTranscriptRows(records.map((rec) => rec.message))) {
    const rec = byId.get(row.message.id);
    if (rec !== undefined) out.push({ ...row, record: rec });
  }
  return out;
};

export const collectOfflineLightboxItems = (
  records: readonly OfflineMessageRecord[],
): OfflineLightboxItem[] => {
  const out: OfflineLightboxItem[] = [];
  for (const rec of records) {
    for (const att of rec.message.attachments) {
      if (att.kind !== "image" && att.kind !== "video" && att.kind !== "emoji") continue;
      const url = rec.assets[att.id]?.url ?? null;
      if (url === null) continue;
      out.push({
        id: att.id,
        kind: att.kind,
        url,
        label: att.file_name ?? (att.kind === "video" ? "视频" : "图片"),
      });
    }
  }
  return out;
};

export const prefersReducedMotion = (): boolean =>
  typeof window.matchMedia === "function" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;
