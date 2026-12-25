export function attachmentName(disposition: string | null, id: number): string {
  const encoded = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(disposition || "");
  const ordinary = /filename\s*=\s*(?:"([^"]*)"|([^;]+))/i.exec(disposition || "");
  let name = ordinary?.[1] || ordinary?.[2] || `apix-result-${id}`;
  if (encoded) { try { name = decodeURIComponent(encoded[1]); } catch { /* Keep the safe ordinary filename. */ } }
  return name.replace(/[/\\\u0000-\u001f\u007f]/g, "_").trim().slice(0, 180) || `apix-result-${id}`;
}

export function saveDownload(file: { blob: Blob; filename: string }): void {
  const url = URL.createObjectURL(file.blob), link = document.createElement("a");
  link.href = url; link.download = file.filename; document.body.appendChild(link); link.click(); link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
}

/** Pass the HTTPS attachment directly to Telegram/Safari: no full-file blob. */
export function saveVideoDownload(ticket: { url: string; filename: string }, generationId: number): void {
  const url = new URL(ticket.url);
  if (url.protocol !== "https:" || url.username || url.password || url.pathname !== `/api/v1/result-video-download/${generationId}`) {
    throw new Error("Сервер не вернул безопасную ссылку для скачивания.");
  }
  const app = window.Telegram?.WebApp;
  if (app?.initData && app.downloadFile && app.isVersionAtLeast?.("8.0")) {
    try {
      app.downloadFile({ url: url.href, file_name: ticket.filename });
      return;
    } catch {
      // Older SDKs may expose the method before the native bridge supports it.
    }
  }
  if (app?.initData && app.openLink) {
    app.openLink(url.href);
  } else {
    window.location.assign(url.href);
  }
}
