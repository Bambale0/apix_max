import {expect,test} from "@playwright/test";
const signed="auth_date="+Math.floor(Date.now()/1000)+"&query_id=photo-refs&user=%7B%22id%22%3A123%7D&hash="+"a".repeat(64);

test("explicit prior owned source transfers, holds until manual resume, previews original and clears selection",async({page})=>{
  const paths:string[]=[];let advances=0,selected=false;
  const source="00000000-0000-4000-8000-000000000001",id="00000000-0000-4000-8000-000000000002";
  const png=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a9j0AAAAASUVORK5CYII=","base64");
  const pending={id,source_id:source,state:"pending",selected:true,size_bytes:png.length,mime:"image/png",received_count:0,chunk_count:1,error_code:null,media:null};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  const base="/api/v1/canonical/photo-refs";
  await page.route("**/api/**",async route=>{
    const req=route.request(),path=new URL(req.url()).pathname;paths.push(path);
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(req.headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:true,account_id:"fixture",credits:"3",referral_balance_rub:"0",legacy_max_credits_minor:0,legacy_max_debt_minor:0,photo_refs_enabled:true}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[],next_cursor:null}});
    if(path===base+"/sources")return route.fulfill({json:{items:[{id:source,filename:"first.png",mime:"image/png",size_bytes:png.length}]}});
    if(path===base)return route.fulfill({json:{items:selected?[pending]:[]}});
    if(path===base+"/select"){expect(req.postDataJSON()).toEqual({source_id:source});selected=true;return route.fulfill({json:pending});}
    if(path===base+"/"+id+"/advance"){expect(req.postDataJSON()).toEqual({});advances++;
      return route.fulfill({json:advances===1?{...pending,state:"held",error_code:"canonical_media_unavailable"}:
        {...pending,state:"complete",received_count:1,media:{media_id:"00000000-0000-4000-8000-000000000003",mime:"image/png",size_bytes:png.length,width:1,height:1,sha256:"a".repeat(64)}}});
    }
    if(path===base+"/"+id+"/download")return route.fulfill({body:png,contentType:"image/png"});
    if(path===base+"/clear"){expect(req.postDataJSON()).toEqual({});selected=false;return route.fulfill({json:{selected:[]}});}
    throw Error("Unexpected route "+path);
  });
  await page.goto("/app/");
  await expect(page.getByText("Новая загрузка и генерация с референсами пока недоступны.",{exact:false})).toBeVisible({timeout:15000});
  expect(paths.filter(p=>p.startsWith(base))).toEqual([]);
  await page.getByRole("button",{name:"Показать мои фото-рефы"}).click();
  await page.getByRole("button",{name:"Выбрать first.png · 1 КБ"}).click();
  await expect(page.getByText("Перенос нужно продолжить вручную")).toBeVisible();
  expect(advances).toBe(1);
  await page.getByRole("button",{name:"Продолжить перенос"}).click();
  await expect(page.getByText("Фото перенесено")).toBeVisible();
  expect(advances).toBe(2);
  await page.getByRole("button",{name:"Открыть перенесённое фото"}).click();
  await expect(page.getByAltText("Перенесённый фото-референс")).toBeVisible();
  await page.getByRole("button",{name:"Очистить выбор фото-рефов"}).click();
  await expect(page.getByAltText("Перенесённый фото-референс")).toHaveCount(0);
  expect(paths.filter(p=>/generations|payment|repeat/.test(p))).toEqual([]);
});

test("owner ingress sends explicit multipart then lists original without generation",async({page})=>{
  const id="00000000-0000-4000-8000-000000000001";
  const png=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a9j0AAAAASUVORK5CYII=","base64");
  let uploads=0;
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  const base="/api/v1/canonical/photo-refs";
  await page.route("**/api/**",async route=>{
    const req=route.request(),path=new URL(req.url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(req.headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:true,credits:"3",referral_balance_rub:"0",legacy_max_credits_minor:0,legacy_max_debt_minor:0,photo_refs_enabled:true,photo_ingress_enabled:true}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[],next_cursor:null}});
    if(path===base+"/upload"){
      expect(req.headers()["content-type"]).toMatch(/^multipart\/form-data; boundary=/);
      const body=req.postDataBuffer();expect(body?.includes(png)).toBe(true);
      expect(body?.toString("utf8")).toContain('name="file"; filename="ref.png"');
      uploads++;return route.fulfill({status:201,json:{source_id:id}});
    }
    if(path===base+"/sources")return route.fulfill({json:{items:uploads?[{id,filename:"ref.png",mime:"image/png",size_bytes:png.length}]:[]}});
    if(path===base)return route.fulfill({json:{items:[]}});
    throw Error("Unexpected route "+path);
  });
  await page.goto("/app/");
  await expect(page.getByLabel("Загрузить фото")).toBeVisible({timeout:15000});
  expect(uploads).toBe(0);
  await page.getByLabel("Загрузить фото").setInputFiles({name:"ref.png",mimeType:"image/png",buffer:png});
  await expect(page.getByRole("button",{name:"Выбрать ref.png · 1 КБ"})).toBeVisible();
  expect(uploads).toBe(1);
  await expect(page.getByText("Генерация с референсами пока недоступна.",{exact:false})).toBeVisible();
});

test("owner edit uses ordered duplicate completed slots and shared explicit confirmation",async({page})=>{
  const a="00000000-0000-4000-8000-000000000001",b="00000000-0000-4000-8000-000000000002",sa="00000000-0000-4000-8000-000000000003",sb="00000000-0000-4000-8000-000000000004",intent="00000000-0000-4000-8000-000000000005";
  const transfer=(id:string,source_id:string)=>({id,source_id,state:"complete",selected:true,size_bytes:68,mime:"image/png",received_count:1,chunk_count:1,error_code:null,media:{media_id:"00000000-0000-4000-8000-000000000006",mime:"image/png",width:20,height:20,size_bytes:68,sha256:"a".repeat(64)}});
  let quotes=0,admissions=0;
  const job=(status:string)=>({id:intent,status,model:"nano-banana-2",edit:true,edit_ref_count:3,credits:"2",expires_at:new Date(Date.now()+300000).toISOString(),job_id:null,recovery_required:status==="unknown",delivery:"none",media_available:false,error_code:null,admission_enabled:true});
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  const base="/api/v1/canonical/photo-refs",gen="/api/v1/canonical/generations";
  await page.route("**/api/**",async route=>{
    const req=route.request(),path=new URL(req.url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(req.headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:true,credits:"3",referral_balance_rub:"0",legacy_max_credits_minor:0,legacy_max_debt_minor:0,photo_refs_enabled:true,photo_edit_enabled:true,photo_pilot_enabled:true}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[],next_cursor:null}});
    if(path===gen+"/active")return route.fulfill({json:null});
    if(path===gen+"/history")return route.fulfill({json:[]});
    if(path===base+"/sources")return route.fulfill({json:{items:[{id:sa,filename:"A.png",mime:"image/png",size_bytes:68},{id:sb,filename:"B.png",mime:"image/png",size_bytes:68}]}});
    if(path===base)return route.fulfill({json:{items:[transfer(a,sa),transfer(b,sb)]}});
    if(path===gen+"/photo-edit/quote"){
      quotes++;expect(req.postDataJSON()).toEqual({prompt:"Move subject",transfer_ids:[a,b,a]});
      return route.fulfill({status:201,json:job("quoted")});
    }
    if(path===gen+"/"+intent+"/admit"){admissions++;return route.fulfill({status:202,json:job("unknown")});}
    if(path===gen+"/"+intent)return route.fulfill({json:job("unknown")});
    throw Error("Unexpected route "+path);
  });
  await page.goto("/app/");
  await expect(page.getByRole("button",{name:"Показать мои фото-рефы"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:"Показать мои фото-рефы"}).click();
  const first=page.locator("article").filter({hasText:"A.png"}),second=page.locator("article").filter({hasText:"B.png"});
  await first.getByRole("button",{name:"Добавить фото в слот"}).click();
  await second.getByRole("button",{name:"Добавить фото в слот"}).click();
  await first.getByRole("button",{name:"Добавить фото в слот"}).click();
  await expect(page.getByText("Фото 1 · A.png")).toBeVisible();
  await expect(page.getByText("Фото 2 · B.png")).toBeVisible();
  await expect(page.getByText("Фото 3 · A.png")).toBeVisible();
  await page.getByLabel("Промпт редактирования").fill("Move subject");
  await page.getByRole("button",{name:"Рассчитать редактирование"}).click();
  await expect(page.getByText("Стоимость: 2 кредитов")).toBeVisible();
  expect(quotes).toBe(1);expect(admissions).toBe(0);
  await page.getByRole("button",{name:"Подтвердить редактирование"}).click();
  await expect(page.getByText("Запрос сохранён. Проверяем существующую задачу, повторный запуск закрыт.")).toBeVisible();
  expect(admissions).toBe(1);
});
