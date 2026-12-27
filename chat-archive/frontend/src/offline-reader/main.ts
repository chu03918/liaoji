import PrimeVue from "primevue/config";
import { createApp } from "vue";

import { workspaceKey } from "@/lib/workspaceContext";
import "@/styles/themes.css";
import "../../../backend/src/chat_archive/transcript.css";
import "@/styles/main.css";
import "@/styles/actionControls.css";
import "./offlineReader.css";

import OfflineReaderApp from "./OfflineReaderApp.vue";

const mountOfflineReader = (): void => {
  const root = document.getElementById("app");
  if (root === null) return;
  const app = createApp(OfflineReaderApp);
  app.use(PrimeVue, { unstyled: true });
  app.provide(workspaceKey, "local");
  app.mount(root);
};

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", mountOfflineReader, { once: true });
} else {
  mountOfflineReader();
}
