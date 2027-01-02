import {expect,test} from "@playwright/test";
const signed="auth_date="+Math.floor(Date.now()/1000)+"&query_id=max-qa&user=%7B%22id%22%3A123%7D&hash="+"a".repeat(64);
test("Seedance 2.5 catalog uses full 40k ASCII and exact reserve settlement",async({page})=>{
  const revision="b".repeat(64),variantId="c".repeat(64),id="a41bda6b-1c58-4c12-9872-9ddaa51e5000";
  let quotes=0,admissions=0,mediaReads=0,state="none";
  const intent=()=>({id,status:state==="quoted"?"quoted":state==="done"?"done":"unknown",model:"bytedance/seedance-2-5",kind:"video",job_id:state==="done"?id:null,credits:"16.000000",actual_credits:state==="done"?"16.000000":null,expires_at:new Date(Date.now()+300000).toISOString(),recovery_required:state==="unknown",delivery:state==="done"?"app_only":"none",media_available:state==="done",error_code:null});
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:true,photo_pilot_enabled:true,catalog_read_enabled:true,credits:"125.5",referral_balance_rub:"5",legacy_max_credits_minor:1000,legacy_max_debt_minor:0}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[],next_cursor:null}});
    if(path==="/api/v1/canonical/generations/active")return route.fulfill({json:["quoted","unknown"].includes(state)?intent():null});
    if(path==="/api/v1/canonical/generations/history")return route.fulfill({json:state==="done"?[intent()]:[]});
    if(path==="/api/v1/canonical/catalog")return route.fulfill({json:{revision,items:[{model_key:"bytedance/seedance-2-5",kind:"video",contract_revision:"canonical-seedance25-text-480p-4s-9to16-silent-v1",variants:[{variant_id:variantId,mode:"text",settings:{resolution:"480p",duration:4,aspect_ratio:"9:16",generate_audio:false,count:1},max_prompt_bytes:40000,max_prompt_chars:40000}]}]}});
    if(path==="/api/v1/canonical/generations/quote"){quotes++;expect(route.request().postDataJSON()).toEqual({model_key:"bytedance/seedance-2-5",prompt:"a".repeat(40000),catalog_revision:revision,variant_id:variantId});state="quoted";return route.fulfill({status:201,json:intent()});}
    if(path==="/api/v1/canonical/generations/"+id+"/admit"){admissions++;state="unknown";return route.fulfill({status:202,json:intent()});}
    if(path==="/api/v1/canonical/generations/"+id)return route.fulfill({json:intent()});
    if(path==="/api/v1/canonical/generations/"+id+"/media"){mediaReads++;return route.fulfill({contentType:"video/mp4",body:Buffer.from("000000186674797069736f6d","hex")});}
    throw Error("Unexpected route "+path);
  });
  await page.goto("/app/");
  await expect(page.getByRole("heading",{name:"Создать видео · Seedance 2.5"})).toBeVisible({timeout:15000});
  const prompt=page.getByLabel("Промпт",{exact:true});
  await prompt.fill("a".repeat(40001));await page.getByRole("button",{name:"Рассчитать стоимость"}).click();
  await expect(page.getByText("Промпт превышает допустимый объём модели.")).toBeVisible();expect(quotes).toBe(0);
  await prompt.fill("a".repeat(40000));await page.getByRole("button",{name:"Рассчитать стоимость"}).click();
  await expect(page.getByText("Резерв: 16.000000 кредитов")).toBeVisible();expect(admissions).toBe(0);
  await page.getByRole("button",{name:"Запустить видео"}).click();
  await expect(page.getByText("Запрос сохранён. Проверяем существующую задачу, повторный запуск закрыт.")).toBeVisible();expect(admissions).toBe(1);
  state="done";await expect(page.getByText("Итоговое списание: 16.000000 кредитов (резерв 16.000000)")).toBeVisible({timeout:10000});
  await page.getByRole("button",{name:"Открыть готовое видео"}).click();
  await expect(page.locator("video[aria-label='Готовое видео Seedance 2.5']")).toBeVisible();await expect(page.getByText("Скачать видео")).toBeVisible();
  expect(quotes).toBe(1);expect(admissions).toBe(1);expect(mediaReads).toBe(1);
});
