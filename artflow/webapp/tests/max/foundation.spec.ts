import { createHash } from "node:crypto";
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

test("Grok fixed two-image bundle submits one quote at the task price", async ({page}) => {
  const submitted: any[]=[],quotes:any[]=[];
  const model={key:"grok-imagine/text-to-image",display_name:"Grok Imagine",credits:2,native_generation:true,available_in_studio:true,modes:["text"],counts:[2],max_refs:0,price_per_output:false,fixed_bundle_outputs:2,aspect_ratios:["1:1"]};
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
    if(path==="/api/v1/catalog")return route.fulfill({json:{cards:{image:["Grok Imagine"],video:[],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return route.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/generate/image/quote"){quotes.push(route.request().postDataJSON());return route.fulfill({json:{quote_revision:1,cost_minor:200,cost_credits:2,balance_credits:10,can_run:true}});}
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
  await expect(page.getByText("2 изображения за одну задачу",{exact:true})).toBeVisible();
  await page.getByRole("complementary").getByRole("button",{name:"Создать",exact:true}).click();
  await expect.poll(()=>submitted.length).toBe(1);
  expect(submitted[0]).toMatchObject({model:model.key,prompt:"Synthetic QA prompt",quoted_minor:200,quote_revision:1,count:2,mode:"text",reference_ids:[]});
  expect(quotes[0]).toMatchObject({count:2,model:model.key});
  expect(submitted[0].request_key).toMatch(/^[a-f0-9-]{36}$/);
});

test("Wan Image four outputs retain one task price in the native composer", async ({page}) => {
  const submitted: any[]=[],quotes:any[]=[];
  const model={key:"wan/2-7-image",display_name:"Wan Image",credits:1.5,native_generation:true,available_in_studio:true,modes:["text"],counts:[1,2,4],max_refs:0,price_per_output:false,task_price_for_counts:true,quality_options:[{value:"1K",credits:1.5},{value:"2K",credits:2}],aspect_ratios:["1:1"]};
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
    if(path==="/api/v1/catalog")return route.fulfill({json:{cards:{image:["Wan Image"],video:[],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return route.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/generate/image/quote"){quotes.push(route.request().postDataJSON());return route.fulfill({json:{quote_revision:1,cost_minor:150,cost_credits:1.5,balance_credits:10,can_run:true}});}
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
  await expect(page.getByText("Одна цена за задачу, независимо от количества изображений",{exact:true})).toBeVisible();
  await page.getByRole("group",{name:"Результатов в задаче"}).getByRole("button",{name:"4",exact:true}).click();
  await page.getByRole("complementary").getByRole("button",{name:"Создать",exact:true}).click();
  await expect.poll(()=>submitted.length).toBe(1);
  expect(submitted[0]).toMatchObject({model:model.key,prompt:"Synthetic QA prompt",quoted_minor:150,quote_revision:1,count:4,mode:"text",reference_ids:[]});
  expect(quotes[0]).toMatchObject({count:4,model:model.key});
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

test("native HappyWan uploads typed refs and confirms exact measured seconds before admission", async ({page}) => {
  const submitted:any[]=[];const uploads:string[]=[];let quoteCalls=0;
  const largeVideo=Buffer.alloc(21*1024*1024,23),partSize=2*1024*1024;
  const sha=(bytes:Buffer|string)=>createHash("sha256").update(bytes).digest("hex");
  const partHashes=Array.from({length:Math.ceil(largeVideo.length/partSize)},(_,i)=>sha(largeVideo.subarray(i*partSize,(i+1)*partSize)));
  const receivedParts:number[]=[];const uploadSession="10000000-0000-4000-8000-000000000022";
  const ids=["00000000-0000-4000-8000-000000000011","00000000-0000-4000-8000-000000000012","00000000-0000-4000-8000-000000000013"];
  const model={key:"happywan",display_name:"HappyWan",credits:10,native_generation:true,native_omni:true,generate_audio_option:true,
    available_in_studio:true,modes:["text","image","video","audio"],aspect_ratios:["9:16","adaptive","1:1","16:9","4:3","3:4","21:9"],resolution_options:["720p"],
    duration_options:Array.from({length:44},(_,i)=>i+2),counts:[1],max_refs:50,reference_limits:{image:50,video:10,audio:10},is_per_second:true};
  await page.route("https://st.max.ru/js/max-web-app.js", r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/web/**",route=>route.fulfill({status:500,json:{error:"legacy API must not be used"}}));
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:1000,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/models/video")return route.fulfill({json:[model]});
    if(path==="/api/v1/catalog")return route.fulfill({json:{cards:{image:[],video:["HappyWan"],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return route.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/media-uploads/policy")return route.fulfill({json:{max_bytes:100*1024*1024,chunk_bytes:partSize}});
    if(path==="/api/v1/media-uploads"){
      const body=route.request().postDataJSON();expect(body.size_bytes).toBe(largeVideo.length);
      expect(body.manifest_sha256).toBe(sha(partHashes.join("")));
      return route.fulfill({json:{id:uploadSession,status:"active",chunk_bytes:partSize,size_bytes:largeVideo.length,received:[{index:0,sha256:partHashes[0]}]}});
    }
    if(path.startsWith("/api/v1/media-uploads/"+uploadSession+"/chunks/")){
      const index=Number(path.split("/").pop());expect(route.request().headers()["x-chunk-sha256"]).toBe(partHashes[index]);
      expect(sha(route.request().postDataBuffer()!)).toBe(partHashes[index]);receivedParts.push(index);
      return route.fulfill({json:{index,sha256:partHashes[index]}});
    }
    if(path==="/api/v1/media-uploads/"+uploadSession+"/finalize"){
      uploads.push("video");return route.fulfill({json:{id:uploadSession,status:"complete",media:{id:ids[1],kind:"video",purpose:"reference",content_type:"video/mp4",size:largeVideo.length}}});
    }
    if(path==="/api/v1/media/"+ids[1])return route.fulfill({body:largeVideo,contentType:"application/octet-stream",headers:{"X-Media-Content-Type":"video/mp4","Content-Length":String(largeVideo.length)}});
    if(path==="/api/v1/media/reference"){
      expect(route.request().method()).toBe("PUT");
      const kind=route.request().headers()["content-type"].split("/")[0];const index=uploads.length;uploads.push(kind);
      return route.fulfill({status:201,json:{id:ids[index],kind}});
    }
    if(path==="/api/v1/generate/video/quote"){
      const body=route.request().postDataJSON();quoteCalls++;
      const us=body.reference_ids?.includes(ids[1])?7250000:5000000;
      return route.fulfill({json:{quote_revision:4,cost_minor:us===7250000?7250:5000,cost_credits:us===7250000?72.5:50,balance_credits:1000,can_run:true,billable_duration_us:us}});
    }
    if(path.startsWith("/api/v1/generation-intents/"))return route.fulfill({status:404,json:{error:"not found"}});
    if(path==="/api/v1/generate/video"&&route.request().method()==="POST"){
      const body=route.request().postDataJSON();submitted.push(body);
      return route.fulfill({status:202,json:{id:202,model:model.key,gen_type:"video",status:"pending",native_generation:true,publication_allowed:false,prompt:body.prompt}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");
  await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:/Оживить фото/}).first().click();
  await page.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Сцена @Image 1 @Video 1 @Audio 1");
  await page.getByLabel("Режим HappyWan").selectOption("reference");
  const ratio=page.getByRole("region",{name:"Студия HappyWan"}).getByLabel("Формат");
  await expect(ratio.locator("option")).toHaveCount(7);
  await ratio.selectOption("16:9");
  await expect(page.getByRole("option",{name:/редактирование видео/})).toHaveAttribute("disabled","");
  await page.getByLabel("Загрузить фото HappyWan").setInputFiles({name:"ref.png",mimeType:"image/png",buffer:Buffer.from("synthetic image")});
  await expect(page.getByText("@Image 1",{exact:true})).toBeVisible();
  await page.getByLabel("Загрузить видео HappyWan").setInputFiles({name:"ref.mp4",mimeType:"video/mp4",buffer:largeVideo});
  await expect(page.getByText("@Video 1",{exact:true})).toBeVisible();
  await page.getByRole("button",{name:"Просмотреть",exact:true}).nth(1).click();
  await expect(page.getByText("Файл сохранён. Предпросмотр файлов больше 20 МиБ недоступен.")).toBeVisible();
  await expect(page.getByRole("button",{name:"Скачать оригинал",exact:true})).toBeVisible();
  await page.getByLabel("Загрузить аудио HappyWan").setInputFiles({name:"ref.wav",mimeType:"audio/wav",buffer:Buffer.from("synthetic audio")});
  await expect(page.getByText("@Audio 1",{exact:true})).toBeVisible();
  await page.getByLabel("Видео со звуком").uncheck();
  await expect(page.getByText("7.25 сек к оплате")).toBeVisible();
  expect(submitted).toHaveLength(0);
  await page.getByRole("complementary").getByRole("button",{name:"Создать видео",exact:true}).click();
  await expect(page.getByText("Видеореференсы: 2.25 сек")).toBeVisible();
  expect(submitted).toHaveLength(0);
  await page.getByRole("button",{name:/Запустить за 72.5/}).click();
  await expect.poll(()=>submitted.length).toBe(1);
  expect(uploads).toEqual(["image","video","audio"]);
  expect(receivedParts).toEqual(partHashes.slice(1).map((_,index)=>index+1));
  expect(quoteCalls).toBeGreaterThan(1);
  expect(submitted[0]).toMatchObject({model:"happywan",mode:"video",prompt:"Сцена @Image 1 @Video 1 @Audio 1",reference_ids:ids,generate_audio:false,duration:5,aspect_ratio:"16:9",quoted_minor:7250,quote_revision:4});
});

test("MAX assistant and video analysis explicitly confirm zero and paid quotes and recover own text",async({page})=>{
  const submitted:any[]=[];const history:any[]=[];const legacy:string[]=[];
  const models=[
    {key:"max-assistant",display_name:"AI-помощник",native_generation:true,modes:["text"],credits:0},
    {key:"max-video-prompt",display_name:"Видео → промпт",native_generation:true,modes:["video"],credits:3},
    {key:"max-photo-prompt",display_name:"Фото → промпт",native_generation:true,modes:["image"],credits:0},
  ];
  const ref="00000000-0000-4000-8000-000000000077";
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:100,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/models/assistant")return route.fulfill({json:[models[0]]});
    if(path==="/api/v1/models/analysis")return route.fulfill({json:models.slice(1)});
    if(path==="/api/v1/history")return route.fulfill({json:history});
    if(path==="/api/v1/catalog")return route.fulfill({json:{cards:{image:[],video:[],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return route.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/media/reference"){expect(route.request().method()).toBe("PUT");return route.fulfill({status:201,json:{id:ref,kind:"video"}});}
    if(path.endsWith("/quote")){
      const body=route.request().postDataJSON();const price=body.model==="max-video-prompt"?300:0;
      return route.fulfill({json:{quote_revision:1,cost_minor:price,cost_credits:price/100,balance_credits:100,can_run:true}});
    }
    if(path==="/api/v1/generate/assistant"||path==="/api/v1/generate/analysis"){
      const body=route.request().postDataJSON();submitted.push(body);
      const gen_type=path.endsWith("assistant")?"assistant":"analysis";
      const task={id:100+submitted.length,gen_type,native_generation:true,status:"pending",model:body.model,prompt:body.prompt,created_at:new Date().toISOString()};
      history.unshift(task);return route.fulfill({status:202,json:task});
    }
    if(path.startsWith("/api/v1/generations/")){
      const task=history.find(row=>String(row.id)===path.split("/").at(-1));if(!task)return route.fulfill({status:404,json:{}});
      Object.assign(task,{status:"done",result:{text:task.gen_type==="assistant"?"Синтетический ответ":"Промпт с кадров"}});
      return route.fulfill({json:task});
    }
    if(path.startsWith("/api/v1/generation-intents/"))return route.fulfill({status:404,json:{}});
    if(["/api/v1/assistant","/api/v1/photo-prompt","/api/v1/video-prompt"].includes(path))legacy.push(path);
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");
  const nav=page.getByRole("navigation",{name:"Основная навигация"});
  await expect(nav).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:"AI-помощник",exact:true}).first().click();
  await page.getByLabel("Сообщение помощнику").fill("Тестовая идея");
  await page.getByRole("button",{name:"Проверить стоимость",exact:true}).click();
  await expect(page.getByText("Бесплатно",{exact:true})).toBeVisible();
  expect(submitted).toHaveLength(0);
  await page.getByRole("button",{name:"Подтвердить бесплатный запуск"}).click();
  await expect(page.getByRole("log")).toContainText("Синтетический ответ",{timeout:12000});
  expect(submitted[0]).toMatchObject({model:"max-assistant",quoted_minor:0,prompt:"Тестовая идея",conversation:[]});
  await nav.getByRole("tab").first().click();
  await page.getByRole("button",{name:"Инструменты",exact:true}).first().click();
  const panel=page.getByLabel("Видео → промпт",{exact:true});
  await expect(panel.getByLabel("Выбрать видео для анализа")).toBeEnabled();
  await panel.getByLabel("Выбрать видео для анализа").setInputFiles({name:"test.mp4",mimeType:"video/mp4",buffer:Buffer.from("synthetic video")});
  await expect(panel.getByText("test.mp4",{exact:false})).toBeVisible();
  await panel.getByRole("button",{name:"Проверить стоимость"}).click();
  await expect(panel.getByText("3 кр.",{exact:true})).toBeVisible();
  expect(submitted).toHaveLength(1);
  await panel.getByRole("button",{name:"Запустить за 3 кр."}).click();
  await expect(panel.getByLabel("Готовый промпт")).toHaveValue("Промпт с кадров",{timeout:12000});
  expect(submitted[1]).toMatchObject({model:"max-video-prompt",quoted_minor:300,mode:"video",reference_ids:[ref]});
  expect(legacy).toEqual([]);
});

test("MAX native top-up requires price confirmation and recovers one admitted invoice",async({page})=>{
  const q={plan_key:"credits_15",provider:"lava",label:"15",credits_minor:1500,price_rub_minor:15050,currency:"RUB",quote:"b".repeat(64)};
  const id="00000000-0000-4000-8000-000000000077";
  const posts:any[]=[];let status="awaiting_payment";
  const inv=()=>({...q,id,status,active:status!=="paid",can_cancel:false,expires_at:new Date(Date.now()+600000).toISOString(),checkout_url:status==="paid"?null:"https://checkout.example.test/pay"});
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}},openLink:(url:string)=>{(window as any).__checkout=url;}};},signed);
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:status==="paid"?15:0,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/plans")return route.fulfill({json:[q]});
    if(path==="/api/v1/payments/quote")return route.fulfill({json:q});
    if(path==="/api/v1/payments/active")return route.fulfill({json:posts.length&&status!=="paid"?inv():null});
    if(path.startsWith("/api/v1/payments/intents/"))return route.fulfill({json:inv()});
    if(path==="/api/v1/payments/invoices"&&route.request().method()==="POST"){posts.push(route.request().postDataJSON());return route.fulfill({status:503,json:{detail:"Synthetic lost response"}});}
    if(path.startsWith("/api/v1/payments/invoices/"))return route.fulfill({json:inv()});
    if(path.includes("/topup/"))throw Error("legacy topup called");
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");
  await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  const open=()=>page.getByRole("button",{name:"Баланс — Пополнить"}).click();
  await open();
  await page.getByRole("button",{name:/15 💋.*150,50 ₽/}).click();
  await expect(page.getByRole("heading",{name:"Оплата",exact:true})).toBeVisible();
  expect(posts).toHaveLength(0);
  await page.getByLabel("Email для чека").fill("buyer@example.test");
  await page.getByRole("button",{name:"Оплатить 150,50 ₽"}).click();
  await expect(page.getByText("Ожидает оплаты")).toBeVisible();
  expect(posts).toHaveLength(1);expect(posts[0]).toMatchObject({plan_key:q.plan_key,price_rub_minor:15050,credits_minor:1500,email:"buyer@example.test",quote:q.quote});
  await expect.poll(()=>page.evaluate(()=>localStorage.getItem("apix:max:payment-intent:1"))).toBe(posts[0].request_key);
  expect(await page.evaluate(()=>(window as any).__checkout)).toBeUndefined();
  await page.reload();await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await open();await expect(page.getByText("Ожидает оплаты")).toBeVisible();
  await page.getByRole("button",{name:"Перейти к оплате"}).click();
  expect(await page.evaluate(()=>(window as any).__checkout)).toBe("https://checkout.example.test/pay");
  status="paid";await expect(page.getByRole("button",{name:"Проверить оплату"})).toHaveCount(0);
  await expect(page.getByText("Оплата подтверждена")).toBeVisible({timeout:10000});expect(posts).toHaveLength(1);
  await expect.poll(()=>page.evaluate(()=>localStorage.getItem("apix:max:payment-intent:1"))).toBe(null);
});

test("MAX payment admin uses revised native package config and owner receipt history",async({page})=>{
  const plans=[{plan_key:"credits_15",label:"мини",credits_minor:1500,price_rub_minor:15000,plan_revision:1,binding_revision:0,plan_enabled:false,binding_enabled:false,provider:"lava",merchant_ref:null,offer_id:null,product_name:null,offer_name:null}];
  const patches:any[]=[];
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:15,language:"ru",miniapp_ux2_available:true,is_admin:false,payment_admin:true}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/payments/active")return route.fulfill({json:null});
    if(path==="/api/v1/payments/history")return route.fulfill({json:[]});
    if(path==="/api/v1/max-admin/payments")return route.fulfill({json:{merchant_ref:"synthetic",activation_allowed:false,plans}});
    if(path==="/api/v1/max-admin/payments/credits_15"&&route.request().method()==="PATCH"){
      const body=route.request().postDataJSON();patches.push(body);
      return route.fulfill({json:{...plans[0],...body,plan_revision:2,binding_revision:1,merchant_ref:"synthetic"}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");
  await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:"Баланс — Пополнить"}).click();
  await page.getByRole("button",{name:"История платежей и настройки"}).click();
  await expect(page.getByText("Платежей пока нет.",{exact:false})).toBeVisible();
  await expect(page.getByRole("heading",{name:"Настройки пополнений MAX"})).toBeVisible();
  await page.getByRole("button",{name:/мини · 150 ₽ · Выкл/}).click();
  await page.getByLabel("Цена, ₽").fill("151,25");
  await page.getByLabel("UUID предложения Lava.TOP").fill("00000000-0000-4000-8000-000000000022");
  await page.getByLabel("Название продукта").fill("Synthetic product");
  await page.getByLabel("Название предложения").fill("Synthetic offer");
  await expect(page.getByRole("checkbox",{name:"Разрешить эту оплату"})).toBeDisabled();
  await page.getByRole("button",{name:"Сохранить настройки"}).click();
  await expect(page.getByText("Настройки сохранены.",{exact:false})).toBeVisible();
  expect(patches).toHaveLength(1);
  expect(patches[0]).toMatchObject({expected_plan_revision:1,expected_binding_revision:0,credits_minor:1500,price_rub_minor:15125,enabled:false});
});

test("MAX payment method is provider-neutral and confirmed checkout opens once",async({page})=>{
  const lava={plan_key:"credits_15",provider:"lava",label:"15",credits_minor:1500,price_rub_minor:15000,currency:"RUB",quote:"a".repeat(64)};
  const tbank={...lava,provider:"tbank",quote:"c".repeat(64)};
  const posts:any[]=[];const id="00000000-0000-4000-8000-000000000033";
  let status="pending_create";const invoice=()=>({...tbank,id,status,active:true,can_cancel:status==="pending_create",expires_at:new Date(Date.now()+600000).toISOString(),checkout_url:status==="awaiting_payment"?"https://checkout.example.test/pay":null});
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}},openLink:(url:string)=>{((window as any).__checkoutCalls??=[]).push(url);}};},signed);
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/plans")return route.fulfill({json:[lava,tbank]});
    if(path==="/api/v1/payments/active")return route.fulfill({json:posts.length?invoice():null});
    if(path==="/api/v1/payments/quote"){expect(route.request().postDataJSON().provider).toBe("tbank");return route.fulfill({json:tbank});}
    if(path==="/api/v1/payments/invoices"){posts.push(route.request().postDataJSON());return route.fulfill({status:202,json:invoice()});}
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:"Баланс — Пополнить"}).click();
  await expect(page.getByRole("button",{name:/15 💋.*Способ 1/})).toBeVisible();
  await page.getByRole("button",{name:/15 💋.*Способ 2/}).click();
  await expect(page.getByText("15 💋 за 150 ₽ · Карта / СБП")).toBeVisible();
  await page.getByLabel("Email для чека").fill("buyer@example.test");
  await page.getByRole("button",{name:"Оплатить 150 ₽"}).click();
  await expect(page.getByText("Счёт в очереди на создание")).toBeVisible();
  expect(posts).toHaveLength(1);
  expect(posts[0]).toMatchObject({plan_key:tbank.plan_key,provider:"tbank",quote:tbank.quote,price_rub_minor:15000});
  expect(await page.evaluate(()=>(window as any).__checkoutCalls)).toBeUndefined();
  status="awaiting_payment";
  await expect(page.getByRole("button",{name:"Проверить оплату"})).toHaveCount(0);
  await expect.poll(()=>page.evaluate(()=>(window as any).__checkoutCalls),{timeout:10000}).toEqual(["https://checkout.example.test/pay"]);
  await expect(page.getByRole("button",{name:"Перейти к оплате"})).toBeEnabled();
  expect(await page.evaluate(()=>(window as any).__checkoutCalls)).toEqual(["https://checkout.example.test/pay"]);
  expect(posts).toHaveLength(1);
});

test("MAX partner cabinet uses native signed account links and does not promise inactive commission",async({page})=>{
  const code="abcdefghijklmnop";
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  const partnerCalls:string[]=[];
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    if(path.includes("referral"))partnerCalls.push(path);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false,native_referrals_enabled:true,referral_admin:false}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/referrals/native"){
      expect(route.request().headers()["x-max-init-data"]).toBe(signed);
      return route.fulfill({json:{enabled:true,commissions_enabled:false,code,bot_link:"https://max.ru/test_max_bot?start=ref_"+code,miniapp_link:"https://max.ru/test_max_bot?startapp=ref_"+code,counts:{l1:1,l2:2,l3:0},policy:null,balance_minor:0,earned_minor:0,ledger:[]}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");const nav=page.getByRole("navigation",{name:"Основная навигация"});
  await expect(nav).toBeVisible({timeout:15000});
  await nav.getByRole("tab",{name:"Профиль"}).click();
  await page.getByRole("button",{name:"Партнёрский кабинет"}).click();
  await expect(page.getByText("Начисления пока отключены.",{exact:false})).toBeVisible();
  await expect(page.getByLabel("Ссылка бота")).toHaveValue("https://max.ru/test_max_bot?start=ref_"+code);
  await expect(page.getByLabel("Ссылка студии")).toHaveValue("https://max.ru/test_max_bot?startapp=ref_"+code);
  await expect(page.getByText("Вывод и обмен пока закрыты.")).toBeVisible();
  expect(partnerCalls).toEqual(["/api/v1/referrals/native","/api/v1/referrals/operations/history"]);
});

test("MAX referral exchange requires exact quote and explicit confirmation",async({page})=>{
  const code="abcdefghijklmnop",posts:any[]=[];
  const id="00000000-0000-4000-8000-000000000044";
  const operation={id,kind:"exchange",status:"exchanged",active:false,version:1,amount_minor:10000,credits_minor:1000,rate_minor:1000,created_at:new Date().toISOString()};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/**",async route=>{
    const routePath=new URL(route.request().url()).pathname;
    if(routePath==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(routePath==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    if(routePath==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false,native_referrals_enabled:true,referral_admin:false,referral_cashouts_enabled:true}});
    if(routePath==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(routePath==="/api/v1/referrals/native")return route.fulfill({json:{enabled:true,commissions_enabled:true,code,bot_link:"https://max.ru/test_max_bot?start=ref_"+code,miniapp_link:null,counts:{l1:1,l2:0,l3:0},policy:{revision:1,enabled:true,l1_bps:4000,l2_bps:700,l3_bps:300,first_bonus_minor:300},balance_minor:posts.length?190000:200000,available_minor:posts.length?190000:200000,held_minor:0,debt_minor:0,earned_minor:200000,ledger:[],cashouts_enabled:true}});
    if(routePath==="/api/v1/referrals/operations/history")return route.fulfill({json:posts.length?[operation]:[]});
    if(routePath==="/api/v1/referrals/operations/quote")return route.fulfill({json:{kind:"exchange",amount_minor:10000,credits_minor:1000,rate_minor:1000,revision:1,minimum_minor:10000,available_minor:200000,can_submit:true}});
    if(routePath==="/api/v1/referrals/operations"){posts.push(route.request().postDataJSON());return route.fulfill({status:202,json:operation});}
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");const nav=page.getByRole("navigation",{name:"Основная навигация"});
  await expect(nav).toBeVisible({timeout:15000});
  await nav.getByRole("tab",{name:"Профиль"}).click();
  await page.getByRole("button",{name:"Партнёрский кабинет"}).click();
  await page.getByLabel("Сумма, ₽").fill("100");
  await page.getByRole("button",{name:"Проверить условия"}).click();
  await expect(page.getByText("100 ₽ → 10 💋",{exact:true})).toBeVisible();
  expect(posts).toHaveLength(0);
  await page.getByRole("button",{name:"Подтвердить обмен"}).click();
  await expect(page.getByText("100 ₽ · Кредиты начислены",{exact:true})).toBeVisible();
  expect(posts).toHaveLength(1);
  expect(posts[0]).toMatchObject({kind:"exchange",amount_minor:10000,quoted_credits_minor:1000,expected_revision:1});
});

test("MAX original author reward history and separately gated admin policy",async({page})=>{
  const code="abcdefghijklmnop",updates:any[]=[];
  const policy={revision:1,enabled:false,l1_bps:4000,l2_bps:700,l3_bps:300,first_bonus_minor:300,withdraw_min_minor:100000,exchange_min_minor:10000,exchange_rate_minor:1000};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false,native_referrals_enabled:true,referral_admin:true}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/referrals/native")return route.fulfill({json:{enabled:true,commissions_enabled:false,code,bot_link:null,miniapp_link:null,counts:{l1:0,l2:0,l3:0},policy:null,balance_minor:500,earned_minor:500,feed_earned_minor:500,commission_earned_minor:0,feed_reward_history:[{root_id:42,amount_minor:500,created_at:"2026-12-25T10:00:00Z"}],ledger:[]}});
    if(path==="/api/v1/max-admin/referrals")return route.fulfill({json:{activation_allowed:false,policy}});
    if(path==="/api/v1/max-admin/referral-risk")return route.fulfill({json:{activation_allowed:false,policy:{revision:1,enabled:false,window_minutes:60,min_l1:25,inactive_bps:9500}}});
    if(path==="/api/v1/max-admin/feed-rewards"){
      expect(route.request().headers()["x-max-init-data"]).toBe(signed);
      if(route.request().method()==="PATCH"){updates.push(route.request().postDataJSON());return route.fulfill({json:{revision:2,enabled:false,reward_minor:600}});}
      return route.fulfill({json:{activation_allowed:false,policy:{revision:1,enabled:false,reward_minor:500}}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");const nav=page.getByRole("navigation",{name:"Основная навигация"});
  await expect(nav).toBeVisible({timeout:15000});
  await nav.getByRole("tab",{name:"Профиль"}).click();
  await page.getByRole("button",{name:"Партнёрский кабинет"}).click();
  await expect(page.getByText("Повтор вашей работы #42",{exact:false})).toBeVisible();
  await expect(page.getByRole("checkbox",{name:"Включить для новых повторов"})).toBeDisabled();
  await page.getByLabel("Фиксированная награда за завершённый повтор, ₽").fill("6");
  expect(updates).toHaveLength(0);
  await page.getByRole("button",{name:"Сохранить награду"}).click();
  await expect(page.getByText("Награда сохранена. Уже принятые повторы не изменятся.")).toBeVisible();
  expect(updates).toEqual([{expected_revision:1,enabled:false,reward_minor:600}]);
});

test("MAX risk case review requires explicit reason and confirmation",async({page})=>{
  const code="abcdefghijklmnop",updates:any[]=[];
  const id="00000000-0000-4000-8000-000000000075";
  const observation={id,referrer_id:2,status:"open",version:1,policy_revision:1,total_refs:25,generation_refs:0,paid_refs:0,inactive_bps:10000,observed_at:"2026-12-25T10:00:00Z"};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false,native_referrals_enabled:true,referral_admin:false,referral_risk_reviewer:true}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/referrals/native")return route.fulfill({json:{enabled:true,commissions_enabled:false,code,bot_link:null,miniapp_link:null,counts:{l1:0,l2:0,l3:0},policy:null,balance_minor:0,earned_minor:0,ledger:[]}});
    if(path==="/api/v1/max-admin/referral-risk/cases")return route.fulfill({json:[observation]});
    if(path==="/api/v1/max-admin/referral-risk/cases/"+id){
      expect(route.request().headers()["x-max-init-data"]).toBe(signed);
      updates.push(route.request().postDataJSON());
      return route.fulfill({json:{...observation,status:"released",version:2}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");const nav=page.getByRole("navigation",{name:"Основная навигация"});
  await expect(nav).toBeVisible({timeout:15000});
  await nav.getByRole("tab",{name:"Профиль"}).click();
  await page.getByRole("button",{name:"Партнёрский кабинет"}).click();
  await expect(page.getByText("Пользователь #2 · На проверке")).toBeVisible();
  await page.getByRole("button",{name:"Снять проверку"}).click();
  await expect(page.getByRole("button",{name:"Подтвердить решение"})).toBeDisabled();
  await page.getByLabel("Основание").selectOption("insufficient_evidence");
  expect(updates).toHaveLength(0);
  await page.getByRole("button",{name:"Подтвердить решение"}).click();
  await expect(page.getByText("Пользователь #2 · Снята")).toBeVisible();
  expect(updates).toEqual([{expected_version:1,action:"release",reason:"insufficient_evidence"}]);
});

test("native Wan 3 selects documented text controls without legacy quote or materials",async({page})=>{
  const submitted:any[]=[],nativeQuotes:any[]=[],legacy:string[]=[];
  const model={key:"wan/3-0-video",display_name:"Wan 3",credits:4,native_generation:true,generate_audio_option:true,
    available_in_studio:true,modes:["text"],aspect_ratios:[],resolution_options:["720p"],duration_options:[5],counts:[1],max_refs:0,
    is_per_second:true,resolution_credits_per_sec:{"720p":4},price_table:{"720p":{"5":20}},max_prompt:4500};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/web/**",route=>{legacy.push(route.request().url());return route.fulfill({status:500});});
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:1000,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/models/video")return route.fulfill({json:[model]});
    if(path==="/api/v1/catalog")return route.fulfill({json:{cards:{image:[],video:["Wan 3"],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return route.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/generate/video/quote"){nativeQuotes.push(route.request().postDataJSON());return route.fulfill({json:{quote_revision:4,cost_minor:2000,cost_credits:20,balance_credits:1000,can_run:true}});}
    if(path.includes("wan")&&path.includes("quote")){legacy.push(path);return route.fulfill({status:500});}
    if(path.startsWith("/api/v1/generation-intents/"))return route.fulfill({status:404,json:{error:"not found"}});
    if(path==="/api/v1/generate/video"&&route.request().method()==="POST"){
      const body=route.request().postDataJSON();submitted.push(body);return route.fulfill({status:202,json:{id:222,model:model.key,gen_type:"video",status:"pending",native_generation:true,prompt:body.prompt}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");
  await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:/Оживить фото/}).first().click();
  await page.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Тестовая сцена");
  await expect(page.getByLabel("Видео со звуком")).toBeVisible();
  await page.getByLabel("Видео со звуком").uncheck();
  await expect(page.getByText("Дополнительные видеореференсы",{exact:true})).toHaveCount(0);
  await page.getByRole("complementary").getByRole("button",{name:"Создать",exact:true}).click();
  await expect(page.getByRole("button",{name:/Запустить за 20/})).toBeVisible();
  expect(submitted).toHaveLength(0);
  await page.getByRole("button",{name:/Запустить за 20/}).click();
  await expect.poll(()=>submitted.length).toBe(1);
  expect(nativeQuotes.length).toBeGreaterThan(0);
  expect(legacy).toEqual([]);
  expect(submitted[0]).toMatchObject({model:model.key,prompt:"Тестовая сцена",mode:"text",duration:5,resolution:"720p",generate_audio:false,quoted_minor:2000,reference_ids:[]});
  expect(submitted[0]).not.toHaveProperty("aspect_ratio");
});

test("native typed Wan uploads photo and audio privately, protects ordinals and confirms exact quote",async({page})=>{
  const submitted:any[]=[],quotes:any[]=[],legacy:string[]=[],uploads:string[]=[];
  const photo="00000000-0000-4000-8000-000000000071",audio="00000000-0000-4000-8000-000000000072";
  const model={key:"wan/3-0-video",display_name:"Wan 3",credits:4,native_generation:true,native_omni:true,native_typed_references:true,require_billed_duration:true,generate_audio_option:true,
    available_in_studio:true,modes:["text","image"],aspect_ratios:[],resolution_options:["720p"],duration_options:[5],counts:[1],max_refs:15,reference_limits:{image:10,audio:5},is_per_second:true,resolution_credits_per_sec:{"720p":4},price_table:{"720p":{"5":20}},max_prompt:4500};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.addInitScript(modelKey=>{
    sessionStorage.setItem("apix:ux2:drafts:v3:1",JSON.stringify({version:3,owner:1,drafts:{video:{kind:"video",model:modelKey,prompt:"Synthetic saved scene",promptId:null,aspectRatio:"16:9",quality:"basic",mode:"text",resolution:"720p",videoUrl:"",grokMode:"normal",count:1,taskCount:1,duration:5,videoStart:0,videoEnd:null,seed:null,referenceUrls:[],audioIds:[],characterIds:[],wanAudio:true,wanNsfwChecker:true,referenceMaterials:[{id:"old-failed-upload",url:"",included:true,upload:{operationId:"old-operation",status:"uploading",name:"old.png",size:5,contentType:"image/png"}}]}}}));
  },model.key);
  await page.route("**/api/web/**",r=>{legacy.push(r.request().url());return r.fulfill({status:500});});
  await page.route("**/api/v1/**",async r=>{
    const path=new URL(r.request().url()).pathname;
    if(path==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:1000,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/models/video")return r.fulfill({json:[model]});
    if(path==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:["Wan 3"],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/media/reference"){
      expect(r.request().method()).toBe("PUT");const mime=r.request().headers()["content-type"];uploads.push(mime);
      return r.fulfill({status:201,json:{id:mime.startsWith("image/")?photo:audio,kind:mime.startsWith("image/")?"image":"audio"}});
    }
    if(path==="/api/v1/generate/video/quote"){quotes.push(r.request().postDataJSON());return r.fulfill({json:{quote_revision:4,cost_minor:2000,cost_credits:20,balance_credits:1000,can_run:true,billable_duration_us:5000000}});}
    if(path.startsWith("/api/v1/generation-intents/"))return r.fulfill({status:404,json:{error:"not found"}});
    if(path==="/api/v1/generate/video"&&r.request().method()==="POST"){const body=r.request().postDataJSON();submitted.push(body);return r.fulfill({status:202,json:{id:999,model:model.key,gen_type:"video",status:"pending",native_generation:true,prompt:body.prompt}});}
    if(path.includes("wan")&&path.includes("quote")){legacy.push(path);return r.fulfill({status:500});}
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:/Оживить фото/}).first().click();
  await page.getByRole("button",{name:"Фото",exact:true}).click();
  const panel=page.getByLabel("Референсы MAX",{exact:true}),photoInput=panel.getByLabel("Загрузить фото MAX"),audioInput=panel.getByLabel("Загрузить аудио MAX");
  await expect(page.getByPlaceholder("Сцена, стиль, свет, движение, детали")).toHaveValue("Synthetic saved scene");
  await page.getByRole("button",{name:"Очистить прежние материалы",exact:true}).click();
  await page.getByRole("button",{name:"Подтвердить очистку прежних материалов",exact:true}).click();
  await expect(page.getByRole("button",{name:"Очистить прежние материалы",exact:true})).toHaveCount(0);
  await expect(photoInput).toBeEnabled();await expect(audioInput).toBeDisabled();
  await photoInput.setInputFiles({name:"ref.png",mimeType:"image/png",buffer:Buffer.from("synthetic photo")});
  await expect(panel.getByText("@Image 1",{exact:true})).toBeVisible();await expect(audioInput).toBeEnabled();
  await audioInput.setInputFiles({name:"voice.wav",mimeType:"audio/wav",buffer:Buffer.from("synthetic audio")});
  await expect(panel.getByText("@Audio 1",{exact:true})).toBeVisible();
  await page.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Animate @Image 1 to @Audio 1");
  await panel.getByRole("button",{name:"Обнулить аудиореференсы"}).click();
  await expect(panel.getByText("Сначала удалите ярлыки @Audio из промпта.")).toBeVisible();
  await panel.getByRole("button",{name:"Убрать @Image 1"}).click();
  await expect(panel.getByText("@Image 1",{exact:true})).toBeVisible();
  await page.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Animate @Image 1");
  await panel.getByRole("button",{name:"Обнулить аудиореференсы"}).click();
  await expect(panel.getByText("@Audio 1",{exact:true})).toHaveCount(0);
  await expect(audioInput).toBeEnabled();await audioInput.setInputFiles({name:"voice.wav",mimeType:"audio/wav",buffer:Buffer.from("synthetic audio")});
  await expect(panel.getByText("@Audio 1",{exact:true})).toBeVisible();
  await page.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Animate @Image 1 to @Audio 1");
  await page.getByLabel("Видео со звуком").uncheck();
  await page.getByRole("complementary").getByRole("button",{name:"Создать",exact:true}).click();
  await expect(page.getByRole("button",{name:/Запустить за 20/})).toBeVisible();expect(submitted).toHaveLength(0);
  await page.getByRole("button",{name:/Запустить за 20/}).click();await expect.poll(()=>submitted.length).toBe(1);
  expect(uploads).toEqual(["image/png","audio/wav","audio/wav"]);expect(legacy).toEqual([]);expect(quotes.length).toBeGreaterThan(0);
  expect(submitted[0]).toMatchObject({model:model.key,mode:"image",reference_ids:[photo,audio],prompt:"Animate @Image 1 to @Audio 1",duration:5,generate_audio:false,quoted_minor:2000});
});

test("native Seedance 2.5 image-only composer never mounts legacy enhancer or requests unsupported media",async({page})=>{
  const submitted:any[]=[],legacy:string[]=[],uploads:string[]=[];
  const photo="00000000-0000-4000-8000-000000000081";
  const model={key:"bytedance/seedance-2-5",display_name:"Seedance 2.5",credits:7,native_generation:true,native_omni:true,native_typed_references:true,require_billed_duration:true,generate_audio_option:true,
    available_in_studio:true,modes:["text","image"],aspect_ratios:["16:9"],resolution_options:["720p"],duration_options:[5],counts:[1],max_refs:30,reference_limits:{image:30},is_per_second:true,resolution_credits_per_sec:{"720p":7},price_table:{"720p":{"5":35}},max_prompt:4000};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/web/**",r=>{legacy.push(r.request().url());return r.fulfill({status:500});});
  await page.route("**/api/v1/**",async r=>{
    const path=new URL(r.request().url()).pathname;
    if(path==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:1000,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/models/video")return r.fulfill({json:[model]});
    if(path==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:["Seedance 2.5"],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/media/reference"){uploads.push(r.request().headers()["content-type"]);return r.fulfill({status:201,json:{id:photo,kind:"image"}});}
    if(path==="/api/v1/generate/video/quote")return r.fulfill({json:{quote_revision:4,cost_minor:3500,cost_credits:35,balance_credits:1000,can_run:true,billable_duration_us:5000000}});
    if(path.startsWith("/api/v1/generation-intents/"))return r.fulfill({status:404,json:{error:"not found"}});
    if(path==="/api/v1/generate/video"&&r.request().method()==="POST"){const body=r.request().postDataJSON();submitted.push(body);return r.fulfill({status:202,json:{id:997,model:model.key,gen_type:"video",status:"pending",native_generation:true,prompt:body.prompt}});}
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:/Оживить фото/}).first().click();await page.getByRole("button",{name:"Фото",exact:true}).click();
  const panel=page.getByLabel("Референсы MAX",{exact:true}),photoInput=panel.getByLabel("Загрузить фото MAX");
  await expect(photoInput).toBeEnabled();await expect(panel.getByLabel("Загрузить аудио MAX")).toHaveCount(0);
  await photoInput.setInputFiles({name:"ref.png",mimeType:"image/png",buffer:Buffer.from("synthetic photo")});
  await expect(panel.getByText("@Image 1",{exact:true})).toBeVisible();await page.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Animate @Image 1");
  await page.getByLabel("Видео со звуком").uncheck();
  await expect(page.getByRole("group",{name:"Материалы Seedance 2.5"})).toHaveCount(0);
  await page.getByRole("complementary").getByRole("button",{name:"Создать",exact:true}).click();
  await expect(page.getByRole("button",{name:/Запустить за 35/})).toBeVisible();expect(submitted).toHaveLength(0);
  await page.getByRole("button",{name:/Запустить за 35/}).click();await expect.poll(()=>submitted.length).toBe(1);
  expect(uploads).toEqual(["image/png"]);expect(legacy).toEqual([]);expect(submitted[0]).toMatchObject({model:model.key,mode:"image",duration:5,aspect_ratio:"16:9",reference_ids:[photo],prompt:"Animate @Image 1",generate_audio:false,quoted_minor:3500});
  expect(submitted[0]).not.toHaveProperty("audio_ids");expect(submitted[0]).not.toHaveProperty("omni_reference_task_type");
});

test("native Grok 1.5 keeps canonical reference labels and exact quote",async({page})=>{
  const submitted:any[]=[],legacy:string[]=[],uploads:string[]=[];
  const photo="00000000-0000-4000-8000-000000000081";
  const model={key:"grok-imagine-video-1-5-preview",display_name:"Grok Imagine Video 1.5",credits:1,native_generation:true,native_omni:true,native_typed_references:true,require_billed_duration:true,generate_audio_option:false,
    available_in_studio:true,modes:["text","image"],aspect_ratios:["16:9"],resolution_options:["720p"],duration_options:[5],counts:[1],max_refs:7,reference_limits:{image:7},is_per_second:true,resolution_credits_per_sec:{"720p":1},price_table:{"720p":{"5":5}},max_prompt:4000};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/web/**",r=>{legacy.push(r.request().url());return r.fulfill({status:500});});
  await page.route("**/api/v1/**",async r=>{
    const path=new URL(r.request().url()).pathname;
    if(path==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:1000,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/models/video")return r.fulfill({json:[model]});
    if(path==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:["Grok Imagine Video 1.5"],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/media/reference"){uploads.push(r.request().headers()["content-type"]);return r.fulfill({status:201,json:{id:photo,kind:"image"}});}
    if(path==="/api/v1/generate/video/quote")return r.fulfill({json:{quote_revision:4,cost_minor:500,cost_credits:5,balance_credits:1000,can_run:true,billable_duration_us:5000000}});
    if(path.startsWith("/api/v1/generation-intents/"))return r.fulfill({status:404,json:{error:"not found"}});
    if(path==="/api/v1/generate/video"&&r.request().method()==="POST"){const body=r.request().postDataJSON();submitted.push(body);return r.fulfill({status:202,json:{id:997,model:model.key,gen_type:"video",status:"pending",native_generation:true,prompt:body.prompt}});}
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:/Оживить фото/}).first().click();await page.getByRole("button",{name:"Фото",exact:true}).click();
  const panel=page.getByLabel("Референсы MAX",{exact:true}),photoInput=panel.getByLabel("Загрузить фото MAX");
  await expect(photoInput).toBeEnabled();await expect(panel.getByLabel("Загрузить аудио MAX")).toHaveCount(0);
  await photoInput.setInputFiles({name:"ref.png",mimeType:"image/png",buffer:Buffer.from("synthetic photo")});
  await expect(panel.getByText("@Image 1",{exact:true})).toBeVisible();await page.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Animate @Image 1");
  await expect(page.getByLabel("Видео со звуком")).toHaveCount(0);
  await page.getByRole("complementary").getByRole("button",{name:"Создать",exact:true}).click();
  await expect(page.getByRole("button",{name:/Запустить за 5/})).toBeVisible();expect(submitted).toHaveLength(0);
  await page.getByRole("button",{name:/Запустить за 5/}).click();await expect.poll(()=>submitted.length).toBe(1);
  expect(uploads).toEqual(["image/png"]);expect(legacy).toEqual([]);expect(submitted[0]).toMatchObject({model:model.key,mode:"image",duration:5,aspect_ratio:"16:9",reference_ids:[photo],prompt:"Animate @Image 1",quoted_minor:500});
  expect(submitted[0]).not.toHaveProperty("generate_audio");expect(submitted[0]).not.toHaveProperty("audio_ids");expect(submitted[0]).not.toHaveProperty("omni_reference_task_type");
});

test("own MAX result clones exact selected output and restores recipe without submitting",async({page})=>{
  const cloneCalls:string[]=[],recipeCalls:string[]=[],paid:string[]=[],legacy:string[]=[];
  const id=101,path=(suffix:string)=>`/api/v1/media/00000000-0000-4000-8000-0000000000${suffix}`;
  const result1=path("81"),result2=path("82"),reference=path("83"),clone=path("84");
  const image={key:"synthetic-image",display_name:"Synthetic QA",credits:1,native_generation:true,available_in_studio:true,modes:["text","image"],counts:[1,2],max_refs:2,price_per_output:true,quality_options:[{value:"1K",credits:1}],quality_prices:{"1K":1},aspect_ratios:["1:1"]};
  const video={key:"wan/3-0-video",display_name:"Wan 3",credits:4,native_generation:true,native_omni:true,native_typed_references:true,require_billed_duration:true,generate_audio_option:true,available_in_studio:true,modes:["text","image"],aspect_ratios:[],resolution_options:["720p"],duration_options:[5],counts:[1],max_refs:15,reference_limits:{image:10,audio:5},is_per_second:true,resolution_credits_per_sec:{"720p":4},price_table:{"720p":{"5":20}}};
  const job={id,model:image.key,gen_type:"image",status:"done",native_generation:true,publication_allowed:true,prompt:"My own synthetic work",result_url:result1,result_urls:[result1,result2],created_at:new Date().toISOString()};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/**",async r=>{
    const u=new URL(r.request().url()),p=u.pathname;
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:1000,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/models/image")return r.fulfill({json:[image]});
    if(p==="/api/v1/models/video")return r.fulfill({json:[video]});
    if(p==="/api/v1/history")return r.fulfill({json:[job]});
    if(p===`/api/v1/generations/${id}`)return r.fulfill({json:job});
    if(p===`/api/v1/generations/${id}/clone-reference`){expect(r.request().method()).toBe("POST");cloneCalls.push(u.searchParams.get("index")||"");return r.fulfill({status:201,json:{id:clone.split("/").at(-1),kind:"image",purpose:"reference"}});}
    if(p===`/api/v1/generations/${id}/own-recipe`){recipeCalls.push(p);return r.fulfill({json:{job_id:id,kind:"image",model:image.key,prompt:job.prompt,mode:"image",count:2,duration:null,aspect_ratio:"1:1",quality:"1K",resolution:null,generate_audio:null,references:[{url:reference,kind:"image"},{url:reference,kind:"image"}]}});}
    if(p==="/api/v1/catalog")return r.fulfill({json:{cards:{image:["Synthetic QA"],video:["Wan 3"],music:[]},variants:[],generation_enabled:true}});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(p==="/api/web/upload-media/check")return r.fulfill({json:{status:"available"}});
    if(p.startsWith("/api/v1/media/"))return r.fulfill({status:404});
    if(p.includes("/generate/")){paid.push(p);return r.fulfill({status:500});}
    if(p.startsWith("/api/web/")){if(p.includes("recipe")||p.includes("import-photo")||p.includes("remix")||r.request().method()==="POST")legacy.push(p);return r.fulfill({json:[]});}
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");const nav=page.getByRole("navigation",{name:"Основная навигация"});await expect(nav).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:/My own synthetic work/}).click();
  await page.getByRole("button",{name:"Создать видео из фото 2",exact:true}).click();
  await expect(page.getByLabel("Референсы MAX",{exact:true}).getByText("@Image 1",{exact:true})).toBeVisible();expect(cloneCalls).toEqual(["1"]);
  await nav.getByRole("tab").first().click();await page.getByRole("button",{name:/My own synthetic work/}).click();
  await page.getByRole("button",{name:"Использовать задание в редакторе",exact:true}).click();
  await expect(page.getByPlaceholder("Сцена, стиль, свет, движение, детали")).toHaveValue(job.prompt);
  expect(recipeCalls).toEqual([`/api/v1/generations/${id}/own-recipe`]);expect(paid).toEqual([]);expect(legacy).toEqual([]);
});

test("MAX user admin confirms versioned access changes without legacy admin routes",async({page})=>{
  const patches:any[]=[];let blocked=false,revision=1;
  const account=()=>({id:42,max_user_id:"9007199254740993",username:"synthetic",name:"QA Target",blocked,access_revision:revision,protected:false,registered_at:null,
    credits_minor:1750,credit_debt_minor:0,generation_counts:{done:3,unknown:1},held_minor:100,net_paid_rub_minor:15050});
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  const legacy:string[]=[];await page.route("**/api/web/**",r=>{if(r.request().url().includes("/admin/"))legacy.push(r.request().url());return r.fulfill({status:404,json:{error:"unavailable"}});});
  await page.route("**/api/v1/**",r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false,user_admin:true}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:[],music:[]},variants:[],generation_enabled:false}});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(p==="/api/v1/max-admin/users")return r.fulfill({json:{items:[account()],next_before:null}});
    if(p==="/api/v1/max-admin/users/42/access"){
      const body=r.request().postDataJSON();expect(body.expected_revision).toBe(revision);expect(body.blocked).toBe(!blocked);
      patches.push(body);blocked=body.blocked;revision++;
      return r.fulfill({json:{id:42,blocked,access_revision:revision}});
    }
    if(p==="/api/v1/max-admin/users/42/audit")return r.fulfill({json:[{revision:2,actor_id:1,before_blocked:false,after_blocked:true,reason:"security",created_at:"2026-12-26T00:00:00Z"}]});
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  await page.getByRole("navigation",{name:"Основная навигация"}).getByRole("tab",{name:"Профиль"}).click();
  await page.getByRole("button",{name:"Управление APIX"}).click();
  await page.getByRole("button",{name:/QA Target.*Активен/}).click();
  await page.getByLabel("Причина изменения доступа").selectOption("security");
  await page.getByRole("button",{name:"Ограничить доступ",exact:true}).click();
  expect(patches).toHaveLength(0);
  await page.getByRole("button",{name:"Подтвердить изменение доступа"}).click();
  await expect(page.getByText("Статус доступа изменён. Баланс и ранее принятые задачи не изменены.")).toBeVisible();
  expect(patches).toEqual([{blocked:true,expected_revision:1,reason:"security"}]);
  await page.getByRole("button",{name:"История доступа"}).click();
  await expect(page.getByText(/Версия 2: Ограничен/)).toBeVisible();
  await page.getByRole("button",{name:"Снять ограничение",exact:true}).click();
  await page.getByRole("button",{name:"Подтвердить изменение доступа"}).click();
  await expect.poll(()=>patches.length).toBe(2);
  expect(patches[1]).toEqual({blocked:false,expected_revision:2,reason:"resolved"});
  expect(legacy).toEqual([]);
});

test("MAX operations admin shows read-only reconciliation evidence and scoped filters",async({page})=>{
  const filters:string[]=[];const methods:string[]=[];
  const job={id:71,model:"happywan",kind:"video",status:"unknown",catalog_revision:3,created_at:"2026-12-26T00:00:00Z",claimed_at:null,completed_at:null,poll_after:"2026-12-26T01:00:00Z",error_code:"billing_mismatch",has_provider_task:true,has_operation:true,cost_minor:2500,reservation_status:"held",reservation_minor:2500,debit_minor:-2500,refund_minor:null,ledger_evidence:"matched",attention:"reconciliation_required",review_required:true};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  const legacy:string[]=[];await page.route("**/api/web/**",r=>{if(r.request().url().includes("/admin/"))legacy.push(r.request().url());return r.fulfill({status:404,json:{error:"unavailable"}});});
  await page.route("**/api/v1/**",r=>{
    const url=new URL(r.request().url()),p=url.pathname;
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false,operations_admin:true,user_admin:true}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:[],music:[]},variants:[],generation_enabled:false}});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(p==="/api/v1/max-admin/users")return r.fulfill({json:{items:[],next_before:null}});
    if(p==="/api/v1/max-admin/operations/overview"){methods.push(r.request().method());return r.fulfill({json:{scope:"recent_jobs",sample_limit:1000,sample_count:1,status_counts:{unknown:1},review_count:1,ledger_issue_count:0,matched_held_minor:2500,as_of:"2026-12-26T02:00:00Z"}});}
    if(p==="/api/v1/max-admin/operations/jobs"){methods.push(r.request().method());filters.push(url.search);return r.fulfill({json:{items:[job],next_before:null,as_of:"2026-12-26T02:00:00Z"}});}
    if(p==="/api/v1/max-admin/operations/jobs/71/funding"){methods.push(r.request().method());return r.fulfill({json:{job_id:71,state:"review",reason:"capture_not_verified",minimum_cash_funded_minor:1000,cost_minor:2500,ledger_rows_checked:4,capture_verified:false,forward_evidence:"no_admission_evidence",payout_authorized:false}});}
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  await page.getByRole("navigation",{name:"Основная навигация"}).getByRole("tab",{name:"Профиль"}).click();
  await page.getByRole("button",{name:"Управление APIX"}).click();
  await expect(page.getByRole("heading",{name:"Пользователи MAX"})).toBeVisible();
  await page.getByRole("button",{name:"Задачи",exact:true}).click();
  await expect(page.getByRole("heading",{name:"Очередь генераций"})).toBeVisible();
  await page.getByRole("button",{name:/#71.*happywan/}).click();
  await expect(page.getByText("Неопределённый исход, нужна сверка")).toBeVisible();
  await expect(page.getByText(/Локальный учёт совпадает/)).toBeVisible();
  await expect(page.getByText(/Расхождение подтверждения оплаты/)).toBeVisible();
  await page.getByRole("button",{name:"Проверить происхождение кредитов"}).click();
  await expect(page.getByText("Только предварительная проверка. Выплата не разрешена.")).toBeVisible();
  await expect(page.getByText("Нет доказательства при принятии повтора")).toBeVisible();
  await page.getByLabel("Статус задачи").selectOption("unknown");
  await page.getByLabel("Ключ модели").fill("happywan");
  await page.getByLabel("Номер задачи").fill("71");
  await page.getByRole("button",{name:"Найти задачи"}).click();
  await expect.poll(()=>filters.some(q=>q.includes("status=unknown")&&q.includes("model=happywan")&&q.includes("job_id=71"))).toBe(true);
  expect(methods.every(m=>m==="GET")).toBe(true);expect(legacy).toEqual([]);
});

test("MAX synthetic manual credit preview confirms once and recovers same receipt",async({page})=>{
  const id="11111111-2222-4333-8444-555555555555";let key="",previewCount=0,confirmCount=0,applied=false;
  const intent=()=>({id,request_key:key,target_max_id:"9007199254740993",target_id:42,target_name:"QA Target",delta_minor:1250,reason:"correction",funding:"manual_non_cash",before_balance:1000,before_debt:0,after_balance:2250,after_debt:0,status:applied?"applied":"prepared",expires_at:"2026-12-26T02:20:00Z",applied_at:applied?"2026-12-26T02:15:00Z":null});
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  const legacy:string[]=[];await page.route("**/api/web/**",r=>{if(r.request().url().includes("/admin/"))legacy.push(r.request().url());return r.fulfill({status:404,json:{error:"unavailable"}});});
  await page.route("**/api/v1/**",r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false,manual_credit_admin:true}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:[],music:[]},variants:[],generation_enabled:false}});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(p==="/api/v1/max-admin/manual-credits")return r.fulfill({json:key?[intent()]:[]});
    if(p==="/api/v1/max-admin/manual-credits/preview"){
      const body=r.request().postDataJSON();key=body.request_key;previewCount++;expect(body.target_max_id).toBe("9007199254740993");expect(body.delta_minor).toBe(1250);
      return r.fulfill({json:intent()});
    }
    if(p==="/api/v1/max-admin/manual-credits/"+id+"/confirm"){
      confirmCount++;expect(r.request().postDataJSON()).toEqual({confirmed:true});applied=true;
      return r.fulfill({status:503,json:{error:{message:"Ответ потерян"}}});
    }
    if(p==="/api/v1/max-admin/manual-credits/by-request/"+key)return r.fulfill({json:intent()});
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  await page.getByRole("navigation",{name:"Основная навигация"}).getByRole("tab",{name:"Профиль"}).click();
  await page.getByRole("button",{name:"Управление APIX"}).click();
  await page.getByLabel("MAX ID получателя").fill("9007199254740993");
  await page.getByLabel("Сумма корректировки").fill("+12,50");
  await page.getByRole("button",{name:"Рассчитать корректировку"}).click();
  await expect(page.getByText("Статус: Ожидает подтверждения")).toBeVisible();
  expect(previewCount).toBe(1);expect(confirmCount).toBe(0);
  await page.getByRole("button",{name:"Подтвердить корректировку"}).click();
  await expect(page.getByRole("alert")).toBeVisible();
  expect(confirmCount).toBe(1);
  await expect(page.getByRole("button",{name:"Отменить расчёт"})).toHaveCount(0);
  await page.getByRole("button",{name:"Проверить статус корректировки"}).click();
  await expect(page.getByText("Статус: Учтено")).toBeVisible();
  expect(confirmCount).toBe(1);expect(previewCount).toBe(1);expect(legacy).toEqual([]);
});

test("MAX synthetic manual credit stale quote can be discarded only after exact status lookup",async({page})=>{
  const id="11111111-2222-4333-8444-555555555555";let key="",previewCount=0,confirmCount=0,stale=false;
  const intent=()=>({id,request_key:key,target_max_id:"9007199254740993",target_id:42,target_name:"QA Target",delta_minor:1250,reason:"correction",funding:"manual_non_cash",before_balance:1000,before_debt:0,after_balance:2250,after_debt:0,status:stale?"stale":"prepared",expires_at:"2026-12-26T02:20:00Z",applied_at:null});
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  const legacy:string[]=[];await page.route("**/api/web/**",r=>{if(r.request().url().includes("/admin/"))legacy.push(r.request().url());return r.fulfill({status:404,json:{error:"unavailable"}});});
  await page.route("**/api/v1/**",r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false,manual_credit_admin:true}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:[],music:[]},variants:[],generation_enabled:false}});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(p==="/api/v1/max-admin/manual-credits")return r.fulfill({json:key?[intent()]:[]});
    if(p==="/api/v1/max-admin/manual-credits/preview"){
      const body=r.request().postDataJSON();key=body.request_key;previewCount++;expect(body.target_max_id).toBe("9007199254740993");expect(body.delta_minor).toBe(1250);
      return r.fulfill({json:intent()});
    }
    if(p==="/api/v1/max-admin/manual-credits/"+id+"/confirm"){
      confirmCount++;expect(r.request().postDataJSON()).toEqual({confirmed:true});stale=true;
      return r.fulfill({status:409,json:{error:{message:"Баланс изменился"}}});
    }
    if(p==="/api/v1/max-admin/manual-credits/by-request/"+key)return r.fulfill({json:intent()});
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  await page.getByRole("navigation",{name:"Основная навигация"}).getByRole("tab",{name:"Профиль"}).click();
  await page.getByRole("button",{name:"Управление APIX"}).click();
  await page.getByLabel("MAX ID получателя").fill("9007199254740993");
  await page.getByLabel("Сумма корректировки").fill("+12,50");
  await page.getByRole("button",{name:"Рассчитать корректировку"}).click();
  await expect(page.getByText("Статус: Ожидает подтверждения")).toBeVisible();
  expect(previewCount).toBe(1);expect(confirmCount).toBe(0);
  await page.getByRole("button",{name:"Подтвердить корректировку"}).click();
  await expect(page.getByRole("alert")).toBeVisible();
  expect(confirmCount).toBe(1);
  await expect(page.getByRole("button",{name:"Отменить расчёт"})).toHaveCount(0);
  await page.getByRole("button",{name:"Проверить статус корректировки"}).click();
  await expect(page.getByText("Статус: Расчёт устарел — не применён")).toBeVisible();
  await page.getByRole("button",{name:"Новая корректировка",exact:true}).click();
  await expect(page.getByLabel("MAX ID получателя")).toBeVisible();
  expect(confirmCount).toBe(1);expect(previewCount).toBe(1);expect(legacy).toEqual([]);
});

test("MAX finance-only admin shows exact cash and refund amounts with GET period selection",async({page})=>{
  const requests:string[]=[]; const unwanted:string[]=[];
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/web/**",r=>{if(r.request().url().includes("/admin/"))unwanted.push(r.request().url());return r.fulfill({status:404,json:{error:"unavailable"}});});
  const totals={gross_minor:"15050",refund_minor:"20000",net_minor:"-4950",paid_count:1,refund_count:1};
  await page.route("**/api/v1/**",r=>{
    const u=new URL(r.request().url()),p=u.pathname;
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false,finance_admin:true}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:[],music:[]},variants:[],generation_enabled:false}});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(p==="/api/v1/max-admin/finance"){
      const days=Number(u.searchParams.get("days"));requests.push(`${r.request().method()}:${days}`);
      return r.fulfill({json:{days,timezone:"Europe/Moscow",start_utc:"2026-12-25T21:00:00Z",end_utc:"2026-12-26T02:00:00Z",totals,methods:[{method:"lava",...totals}],payment_review:{unverified_paid_count:2,unverified_refund_count:0,refund_ledger_mismatch_count:0,pending_created_count:1,unknown_created_count:3,invoice_review_created_count:0,unresolved_notice_received_count:1},usage:{captured_count:3,captured_credits_minor:"12345",sponsored_count:1,unverified_completed_count:0},profit_available:false}});
    }
    if(p.startsWith("/api/v1/max-admin/"))unwanted.push(p);
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");await page.getByRole("navigation",{name:"Основная навигация"}).getByRole("tab",{name:"Профиль"}).click();
  await page.getByRole("button",{name:"Управление APIX"}).click();
  await expect(page.getByRole("heading",{name:"Финансы"})).toBeVisible();
  await expect(page.getByText("−49,50 ₽",{exact:true}).first()).toBeVisible();
  await expect(page.getByText("Неподтверждённые оплаты: 2")).toBeVisible();
  await page.getByRole("button",{name:"7 дней",exact:true}).click();
  await expect.poll(()=>requests).toEqual(["GET:1","GET:7"]);
  await expect(page.getByText(/Себестоимость поставщиков и прибыль не подтверждены/)).toBeVisible();expect(unwanted).toEqual([]);
});

test("legacy Grok text video native quote confirms exact output seconds",async({page})=>{
  const submitted:any[]=[],legacy:string[]=[],quotes:any[]=[];
  const model={key:"grok-imagine/text-to-video",display_name:"Grok Video",credits:0.6,native_generation:true,require_billed_duration:true,
    available_in_studio:true,modes:["text"],aspect_ratios:["16:9"],resolution_options:["480p"],duration_options:[6],counts:[1],max_refs:0,is_per_second:true,resolution_credits_per_sec:{"480p":0.6},price_table:{"480p":{"6":3.6}},max_prompt:5000};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/web/**",r=>{legacy.push(r.request().url());return r.fulfill({status:500});});
  await page.route("**/api/v1/**",async r=>{
    const path=new URL(r.request().url()).pathname;
    if(path==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:1000,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/models/video")return r.fulfill({json:[model]});
    if(path==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:["Grok Video"],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/generate/video/quote"){quotes.push(r.request().postDataJSON());return r.fulfill({json:{quote_revision:4,cost_minor:360,cost_credits:3.6,balance_credits:1000,can_run:true,billable_duration_us:6000000}});}
    if(path.startsWith("/api/v1/generation-intents/"))return r.fulfill({status:404,json:{error:"not found"}});
    if(path==="/api/v1/generate/video"&&r.request().method()==="POST"){const body=r.request().postDataJSON();submitted.push(body);return r.fulfill({status:202,json:{id:997,model:model.key,gen_type:"video",status:"pending",native_generation:true,prompt:body.prompt}});}
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:/Оживить фото/}).first().click();
  await page.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Synthetic text scene");
  await page.getByRole("complementary").getByRole("button",{name:"Создать",exact:true}).click();
  await expect(page.getByRole("button",{name:/Запустить за 3.6/})).toBeVisible();expect(submitted).toHaveLength(0);
  await page.getByRole("button",{name:/Запустить за 3.6/}).click();await expect.poll(()=>submitted.length).toBe(1);
  expect(legacy).toEqual([]);expect(quotes[0]).toMatchObject({model:model.key,mode:"text",duration:6,aspect_ratio:"16:9",resolution:"480p",reference_ids:[]});
  expect(submitted[0]).toMatchObject({model:model.key,mode:"text",duration:6,quoted_minor:360,reference_ids:[]});
  expect(submitted[0]).not.toHaveProperty("generate_audio");expect(submitted[0]).not.toHaveProperty("grok_mode");
});

test("Grok Animate only exposes explicit aspect ratio after a second private photo",async({page})=>{
  const submitted:any[]=[],legacy:string[]=[],uploads:string[]=[];
  const a="00000000-0000-4000-8000-000000000091",b="00000000-0000-4000-8000-000000000092";
  const model={key:"grok-imagine/image-to-video",display_name:"Grok Animate",credits:1,native_generation:true,native_omni:true,native_typed_references:true,require_billed_duration:true,generate_audio_option:false,
    available_in_studio:true,modes:["image"],aspect_ratios:["16:9","9:16"],aspect_ratio_min_refs:2,resolution_options:["720p"],duration_options:[6],counts:[1],max_refs:7,reference_limits:{image:7},is_per_second:true,resolution_credits_per_sec:{"720p":1},price_table:{"720p":{"6":6}},max_prompt:5000};
  const textModel={...model,key:"grok-imagine/text-to-video",display_name:"Grok Video",modes:["text"],native_omni:false,native_typed_references:false,max_refs:0,reference_limits:{},aspect_ratio_min_refs:0};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/web/**",r=>{legacy.push(r.request().url());return r.fulfill({status:500});});
  await page.route("**/api/v1/**",async r=>{
    const path=new URL(r.request().url()).pathname;
    if(path==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:1000,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/models/video")return r.fulfill({json:[textModel,model]});
    if(path==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:["Grok Video"],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/media/reference"){const id=uploads.length?b:a;uploads.push(id);return r.fulfill({status:201,json:{id,kind:"image"}});}
    if(path==="/api/v1/generate/video/quote")return r.fulfill({json:{quote_revision:4,cost_minor:600,cost_credits:6,balance_credits:1000,can_run:true,billable_duration_us:6000000}});
    if(path.startsWith("/api/v1/generation-intents/"))return r.fulfill({status:404,json:{error:"not found"}});
    if(path==="/api/v1/generate/video"&&r.request().method()==="POST"){const body=r.request().postDataJSON();submitted.push(body);return r.fulfill({status:202,json:{id:997,model:model.key,gen_type:"video",status:"pending",native_generation:true,prompt:body.prompt}});}
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:/Оживить фото/}).first().click();await page.getByRole("button",{name:"По фото",exact:true}).click();
  const panel=page.getByLabel("Референсы MAX",{exact:true}),input=panel.getByLabel("Загрузить фото MAX");
  await expect(input).toBeEnabled();await input.setInputFiles({name:"one.png",mimeType:"image/png",buffer:Buffer.from("synthetic one")});
  await expect(panel.getByText("@Image 1",{exact:true})).toBeVisible();await expect(page.getByRole("button",{name:"9:16",exact:true})).toHaveCount(0);
  await expect(input).toBeEnabled();await input.setInputFiles({name:"two.png",mimeType:"image/png",buffer:Buffer.from("synthetic two")});
  await expect(panel.getByText("@Image 2",{exact:true})).toBeVisible();await page.getByRole("button",{name:"9:16",exact:true}).click();
  await page.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Animate @Image 1 and @Image 2");
  await page.getByRole("complementary").getByRole("button",{name:"Создать",exact:true}).click();
  await expect(page.getByRole("button",{name:/Запустить за 6/})).toBeVisible();expect(submitted).toHaveLength(0);
  await page.getByRole("button",{name:/Запустить за 6/}).click();await expect.poll(()=>submitted.length).toBe(1);
  expect(legacy).toEqual([]);expect(uploads).toEqual([a,b]);expect(submitted[0]).toMatchObject({model:model.key,mode:"image",duration:6,aspect_ratio:"9:16",reference_ids:[a,b],prompt:"Animate @Image 1 and @Image 2",quoted_minor:600});
});

test("Wan Pro ref edit requires new supported quality and keeps saved private photo",async({page})=>{
  const submitted:any[]=[],quotes:any[]=[];
  const id="00000000-0000-4000-8000-000000000093";
  const model={key:"wan/2-7-image-pro",display_name:"Wan Pro",credits:1.5,native_generation:true,available_in_studio:true,modes:["text","image"],counts:[1,2,4],max_refs:9,price_per_output:false,task_price_for_counts:true,quality_options:[{value:"1K",credits:1.5},{value:"2K",credits:2},{value:"4K",credits:2.5}],quality_by_mode:{text:["1K","2K","4K"],image:["1K","2K"]},aspect_ratios:["1:1"],aspect_ratio_modes:["text"]};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.addInitScript(({key,id})=>{
    sessionStorage.setItem("apix:ux2:drafts:v3:1",JSON.stringify({version:3,owner:1,drafts:{image:{kind:"image",model:key,prompt:"Synthetic saved photo edit",promptId:null,aspectRatio:"1:1",quality:"4K",mode:"image",resolution:"720p",videoUrl:"",grokMode:"normal",count:4,taskCount:1,duration:5,videoStart:0,videoEnd:null,seed:null,referenceUrls:[],audioIds:[],characterIds:[],wanAudio:true,wanNsfwChecker:true,referenceMaterials:[{id:"saved-photo",url:"/api/v1/media/"+id,included:true}]}}}));
  },{key:model.key,id});
  await page.route("**/api/web/upload-media/check",r=>r.fulfill({json:{status:"available"}}));
  await page.route("**/api/v1/**",async r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/models/image")return r.fulfill({json:[model]});
    if(p==="/api/v1/catalog")return r.fulfill({json:{cards:{image:["Wan Pro"],video:[],music:[]},variants:[],generation_enabled:true}});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(p==="/api/v1/generate/image/quote"){quotes.push(r.request().postDataJSON());return r.fulfill({json:{quote_revision:4,cost_minor:200,cost_credits:2,balance_credits:10,can_run:true}});}
    if(p.startsWith("/api/v1/generation-intents/"))return r.fulfill({status:404,json:{error:"not found"}});
    if(p==="/api/v1/generate/image"&&r.request().method()==="POST"){const body=r.request().postDataJSON();submitted.push(body);return r.fulfill({status:202,json:{id:101,model:model.key,gen_type:"image",status:"pending",native_generation:true,publication_allowed:false,prompt:body.prompt}});}
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:"Создать фото — главный сценарий"}).click();
  await expect(page.getByPlaceholder("Сцена, стиль, свет, движение, детали")).toHaveValue("Synthetic saved photo edit");
  await expect(page.getByText("Выберите качество для этого режима. Предыдущее качество недоступно.",{exact:true})).toBeVisible();
  await expect(page.getByRole("button",{name:"4K",exact:true})).toHaveCount(0);
  await expect(page.getByRole("button",{name:"1:1",exact:true})).toHaveCount(0);
  const create=page.getByRole("complementary").getByRole("button",{name:"Создать",exact:true});
  await expect(create).toBeDisabled();
  await page.getByRole("button",{name:"2K",exact:true}).click();
  await expect(create).toBeEnabled();await create.click();
  await expect.poll(()=>submitted.length).toBe(1);
  expect(quotes[0]).toMatchObject({model:model.key,mode:"image",quality:"2K",count:4,reference_ids:[id]});
  expect(submitted[0]).toMatchObject({model:model.key,mode:"image",quality:"2K",count:4,reference_ids:[id],quoted_minor:200});
  expect(submitted[0]).not.toHaveProperty("aspect_ratio");
});

test("Kling 3 single shot text mode audio switch is preserved through explicit quote",async({page})=>{
  const submitted:any[]=[],quotes:any[]=[];
  const model={key:"kling-3.0/video",display_name:"Kling 3.0",credits:6,native_generation:true,available_in_studio:true,modes:["text","image"],counts:[1],max_refs:2,aspect_ratios:["16:9","9:16","1:1"],aspect_ratio_modes:["text"],resolution_options:["std","pro","4K"],duration_options:[3,4,5],require_billed_duration:true,generate_audio_option:true,is_per_second:true,resolution_credits_per_sec:{std:6,pro:8,"4K":10},price_table:{std:{"3":18,"4":24,"5":30},pro:{"3":24,"4":32,"5":40},"4K":{"3":30,"4":40,"5":50}}};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/v1/**",async r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:1000,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/models/video")return r.fulfill({json:[model]});
    if(p==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:["Kling 3.0"],music:[]},variants:[],generation_enabled:true}});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(p==="/api/v1/generate/video/quote"){quotes.push(r.request().postDataJSON());return r.fulfill({json:{quote_revision:1,cost_minor:1800,cost_credits:18,balance_credits:1000,can_run:true,billable_duration_us:3000000}});}
    if(p.startsWith("/api/v1/generation-intents/"))return r.fulfill({status:404,json:{error:"not found"}});
    if(p==="/api/v1/generate/video"&&r.request().method()==="POST"){const body=r.request().postDataJSON();submitted.push(body);return r.fulfill({status:202,json:{id:101,model:model.key,gen_type:"video",status:"pending",native_generation:true,publication_allowed:false,prompt:body.prompt}});}
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:/Оживить фото/}).first().click();
  await page.getByRole("group",{name:"Режим"}).getByRole("button",{name:"Текст",exact:true}).click();
  await expect(page.getByRole("group",{name:"Режим"}).getByRole("button",{name:"Текст",exact:true})).toHaveAttribute("aria-pressed","true");
  await page.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Synthetic single shot");
  await page.getByRole("button",{name:"3 сек",exact:true}).click();
  await page.getByRole("button",{name:"std",exact:true}).click();
  await page.getByRole("button",{name:"16:9",exact:true}).click();
  await page.getByRole("checkbox",{name:"Видео со звуком"}).uncheck();
  await page.getByRole("complementary").getByRole("button",{name:"Создать",exact:true}).click();
  await expect(page.getByRole("button",{name:/Запустить за 18/})).toBeVisible();expect(submitted).toHaveLength(0);
  await page.getByRole("button",{name:/Запустить за 18/}).click();
  await expect.poll(()=>submitted.length).toBe(1);
  expect(quotes[0]).toMatchObject({model:model.key,mode:"text",resolution:"std",duration:3,aspect_ratio:"16:9",generate_audio:false,reference_ids:[]});
  expect(submitted[0]).toMatchObject({model:model.key,mode:"text",resolution:"std",duration:3,generate_audio:false,quoted_minor:1800});
});

test("MAX catalog-only admin prices all pending tiers and never activates model",async({page})=>{
  const writes:any[]=[];
  let row:any={key:"seedream-5.5",kind:"image",enabled:false,revision:1,contract:{display_name:"Seedream 5.5",credits_minor:null,pending_price:{dimension:"quality_price_minor",tiers:["1K","2K"],upstream_public_rub:{"1K":"2.28","2K":"3.99"},unit:"generation"}}};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/web/**",r=>r.fulfill({status:404}));
  await page.route("**/api/v1/**",r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false,catalog_admin:true}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:[],music:[]},variants:[],generation_enabled:false}});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(p==="/api/v1/max-admin/catalog")return r.fulfill({json:[row]});
    if(p==="/api/v1/max-admin/catalog/seedream-5.5"){
      const body=r.request().postDataJSON();writes.push(body);
      if(writes.length>1)return r.fulfill({status:409,json:{detail:"Каталог изменился"}});
      row={...row,revision:2,contract:{display_name:"Seedream 5.5",credits_minor:125,generation:{pricing:"fixed",quality_price_minor:{"1K":125,"2K":230}}}};
      return r.fulfill({json:row});
    }
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  await page.getByRole("navigation",{name:"Основная навигация"}).getByRole("tab",{name:"Профиль"}).click();
  await page.getByRole("button",{name:"Управление APIX"}).click();
  await expect(page.getByRole("heading",{name:"Тарифы моделей"})).toBeVisible();
  await page.getByRole("button",{name:/Seedream 5.5.*Тариф не задан/}).click();
  await page.getByLabel("1K (кр.)").fill("1,25");
  await expect(page.getByRole("button",{name:"Проверить тариф"})).toBeDisabled();
  await page.getByLabel("2K (кр.)").fill("2.30");
  await page.getByRole("button",{name:"Проверить тариф"}).click();
  expect(writes).toEqual([]);
  await page.getByRole("button",{name:"Подтвердить тариф"}).click();
  await expect(page.getByText("Тариф сохранён. Доступность модели не изменена.")).toBeVisible();
  expect(writes).toEqual([{expected_revision:1,credits_minor:125,quality_price_minor:{"1K":125,"2K":230}}]);
  await page.getByRole("button",{name:"Назад к списку"}).click();
  await expect(page.getByRole("button",{name:/Seedream 5.5.*Отключена/})).toBeVisible();
  await page.getByRole("button",{name:/Seedream 5.5.*Отключена/}).click();
  await page.getByLabel("2K (кр.)").fill("3.00");
  await page.getByRole("button",{name:"Проверить тариф"}).click();
  await page.getByRole("button",{name:"Подтвердить тариф"}).click();
  await expect(page.getByRole("alert")).toContainText("Обновите каталог");
  await expect(page.getByRole("button",{name:"Проверить тариф"})).toBeDisabled();
  expect(writes.length).toBe(2);
  await page.getByRole("button",{name:"Обновить каталог"}).click();
  await expect(page.getByRole("button",{name:/Seedream 5.5.*Отключена/})).toBeEnabled();
  expect(writes.length).toBe(2);
});

test("MAX read-only catalog works before generation and hides unsupported music",async({page})=>{
  const legacy:string[]=[];let requests=0;
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/web/**",r=>{if(/music|pinterest/.test(r.request().url()))legacy.push(r.request().url());return r.fulfill({status:404});});
  await page.route("**/api/v1/**",r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/catalog"){requests++;if(requests===1)return r.fulfill({status:503,json:{detail:"unavailable"}});return r.fulfill({json:{cards:{image:["Seedream 5.5"],video:["Seedance 2.6 Flash"],music:[]},variants:[],generation_enabled:false}});}
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(p==="/api/v1/models/music")legacy.push(p);
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  await expect(page.getByRole("button",{name:"Все нейросети",exact:true})).toBeVisible();
  await expect(page.getByRole("button",{name:"Создать музыку",exact:true})).toHaveCount(0);
  await page.getByRole("button",{name:"Все нейросети",exact:true}).click();
  await expect(page.getByRole("heading",{name:"Нейросети"})).toBeVisible();
  await expect(page.getByRole("alert")).toContainText("Не удалось загрузить каталог");
  await page.getByRole("button",{name:"Повторить загрузку"}).click();
  await expect(page.getByRole("button",{name:"Seedream 5.5 — готовится к подключению"})).toBeDisabled();
  await page.getByRole("button",{name:"Видео",exact:true}).click();
  await expect(page.getByRole("button",{name:"Seedance 2.6 Flash — готовится к подключению"})).toBeDisabled();
  await expect(page.getByRole("button",{name:"Музыка",exact:true})).toHaveCount(0);
  expect(legacy).toEqual([]);
});

for (const [section,heading,admin] of [
  ["feed","Лента",false],
  ["trends","Тренды по категориям",false],
  ["library","Библиотека промптов",false],
  ["owner","Тарифы моделей",true],
] as const) {
  test("MAX signed menu launch opens "+section+" without submitting anything", async ({page}) => {
    const calls: string[]=[];
    const raw=signed+"&start_param=section_"+section;
    await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
    await page.addInitScript(value=>{(window as any).WebApp={initData:value,BackButton:{onClick(){},offClick(){}}};},raw);
    await page.route("**/api/v1/**",r=>{
      const p=new URL(r.request().url()).pathname;
      if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
      if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
      expect(r.request().headers()["x-max-init-data"]).toBe(raw);
      calls.push(r.request().method()+" "+p);
      if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false,catalog_admin:admin,native_library_enabled:true,native_trends_enabled:true}});
      if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
      if(p==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:[],music:[]},variants:[],generation_enabled:false}});
      if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
      if(p==="/api/v1/prompts")return r.fulfill({json:{items:[],total:0}});
      if(p==="/api/v1/trend-categories")return r.fulfill({json:{items:[],has_more:false,next_cursor:null}});
      return r.fulfill({json:[]});
    });
    // Signed SDK data, not a crafted direct URL, carries the launch section.
    await page.goto("/app/");
    await expect(page.getByRole("heading",{name:heading,exact:true})).toBeVisible({timeout:15000});
    if(section==="trends")await expect.poll(()=>calls.includes("GET /api/v1/trend-categories")).toBe(true);
    expect(calls.some(c=>c.startsWith("POST /api/v1/generate")||c.startsWith("POST /api/v1/payments"))).toBe(false);
  });
}

test("forged owner menu hint does not expose admin screens",async({page})=>{
  const raw=signed+"&start_param=section_owner";
  let adminCalled=false;
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(value=>{(window as any).WebApp={initData:value,BackButton:{onClick(){},offClick(){}}};},raw);
  await page.route("**/api/v1/**",r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false,catalog_admin:false}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:[],music:[]},variants:[],generation_enabled:false}});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(p.includes("/max-admin/"))adminCalled=true;
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  await expect(page.getByRole("navigation",{name:"Основная навигация"}).getByRole("tab",{name:"Профиль"})).toHaveAttribute("aria-selected","true");
  await expect(page.getByRole("heading",{name:"Тарифы моделей"})).toHaveCount(0);
  expect(adminCalled).toBe(false);
});

test("MAX dedicated model preview keeps the editor selectable without pricing, upload, or admission",async({page})=>{
  const writes:string[]=[];
  const base={aspect_ratio_modes:[],aspect_ratio_min_refs:0,quality_by_mode:{},fixed_bundle_outputs:null,counts:[1],max_prompt:4000,max_refs:0,reference_kinds:[],reference_limits:{},generate_audio_option:false,aspect_ratios:["1:1","9:16"],quality:[],resolutions:[],durations:[]};
  const models=[
    {...base,key:"nano-banana-3",kind:"image",name:"Nano Banana 3",display_name:"Nano Banana 3",modes:["text","image"],quality:["1K","2K"],max_refs:3,reference_kinds:["image"],reference_limits:{image:3}},
    {...base,key:"nano-banana-pro",kind:"image",name:"Nano Banana Pro",display_name:"Nano Banana Pro",modes:["text","image"],quality:["1K","2K"],max_refs:1,reference_kinds:["image"],reference_limits:{image:1}},
    {...base,key:"happywan",kind:"video",name:"HappyWan",display_name:"HappyWan",modes:["text","image","video","audio"],durations:[5,10,12,15],resolutions:["480p","720p"],max_prompt:20000,max_refs:50,reference_kinds:["image","video","audio"],reference_limits:{image:50,video:10,audio:10},generate_audio_option:true},
    {...base,key:"seedance-2.6",kind:"video",name:"Seedance 2.6",display_name:"Seedance 2.6",modes:["text"],durations:[4,8],resolutions:["1080p"]},
  ];
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/**",r=>{
    const p=new URL(r.request().url()).pathname;
    if(/generate|quote|media-uploads|upload-media|\/media\/reference/.test(p)&&r.request().method()!=="GET")writes.push(p);
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false,test_model_previews:models}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/catalog")return r.fulfill({json:{cards:{image:["Nano Banana 3","Nano Banana Pro"],video:["HappyWan","Seedance 2.6"],music:[]},variants:[],generation_enabled:false}});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  await page.getByRole("button",{name:"Все нейросети",exact:true}).click();
  await page.getByRole("button",{name:"Видео",exact:true}).click();
  await page.getByRole("button",{name:/HappyWan.*Тестовый режим/}).click();
  const editor=page.getByTestId("model-preview-editor");
  await expect(editor).toBeVisible();
  await expect(editor.getByLabel("Модель",{exact:true})).toHaveValue("happywan");
  await editor.getByRole("button",{name:"Видео",exact:true}).click();
  const localPng=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9UG1sAAAAASUVORK5CYII=","base64");
  await editor.getByLabel("Добавить фото (локально)",{exact:true}).setInputFiles({name:"ref.png",mimeType:"image/png",buffer:localPng});
  await editor.getByLabel("Добавить видео (локально)",{exact:true}).setInputFiles({name:"ref.mp4",mimeType:"video/mp4",buffer:Buffer.from("synthetic-local-video")});
  await editor.getByLabel("Добавить аудио (локально)",{exact:true}).setInputFiles({name:"ref.wav",mimeType:"audio/wav",buffer:Buffer.from("synthetic-local-audio")});
  await expect(editor.getByRole("img",{name:"@Image 1"})).toBeVisible();
  await expect(editor.locator('video[aria-label="@Video 1"]')).toBeVisible();
  await expect(editor.locator('audio[aria-label="@Audio 1"]')).toBeVisible();
  await expect(editor.getByRole("button",{name:"Видео",exact:true})).toHaveAttribute("aria-pressed","true");
  await editor.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Тестовый промпт @Audio 1");
  await editor.getByRole("button",{name:"Обнулить аудиореференсы"}).click();
  await expect(editor.getByRole("alert")).toContainText("ярлыки");
  await editor.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Тестовый промпт");
  await editor.getByRole("button",{name:"Обнулить аудиореференсы"}).click();
  await expect(editor.locator('audio[aria-label="@Audio 1"]')).toHaveCount(0);
  await expect(editor.getByRole("img",{name:"@Image 1"})).toBeVisible();
  await expect(editor.locator('video[aria-label="@Video 1"]')).toBeVisible();
  await editor.getByRole("button",{name:"12 сек",exact:true}).click();
  await expect(editor.getByRole("slider",{name:"Длительность видео"})).toHaveAttribute("aria-valuetext","12 секунд");
  await editor.getByRole("button",{name:"720p",exact:true}).click();
  await editor.getByRole("button",{name:"9:16",exact:true}).click();
  await editor.getByRole("button",{name:"Без звука",exact:true}).click();
  await editor.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Тестовый промпт");
  await expect(editor.getByRole("button",{name:"Запуск закрыт"})).toBeDisabled();
  await expect(editor).toContainText("Тариф не рассчитан");
  await editor.getByLabel("Модель",{exact:true}).selectOption("seedance-2.6");
  await expect(editor.getByLabel("Модель",{exact:true})).toHaveValue("happywan");
  await expect(editor.getByRole("alert")).toContainText("не подходят");
  await expect(editor.locator('video[aria-label="@Video 1"]')).toBeVisible();
  await editor.getByRole("button",{name:"Очистить материалы"}).click();
  await editor.getByLabel("Модель",{exact:true}).selectOption("seedance-2.6");
  await expect(editor.getByPlaceholder("Сцена, стиль, свет, движение, детали")).toHaveValue("Тестовый промпт");
  await expect(editor.getByRole("button",{name:"1080p",exact:true})).toHaveAttribute("aria-pressed","true");
  await expect(editor.getByRole("button",{name:"Без звука",exact:true})).toHaveCount(0);
  const nav=page.getByRole("navigation",{name:"Основная навигация"});
  await nav.getByRole("tab").first().click();
  await expect(page.getByRole("heading",{name:"Продолжить черновик"})).toBeVisible();
  await page.getByRole("button",{name:/Видео.*Тестовый промпт/}).click();
  await expect(editor.getByLabel("Модель",{exact:true})).toHaveValue("seedance-2.6");
  await expect(editor.getByPlaceholder("Сцена, стиль, свет, движение, детали")).toHaveValue("Тестовый промпт");
  await nav.getByRole("tab").first().click();
  await page.getByRole("button",{name:"Создать фото — главный сценарий"}).click();
  await expect(editor.getByLabel("Модель",{exact:true})).toHaveValue("nano-banana-3");
  await editor.getByRole("button",{name:"2K",exact:true}).click();
  await expect(editor.getByRole("button",{name:"2K",exact:true})).toHaveAttribute("aria-pressed","true");
  const png=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9UG1sAAAAASUVORK5CYII=","base64");
  await editor.getByLabel("Добавить фото (локально)",{exact:true}).setInputFiles([{name:"a.png",mimeType:"image/png",buffer:png},{name:"b.png",mimeType:"image/png",buffer:png}]);
  await expect(editor.getByRole("img",{name:"Локальное фото 1"})).toBeVisible();
  await expect(editor.getByRole("img",{name:"Локальное фото 2"})).toBeVisible();
  await expect(editor.getByRole("button",{name:"Фото",exact:true})).toHaveAttribute("aria-pressed","true");
  await editor.getByLabel("Модель",{exact:true}).selectOption("nano-banana-pro");
  await expect(editor.getByLabel("Модель",{exact:true})).toHaveValue("nano-banana-3");
  await expect(editor.getByRole("alert")).toContainText("меньше слотов");
  await editor.getByRole("button",{name:"Удалить локальное фото 2"}).click();
  await editor.getByLabel("Модель",{exact:true}).selectOption("nano-banana-pro");
  await expect(editor.getByLabel("Модель",{exact:true})).toHaveValue("nano-banana-pro");
  await expect(editor.getByRole("img",{name:"Локальное фото 1"})).toBeVisible();
  await editor.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Локальная фотозадача");
  await nav.getByRole("tab").first().click();
  await page.getByRole("button",{name:/Фото.*Локальная фотозадача/}).click();
  await expect(editor.getByRole("img",{name:"Локальное фото 1"})).toBeVisible();
  await editor.getByRole("button",{name:"Текст",exact:true}).click();
  await expect(editor.getByRole("alert")).toContainText("Сначала уберите");
  await editor.getByRole("button",{name:"Очистить фото"}).click();
  await editor.getByRole("button",{name:"Текст",exact:true}).click();
  await expect(editor.getByRole("button",{name:"Текст",exact:true})).toHaveAttribute("aria-pressed","true");
  await expect(editor.getByRole("button",{name:"Запуск закрыт"})).toBeDisabled();
  expect(writes).toEqual([]);
});

test("native feed view opens exact public card outside first page without a repeat",async({page})=>{
  const target={id:456,model:"Exact public model",gen_type:"image",native_generation:true,repeat_available:true,prompt_hidden:true,result_url:"/api/v1/feed-media/exact/0"};
  const nearby={...target,id:123,model:"Nearby model",result_url:"/api/v1/feed-media/nearby/0"};
  const calls:string[]=[];
  const raw=signed+"&start_param=feedview_456";
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};Object.defineProperty(navigator,"clipboard",{value:{writeText:async()=>{throw new Error("unsupported");}},configurable:true});},raw);
  await page.route("**/api/v1/**",r=>{
    const p=new URL(r.request().url()).pathname;
    calls.push(p);
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    if(p.startsWith("/api/v1/feed-media/"))return r.fulfill({body:Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9UG1sAAAAASUVORK5CYII=","base64"),contentType:"image/png"});
    expect(r.request().headers()["x-max-init-data"]).toBe(raw);
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/feed")return r.fulfill({json:[nearby]});
    if(p==="/api/v1/feed/456")return r.fulfill({json:target});
    if(p==="/api/v1/feed/456/link")return r.fulfill({json:{link:"https://max.ru/test_max_bot?start=feedview_456"}});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  const dialog=page.getByRole("dialog",{name:"Просмотр работы"});
  await expect(dialog.getByRole("heading",{name:"Exact public model"})).toBeVisible({timeout:15000});
  expect(calls).toContain("/api/v1/feed/456");
  expect(calls.filter(p=>p.includes("repeat")||p.includes("generate"))).toEqual([]);
  await expect(page.getByRole("dialog",{name:"Повторить работу"})).toHaveCount(0);
  await dialog.getByRole("button",{name:"Поделиться",exact:true}).click();
  await expect(dialog.getByRole("textbox",{name:"Ссылка на работу"})).toHaveValue("https://max.ru/test_max_bot?start=feedview_456");
  expect(calls.filter(p=>p.endsWith("/link"))).toEqual(["/api/v1/feed/456/link"]);
});

test("native trend view uses exact published metadata without loading a repeat plan",async({page})=>{
  const calls:string[]=[];
  const raw=signed+"&start_param=trendview_456";
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},raw);
  await page.route("**/api/v1/**",r=>{
    const p=new URL(r.request().url()).pathname;calls.push(p);
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false,native_trends_enabled:true,test_model_previews:[]}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/trends/456")return r.fulfill({json:{id:456,native_trend:true,title:"Exact curated trend",kind:"image",description:"Approved description",model:"nano-banana-3",uses_count:5}});
    if(p==="/api/v1/trend-categories")return r.fulfill({json:{items:[],has_more:false,next_cursor:null}});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  const dialog=page.getByRole("dialog",{name:"Exact curated trend"});
  await expect(dialog).toBeVisible({timeout:15000});
  await expect(dialog).toContainText("Запуск в тестовом режиме закрыт.");
  expect(calls.filter(p=>p.includes("native-plan")||p.includes("native-run")||p.includes("generate"))).toEqual([]);
});

test("MAX Pinterest preview opens from the native signed menu and keeps reference files local",async({page})=>{
  const raw=signed+"&start_param=section_pinterest";
  const writes:string[]=[];
  const info={id:"pinterest",title:"Pinterest AI",description:"Повторяй Pinterest-сцены со своей внешностью",model:"nano-banana-pro",quality:"2K",price_credits:null,preview_only:true,available:false,max_identity_angles:2,height_min_cm:120,height_max_cm:230,weight_min_kg:30,weight_max_kg:250};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(value=>{(window as any).WebApp={initData:value,BackButton:{onClick(){},offClick(){}}};},raw);
  await page.route("**/api/**",r=>{
    const p=new URL(r.request().url()).pathname;
    if(r.request().method()!=="GET"&&(/pinterest|media\/reference|generate|upload/.test(p)))writes.push(p);
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false,pinterest_preview:true,test_model_previews:[]}});
    if(p==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(p==="/api/v1/services/pinterest"){expect(r.request().headers()["x-max-init-data"]).toBe(raw);return r.fulfill({json:info});}
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  const dialog=page.getByRole("dialog",{name:"Повтори фото с Pinterest"});
  await expect(dialog).toBeVisible({timeout:15000});
  await expect(dialog.getByRole("button",{name:"Запуск закрыт"})).toBeDisabled();
  const png=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9UG1sAAAAASUVORK5CYII=","base64");
  await dialog.getByLabel("Загрузить референс Pinterest").setInputFiles({name:"scene.png",mimeType:"image/png",buffer:png});
  await dialog.getByLabel("Загрузить ваше фото").setInputFiles({name:"identity.png",mimeType:"image/png",buffer:png});
  await expect(dialog.getByText("Выбрано локально",{exact:true})).toHaveCount(2);
  await dialog.getByLabel("Добавить дополнительные ракурсы").setInputFiles([{name:"angle1.png",mimeType:"image/png",buffer:png},{name:"angle2.png",mimeType:"image/png",buffer:png}]);
  await expect(dialog.getByLabel("Удалить ракурс 1")).toBeVisible();
  await expect(dialog.getByLabel("Добавить дополнительные ракурсы")).toHaveCount(0);
  await dialog.getByLabel("Рост",{exact:true}).fill("119");
  await expect(dialog.getByText("Рост должен быть от 120 до 230 см.")).toBeVisible();
  await dialog.getByLabel("Рост",{exact:true}).fill("170");
  await dialog.getByLabel("Вес",{exact:true}).fill("65");
  await expect(dialog.getByText("Тестовые настройки готовы. Фото не отправлены.")).toBeVisible();
  await expect(dialog.getByRole("button",{name:"Запуск закрыт"})).toBeDisabled();
  await expect(dialog.getByText("0 💋",{exact:true})).toHaveCount(0);
  expect(writes).toEqual([]);
});

test("MAX feed finds a video beyond 500 works with fixed bounded pages", async ({page}) => {
  const calls: {source:string|null; offset:number; limit:number}[] = [];
  const raw=signed+"&start_param=section_feed";
  const items=Array.from({length:512},(_,i)=>({id:512-i,model:i===510?"Video beyond five hundred":"Synthetic image",
    gen_type:i===510?"video":"image",native_generation:true,repeat_available:false,prompt_hidden:true,
    result_url:i===510?"/api/v1/feed-media/synthetic/video.mp4":"/api/v1/feed-media/synthetic/photo.png"}));
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},raw);
  await page.route("**/api/v1/**",r=>{
    const url=new URL(r.request().url()),p=url.pathname;
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    if(p.startsWith("/api/v1/feed-media/"))return r.fulfill({status:404});
    expect(r.request().headers()["x-max-init-data"]).toBe(raw);
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:false,is_admin:false}});
    if(p==="/api/v1/feed"){
      const limit=Number(url.searchParams.get("limit")),offset=Number(url.searchParams.get("offset")||0);
      calls.push({source:url.searchParams.get("source"),offset,limit});
      if(limit>500)return r.fulfill({status:422,json:{detail:"limit exceeded"}});
      return r.fulfill({json:items.slice(offset,offset+limit)});
    }
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  await page.getByRole("group",{name:"Тип работ"}).getByRole("button",{name:"Видео",exact:true}).click({timeout:15000});
  await expect(page.getByText("Video beyond five hundred",{exact:true})).toBeVisible({timeout:20000});
  expect(calls.map(c=>c.offset)).toEqual([0,96,192,288,384,480]);
  expect(calls.every(c=>c.limit===96&&c.source==="recent")).toBe(true);
  await page.getByRole("group",{name:"Сортировка работ"}).getByRole("button",{name:"Лучшие",exact:true}).click();
  await expect.poll(()=>calls.some(c=>c.source==="top"&&c.offset===0)).toBe(true);
});

test("MAX own publications page past 500 without another owner's feed",async({page})=>{
  test.setTimeout(60_000);
  const calls:{offset:number;limit:number}[]=[];
  const raw=signed+"&start_param=section_feed";
  const items=Array.from({length:512},(_,i)=>({id:512-i,author:"QA owner",is_mine:true,
    model:i===511?"Oldest own publication":"My image",gen_type:"image",native_generation:true,
    repeat_available:false,prompt_hidden:true,result_url:""}));
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{
    (window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};
    // Drive the actual visible load/reveal buttons deterministically.
    (window as any).IntersectionObserver=class {observe(){} unobserve(){} disconnect(){}};
  },raw);
  await page.route("**/api/v1/**",r=>{
    const url=new URL(r.request().url()),p=url.pathname;
    if(p==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(p==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(raw);
    if(p==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:false,is_admin:false}});
    if(p==="/api/v1/me/feed"){
      const limit=Number(url.searchParams.get("limit")),offset=Number(url.searchParams.get("offset")||0);
      calls.push({offset,limit});
      if(limit>500)return r.fulfill({status:422});
      return r.fulfill({json:items.slice(offset,offset+limit)});
    }
    if(p==="/api/v1/feed")return r.fulfill({json:[{...items[0],id:700,is_mine:false,author:"Other author",model:"Other public work"}]});
    if(p==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");
  await page.getByRole("group",{name:"Тип работ"}).getByRole("button",{name:"Мои",exact:true}).click({timeout:15000});
  const oldest=page.getByText("Oldest own publication",{exact:true});
  for(let i=0;i<30 && !await oldest.count();i++){
    await page.getByRole("button",{name:/^(Показать|Загрузить) ещё$/}).click({timeout:10000});
  }
  await expect(oldest).toBeVisible();
  expect(calls.map(c=>c.offset)).toEqual([0,96,192,288,384,480]);
  expect(calls.every(c=>c.limit===96)).toBe(true);
  await expect(page.getByText("Other public work",{exact:true})).toHaveCount(0);
});

test("MAX native amount opens exact signed payment selection and no invoice until receipt consent",async({page})=>{
  const nativeSigned=signed+"&start_param=payment_tbank_credits_15";
  const lava={plan_key:"credits_15",provider:"lava",label:"15",credits_minor:1500,price_rub_minor:15000,currency:"RUB",quote:"a".repeat(64)};
  const tbank={...lava,provider:"tbank",quote:"c".repeat(64)};
  const posts:any[]=[];const id="00000000-0000-4000-8000-000000000033";
  let status="pending_create";const invoice=()=>({...tbank,id,status,active:true,can_cancel:status==="pending_create",expires_at:new Date(Date.now()+600000).toISOString(),checkout_url:status==="awaiting_payment"?"https://checkout.example.test/pay":null});
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}},openLink:(url:string)=>{((window as any).__checkoutCalls??=[]).push(url);}};},nativeSigned);
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(nativeSigned);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/plans")return route.fulfill({json:[lava,tbank]});
    if(path==="/api/v1/payments/active")return route.fulfill({json:posts.length?invoice():null});
    if(path==="/api/v1/payments/quote"){expect(route.request().postDataJSON().provider).toBe("tbank");return route.fulfill({json:tbank});}
    if(path==="/api/v1/payments/invoices"){posts.push(route.request().postDataJSON());return route.fulfill({status:202,json:invoice()});}
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await expect(page.getByRole("heading",{name:"Оплата",exact:true})).toBeVisible();
  expect(posts).toHaveLength(0);
  await expect(page.getByRole("button",{name:/15 💋.*Способ 1/})).toHaveCount(0);
  await expect(page.getByText("15 💋 за 150 ₽ · Карта / СБП")).toBeVisible();
  await page.getByLabel("Email для чека").fill("buyer@example.test");
  await page.getByRole("button",{name:"Оплатить 150 ₽"}).click();
  await expect(page.getByText("Счёт в очереди на создание")).toBeVisible();
  expect(posts).toHaveLength(1);
  expect(posts[0]).toMatchObject({plan_key:tbank.plan_key,provider:"tbank",quote:tbank.quote,price_rub_minor:15000});
  expect(await page.evaluate(()=>(window as any).__checkoutCalls)).toBeUndefined();
  status="awaiting_payment";
  await expect(page.getByRole("button",{name:"Проверить оплату"})).toHaveCount(0);
  await expect.poll(()=>page.evaluate(()=>(window as any).__checkoutCalls),{timeout:10000}).toEqual(["https://checkout.example.test/pay"]);
  await expect(page.getByRole("button",{name:"Перейти к оплате"})).toBeEnabled();
  expect(await page.evaluate(()=>(window as any).__checkoutCalls)).toEqual(["https://checkout.example.test/pay"]);
  await page.getByRole("button",{name:"Перейти к оплате"}).click();
  expect(await page.evaluate(()=>(window as any).__checkoutCalls)).toEqual(["https://checkout.example.test/pay","https://checkout.example.test/pay"]);
  expect(posts).toHaveLength(1);
});


test("MAX native continuation polls one owned invoice and blocks duplicate or uncertain checkout",async({page})=>{
  const nativeSigned=signed+"&start_param=checkout_00000000-0000-4000-8000-000000000033";
  const lava={plan_key:"credits_15",provider:"lava",label:"15",credits_minor:1500,price_rub_minor:15000,currency:"RUB",quote:"a".repeat(64)};
  const tbank={...lava,provider:"tbank",quote:"c".repeat(64)};
  const posts:any[]=[];const id="00000000-0000-4000-8000-000000000033";
  let status="unknown_payment";const invoice=()=>({...tbank,id,status,active:true,can_cancel:status==="pending_create",expires_at:new Date(Date.now()+600000).toISOString(),checkout_url:status==="awaiting_payment"?"https://checkout.example.test/pay":null});
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}},openLink:(url:string)=>{((window as any).__checkoutCalls??=[]).push(url);}};},nativeSigned);
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(nativeSigned);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:0,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/plans")return route.fulfill({json:[lava,tbank]});
    if(path==="/api/v1/payments/active")return route.fulfill({json:invoice()});
    if(path==="/api/v1/payments/quote"){expect(route.request().postDataJSON().provider).toBe("tbank");return route.fulfill({json:tbank});}
    if(path==="/api/v1/payments/invoices"){posts.push(route.request().postDataJSON());return route.fulfill({status:202,json:invoice()});}
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await expect(page.getByText("Статус платежа проверяется. Не оплачивайте повторно.")).toBeVisible();
  expect(posts).toHaveLength(0);
  await expect(page.getByRole("button",{name:"Перейти к оплате"})).toHaveCount(0);
  await expect(page.getByRole("button",{name:"Проверить оплату"})).toHaveCount(0);
  await expect(page.getByRole("button",{name:/Отменить/})).toHaveCount(0);
  await expect(page.getByLabel("Email для чека")).toHaveCount(0);
  expect(await page.evaluate(()=>(window as any).__checkoutCalls)).toBeUndefined();
  // Only for the exact existing invoice after a valid checkout is available.
  status="awaiting_payment";
  await expect(page.getByRole("button",{name:"Перейти к оплате"})).toBeEnabled({timeout:10000});
  await expect.poll(()=>page.evaluate(()=>(window as any).__checkoutCalls),{timeout:10000}).toEqual(["https://checkout.example.test/pay"]);
  await page.getByRole("button",{name:"Перейти к оплате"}).click();
  expect(await page.evaluate(()=>(window as any).__checkoutCalls)).toEqual(["https://checkout.example.test/pay","https://checkout.example.test/pay"]);
  expect(posts).toHaveLength(0);
});

test("canonical read MAX entry supports explicit two-sided link and public feed without legacy spending",async({page})=>{
  const paths:string[]=[];let phase="pending_tg",linked=false;
  const id="781d88b0-1e0a-4c12-9872-9ddaa51e5000";
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;paths.push(path);
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked,mode:"canonical_read",legacy_max_credits_minor:1000,legacy_max_debt_minor:0,...(linked?{credits:"125.123456",referral_balance_rub:"5.01"}:{})}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[{id:"1234",kind:"image",model:"nano-banana",likes:1,shares:2,repeat_count:3,can_repeat:false,media:[{handle:"synthetic.signed-handle",type:"image"}]}],next_cursor:null}});
    if(path==="/api/v1/canonical/media"){expect(route.request().postDataJSON()).toEqual({handle:"synthetic.signed-handle"});return route.fulfill({contentType:"image/png",body:Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a9j0AAAAASUVORK5CYII=","base64")});}
    if(path==="/api/v1/canonical/links/challenges")return route.fulfill({json:{challenge_id:id,state:phase,expires_at:"2027-01-01T00:00:00Z",code:"abcdefghijklmnopqrstuv"}});
    if(path==="/api/v1/canonical/links/challenges/"+id+"/confirm"){expect(phase).toBe("pending_max");phase="linked";linked=true;}
    if(path.startsWith("/api/v1/canonical/links/challenges/"+id))return route.fulfill({json:{challenge_id:id,state:phase,expires_at:"2027-01-01T00:00:00Z"}});
    throw Error("Unexpected legacy route "+path);
  });
  await page.goto("/app/");
  await expect(page.getByRole("heading",{name:"APIX · общий аккаунт"})).toBeVisible({timeout:15000});
  await expect(page.getByText("Аккаунт Telegram не связан.")).toBeVisible();
  await expect(page.getByText(/Старый баланс MAX/)).toBeVisible();
  await expect(page.getByText(/nano-banana/)).toBeVisible();
  await expect(page.getByRole("button",{name:"Подтвердить привязку в MAX"})).toHaveCount(0);
  await page.getByRole("button",{name:"Показать фото"}).click();
  await expect(page.getByAltText("Работа из общей ленты")).toBeVisible();
  await page.getByRole("button",{name:"Связать аккаунт"}).click();
  await expect(page.getByText("/link abcdefghijklmnopqrstuv")).toBeVisible();
  await expect(page.getByRole("button",{name:"Подтвердить привязку в MAX"})).toHaveCount(0);
  phase="pending_max";
  await page.getByRole("button",{name:"Проверить статус привязки"}).click();
  await page.getByRole("button",{name:"Подтвердить привязку в MAX"}).click();
  await expect(page.getByText("125.123456 кредитов")).toBeVisible();
  await expect(page.getByText("Реферальный баланс: 5.01 ₽")).toBeVisible();
  expect(paths.filter(path=>path.includes("/generate/")||path.includes("/payments/")||path.includes("/max-admin/"))).toEqual([]);
});

test("canonical NB2 pilot uses explicit quote and durable status without legacy spend",async({page})=>{
  const id="a41bda6b-1c58-4c12-9872-9ddaa51e5000";let state="none",admissions=0,quotes=0;
  const receipt=()=>({id,status:state,job_id:state==="done"?"00aabbcc-0000-4000-8000-000000000033":null,model:"nano-banana-2",credits:"8.50",expires_at:new Date(Date.now()+300000).toISOString(),recovery_required:state==="unknown",delivery:state==="done"?"pending":"none",media_available:state==="done",error_code:null});
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:true,photo_pilot_enabled:true,credits:"125.5",referral_balance_rub:"5.01",legacy_max_credits_minor:1000,legacy_max_debt_minor:0}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[],next_cursor:null}});
    if(path==="/api/v1/canonical/generations/active")return route.fulfill({json:["quoted","unknown","processing"].includes(state)?receipt():null});
    if(path==="/api/v1/canonical/generations/history")return route.fulfill({json:state==="none"?[]:[receipt()]});
    if(path==="/api/v1/canonical/generations/quote"){quotes++;expect(route.request().postDataJSON()).toEqual({prompt:"synthetic cat"});state="quoted";return route.fulfill({status:201,json:receipt()});}
    if(path==="/api/v1/canonical/generations/"+id+"/admit"){admissions++;state="unknown";return route.fulfill({status:202,json:receipt()});}
    if(path==="/api/v1/canonical/generations/"+id+"/media")return route.fulfill({contentType:"image/png",body:Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a9j0AAAAASUVORK5CYII=","base64")});
    if(path==="/api/v1/canonical/generations/"+id)return route.fulfill({json:receipt()});
    throw Error("Unexpected noncanonical path "+path);
  });
  await page.goto("/app/");
  await expect(page.getByRole("heading",{name:"Создать фото · Nano Banana 2"})).toBeVisible({timeout:15000});
  await page.getByLabel("Промпт",{exact:true}).fill("synthetic cat");
  await page.getByRole("button",{name:"Рассчитать стоимость"}).click();
  await expect(page.getByText("Стоимость: 8.50 кредитов")).toBeVisible();expect(admissions).toBe(0);
  await page.getByRole("button",{name:"Запустить фото"}).click();
  await expect(page.getByText("Статус запуска уточняется. Не запускайте повторно.",{exact:true})).toBeVisible();
  expect(admissions).toBe(1);expect(quotes).toBe(1);
  await expect(page.getByRole("button",{name:"Рассчитать стоимость"})).toHaveCount(0);
  await page.reload();
  await expect(page.getByText("Статус запуска уточняется. Не запускайте повторно.",{exact:true})).toBeVisible({timeout:15000});
  expect(admissions).toBe(1);expect(quotes).toBe(1);
  state="done";
  await page.getByRole("button",{name:"Проверить статус"}).click();
  await expect(page.getByRole("button",{name:"Открыть готовое фото"})).toBeVisible({timeout:10000});
  await page.getByRole("button",{name:"Открыть готовое фото"}).click();
  await expect(page.getByAltText("Готовое фото Nano Banana 2")).toBeVisible();
  expect(admissions).toBe(1);expect(quotes).toBe(1);
});

test("canonical checkout native amount opens exact receipt form and one verified checkout",async({page})=>{
  const nativeSigned=signed+"&start_param=canonical_pay_small";
  const id="a41bda6b-1c58-4c12-9872-9ddaa51e5000";
  let state="none",admissions=0,quotes=0;
  const invoice=()=>({id,invoice_id:state==="quoted"?null:"00aabbcc-0000-4000-8000-000000000033",state,plan_key:"small",price_rub_minor:15050,credits:"15.000000",refunded_rub_minor:0,expires_at_unix:Math.floor(Date.now()/1000)+300,checkout_url:state==="awaiting"?"https://checkout.example.test/opaque":null,error_code:null});
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}},openLink:(url:string)=>{((window as any).__checkoutCalls??=[]).push(url);}};},nativeSigned);
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(nativeSigned);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:true,payment_pilot_enabled:true,credits:state==="paid"?"140.5":"125.5",referral_balance_rub:"5.01",legacy_max_credits_minor:1000,legacy_max_debt_minor:0}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[],next_cursor:null}});
    if(path==="/api/v1/canonical/payments/plans")return route.fulfill({json:{items:[{plan_key:"small",label:"15",price_rub_minor:15050,credits:"15.000000"}]}});
    if(path==="/api/v1/canonical/payments/active")return route.fulfill({json:["quoted","pending","awaiting"].includes(state)?invoice():null});
    if(path==="/api/v1/canonical/payments/history")return route.fulfill({json:state==="none"?[]:[invoice()]});
    if(path==="/api/v1/canonical/payments/quote"){quotes++;expect(route.request().postDataJSON()).toEqual({plan_key:"small"});state="quoted";return route.fulfill({status:201,json:invoice()});}
    if(path==="/api/v1/canonical/payments/"+id+"/admit"){admissions++;expect(route.request().postDataJSON()).toEqual({receipt_email:"receipt@example.test"});state="pending";return route.fulfill({status:202,json:invoice()});}
    if(path==="/api/v1/canonical/payments/"+id)return route.fulfill({json:invoice()});
    throw Error("Unexpected legacy route "+path);
  });
  await page.goto("/app/");
  await expect(page.getByRole("heading",{name:"Оплата 150,50 ₽"})).toBeVisible({timeout:15000});
  expect(quotes).toBe(1);expect(admissions).toBe(0);
  await page.getByLabel("Email для чека").fill("receipt@example.test");
  await page.getByRole("button",{name:"Оплатить 150,50 ₽"}).click();
  await expect(page.getByText("Счёт в очереди",{exact:true})).toBeVisible();expect(admissions).toBe(1);
  await expect(page.getByRole("button",{name:/Проверить оплату|Отменить/})).toHaveCount(0);
  state="awaiting";
  await expect.poll(()=>page.evaluate(()=>(window as any).__checkoutCalls),{timeout:10000}).toEqual(["https://checkout.example.test/opaque"]);
  await page.getByRole("button",{name:"Перейти к оплате"}).click();
  expect(await page.evaluate(()=>(window as any).__checkoutCalls)).toEqual(["https://checkout.example.test/opaque","https://checkout.example.test/opaque"]);
  state="paid";
  await expect(page.getByRole("heading",{name:"Оплата подтверждена"})).toBeVisible({timeout:10000});
  await expect(page.getByText("140.5 кредитов")).toBeVisible({timeout:10000});
  expect(admissions).toBe(1);expect(quotes).toBe(1);
});

test("enabled canonical catalog shows only reviewed returned variant and guards quote metadata",async({page})=>{
  let available=false,quotes=0;
  const revision="b".repeat(64),variantId="c".repeat(64);
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:true,photo_pilot_enabled:true,catalog_read_enabled:true,credits:"125.5",referral_balance_rub:"5",legacy_max_credits_minor:1000,legacy_max_debt_minor:0}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[],next_cursor:null}});
    if(path==="/api/v1/canonical/generations/active")return route.fulfill({json:null});
    if(path==="/api/v1/canonical/generations/history")return route.fulfill({json:[]});
    if(path==="/api/v1/canonical/catalog")return route.fulfill({json:{revision,items:available?[{model_key:"nano-banana-2",kind:"image",contract_revision:"canonical-nb2-text-1k-1to1-v1",variants:[{variant_id:variantId,mode:"text",settings:{quality:"1K",aspect_ratio:"1:1",count:1},max_prompt_bytes:16000,max_prompt_chars:4000}]}]:[]}});
    if(path==="/api/v1/canonical/generations/quote"){quotes++;expect(route.request().postDataJSON()).toEqual({prompt:"😀".repeat(4000),catalog_revision:revision,variant_id:variantId});return route.fulfill({status:201,json:{id:"a41bda6b-1c58-4c12-9872-9ddaa51e5000",status:"quoted",job_id:null,model:"nano-banana-2",credits:"2",expires_at:new Date(Date.now()+300000).toISOString(),recovery_required:false,delivery:"none",media_available:false,error_code:null}});}
    throw Error("Unexpected route "+path);
  });
  await page.goto("/app/");
  await expect(page.getByText("Модели пилота сейчас недоступны.")).toBeVisible({timeout:15000});
  await expect(page.getByRole("button",{name:"Рассчитать стоимость"})).toHaveCount(0);expect(quotes).toBe(0);
  available=true;await page.getByRole("button",{name:"Обновить модели"}).click();
  await expect(page.getByRole("heading",{name:"Создать фото · Nano Banana 2"})).toBeVisible();
  await page.getByLabel("Промпт",{exact:true}).fill("😀".repeat(4000));
  await page.getByRole("button",{name:"Рассчитать стоимость"}).click();
  await expect(page.getByText("Стоимость: 2 кредитов")).toBeVisible();expect(quotes).toBe(1);
});
