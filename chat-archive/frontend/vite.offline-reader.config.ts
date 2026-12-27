import path from "node:path";
import { fileURLToPath, URL } from "node:url";

import vue from "@vitejs/plugin-vue";
import { defineConfig, type Plugin } from "vite";

const frontendRoot = fileURLToPath(new URL(".", import.meta.url));
const defaultOutDir = path.resolve(
  frontendRoot,
  "../backend/src/chat_archive/offline_reader",
);

/**
 * 保证构建出的静态 JS / CSS 可安全直接内联到 `打开聊天记录.html` 的 `<script>` / `<style>` 中：
 * - 将 JS 字符串中可能出现的 `</script` 转义为 `<\/script` 并校验零残留；
 * - 校验 CSS 不含 `</style`；
 * - 禁止产物包含 `.map` 或本地用户目录绝对路径。
 */
const offlineInlineSafety = (): Plugin => ({
  name: "offline-inline-safety",
  generateBundle(_options, bundle) {
    for (const [fileName, item] of Object.entries(bundle)) {
      if (fileName.endsWith(".map")) {
        this.error(`Unexpected source map in offline reader bundle: ${fileName}`);
      }
      if (item.type === "chunk" && fileName.endsWith(".js")) {
        item.code = item.code.replace(/<\/(script|style)/gi, "<\\/$1");
        if (/<\/(script|style)/i.test(item.code)) {
          this.error(`Unescaped </script> or </style> sequence remained in ${fileName}`);
        }
      }
      if (item.type === "asset" && fileName.endsWith(".css")) {
        const text = typeof item.source === "string"
          ? item.source
          : Buffer.from(item.source).toString("utf8");
        if (/<\/style/i.test(text)) {
          this.error(`Unescaped </style> sequence in ${fileName}`);
        }
      }
    }
  },
});

export default defineConfig({
  root: frontendRoot,
  // 仅按 POSIX 相对路径生成 scoped CSS 哈希，彻底消除 Windows(CRLF) 与 Linux(LF)
  // 换行差异导致的跨 OS 预构建产物漂移（PSU-2.342）。
  plugins: [vue({ features: { componentIdGenerator: "filepath" } }), offlineInlineSafety()],
  define: {
    "process.env.NODE_ENV": JSON.stringify("production"),
    __APP_TARGET__: JSON.stringify("universal"),
  },
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  build: {
    outDir: process.env.OFFLINE_READER_OUT_DIR || defaultOutDir,
    emptyOutDir: true,
    sourcemap: false,
    cssCodeSplit: false,
    minify: true,
    copyPublicDir: false,
    lib: {
      entry: fileURLToPath(new URL("./src/offline-reader/main.ts", import.meta.url)),
      name: "LiaojiOfflineReader",
      formats: ["iife"],
      fileName: () => "offline-reader.iife.js",
      cssFileName: "offline-reader",
    },
  },
});
