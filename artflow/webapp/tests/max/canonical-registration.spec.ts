import {expect,test} from "@playwright/test";
const signed="auth_date="+Math.floor(Date.now()/1000)+"&query_id=registration-qa&user=%7B%22id%22%3A123%7D&hash="+"a".repeat(64);
const challenge="781d88b0-1e0a-4c12-9872-9ddaa51e5000",account="49cddbc0-cb17-4de6-b3ac-bd6acac31000";
for(const scenario of ["legacy","registration","enrolled-read"] as const)test(`registration pilot ${scenario}`,async({page})=>{
  const enabled=scenario==="registration",readOnly=scenario==="enrolled-read";
  let confirmed=readOnly,creates=0,confirms=0,payCalls=0;
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/**",async route=>{
    const req=route.request(),path=new URL(req.url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[],next_cursor:null}});
    expect(req.headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:confirmed,...(confirmed?{account_id:account,credits:"0.0",referral_balance_rub:"0.0"}:{}),legacy_max_credits_minor:0,legacy_max_debt_minor:0,payment_pilot_enabled:false,...((enabled||readOnly)?{registration_pilot_enabled:enabled,account_mode_read_enabled:true,registration_mode:confirmed?"max_only":"none"}:{})}});
    if(path.endsWith("/registration/challenges")){creates++;expect(req.postDataJSON()).toEqual({});}
    else if(path.endsWith("/confirm")){confirms++;expect(req.postDataJSON()).toEqual({confirm:true});confirmed=true;}
    else if(path.includes("/payments/")){payCalls++;throw Error("payment unexpected");}
    else throw Error("unexpected route "+path);
    return route.fulfill({json:{challenge_id:challenge,state:confirmed?"confirmed":"pending",expires_at:"2027-01-01T00:00:00Z",...(confirmed?{account_id:account}:{})}});
  });
  await page.goto("/app/");
  if(readOnly){await expect(page.getByText("Аккаунт APIX подключён.")).toBeVisible();await expect(page.getByText("0.0 кредитов",{exact:true})).toBeVisible();await expect(page.getByRole("button",{name:"Создать аккаунт APIX"})).toHaveCount(0);expect(payCalls).toBe(0);return;}
  if(!enabled){await expect(page.getByRole("button",{name:"Связать аккаунт"})).toBeVisible();await expect(page.getByRole("button",{name:"Создать аккаунт APIX"})).toHaveCount(0);return;}
  await expect(page.getByRole("button",{name:"Связать Telegram"})).toBeVisible();
  await page.getByRole("button",{name:"Создать аккаунт APIX"}).click();
  await expect(page.getByText(/с нулевым балансом/)).toBeVisible();
  expect(creates).toBe(1);expect(confirms).toBe(0);
  await page.getByRole("button",{name:"Подтвердить создание"}).click();
  await expect(page.getByText("Аккаунт APIX подключён.")).toBeVisible();
  await expect(page.getByText("0.0 кредитов",{exact:true})).toBeVisible();
  expect(confirms).toBe(1);expect(payCalls).toBe(0);
});
