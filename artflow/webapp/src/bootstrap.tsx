import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "@/app/App";
import { openPinterestService } from "@/features/pinterest-service-runner";
import { installAdminModelVisibility } from "@/lib/admin-model-visibility";
import { installFeedVideoStabilizer } from "@/lib/feed-video-stabilizer";
import { installModelEnhancerLoader } from "@/lib/model-enhancer-loader";
import { installMaxNavigation } from "@/lib/max-navigation";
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

export function mountApplication(root: HTMLElement, onStartupSettled?: () => void, winterEnabled = false) {
  installAdminModelVisibility();
  installFeedVideoStabilizer();
  installModelEnhancerLoader();
  createRoot(root).render(
    <StrictMode>
      <App onStartupSettled={onStartupSettled} winterEnabled={winterEnabled} />
    </StrictMode>,
  );
  installMaxNavigation();
  if (new URLSearchParams(window.location.search).get("service") === "pinterest") {
    window.setTimeout(() => openPinterestService(), 120);
  }
}
