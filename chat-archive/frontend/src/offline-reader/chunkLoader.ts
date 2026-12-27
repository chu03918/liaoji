import type {
  OfflineConversationMeta,
  OfflineExportGlobals,
  OfflineExportMeta,
  OfflineMessageRecord,
  OfflineSearchEntry,
} from "./types";

const globals = (): OfflineExportGlobals => window as unknown as OfflineExportGlobals;

/**
 * 串行化动态 `<script>` 加载队列：不同页或检索分片复写同一全局槽位
 * （`__LJ_PAGE__` / `__LJ_SEARCH_CHUNK__`），串行加载确保零竞态且 100% 兼容 `file://`。
 */
let scriptQueue: Promise<void> = Promise.resolve();

const loadScriptChunk = <T>(src: string, pick: () => T | undefined): Promise<T> => {
  const run = (): Promise<T> =>
    new Promise<T>((resolve, reject) => {
      const script = document.createElement("script");
      script.src = src;
      script.async = false;
      script.onload = () => {
        script.remove();
        const value = pick();
        if (value === undefined) {
          reject(new Error(`Empty offline chunk: ${src}`));
          return;
        }
        resolve(value);
      };
      script.onerror = () => {
        script.remove();
        reject(new Error(`Failed to load offline chunk: ${src}`));
      };
      document.head.appendChild(script);
    });

  const next = scriptQueue.then(run, run);
  scriptQueue = next.then(
    () => undefined,
    () => undefined,
  );
  return next;
};

export interface OfflineLoadPageOptions {
  readonly cache?: boolean | undefined;
}

export interface OfflineChunkStore {
  readonly loadPage: (
    conv: OfflineConversationMeta,
    page: number,
    options?: OfflineLoadPageOptions,
  ) => Promise<readonly OfflineMessageRecord[]>;
  readonly loadSearchAll: () => Promise<readonly OfflineSearchEntry[]>;
}

const MAX_CACHED_PAGES = 12;

export const createOfflineChunkStore = (
  meta: OfflineExportMeta,
  initialPage: readonly OfflineMessageRecord[] | undefined,
  onUnzipHint: () => void,
): OfflineChunkStore => {
  const pageCache = new Map<string, readonly OfflineMessageRecord[]>();
  const firstConv = meta.conversations[0];
  const pinnedInitialKey = firstConv !== undefined ? `${firstConv.stem}:1` : null;
  if (pinnedInitialKey !== null && initialPage !== undefined) {
    pageCache.set(pinnedInitialKey, initialPage);
  }

  let searchAll: readonly OfflineSearchEntry[] | null =
    Array.isArray(meta.inlineSearch) ? meta.inlineSearch : null;
  let pendingSearchPromise: Promise<readonly OfflineSearchEntry[]> | null = null;

  const rememberPage = (key: string, records: readonly OfflineMessageRecord[]): void => {
    pageCache.delete(key);
    pageCache.set(key, records);
    while (pageCache.size > MAX_CACHED_PAGES) {
      let evicted = false;
      for (const candidate of pageCache.keys()) {
        if (candidate === pinnedInitialKey || candidate === key) continue;
        pageCache.delete(candidate);
        evicted = true;
        break;
      }
      if (!evicted) break;
    }
  };

  const loadPage = async (
    conv: OfflineConversationMeta,
    page: number,
    options?: OfflineLoadPageOptions,
  ): Promise<readonly OfflineMessageRecord[]> => {
    const key = `${conv.stem}:${String(page)}`;
    const cached = pageCache.get(key);
    if (cached !== undefined) {
      // Touch LRU order when normal browsing hits cache.
      if (options?.cache !== false) rememberPage(key, cached);
      return cached;
    }
    try {
      const records = await loadScriptChunk<readonly OfflineMessageRecord[]>(
        `data/pages/${conv.stem}-${String(page)}.js`,
        () => {
          const g = globals();
          const val = g.__LJ_PAGE__;
          g.__LJ_PAGE__ = undefined;
          return val;
        },
      );
      if (options?.cache !== false) {
        rememberPage(key, records);
      }
      return records;
    } catch (error) {
      onUnzipHint();
      throw error;
    }
  };

  const loadSearchAll = async (): Promise<readonly OfflineSearchEntry[]> => {
    if (searchAll !== null) return searchAll;
    if (pendingSearchPromise !== null) return pendingSearchPromise;
    pendingSearchPromise = (async (): Promise<readonly OfflineSearchEntry[]> => {
      const merged: OfflineSearchEntry[] = [];
      for (let part = 0; part < meta.searchParts; part += 1) {
        try {
          const chunk = await loadScriptChunk<readonly OfflineSearchEntry[]>(
            `data/search/${String(part)}.js`,
            () => {
              const g = globals();
              const val = g.__LJ_SEARCH_CHUNK__;
              g.__LJ_SEARCH_CHUNK__ = undefined;
              return val;
            },
          );
          for (const item of chunk) merged.push(item);
        } catch (error) {
          onUnzipHint();
          throw error;
        }
      }
      searchAll = merged;
      return merged;
    })();
    try {
      return await pendingSearchPromise;
    } finally {
      pendingSearchPromise = null;
    }
  };

  return { loadPage, loadSearchAll };
};

export interface SnippetPart {
  readonly text: string;
  readonly hit: boolean;
}

export const buildSnippetParts = (raw: string, query: string): SnippetPart[] => {
  const clean = raw.replace(/\s+/g, " ").trim();
  const needle = query.toLowerCase();
  const idx = clean.toLowerCase().indexOf(needle);
  if (idx < 0 || needle === "") {
    return [{ text: clean.slice(0, 120), hit: false }];
  }
  const start = Math.max(0, idx - 24);
  const end = Math.min(clean.length, idx + needle.length + 44);
  const parts: SnippetPart[] = [];
  const prefix = (start > 0 ? "…" : "") + clean.slice(start, idx);
  if (prefix !== "") parts.push({ text: prefix, hit: false });
  parts.push({ text: clean.slice(idx, idx + needle.length), hit: true });
  const suffix = clean.slice(idx + needle.length, end) + (end < clean.length ? "…" : "");
  if (suffix !== "") parts.push({ text: suffix, hit: false });
  return parts;
};

export const formatOfflineDate = (ts: number, withTime = false): string => {
  if (!Number.isFinite(ts) || ts <= 0) return "";
  const shifted = new Date(ts * 1000 + 8 * 3600 * 1000);
  const y = shifted.getUTCFullYear();
  const m = String(shifted.getUTCMonth() + 1).padStart(2, "0");
  const d = String(shifted.getUTCDate()).padStart(2, "0");
  if (!withTime) return `${String(y)}-${m}-${d}`;
  const hh = String(shifted.getUTCHours()).padStart(2, "0");
  const mm = String(shifted.getUTCMinutes()).padStart(2, "0");
  return `${String(y)}-${m}-${d} ${hh}:${mm}`;
};
