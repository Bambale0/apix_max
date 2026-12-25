import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "@/app/App";
import { openPinterestService } from "@/features/pinterest-service-runner";
import { installAdminModelVisibility } from "@/lib/admin-model-visibility";
import { installFeedVideoStabilizer } from "@/lib/feed-video-stabilizer";
import { installModelEnhancerLoader } from "@/lib/model-enhancer-loader";
import { installTelegramNavigation } from "@/lib/telegram-navigation";
import "@/styles/globals.css";
import "@/styles/color-schemes.css";
import "@/styles/responsive.css";
import "@/styles/performance.css";
import "@/styles/ux2.css";
import "@/styles/lilac.css";
import "@/styles/creation-menu.css";
import "@/styles/creation-studio.css";
import "@/styles/feed-gallery.css";
import "@/features/winter/winter-theme.css";
import "@/features/winter/winter-art.css";


const search = new URLSearchParams(window.location.search);
const legacy = search.get("legacy") === "1";
const requestedService = String(search.get("service") || "").trim().toLowerCase();
const standaloneHappyWan = requestedService === "happywan"
  && !search.has("tgWebAppData")
  && !new URLSearchParams(location.hash.slice(1)).has("tgWebAppData")
  && !window.Telegram?.WebApp?.initData;

function openRequestedService(): void {
  if (requestedService !== "pinterest") return;
  // The Pinterest portal mounts globally after module evaluation. A short delay
  // guarantees its React effect is listening before we dispatch the open event.
  window.setTimeout(() => openPinterestService(), 120);
}

export function mountApplication(root: HTMLElement, onStartupSettled?: () => void, winterEnabled = false) {
installAdminModelVisibility();

if (standaloneHappyWan) {
  void import("./app/HappyWanWebStudio").then(({ HappyWanWebStudio }) => {
    createRoot(root).render(<StrictMode><HappyWanWebStudio /></StrictMode>);
  });
} else if (legacy) {
  void import("./main.jsx");
} else {
  installFeedVideoStabilizer();
  installModelEnhancerLoader();
  createRoot(root).render(
    <StrictMode>
      <App onStartupSettled={onStartupSettled} winterEnabled={winterEnabled} />
    </StrictMode>,
  );
  installTelegramNavigation();
  openRequestedService();
}

}
