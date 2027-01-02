import {expect,test} from "@playwright/test";
const signed="auth_date="+Math.floor(Date.now()/1000)+"&query_id=repeat-qa&user=%7B%22id%22%3A123%7D&hash="+"a".repeat(64);

test("canonical protected repeat selects feed detail, calculates then explicitly confirms",async({page})=>{
  const id="781d88b0-1e0a-4c12-9872-9ddaa51e5000";
  const calls:{path:string;method:string;body?:unknown}[]=[];let current:any=null;
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  const intent={id,status:"quoted",job_id:null,model:"nano-banana-2",credits:"8.50",expires_at:"2027-01-01T00:00:00Z",recovery_required:false,delivery:"none",media_available:false,error_code:null,source_id:"1234",source_revision:3,admission_enabled:true};
  await page.route("**/api/**",async route=>{
    const req=route.request(),path=new URL(req.url()).pathname;calls.push({path,method:req.method(),...(req.method()==="POST"?{body:req.postDataJSON()}: {})});
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(req.headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:true,photo_pilot_enabled:true,repeat_pilot_enabled:true,credits:"125.5",referral_balance_rub:"5",legacy_max_credits_minor:0,legacy_max_debt_minor:0}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[{id:"1234",kind:"image",model:"nano-banana-2",likes:1,shares:0,repeat_count:0,can_repeat:false,media:[{handle:"public.signed",type:"image"}]}],next_cursor:null}});
    if(path==="/api/v1/canonical/feed/1234/repeat/availability")return route.fulfill({json:{can_repeat:true,source_revision:3}});
    if(path==="/api/v1/canonical/feed/1234/repeat/quote"){
      expect(req.postDataJSON()).toEqual({expected_revision:3});current=intent;return route.fulfill({status:201,json:current});
    }
    const base="/api/v1/canonical/generations/";
    if(path===base+"active")return route.fulfill({json:current});
    if(path===base+"history")return route.fulfill({json:current?[current]:[]});
    if(path===base+id+"/admit"){
      expect(req.postDataJSON()).toEqual({});
      current={...intent,status:"unknown",recovery_required:true};return route.fulfill({json:current});
    }
    if(path===base+id)return route.fulfill({json:current});
    throw Error("Unexpected route "+path);
  });
  await page.goto("/app/");
  await expect(page.getByRole("button",{name:"Проверить возможность повтора"})).toBeVisible({timeout:15000});
  expect(calls.filter(x=>x.path.includes("/repeat/"))).toHaveLength(0);
  await page.getByRole("button",{name:"Проверить возможность повтора"}).click();
  await expect(page.getByRole("button",{name:"Повторить — рассчитать стоимость"})).toBeVisible();
  expect(calls.filter(x=>x.method==="POST")).toHaveLength(0);
  await page.getByRole("button",{name:"Повторить — рассчитать стоимость"}).click();
  await expect(page.getByText("Повтор работы #1234")).toBeVisible();
  await expect(page.getByText("Стоимость: 8.50 кредитов")).toBeVisible();
  await expect(page.getByRole("button",{name:"Подтвердить повтор"})).toBeVisible();
  expect(calls.filter(x=>x.method==="POST")).toHaveLength(1);
  await page.getByRole("button",{name:"Подтвердить повтор"}).click();
  await expect(page.getByText("Статус запуска уточняется. Не запускайте повторно.")).toBeVisible();
  await expect(page.getByRole("button",{name:"Подтвердить повтор"})).toHaveCount(0);
  await page.getByRole("button",{name:"Проверить статус"}).click();
  await expect(page.getByText("Запрос сохранён. Проверяем существующую задачу, повторный запуск закрыт.")).toBeVisible();
  expect(calls.filter(x=>x.method==="POST").map(x=>x.body)).toEqual([{expected_revision:3},{}]);
});
