import { startOpening } from "./startup/opening-gate";
import { readWinterTheme } from "./startup/winter-policy";

const root = document.getElementById("root");
if (!root) throw new Error("Mini App root element is missing");
async function launch(target: HTMLElement) {
  const winterEnabled = await readWinterTheme();
  const gate = winterEnabled ? startOpening(target) : null;
  try {
    const { mountApplication } = await import("./bootstrap");
    mountApplication(target, gate?.settle, winterEnabled);
  } catch {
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
