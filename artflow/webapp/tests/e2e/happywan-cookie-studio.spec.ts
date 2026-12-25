import { expect, test } from "@playwright/test";

const yes = (data: unknown) => ({ ok: true, data });
const fixture = { id: 7, credits: 100, language: "ru" };

test("cookie web portal quotes before a single confirmed native HappyWan job", async ({ page }) => {
  const submitted: Record<string, unknown>[] = [];
  const quotes: Record<string, unknown>[] = [];
  await page.route("https://telegram.org/js/telegram-web-app.js", route =>
    route.fulfill({ contentType: "application/javascript", body: "" }));
  await page.route("**/api/web/me", route => {
    expect(route.request().headers()["x-telegram-init-data"]).toBeUndefined();
    return route.fulfill({ json: yes(fixture) });
  });
  await page.route("**/api/web/models/video", route => route.fulfill({ json: yes([{ key: "happywan" }]) }));
  await page.route("**/api/web/happywan/assets", route => {
    expect(route.request().postData()).toContain('name="owner_id"');
    const isAudio = route.request().postData()?.includes('filename="reference.m4a"');
    const kind = isAudio ? "audio" : "video";
    const file = isAudio ? "reference.m4a" : "video.mp4";
    return route.fulfill({ json: yes({ kind, url: `https://media.example/happywan/7/${file}` }) });
  });
  await page.route("**/api/web/generate/video/quote", route => {
    quotes.push(route.request().postDataJSON());
    return route.fulfill({ json: yes({
      cost_credits: 14, balance_credits: 100, billable_seconds: 7,
      output_seconds: 5, reference_seconds: 2, can_run: true,
    }) });
  });
  await page.route("**/api/web/generate/video", route => {
    submitted.push(route.request().postDataJSON());
    return route.fulfill({ status: 202, json: yes({ id: 31, status: "pending" }) });
  });
  await page.goto("/app/?service=happywan");
  await expect(page.getByRole("heading", { name: "Студия HappyWan" })).toBeVisible();
  await page.getByLabel("Промпт").fill("Animate @Video 1 using @Audio 1");
  await page.getByLabel("Режим HappyWan").selectOption("reference");
  await page.getByLabel("Загрузить видео HappyWan").setInputFiles({
    name: "video.mp4", mimeType: "video/mp4", buffer: Buffer.from("bounded synthetic upload fixture"),
  });
  await expect(page.getByText("@Video 1", { exact: true })).toBeVisible();
  const audio = page.getByLabel("Загрузить аудио HappyWan");
  await expect(audio).toHaveAttribute("accept", /(?:^|,)\.mp3(?:,|$)/);
  await expect(audio).toHaveAttribute("accept", /(?:^|,)\.m4a(?:,|$)/);
  await audio.setInputFiles({
    name: "reference.m4a", mimeType: "audio/mp4", buffer: Buffer.from("bounded synthetic audio fixture"),
  });
  await expect(page.getByText("@Audio 1", { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Подтверждение стоимости" })).toContainText("14 кр.");
  expect(submitted).toHaveLength(0);
  await page.getByRole("button", { name: "Создать видео" }).click();
  await expect(page.getByRole("region", { name: "Результат HappyWan" })).toContainText("31");
  expect(submitted).toHaveLength(1);
  expect(quotes.at(-1)).toMatchObject({ prompt: "Animate @Video 1 using @Audio 1" });
  expect(quotes.some(value => value.prompt === "Проверка стоимости")).toBe(true);
  expect(submitted[0]).toMatchObject({
    model: "happywan", quoted_credits: 14, happywan_owner_id: 7,
    happywan: { scenario: "reference", video_urls: ["https://media.example/happywan/7/video.mp4"],
      audio_urls: ["https://media.example/happywan/7/reference.m4a"] },
  });
  expect(submitted[0].intent_id).toMatch(/^[a-f0-9-]{36}$/);
});

test("rising live price cannot charge the amount before it is shown", async ({ page }) => {
  const submitted: number[] = [];
  let livePrice = 10;
  await page.route("https://telegram.org/js/telegram-web-app.js", route =>
    route.fulfill({ contentType: "application/javascript", body: "" }));
  await page.route("**/api/web/me", route => route.fulfill({ json: yes(fixture) }));
  await page.route("**/api/web/models/video", route => route.fulfill({ json: yes([{ key: "happywan" }]) }));
  await page.route("**/api/web/generate/video/quote", route => route.fulfill({ json: yes({
    cost_credits: livePrice, balance_credits: 100, billable_seconds: 5, output_seconds: 5,
    reference_seconds: 0, can_run: true,
  }) }));
  await page.route("**/api/web/generate/video", route => {
    submitted.push(route.request().postDataJSON().quoted_credits);
    return route.fulfill({ status: 202, json: yes({ id: 32, status: "done" }) });
  });
  await page.goto("/app/?service=happywan");
  await page.getByLabel("Промпт").fill("Тестовый ролик");
  const amount = page.getByRole("region", { name: "Подтверждение стоимости" });
  await expect(amount).toContainText("10 кр.");
  livePrice = 12;
  const create = page.getByRole("button", { name: "Создать видео" });
  await create.click();
  await expect(amount).toContainText("12 кр.");
  expect(submitted).toEqual([]);
  await create.click();
  await expect(page.getByRole("region", { name: "Результат HappyWan" })).toContainText("32");
  expect(submitted).toEqual([12]);
});

test("signed-out browser cannot reach quote and existing Telegram auth is not faked", async ({ page }) => {
  let quote = 0;
  await page.route("https://telegram.org/js/telegram-web-app.js", route =>
    route.fulfill({ contentType: "application/javascript", body: "" }));
  await page.route("**/api/web/me", route => route.fulfill({ status: 401, json: { error: "login_required" } }));
  await page.route("**/api/web/generate/video/quote", route => { quote += 1; return route.abort(); });
  await page.goto("/app/?service=happywan");
  await expect(page.getByText(/Войдите через/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Создать видео" })).toHaveCount(0);
  expect(quote).toBe(0);
});

test("duration slider and presets requote without creating a job", async ({ page }) => {
  const quotes: Record<string, unknown>[] = [];
  let submissions = 0;
  await page.route("**/api/web/generate/video", route => { submissions++; return route.abort(); });
  await page.route("https://telegram.org/js/telegram-web-app.js", route =>
    route.fulfill({ contentType: "application/javascript", body: "" }));
  await page.route("**/api/web/me", route => route.fulfill({ json: yes(fixture) }));
  await page.route("**/api/web/models/video", route => route.fulfill({ json: yes([{ key: "happywan" }]) }));
  await page.route("**/api/web/generate/video/quote", route => {
    quotes.push(route.request().postDataJSON());
    return route.fulfill({ json: yes({ cost_credits: 20, balance_credits: 100,
      billable_seconds: 10, output_seconds: 10, reference_seconds: 0, can_run: true }) });
  });
  await page.goto("/app/?service=happywan");
  await page.getByLabel("Промпт").fill("A city at night");
  const seconds = page.getByRole("slider", { name: "Длительность HappyWan" });
  await expect(seconds).toHaveValue("5");
  await seconds.press("Home");
  await expect(seconds).toHaveValue("2");
  await seconds.press("End");
  await expect(seconds).toHaveValue("45");
  await seconds.press("ArrowLeft");
  await expect(seconds).toHaveValue("44");
  await page.getByRole("button", { name: "10 с", exact: true }).click();
  await expect(seconds).toHaveValue("10");
  await expect.poll(() => quotes.at(-1)).toMatchObject({ happywan: { duration: 10 } });
  await expect(page.getByRole("region", { name: "Подтверждение стоимости" })).toContainText("20 кр.");
  await page.getByLabel("Режим HappyWan").selectOption("edit");
  await expect(seconds).toHaveCount(0);
  expect(submissions).toBe(0);
});

test("top-up rechecks an insufficient quote without starting a job", async ({ page }) => {
  let credits = 3;
  let submissions = 0;
  await page.route("https://telegram.org/js/telegram-web-app.js", route =>
    route.fulfill({ contentType: "application/javascript", body: "" }));
  await page.route("**/api/web/me", route => route.fulfill({ json: yes({ ...fixture, credits }) }));
  await page.route("**/api/web/models/video", route => route.fulfill({ json: yes([{ key: "happywan" }]) }));
  await page.route("**/api/web/generate/video/quote", route => route.fulfill({ json: yes({
    cost_credits: 10, balance_credits: credits, billable_seconds: 5, output_seconds: 5,
    reference_seconds: 0, can_run: credits >= 10,
  }) }));
  await page.route("**/api/web/generate/video", route => {
    submissions++;
    return route.fulfill({ status: 202, json: yes({ id: 33, status: "done" }) });
  });
  await page.goto("/app/?service=happywan");
  await page.getByLabel("Промпт").fill("Тестовый ролик");
  const create = page.getByRole("button", { name: "Создать видео" });
  await expect(page.getByText("Недостаточно кредитов.")).toBeVisible();
  await expect(create).toBeDisabled();
  const topup = page.getByRole("link", { name: "Пополнить баланс" });
  await expect(topup).toHaveAttribute("href", "/account.html#billing");
  await expect(topup).toHaveAttribute("target", "_blank");
  credits = 20;
  await page.getByRole("button", { name: "Обновить баланс" }).click();
  await expect(create).toBeEnabled();
  expect(submissions).toBe(0);
  await create.click();
  await expect(page.getByRole("region", { name: "Результат HappyWan" })).toContainText("33");
  expect(submissions).toBe(1);
});


test("full HappyWan Unicode prompt reaches checkout and excess stays visible without a charge", async ({ page }) => {
  const submitted: Record<string, unknown>[] = [];
  await page.route("https://telegram.org/js/telegram-web-app.js", route =>
    route.fulfill({ contentType: "application/javascript", body: "" }));
  await page.route("**/api/web/me", route => route.fulfill({ json: yes(fixture) }));
  await page.route("**/api/web/models/video", route => route.fulfill({ json: yes([{ key: "happywan" }]) }));
  await page.route("**/api/web/generate/video/quote", route => route.fulfill({ json: yes({
    cost_credits: 10, balance_credits: 100, billable_seconds: 5, output_seconds: 5, reference_seconds: 0, can_run: true,
  }) }));
  await page.route("**/api/web/generate/video", route => {
    submitted.push(route.request().postDataJSON());
    return route.fulfill({ status: 202, json: yes({ id: 32, status: "done" }) });
  });
  await page.goto("/app/?service=happywan");
  const input = page.getByLabel("Промпт");
  const full = "😀".repeat(10_000) + "я".repeat(9_997) + "END";
  await input.fill(full + "x");
  await expect(input).toHaveValue(full + "x");
  await expect(page.getByRole("alert")).toContainText("20 000");
  const create = page.getByRole("button", { name: "Создать видео" });
  await expect(create).toBeDisabled();
  expect(submitted).toHaveLength(0);
  await input.fill(full);
  await expect(create).toBeEnabled();
  await create.click();
  await expect.poll(() => submitted.length).toBe(1);
  expect(submitted[0].prompt).toBe(full);
});
