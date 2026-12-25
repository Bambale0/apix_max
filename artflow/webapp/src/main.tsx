import { startOpening } from "./startup/opening-gate";
import { readWinterTheme } from "./startup/winter-policy";

const root = document.getElementById("root");
if (!root) throw new Error("Mini App root element is missing");
const search = new URLSearchParams(location.search);
const standaloneHappyWan = search.get("service")?.trim().toLowerCase() === "happywan"
  && !search.has("tgWebAppData")
  && !new URLSearchParams(location.hash.slice(1)).has("tgWebAppData")
  && !window.Telegram?.WebApp?.initData;

// Explicit legacy/classic interfaces and standalone HappyWan keep their own startup.
const excluded = search.get("legacy") === "1" || standaloneHappyWan || ["1", "2"].includes(search.get("ux") || "");
async function launch(target: HTMLElement) {
  const winterEnabled = !excluded && await readWinterTheme();
  const gate = winterEnabled ? startOpening(target) : null;
  try {
    const { mountApplication } = await import("./bootstrap");
    mountApplication(target, gate?.settle, winterEnabled);
  } catch (error) {
    console.error("[apix:startup] application chunk failed", error);
    if (gate) gate.fail();
    else {
      const retry = document.createElement("button");
      retry.textContent = "Не удалось загрузить приложение. Повторить";
      retry.onclick = () => location.reload();
      target.replaceChildren(retry);
    }
  }
}
void launch(root);
