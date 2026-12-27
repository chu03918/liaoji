import type { RenderMessage, ReplyPreview } from "@/lib/transcript";

export interface OfflineConversationMeta {
  readonly idx: number;
  readonly stem: string;
  readonly name: string;
  readonly is_group: boolean;
  readonly pages: number;
  readonly count: number;
  readonly first_at: number;
  readonly last_at: number;
}

export interface OfflineReplyJump {
  readonly conv_idx: number;
  readonly page: number;
  readonly dom_id: string;
}

export interface OfflineAttachmentAsset {
  readonly url: string | null;
  readonly path: string | null;
  readonly note: string | null;
}

export interface OfflineMessageRecord {
  readonly dom_id: string;
  readonly message: RenderMessage;
  readonly reply_preview: ReplyPreview | null;
  readonly reply_jump: OfflineReplyJump | null;
  readonly reply_missing: boolean;
  readonly assets: Readonly<Record<string, OfflineAttachmentAsset>>;
}

export type OfflineSearchEntry = readonly [
  convIdx: number,
  page: number,
  domId: string,
  sender: string,
  text: string,
  timestamp: number,
];

export interface OfflineExportMeta {
  readonly schema: "offline-html.v3";
  readonly title: string;
  readonly defaultTheme?: string;
  readonly pageSize: number;
  readonly totalMessages: number;
  readonly searchParts: number;
  readonly conversations: readonly OfflineConversationMeta[];
  readonly inlineSearch?: readonly OfflineSearchEntry[] | null;
}

export interface OfflineLightboxItem {
  readonly id: string;
  readonly kind: "image" | "video" | "emoji";
  readonly url: string;
  readonly label: string;
}

export interface OfflineDisplayRow {
  readonly message: RenderMessage;
  readonly dateLabel: string | null;
  readonly record: OfflineMessageRecord;
}

export interface OfflineExportGlobals {
  __LJ_EXPORT__?: OfflineExportMeta | undefined;
  __LJ_INITIAL_PAGE__?: readonly OfflineMessageRecord[] | undefined;
  __LJ_PAGE__?: readonly OfflineMessageRecord[] | undefined;
  __LJ_SEARCH_CHUNK__?: readonly OfflineSearchEntry[] | undefined;
}
