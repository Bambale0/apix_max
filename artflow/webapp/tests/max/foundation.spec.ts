import { expect, test } from "@playwright/test";

const signed = "auth_date=" + Math.floor(Date.now()/1000) + "&query_id=max-qa&user=%7B%22id%22%3A123%7D&hash=" + "a".repeat(64);

test("MAX runtime uses the full studio and sends raw credentials only to local API", async ({page}) => {
  const calls: string[] = [];
  await page.route("https://st.max.ru/js/max-web-app.js", r => r.fulfill({body:"", contentType:"application/javascript"}));
  await page.addInitScript(raw => {
    let back: (() => void) | undefined;
    (window as any).WebApp = { initData: raw, BackButton: {
      isVisible: false, onClick: (fn: () => void) => { back = fn; },
      offClick: () => { back = undefined; },
    }};
    (window as any).__maxTestBack = () => back?.();
  }, signed);
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname;
    calls.push(path);
    if (path === "/api/v1/auth/config") return route.fulfill({json:{bot_username:"test_max_bot"}});
    if (path === "/api/v1/theme/winter") return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    expect(route.request().headers()["x-telegram-init-data"]).toBeUndefined();
    if (path === "/api/v1/me") return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if (path === "/api/v1/studio/preview") return route.fulfill({json:{allowed:true,ui_version:3}});
    if (path === "/api/v1/catalog") return route.fulfill({json:{cards:{image:["Muse Image 2"],video:["HappyWan"],music:["Suno 5.5"]},variants:[],generation_enabled:false}});
    if (path === "/api/v1/payment-options") return route.fulfill({json:{lava_plan_keys:[]}});
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");
  const nav = page.getByRole("navigation", {name:"Основная навигация"});
  await expect(nav).toBeVisible({timeout:15000});
  const profile = nav.getByRole("tab",{name:"Профиль"});
  await profile.click();
  await expect(profile).toHaveAttribute("aria-selected","true");
  await expect.poll(() => page.evaluate(() => (window as any).WebApp.BackButton.isVisible)).toBe(true);
  await page.evaluate(() => (window as any).__maxTestBack());
  await expect(nav.getByRole("tab").first()).toHaveAttribute("aria-selected","true");
  await page.getByRole("button", {name: /Все нейросети/}).click();
  await expect(page.getByRole("button", {name:"Muse Image 2 — готовится к подключению"})).toBeDisabled();
  await page.getByRole("button", {name:"Видео", exact:true}).click();
  await expect(page.getByRole("button", {name:"HappyWan — готовится к подключению"})).toBeDisabled();
  expect(calls).toContain("/api/v1/me");
  expect(await page.evaluate(() => typeof (window as any).Telegram)).toBe("undefined");
});

test("Telegram launch data is not accepted by MAX entry point", async ({page}) => {
  await page.route("https://st.max.ru/js/max-web-app.js", r => r.fulfill({body:"", contentType:"application/javascript"}));
  let meCalled = false;
  await page.route("**/api/v1/**", route => {
    if(route.request().url().includes("/api/v1/me")) meCalled = true;
    return route.fulfill({json:{bot_username:"test_max_bot",enabled:false}});
  });
  await page.goto("/app/#tgWebAppData=" + encodeURIComponent(signed));
  await expect(page.getByRole("button", {name:/MAX/})).toBeVisible({timeout:15000});
  expect(meCalled).toBe(false);
});

test("native image studio uses a server-confirmed intent, not the legacy submission", async ({page}) => {
  const submitted: any[]=[];
  const model={key:"synthetic-image",display_name:"Synthetic QA",credits:1,native_generation:true,available_in_studio:true,modes:["text","image"],counts:[1],max_refs:2,price_per_output:true};
  await page.route("https://st.max.ru/js/max-web-app.js", r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/v1/**", async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/models/image")return route.fulfill({json:[model]});
    if(path==="/api/v1/catalog")return route.fulfill({json:{cards:{image:["Synthetic QA"],video:[],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return route.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/generate/image/quote")return route.fulfill({json:{quote_revision:1,cost_minor:100,cost_credits:1,balance_credits:10,can_run:true}});
    if(path==="/api/v1/generate/image"&&route.request().method()==="POST"){
      const body=route.request().postDataJSON();submitted.push(body);
      return route.fulfill({status:202,json:{id:101,model:model.key,gen_type:"image",status:"pending",native_generation:true,publication_allowed:false,prompt:body.prompt}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");
  await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:"Создать фото — главный сценарий"}).click();
  await page.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Synthetic QA prompt");
  await page.getByRole("complementary").getByRole("button",{name:"Создать",exact:true}).click();
  await expect.poll(()=>submitted.length).toBe(1);
  expect(submitted[0]).toMatchObject({model:model.key,prompt:"Synthetic QA prompt",quoted_minor:100,quote_revision:1,mode:"text",reference_ids:[]});
  expect(submitted[0].request_key).toMatch(/^[a-f0-9-]{36}$/);
});
