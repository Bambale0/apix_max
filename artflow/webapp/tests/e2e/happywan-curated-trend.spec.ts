import { expect, test } from "@playwright/test";

test("HappyWan restored trend does not launch on open and retries the same confirmed intent", async ({ page }) => {
  const sent: Record<string, unknown>[] = [];
  let quotes = 0;
  let credits = 3;
  let opens = 0;
  await page.route("https://telegram.org/js/telegram-web-app.js", route => route.fulfill({
    contentType: "application/javascript", body: "",
  }));
  await page.route("**/api/web/me", route => route.fulfill({ json: { data: { id: 8, credits: 100 } } }));
  await page.route("**/api/web/models/video", route => route.fulfill({ json: { data: [{ key: "happywan" }] } }));
  await page.route("**/api/web/trends/19/happywan/prepare?*", route => {
    opens += 1;
    expect(new URL(route.request().url()).searchParams.get("from_generation")).toBe("15");
    return route.fulfill({ json: {
      owner_id: 8, revision: 3, requires_confirmation: true, trend: { title: "Тренд движения" },
      recipe: { duration: 5, resolution: "720p", aspect_ratio: "9:16",
        slots: [{ id: "own", kind: "image", title: "Своё фото", replaceable: true, required: true },
          { id: "fixed", kind: "video", title: "Движение", replaceable: false, required: true }] },
      reader_assets: { own: "only-current-account-fixture" },
    } });
  });
  await page.route("**/api/web/trends/19/happywan/quote", route => {
    quotes += 1;
    return route.fulfill({ json: {
      cost_credits: 28, billable_seconds: 7, reference_seconds: 2, can_run: credits >= 28, confirmation: "signed-confirmation-fixture",
    } });
  });
  await page.route("**/api/web/trends/19/happywan/run", route => {
    sent.push(route.request().postDataJSON());
    if (sent.length === 1) return route.abort("connectionreset");
    return route.fulfill({ status: 202, json: { task: { id: 31, status: "pending" }, replayed: true } });
  });
  await page.route("**/api/web/generations/31", route => route.fulfill({ json: { data: { id: 31, status: "pending" } } }));
  await page.goto("/app/?service=happywan&trend=19&from_generation=15");
  const dialog = page.getByRole("dialog", { name: "Тренд движения" });
  await expect(dialog).toContainText("Движение · сохранён в тренде");
  await expect(dialog).toContainText("Материал добавлен");
  await expect(dialog.getByLabel("Загрузить: Движение")).toHaveCount(0);
  expect(opens).toBe(1);
  await expect(dialog.getByRole("region", { name: "Стоимость" })).toContainText("28 кр.");
  expect(quotes).toBeGreaterThanOrEqual(1);
  expect(sent).toHaveLength(0);
  const create = dialog.getByRole("button", { name: "Создать видео" });
  await expect(create).toBeDisabled();
  credits = 100;
  await dialog.getByRole("button", { name: "Обновить баланс" }).click();
  await expect(create).toBeEnabled();
  expect(sent).toHaveLength(0);
  await create.click();
  await expect(dialog.getByRole("button", { name: "Повторить отправку без второго списания" })).toBeVisible();
  await dialog.getByRole("button", { name: "Повторить отправку без второго списания" }).click();
  await expect(page.getByRole("region", { name: "Результат HappyWan" })).toContainText("Задача №31");
  expect(sent).toHaveLength(2);
  expect(sent[0]).toEqual(sent[1]);
  expect(sent[0]).toEqual({ owner_id: 8, revision: 3, reader_assets: { own: "only-current-account-fixture" }, confirmation: "signed-confirmation-fixture" });
});

test("Telegram opens curated HappyWan without calling the legacy paid trend route", async ({ page }) => {
  const trend = { id: 77, kind: "video", title: "Тренд движения", studio: "happywan-curated" };
  let paidCalls = 0;
  let opens = 0;
  await page.addInitScript(() => {
    const issued = new URLSearchParams({ auth_date: String(Math.floor(Date.now() / 1000)), hash: "curated-fixture" });
    window.Telegram = { WebApp: { initData: issued.toString(), ready() {}, expand() {}, initDataUnsafe: { user: { id: 8 } } } } as any;
  });
  await page.route("https://telegram.org/js/telegram-web-app.js", route => route.fulfill({
    contentType: "application/javascript", body: "",
  }));
  await page.route("**/api/**", route => {
    const path = new URL(route.request().url()).pathname;
    const json = (value: unknown) => route.fulfill({ json: value });
    if (path.endsWith("/me")) return json({ id: 8, tg_id: 8, full_name: "Тест", credits: 100, language: "ru" });
    if (path.endsWith("/trends/runs/recoverable")) return json({ runs: [] });
    if (path.endsWith("/trends/77")) return json(trend);
    if (path.endsWith("/trends/77/happywan/prepare")) {
      opens += 1;
      expect(route.request().headers()["x-telegram-init-data"]).toContain("hash=curated-fixture");
      return json({ revision: 1, owner_id: 8, requires_confirmation: true, trend,
        recipe: { duration: 5, resolution: "720p", aspect_ratio: "9:16",
          slots: [{ id: "image", kind: "image", title: "Своё фото", replaceable: true, required: true }] } });
    }
    if (path.endsWith("/run") || path.endsWith("/quote") || path.endsWith("/checkout")) paidCalls += 1;
    return json([]);
  });
  await page.goto("/?tgWebAppData=test&startapp=trend_77");
  const dialog = page.getByRole("dialog", { name: "Тренд движения" });
  await expect(dialog.getByLabel("Загрузить: Своё фото")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Создать видео" })).toBeDisabled();
  expect(opens).toBe(1);
  expect(paidCalls).toBe(0);
});
