#!/usr/bin/env node
/**
 * 校验 `chat-archive/backend/src/chat_archive/offline_reader/` 下的预构建离线阅读器静态包
 * 是否与当前前端源码严格一致（PSU-2.342 防漂移门禁）。
 *
 * 将当前源码重新构建到一个临时目录，逐字节比对 `offline-reader.iife.js` 与 `offline-reader.css`，
 * 并核验零 `</script` / `</style`、零 source map 与零个人路径泄漏。
 */

import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const frontendRoot = fileURLToPath(new URL("..", import.meta.url));
const committedDir = path.resolve(frontendRoot, "../backend/src/chat_archive/offline_reader");
const REQUIRED_FILES = ["offline-reader.iife.js", "offline-reader.css"];
const PERSONAL_PATH_RE = /(?:[A-Za-z]:[\\/]+Users[\\/]+(?!Public[\\/]|Default[\\/])[^\\/\s"']+|\/home\/(?!runner\/|build\/|nonroot\/)[A-Za-z0-9_.-]+\/|\/Users\/[A-Za-z0-9_.-]+\/)/i;

const sha256 = (bytes) => createHash("sha256").update(bytes).digest("hex");

const tmpDir = mkdtempSync(path.join(os.tmpdir(), "liaoji-offline-reader-check-"));
try {
  execFileSync(
    process.execPath,
    [path.join(frontendRoot, "node_modules/vite/bin/vite.js"), "build", "--config", "vite.offline-reader.config.ts"],
    {
      cwd: frontendRoot,
      env: { ...process.env, OFFLINE_READER_OUT_DIR: tmpDir },
      stdio: "pipe",
    },
  );

  const builtEntries = readdirSync(tmpDir).sort();
  if (builtEntries.join(",") !== [...REQUIRED_FILES].sort().join(",")) {
    console.error(`Unexpected offline reader build output: ${builtEntries.join(", ")}`);
    process.exit(1);
  }

  for (const name of REQUIRED_FILES) {
    const committedPath = path.join(committedDir, name);
    const builtPath = path.join(tmpDir, name);
    if (!existsSync(committedPath)) {
      console.error(`Missing committed offline reader artifact: ${committedPath}`);
      console.error("Run `pnpm build:offline-reader` inside chat-archive/frontend.");
      process.exit(1);
    }
    const committedBytes = readFileSync(committedPath);
    const builtBytes = readFileSync(builtPath);
    const text = builtBytes.toString("utf8");
    if (name.endsWith(".js") && /<\/script/i.test(text)) {
      console.error(`Forbidden </script sequence found in ${name}`);
      process.exit(1);
    }
    if (name.endsWith(".css") && /<\/style/i.test(text)) {
      console.error(`Forbidden </style sequence found in ${name}`);
      process.exit(1);
    }
    if (PERSONAL_PATH_RE.test(text)) {
      console.error(`Forbidden personal absolute path found in ${name}`);
      process.exit(1);
    }
    if (sha256(committedBytes) !== sha256(builtBytes)) {
      console.error(`Offline reader artifact is out of date: ${name}`);
      console.error("Run `pnpm build:offline-reader` inside chat-archive/frontend to refresh it.");
      process.exit(1);
    }
  }
  console.log(`offline-reader OK (${REQUIRED_FILES.join(", ")})`);
} finally {
  rmSync(tmpDir, { recursive: true, force: true });
}
