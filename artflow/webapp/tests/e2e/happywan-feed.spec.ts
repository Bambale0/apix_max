import { expect, test } from "@playwright/test";

test("HappyWan public feed does not launch on open and retries the same confirmed intent", async ({ page }) => {
  const sent: Record<string, unknown>[] = [];
  let quotes = 0;
  let opens = 0;
  await page.route("https://telegram.org/js/telegram-web-app.js", route => route.fulfill({
    contentType: "application/javascript", body: "",
  }));
  await page.route("**/api/web/me", route => route.fulfill({ json: { data: { id: 8, credits: 100 } } }));
  await page.route("**/api/web/models/video", route => route.fulfill({ json: { data: [{ key: "happywan" }] } }));
  await page.route("**/api/web/trends/-19/happywan/prepare?*", route => {
    opens += 1;
    expect(new URL(route.request().url()).searchParams.get("from_generation")).toBe("15");
    return route.fulfill({ json: {
      owner_id: 8, revision: 3, requires_confirmation: true, trend: { title: "Тренд движения" },
      recipe: { scenario: "reference", duration: 5, resolution: "720p", aspect_ratio: "9:16",
        slots: [{ id: "own", kind: "image", title: "Своё фото", replaceable: true, required: true },
          { id: "fixed", kind: "video", title: "Движение", replaceable: false, required: true }] },
      reader_assets: { own: "only-current-account-fixture" },
    } });
  });
  await page.route("**/api/web/trends/-19/happywan/quote", route => {
    const options = route.request().postDataJSON().options;
    if (options.personalization) expect(options.personalization).toBe("Снег");
    quotes += 1;
    return route.fulfill({ json: {
      cost_credits: 28, billable_seconds: 7, reference_seconds: 2, can_run: true, confirmation: "signed-confirmation-fixture",
    } });
  });
  await page.route("**/api/web/trends/-19/happywan/run", route => {
    sent.push(route.request().postDataJSON());
    if (sent.length === 1) return route.abort("connectionreset");
    return route.fulfill({ status: 202, json: { task: { id: 31, status: "pending" }, replayed: true } });
  });
  await page.route("**/api/web/generations/31", route => route.fulfill({ json: { data: { id: 31, status: "pending" } } }));
  await page.goto("/app/?service=happywan&feed_generation=19&from_generation=15");
  const dialog = page.getByRole("dialog", { name: "Тренд движения" });
  await expect(dialog).toContainText("Движение · закреплено автором");
  await expect(dialog).toContainText("Материал добавлен");
  await expect(dialog.getByLabel("Загрузить: Движение")).toHaveCount(0);
  await dialog.getByLabel("Пожелания к ролику").fill("Снег");
  expect(opens).toBe(1);
  await expect(dialog.getByRole("region", { name: "Стоимость" })).toContainText("28 кр.");
  expect(quotes).toBeGreaterThanOrEqual(1);
  expect(sent).toHaveLength(0);
  await dialog.getByRole("button", { name: "Создать видео" }).click();
  await expect(dialog.getByRole("button", { name: "Повторить отправку без второго списания" })).toBeVisible();
  await page.reload();
  await expect(dialog.getByLabel("Пожелания к ролику")).toHaveValue("Снег");
  expect(sent).toHaveLength(1);
  const quoteCount = quotes;
  await dialog.getByRole("button", { name: "Повторить отправку без второго списания" }).click();
  await expect(page.getByRole("region", { name: "Результат HappyWan" })).toContainText("Задача №31");
  expect(sent).toHaveLength(2);
  expect(quotes).toBe(quoteCount);
  expect(sent[0]).toEqual(sent[1]);
  expect(sent[0]).toEqual({ options: { personalization: "Снег" }, owner_id: 8, revision: 3, reader_assets: { own: "only-current-account-fixture" }, confirmation: "signed-confirmation-fixture" });
});

test("a viewer switch cannot restore or send another account's pending repeat", async ({ page }) => {
  let viewer = 8;
  let submits = 0;
  let quotes = 0;
  await page.route("https://telegram.org/js/telegram-web-app.js", route =>
    route.fulfill({ contentType: "application/javascript", body: "" }));
  await page.route("**/api/web/me", route => route.fulfill({ json: { data: { id: viewer, credits: 100 } } }));
  await page.route("**/api/web/models/video", route => route.fulfill({ json: { data: [{ key: "happywan" }] } }));
  await page.route("**/api/web/trends/-19/happywan/prepare", route => route.fulfill({ json: {
    owner_id: viewer, revision: 3, requires_confirmation: true, trend: { title: "Тренд движения" },
    recipe: { scenario: "reference", generate_audio: true, duration: 5, resolution: "720p",
      slots: [{ id: "own", kind: "image", title: "Своё фото", replaceable: true, required: true }] },
  } }));
  await page.route("**/api/web/trends/-19/happywan/run", route => { submits++; return route.abort(); });
  await page.route("**/api/web/trends/-19/happywan/quote", route => { quotes++; return route.abort(); });
  await page.goto("/app/?service=happywan&feed_generation=19");
  await expect(page.getByRole("dialog", { name: "Тренд движения" })).toBeVisible();
  await page.evaluate(() => sessionStorage.setItem("apix:happywan-feed:8:-19:3", JSON.stringify({
    quote: { cost_credits: 20, billable_seconds: 7, reference_seconds: 2, can_run: true, confirmation: "first-viewer-token" },
    assets: { own: "first-viewer-private-asset" }, options: { personalization: "Текст только первого аккаунта" },
  })));
  viewer = 9;
  await page.reload();
  const dialog = page.getByRole("dialog", { name: "Тренд движения" });
  await expect(dialog.getByLabel("Пожелания к ролику")).toHaveValue("");
  await expect(dialog).not.toContainText("Материал добавлен");
  await expect(dialog.getByRole("button", { name: "Повторить отправку без второго списания" })).toHaveCount(0);
  await expect(dialog.getByRole("button", { name: "Создать видео" })).toBeDisabled();
  expect(submits).toBe(0);
  expect(quotes).toBe(0);
});

for (const missingPhoto of [true, false]) test(
  missingPhoto ? "Telegram app button opens repeat without a paid request" : "Telegram repeat opens checkout with no paid request",
  async ({ page }) => {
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
    if (path.endsWith("/me")) return json({ id: 8, tg_id: 8, full_name: "Тест", credits: missingPhoto ? 100 : 3, language: "ru" });
    if (path.endsWith("/trends/runs/recoverable")) return json({ runs: [] });
    if (path.endsWith("/feed")) return json([{ id: 77, model: "happywan", gen_type: "video",
      result_url: "https://example.test/output.mp4", author: "Автор" }]);
    if (path.endsWith("/trends/-77/happywan/prepare")) {
      opens += 1;
      expect(route.request().headers()["x-telegram-init-data"]).toContain("hash=curated-fixture");
      return json({ revision: 1, owner_id: 8, requires_confirmation: true, trend,
        recipe: { duration: 5, resolution: "720p", aspect_ratio: "9:16",
          slots: [{ id: "image", kind: "image", title: "Своё фото", replaceable: true, required: missingPhoto }] } });
    }
    if (path.endsWith("/trends/-77/happywan/quote")) {
      expect(missingPhoto).toBe(false);
      return json({ confirmation: "fixture", cost_credits: 10, billable_seconds: 5, reference_seconds: 0, can_run: false });
    }
    if (path.endsWith("/run") || path.endsWith("/checkout") || path.endsWith("/remix") ||
      (route.request().method() === "POST" && path.includes("/payments/"))) paidCalls += 1;
    return json([]);
  });
  await page.goto("/app/?tgWebAppData=test&remix=77");
  const dialog = page.getByRole("dialog", { name: "Тренд движения" });
  await expect(dialog.getByLabel("Загрузить: Своё фото")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Создать видео" })).toBeDisabled();
  if (!missingPhoto) {
    await dialog.getByLabel("Пожелания к ролику").fill("Снег");
    await dialog.getByRole("button", { name: "Пополнить баланс" }).click();
    const checkout = page.getByRole("dialog", { name: "Кабинет оплаты" });
    await expect(checkout).toBeVisible();
    await expect(dialog).toBeHidden();
    await checkout.getByRole("button", { name: "Закрыть" }).click();
    await expect(dialog.getByLabel("Загрузить: Своё фото")).toBeVisible();
    await expect(dialog.getByLabel("Пожелания к ролику")).toHaveValue("Снег");
  }
  expect(opens).toBe(1);
  expect(paidCalls).toBe(0);
});

test("publication already allows repeat; fixed files still require explicit rights", async ({ page }) => {
  const submitted: string[] = [];
  await page.route("https://telegram.org/js/telegram-web-app.js", route => route.fulfill({ body: "" }));
  await page.route("**/api/web/me", route => route.fulfill({ json: { id: 8 } }));
  await page.route("**/api/web/models/video", route => route.fulfill({ json: [{ key: "happywan" }] }));
  await page.route("**/api/web/trends/feed/17/permissions", route => {
    if (route.request().method() === "GET") return route.fulfill({ json: { owner_id: 8, revision: 1,
      active: true, recipe: { slots: [{ id: "image_1", title: "Фото 1", kind: "image" }] } } });
    submitted.push(route.request().postDataBuffer()!.toString());
    return route.fulfill({ json: { revision: 1 + submitted.length, active: submitted.length === 1,
      recipe: { slots: [{ id: "image_1", title: "Фото 1", kind: "image", replaceable: false }] } } });
  });
  await page.goto("/app/?service=happywan&manage_feed=17");
  await page.getByRole("button", { name: "Сохранить материалы" }).click();
  await expect(page.getByText("Повторы в ленте · разрешены")).toBeVisible();
  expect(submitted).toHaveLength(0);
  await page.getByLabel("Фото 1").setInputFiles({ name: "test.png", mimeType: "image/png", buffer: Buffer.from("fixture") });
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Сохранить материалы" }).click();
  await expect(page.getByText("Повтор разрешён.")).toBeVisible();
  await expect(page.getByText(/Сейчас закреплены материалы · Фото 1/)).toBeVisible();
  expect(submitted[0]).toContain("grant");
  expect(submitted[0]).toContain("test.png");
  await page.getByRole("button", { name: "Отозвать разрешение" }).click();
  await expect(page.getByText("Разрешение отозвано.")).toBeVisible();
  expect(submitted[1]).toContain("revoke");
  expect(submitted[1]).not.toContain("test.png");
});
