import {expect,test} from "@playwright/test";
const signed="auth_date="+Math.floor(Date.now()/1000)+"&query_id=canonical-preview-qa&user=%7B%22id%22%3A123%7D&hash="+"a".repeat(64);

for(const allowed of [true,false]){
  test("common feed preview navigation keeps independent studio, owner="+allowed,async({page})=>{
    const calls:string[]=[];
    await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
    await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
    await page.route("**/api/**",route=>{
      const req=route.request(),path=new URL(req.url()).pathname;calls.push(path);
      if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
      if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
      expect(req.headers()["x-max-init-data"]).toBe(signed);
      if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false,canonical_feed_preview:allowed}});
      if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
      if(path==="/api/v1/payment-options")return route.fulfill({json:{lava_plan_keys:[]}});
      if(path==="/api/v1/canonical/me"){expect(allowed).toBe(true);return route.fulfill({json:{linked:true,credits:"125.125",referral_balance_rub:"5",legacy_max_credits_minor:1000,legacy_max_debt_minor:0}});}
      if(path==="/api/v1/canonical/feed"){expect(allowed).toBe(true);return route.fulfill({json:{items:[{id:"501",kind:"image",model:"nano-banana-pro",likes:1,shares:0,repeat_count:0,can_repeat:false,media:[{handle:"public.signed",type:"image"}]}],next_cursor:null}});}
      if(path.startsWith("/api/v1/canonical/"))throw Error("Unexpected preview request "+path);
      return route.fulfill({json:[]});
    });
    await page.goto("/app/?startapp=section_commonfeed");
    if(allowed){
      await expect(page.getByRole("heading",{name:"APIX · общий аккаунт"})).toBeVisible({timeout:15000});
      await expect(page.getByText("125.125 кредитов")).toBeVisible();
      await expect(page.getByRole("heading",{name:"Общая лента — только просмотр"})).toBeVisible();
      await page.getByRole("button",{name:"← Назад в MAX"}).click();
      await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible();
      await expect(page.getByRole("button",{name:"🌐 Общая лента"})).toBeVisible();
      await page.getByRole("button",{name:"🌐 Общая лента"}).click();
      await expect(page.getByRole("heading",{name:"APIX · общий аккаунт"})).toBeVisible();
    }else{
      await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
      await expect(page.getByRole("heading",{name:"APIX · общий аккаунт"})).toHaveCount(0);
      expect(calls.filter(path=>path.startsWith("/api/v1/canonical/"))).toHaveLength(0);
    }
  });
}


test("common feed is the ordinary tab for every admitted MAX user; independent navigation remains",async({page})=>{
  const calls:string[]=[];
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/**",route=>{
    const req=route.request(),path=new URL(req.url()).pathname;calls.push(path);
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(req.headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:10,language:"ru",miniapp_ux2_available:true,is_admin:false,canonical_feed_shared:true}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/payment-options")return route.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:false,legacy_max_credits_minor:1000,legacy_max_debt_minor:0}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[{id:"501",kind:"image",model:"nano-banana-pro",likes:1,shares:0,repeat_count:0,can_repeat:false,media:[{handle:"public.signed",type:"image"}]}],next_cursor:null}});
    if(path==="/api/v1/canonical/media")return route.fulfill({contentType:"image/png",body:Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jZ1sAAAAASUVORK5CYII=","base64")});
    if(path.startsWith("/api/v1/canonical/"))throw Error("Unexpected preview request "+path);
    return route.fulfill({json:[]});
  });
  await page.goto("/app/?startapp=section_feed");
  await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await expect(page.getByRole("heading",{name:"Лента",exact:true})).toBeVisible();
  await expect(page.getByAltText("Работа из общей ленты")).toBeVisible();
  expect(calls).not.toContain("/api/v1/canonical/me");
  await expect(page.getByRole("button",{name:"🌐 Общая лента"})).toHaveCount(0);
  await expect(page.getByRole("button",{name:"← Назад в MAX"})).toHaveCount(0);
  await page.getByRole("navigation",{name:"Основная навигация"}).getByRole("tab",{name:"Профиль"}).click();
  await expect(page.getByRole("heading",{name:"Лента",exact:true})).toHaveCount(0);
  expect(calls).toContain("/api/v1/canonical/feed");
});
