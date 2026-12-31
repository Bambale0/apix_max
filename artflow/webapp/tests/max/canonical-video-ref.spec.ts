import {expect,test} from "@playwright/test";
const signed="auth_date="+Math.floor(Date.now()/1000)+"&query_id=vref&user=%7B%22id%22%3A123%7D&hash="+"a".repeat(64);
test("owner chooses original photo, resolves existing preparation, preserves exact label and long prompt with separate confirmation",async({page})=>{
  const id="00000000-0000-4000-8000-000000000001",source="00000000-0000-4000-8000-000000000002",prep="00000000-0000-4000-8000-000000000003",job="00000000-0000-4000-8000-000000000004";
  const revision="b".repeat(64),variant="c".repeat(64),model="happywan",prompt="Move @Image 1 "+"Я".repeat(19986);
  const base="/api/v1/canonical/video-ref",gen="/api/v1/canonical/generations";
  let prepState="",jobState="",starts=0,quotes=0,admits=0;
  const prepared=()=>({id:prep,model,transfer_id:id,state:prepState,ready:prepState==="prepared",expires_at:new Date(Date.now()+10800000).toISOString(),recovery_required:prepState==="unknown",can_cancel:prepState==="prepared",error_code:null});
  const intent=()=>({id:job,status:jobState,video_ref:true,admission_enabled:true,model,kind:"video",job_id:null,credits:"0.938268",actual_credits:null,expires_at:new Date(Date.now()+300000).toISOString(),recovery_required:jobState==="unknown",delivery:"none",media_available:false,error_code:null});
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/**",async route=>{
    const req=route.request(),path=new URL(req.url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(req.headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:true,photo_pilot_enabled:true,catalog_read_enabled:true,video_ref_enabled:true,photo_refs_enabled:true,credits:"3",referral_balance_rub:"0",legacy_max_credits_minor:0,legacy_max_debt_minor:0}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[],next_cursor:null}});
    if(path==="/api/v1/canonical/catalog")return route.fulfill({json:{revision,items:[{model_key:model,kind:"video",variants:[{variant_id:variant,mode:"text",settings:{resolution:"480p",duration:4,aspect_ratio:"9:16",generate_audio:false,count:1},max_prompt_bytes:60000,max_prompt_chars:20000}]}]}});
    if(path==="/api/v1/canonical/photo-refs/sources")return route.fulfill({json:{items:[{id:source,filename:"original.png"}]}});
    if(path==="/api/v1/canonical/photo-refs")return route.fulfill({json:{items:[{id,source_id:source,state:"complete",selected:true,media:{media_id:source,sha256:"a".repeat(64)}}]}});
    if(path===base+"/active")return route.fulfill({json:prepState?prepared():null});
    if(path===base+"/preparations"){starts++;expect(req.postDataJSON()).toEqual({model,transfer_id:id});prepState="unknown";return route.fulfill({status:202,json:prepared()});}
    if(path===base+"/preparations/"+prep){expect(req.method()).toBe("GET");prepState="prepared";return route.fulfill({json:prepared()});}
    if(path===base+"/preparations/"+prep+"/quote"){quotes++;expect(req.postDataJSON()).toEqual({prompt});jobState="quoted";return route.fulfill({status:201,json:intent()});}
    if(path===gen+"/active")return route.fulfill({json:jobState?intent():null});
    if(path===gen+"/history")return route.fulfill({json:[]});
    if(path===gen+"/"+job+"/admit"){admits++;jobState="unknown";return route.fulfill({status:202,json:intent()});}
    if(path===gen+"/"+job)return route.fulfill({json:intent()});
    throw Error("Unexpected route "+path);
  });
  await page.goto("/app/");
  await expect(page.getByRole("heading",{name:"Видео по фото · HappyWan / Seedance 2.5"})).toBeVisible({timeout:15000});
  expect(starts).toBe(0);
  await page.getByRole("button",{name:"Показать подготовку и фото"}).click();
  await page.getByRole("button",{name:"Подготовить одно фото"}).click();
  await expect(page.getByText("Подготовка не подтверждена")).toBeVisible();expect(starts).toBe(1);expect(quotes).toBe(0);
  await page.getByRole("button",{name:"Проверить подготовку"}).click();
  const field=page.getByLabel("Промпт с точным @Image 1");
  await field.fill("Move @Image 2");await expect(page.getByRole("button",{name:"Рассчитать видео по фото"})).toBeDisabled();
  await field.fill(prompt);
  await page.getByRole("button",{name:"Рассчитать видео по фото"}).click();
  await expect(page.getByText("Видео по фото · референс @Image 1")).toBeVisible();expect(quotes).toBe(1);expect(admits).toBe(0);
  await page.getByRole("button",{name:"Запустить видео"}).click();
  await expect(page.getByText("Запрос сохранён. Проверяем существующую задачу, повторный запуск закрыт.")).toBeVisible();expect(admits).toBe(1);expect(starts).toBe(1);
});
