import { expect, test, type Page } from "@playwright/test";
import path from "node:path";

const base = "https://apix.example.test";
const script = path.resolve(process.cwd(), "../landing/js/prototype-premium.js");
const ticketPath = "/api/web/generations/83/video-download-ticket";
const original = `${base}/api/v1/result-video-download/83?e=1&s=fixture`;
const videoTicket = { url: original, filename: "apix-video-83.mp4" };
const video = { id: 83, title: "Тестовый ролик", model: "fixture-video", gen_type: "video", status: "done", result_url: `${base}/media/preview.mp4` };
const image = { id: 84, title: "Тестовое фото", model: "fixture-image", gen_type: "image", status: "done", result_url: `${base}/media/photo.png` };

async function prepareAccount(page: Page) {
  await page.context().addCookies([{ name: "fixture_session", value: "owner", url: base, secure: true, httpOnly: true }]);
  await page.route(`${base}/account`, route => route.fulfill({
    contentType: "text/html",
    body: '<!doctype html><html lang="ru"><body><main data-account-library></main></body></html>',
  }));
  await page.route(`${base}/media/**`, route => route.abort());
  await page.route(`${base}/api/web/**`, route => {
    const pathname = new URL(route.request().url()).pathname;
    const data = pathname === "/api/web/me" ? { id: 7, credits: 100, is_admin: false } :
      pathname === "/api/web/history" ? [video, image] :
      pathname === "/api/web/landing" ? { models: { image: [], video: [], music: [] }, examples: [], prompts: { items: [] }, plans: [] } : [];
    return route.fulfill({ json: { ok: true, data } });
  });
}

async function openAccount(page: Page) {
  await page.goto(`${base}/account`);
  await page.addScriptTag({ path: script });
  await expect(page.getByRole("button", { name: "Скачать видео", exact: true })).toBeVisible();
}

test("website video downloads via actual browser attachment; image keeps old path", async ({ page }) => {
  await prepareAccount(page);
  let attached = 0;
  let videoBlobFetches = 0;
  await page.route(`${base}/api/web/generations/83/download`, route => { videoBlobFetches++; return route.abort(); });
  await page.route(`${base}${ticketPath}`, async route => {
    const cookie = (await route.request().allHeaders()).cookie;
    expect(cookie).toContain("fixture_session=owner");
    await route.fulfill({ json: { ok: true, data: videoTicket } });
  });
  await page.route(original, route => {
    attached++;
    return route.fulfill({ contentType: "video/mp4", headers: { "Content-Disposition": 'attachment; filename="apix-video-83.mp4"' }, body: "synthetic-video" });
  });
  let imageBlobFetches = 0;
  await page.route(`${base}/api/web/generations/84/download`, route => {
    imageBlobFetches++;
    return route.fulfill({ contentType: "image/png", body: "synthetic-image" });
  });
  await openAccount(page);
  const videoDownload = page.waitForEvent("download");
  await page.getByRole("button", { name: "Скачать видео", exact: true }).click();
  expect((await videoDownload).suggestedFilename()).toBe(videoTicket.filename);
  expect(attached).toBe(1);
  expect(videoBlobFetches).toBe(0);
  const imageDownload = page.waitForEvent("download");
  await page.getByRole("button", { name: "Скачать", exact: true }).click();
  expect((await imageDownload).suggestedFilename()).toBe(`${image.title}.png`);
  expect(imageBlobFetches).toBe(1);
});

test("website drops an old ticket when account changes before it returns", async ({ page }) => {
  await prepareAccount(page);
  let attached = 0;
  let release!: () => void;
  let requestStarted!: () => void;
  const started = new Promise<void>(resolve => { requestStarted = resolve; });
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route(`${base}${ticketPath}`, async route => {
    requestStarted();
    await pending;
    await route.fulfill({ json: { ok: true, data: videoTicket } });
  });
  await page.route(original, route => { attached++; return route.abort(); });
  try {
    await openAccount(page);
    await page.getByRole("button", { name: "Скачать видео", exact: true }).click();
    await started;
    await page.evaluate(() => window.eval("forgetAuthSession(); rememberAuthSession({user:{id:8}});"));
    const response = page.waitForResponse(`${base}${ticketPath}`);
    release();
    await response;
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    expect(attached).toBe(0);
  } finally { release(); }
});
