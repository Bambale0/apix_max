// The owner-approved original MP4 belongs at public/winter/opening.mp4.
// No substitute poster or synthetic media is used.
const OPENING_URL = import.meta.env.BASE_URL + "winter/opening.mp4";
const STALL_MS = 20_000;
const STARTUP_MS = 60_000;

export function startOpening(root: HTMLElement) {
  let mediaDone = false;
  let appReady = false;
  let appFailed = false;
  let finished = false;
  let lastTime = 0;
  let lastProgress = performance.now();

  const layer = document.createElement("div");
  layer.id = "apix-opening";
  layer.dataset.phase = "playing";
  layer.setAttribute("aria-label", "Запуск APIX");
  Object.assign(layer.style, { position: "fixed", inset: "0", zIndex: "2147483647", overflow: "hidden" });
  const video = document.createElement("video");
  video.dataset.testid = "apix-opening-video";
  video.muted = true;
  video.defaultMuted = true;
  video.playsInline = true;
  video.autoplay = true;
  video.preload = "auto";
  video.disablePictureInPicture = true;
  video.setAttribute("aria-hidden", "true");
  video.tabIndex = -1;
  Object.assign(video.style, { width: "100%", height: "100%", display: "block", objectFit: "contain" });

  // Preserve layout during bootstrap, but hide app and any body-level portals.
  const styles = document.createElement("style");
  styles.textContent = 'body[data-apix-opening] > :not(#apix-opening) { visibility: hidden !important; }';
  document.head.append(styles);
  document.body.dataset.apixOpening = "true";
  root.inert = true;
  root.setAttribute("aria-hidden", "true");
  layer.append(video);
  document.body.append(layer);

  function cleanup() {
    clearInterval(watchdog);
    clearTimeout(deadline);
    video.pause();
    video.removeAttribute("src");
    video.load();
    video.remove();
  }
  function reconcile() {
    if (finished || !mediaDone) return;
    if (appFailed && !appReady) {
      finished = true;
      cleanup();
      const retry = document.createElement("button");
      retry.textContent = "Не удалось загрузить приложение. Повторить";
      retry.onclick = () => location.reload();
      Object.assign(retry.style, { position: "absolute", left: "50%", top: "50%", transform: "translate(-50%, -50%)", minHeight: "44px" });
      layer.append(retry);
      return;
    }
    if (!appReady) return;
    finished = true;
    // Reveal the prepared app behind the final video frame, then fade the
    // opening out. Never fade up from an empty intermediate screen.
    delete document.body.dataset.apixOpening;
    styles.remove();
    const removeLayer = () => {
      cleanup();
      root.inert = false;
      root.removeAttribute("aria-hidden");
      layer.remove();
    };
    if (mediaDone && layer.dataset.phase === "ended" &&
        !matchMedia("(prefers-reduced-motion: reduce)").matches && typeof layer.animate === "function") {
      const fade = layer.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 380, easing: "ease-out", fill: "forwards" });
      void fade.finished.then(removeLayer, removeLayer);
    } else removeLayer();
  }
  function finishMedia(reason: "ended" | "error" | "blocked" | "stalled") {
    if (mediaDone) return;
    mediaDone = true;
    layer.dataset.phase = reason;
    if (reason !== "ended") {
      console.warn("[apix:startup] opening fallback", reason);
      video.pause();
    }
    reconcile();
  }
  video.addEventListener("ended", () => finishMedia("ended"));
  video.addEventListener("error", () => finishMedia("error"));
  video.addEventListener("timeupdate", () => {
    if (video.currentTime !== lastTime) {
      lastTime = video.currentTime;
      lastProgress = performance.now();
    }
  });
  const watchdog = window.setInterval(() => {
    if (document.hidden) lastProgress = performance.now();
    else if (!mediaDone && performance.now() - lastProgress >= STALL_MS) finishMedia("stalled");
  }, 1000);
  const deadline = window.setTimeout(() => {
    if (!appReady) { appFailed = true; reconcile(); }
  }, STARTUP_MS);

  video.src = OPENING_URL;
  void video.play().catch(() => finishMedia("blocked"));

  return {
    settle: () => { if (!finished) { appReady = true; reconcile(); } },
    fail: () => { if (!finished) { appFailed = true; reconcile(); } },
  };
}
