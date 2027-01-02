import {expect,test} from "@playwright/test";
const signed="auth_date="+Math.floor(Date.now()/1000)+"&query_id=max-qa&user=%7B%22id%22%3A123%7D&hash="+"a".repeat(64);
test("canonical finite photo model selection carries exact model and never admits automatically",async({page})=>{
  const revision="b".repeat(64),id="a41bda6b-1c58-4c12-9872-9ddaa51e5000";
  let quotes=0,admissions=0;
  const items=["nano-banana-2","nano-banana-2.1","nano-banana-3","nano-banana-pro"].map((model,index)=>({model_key:model,kind:"image",contract_revision:"reviewed",variants:[{variant_id:String(index+1).repeat(64),mode:"text",settings:{quality:"1K",aspect_ratio:"1:1",count:1},max_prompt_bytes:16000,max_prompt_chars:4000}]}));
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  const intent=(status:string)=>({id,status,model:"nano-banana-3",job_id:null,credits:"2",expires_at:new Date(Date.now()+300000).toISOString(),recovery_required:status==="unknown",delivery:"none",media_available:false,error_code:null});
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:true,photo_pilot_enabled:true,catalog_read_enabled:true,credits:"125.5",referral_balance_rub:"5",legacy_max_credits_minor:1000,legacy_max_debt_minor:0}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[],next_cursor:null}});
    if(path==="/api/v1/canonical/generations/active")return route.fulfill({json:null});
    if(path==="/api/v1/canonical/generations/history")return route.fulfill({json:[]});
    if(path==="/api/v1/canonical/catalog")return route.fulfill({json:{revision,items:[...items,{...items[0],model_key:"unsupported"}]}});
    if(path==="/api/v1/canonical/generations/quote"){quotes++;expect(route.request().postDataJSON()).toEqual({model_key:"nano-banana-3",prompt:"😀".repeat(4000),catalog_revision:revision,variant_id:"3".repeat(64)});return route.fulfill({status:201,json:intent("quoted")});}
    if(path==="/api/v1/canonical/generations/"+id+"/admit"){admissions++;return route.fulfill({status:202,json:intent("unknown")});}
    if(path==="/api/v1/canonical/generations/"+id)return route.fulfill({json:intent("unknown")});
    throw Error("Unexpected route "+path);
  });
  await page.goto("/app/");
  const selector=page.getByLabel("Модель фото",{exact:true});
  await expect(selector).toBeVisible({timeout:15000});
  await expect(selector.locator("option")).toHaveCount(5);
  await expect(page.getByRole("button",{name:"Рассчитать стоимость"})).toHaveCount(0);
  await selector.selectOption("nano-banana-3");
  await page.getByLabel("Промпт",{exact:true}).fill("😀".repeat(4000));
  await page.getByRole("button",{name:"Рассчитать стоимость"}).click();
  await expect(page.getByText("Стоимость: 2 кредитов")).toBeVisible();
  expect(quotes).toBe(1);expect(admissions).toBe(0);
  await page.getByRole("button",{name:"Запустить фото"}).click();
  await expect(page.getByText("Запрос сохранён. Проверяем существующую задачу, повторный запуск закрыт.")).toBeVisible();
  expect(admissions).toBe(1);await expect(page.getByRole("button",{name:"Рассчитать стоимость"})).toHaveCount(0);
});
