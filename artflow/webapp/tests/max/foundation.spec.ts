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
  const model={key:"synthetic-image",display_name:"Synthetic QA",credits:1,native_generation:true,available_in_studio:true,modes:["text","image"],counts:[1],max_refs:2,price_per_output:true,quality_options:[{value:"1K",credits:1},{value:"4K",credits:2}],quality_prices:{"1K":1,"4K":2}};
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
    if(path==="/api/v1/generate/image/quote")return route.fulfill({json:{quote_revision:1,cost_minor:200,cost_credits:2,balance_credits:10,can_run:true}});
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
  await page.getByRole("button",{name:"4K",exact:true}).click();
  await page.getByRole("complementary").getByRole("button",{name:"Создать",exact:true}).click();
  await expect.poll(()=>submitted.length).toBe(1);
  expect(submitted[0]).toMatchObject({model:model.key,prompt:"Synthetic QA prompt",quoted_minor:200,quote_revision:1,quality:"4K",mode:"text",reference_ids:[]});
  expect(submitted[0].request_key).toMatch(/^[a-f0-9-]{36}$/);
});

test("native result publication requires explicit confirmation and can be removed", async ({page}) => {
  let published=false;
  const mutations: string[]=[];
  const id=101;
  const job=()=>({id,model:"synthetic-image",gen_type:"image",status:"done",native_generation:true,
    publication_allowed:true,is_public_feed:published,prompt:"Synthetic private work",
    result_url:"/api/v1/media/00000000-0000-4000-8000-000000000001",created_at:new Date().toISOString()});
  await page.route("https://st.max.ru/js/max-web-app.js", r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/catalog")return route.fulfill({json:{cards:{image:[],video:[],music:[]},variants:[],generation_enabled:false}});
    if(path==="/api/v1/payment-options")return route.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/history")return route.fulfill({json:[job()]});
    if(path===`/api/v1/generations/${id}`)return route.fulfill({json:job()});
    if(path===`/api/web/feed/generations/${id}/publish`){
      mutations.push("publish");published=true;return route.fulfill({json:{is_public_feed:true}});
    }
    if(path===`/api/v1/feed/${id}/remove`){
      mutations.push("remove");published=false;return route.fulfill({json:{is_public_feed:false}});
    }
    if(path.startsWith("/api/v1/media/"))return route.fulfill({status:404});
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");
  await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:/Synthetic private work/}).click();
  await page.getByRole("button",{name:"Опубликовать",exact:true}).click();
  expect(mutations).toEqual([]);
  await page.getByRole("button",{name:"Подтвердить публикацию",exact:true}).click();
  await expect.poll(()=>mutations).toEqual(["publish"]);
  await page.getByRole("button",{name:"Убрать из ленты",exact:true}).click();
  await expect.poll(()=>mutations).toEqual(["publish","remove"]);
});

test("native repeat opens from a deep link without spending and waits for exact quote confirmation",async({page})=>{
  const submitted:any[]=[];
  const recipe="00000000-0000-4000-8000-000000000002";
  const item={id:101,model:"synthetic-image",gen_type:"image",native_generation:true,repeat_available:true,prompt_hidden:true,result_url:"/api/v1/feed-media/synthetic/0"};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    if(path.startsWith("/api/v1/feed-media/"))return route.fulfill({status:404});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/feed")return route.fulfill({json:[item]});
    if(path==="/api/v1/catalog")return route.fulfill({json:{cards:{image:[],video:[],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return route.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/feed/101/repeat-plan")return route.fulfill({json:{recipe_key:recipe,model:item.model,kind:"image",reference_count:0,count:1,mode:"text"}});
    if(path==="/api/v1/feed/101/repeat-quote")return route.fulfill({json:{quote_revision:1,cost_minor:100,cost_credits:1,balance_credits:10,can_run:true}});
    if(path==="/api/v1/feed/101/repeat"){
      const body=route.request().postDataJSON();submitted.push(body);
      return route.fulfill({status:202,json:{id:201,model:item.model,gen_type:"image",status:"pending",native_generation:true,prompt_hidden:true,source_feed_gen_id:101}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/app/?startapp=remix_101");
  const dialog=page.getByRole("dialog",{name:"Повторить работу"});
  await expect(dialog).toBeVisible({timeout:15000});
  expect(submitted).toEqual([]);
  await dialog.getByRole("button",{name:"Проверить стоимость",exact:true}).click();
  expect(submitted).toEqual([]);
  await dialog.getByRole("button",{name:"Подтвердить повтор",exact:true}).click();
  await expect.poll(()=>submitted.length).toBe(1);
  expect(submitted[0]).toMatchObject({recipe_key:recipe,reference_ids:[],quote_revision:1,quoted_minor:100});
  expect(submitted[0]).not.toHaveProperty("prompt");
});

test("approved native library prompt prepares an editable draft without launching generation",async({page})=>{
  const model={key:"synthetic-image",display_name:"Synthetic QA",credits:1,native_generation:true,available_in_studio:true,modes:["text"],counts:[1],max_refs:0,price_per_output:true};
  const item={id:101,title:"Synthetic public prompt",model:model.key,native_library:true,status:"approved",prompt_text:"Synthetic approved text",tags:[],likes:0};
  let used=0,submitted=0;
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false,native_library_enabled:true}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/models/image")return route.fulfill({json:[model]});
    if(path==="/api/v1/catalog")return route.fulfill({json:{cards:{image:[],video:[],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return route.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/prompts")return route.fulfill({json:{items:[item],total:1}});
    if(path==="/api/v1/prompts/101")return route.fulfill({json:item});
    if(path==="/api/v1/prompts/101/use"){used++;return route.fulfill({json:item});}
    if(path==="/api/v1/generate/image"&&route.request().method()==="POST"){submitted++;return route.fulfill({status:500});}
    return route.fulfill({json:[]});
  });
  await page.goto("/app/?startapp=prompt_101");
  const dialog=page.getByRole("dialog",{name:item.title});
  await expect(dialog).toBeVisible({timeout:15000});
  expect(used).toBe(0);
  await dialog.getByRole("button",{name:"Использовать задание",exact:true}).click();
  await expect(page.getByPlaceholder("Сцена, стиль, свет, движение, детали")).toHaveValue(item.prompt_text);
  await expect(page.getByPlaceholder("Сцена, стиль, свет, движение, детали")).toBeEditable();
  expect(used).toBe(1);expect(submitted).toBe(0);
});

test("native trend deep link displays custom ordered slots and submits only after explicit quote",async({page})=>{
  const submitted:any[]=[];
  const recipe="00000000-0000-4000-8000-000000000003";
  const refIds=["00000000-0000-4000-8000-000000000004","00000000-0000-4000-8000-000000000005"];
  const model={key:"synthetic-image",display_name:"Synthetic QA",credits:1,native_generation:true,available_in_studio:true,modes:["image"],counts:[1],max_refs:2,price_per_output:true};
  const item={id:101,model:model.key,kind:"image",title:"Synthetic trend",native_trend:true,reference_count:2};
  let uploaded=0;
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false,native_trends_enabled:true}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/models/image")return route.fulfill({json:[model]});
    if(path==="/api/v1/trends")return route.fulfill({json:[item]});
    if(path==="/api/v1/trends/101")return route.fulfill({json:item});
    if(path==="/api/v1/catalog")return route.fulfill({json:{cards:{image:[],video:[],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return route.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/trends/101/native-plan")return route.fulfill({json:{recipe_key:recipe,model:item.model,kind:"image",reference_count:2,reference_slots:["Ваше лицо","Ваше лицо с макияжем"],count:1,mode:"image"}});
    if(path==="/api/v1/media/reference"&&route.request().method()==="PUT")return route.fulfill({status:201,json:{id:refIds[uploaded++],kind:"image",content_type:"image/png"}});
    if(path.startsWith("/api/v1/media/"))return route.fulfill({status:404});
    if(path==="/api/v1/trends/101/native-quote")return route.fulfill({json:{quote_revision:1,cost_minor:100,cost_credits:1,balance_credits:10,can_run:true}});
    if(path==="/api/v1/trends/101/native-run"){
      const body=route.request().postDataJSON();submitted.push(body);
      return route.fulfill({status:202,json:{id:201,model:item.model,gen_type:"image",status:"pending",native_generation:true,prompt_hidden:true,curated_trend_id:101}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/app/?startapp=trend_101");
  const dialog=page.getByRole("dialog",{name:"Повторить тренд"});
  await expect(dialog).toBeVisible({timeout:15000});
  expect(submitted).toEqual([]);
  const file={name:"synthetic.png",mimeType:"image/png",buffer:Buffer.from("synthetic bytes")};
  await dialog.getByLabel("Ваше лицо",{exact:true}).setInputFiles(file);
  await expect.poll(()=>uploaded).toBe(1);
  await dialog.getByLabel("Ваше лицо с макияжем",{exact:true}).setInputFiles(file);
  await expect.poll(()=>uploaded).toBe(2);
  await dialog.getByRole("button",{name:"Проверить стоимость",exact:true}).click();
  expect(submitted).toEqual([]);
  await dialog.getByRole("button",{name:"Подтвердить повтор",exact:true}).click();
  await expect.poll(()=>submitted.length).toBe(1);
  expect(submitted[0]).toMatchObject({recipe_key:recipe,reference_ids:refIds,quote_revision:1,quoted_minor:100});
  expect(submitted[0]).not.toHaveProperty("prompt");
});
