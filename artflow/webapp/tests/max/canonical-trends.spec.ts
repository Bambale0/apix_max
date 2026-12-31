import {expect,test} from "@playwright/test";
const signed="auth_date="+Math.floor(Date.now()/1000)+"&query_id=canonical-trends&user=%7B%22id%22%3A123%7D&hash="+"a".repeat(64);

test("unlinked signed MAX browses approved trends and fresh details without generation",async({page})=>{
  const paths:string[]=[];let hidden=false,previewCalls=0;
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  const card={id:"3172",kind:"image",category:"holiday",category_title:"Новый год",title:"Зимний тренд",description:"Зимнее описание",created_at:"2026-12-30T00:00:00Z",likes:2,uses_count:3,preview:{handle:"trend.signed",type:"image"},can_run:false};
  await page.route("**/api/**",async route=>{
    const req=route.request(),path=new URL(req.url()).pathname;paths.push(path);
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(req.headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:false,legacy_max_credits_minor:0,legacy_max_debt_minor:0,trends_read_enabled:true}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[],next_cursor:null}});
    if(path==="/api/v1/canonical/trends")return route.fulfill({json:{items:hidden?[]:[card],next_cursor:null}});
    if(path==="/api/v1/canonical/trends/3172")return hidden?route.fulfill({status:404,json:{detail:"not found"}}):route.fulfill({json:card});
    if(path==="/api/v1/canonical/trends/media"){expect(req.postDataJSON()).toEqual({handle:"trend.signed"});previewCalls++;return route.fulfill({body:Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a9j0AAAAASUVORK5CYII=","base64"),contentType:"image/png"});}
    throw Error("Unexpected route "+path);
  });
  await page.goto("/app/");
  await expect(page.getByText("Аккаунт Telegram не связан.")).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:"Показать тренды"}).click();
  await expect(page.getByText("Зимний тренд")).toBeVisible();
  expect(paths.filter(p=>p.endsWith("/3172"))).toHaveLength(0);
  await page.getByRole("button",{name:"Подробнее"}).click();
  await expect(page.getByText("Зимнее описание")).toBeVisible();
  await page.getByRole("button",{name:"Показать фото"}).click();
  await expect(page.getByAltText("Превью тренда")).toBeVisible();
  expect(previewCalls).toBe(1);
  await expect(page.getByRole("button",{name:/^Запустить$|^Повторить$/})).toHaveCount(0);
  await page.getByRole("button",{name:"Закрыть описание"}).click();
  await expect(page.getByAltText("Превью тренда")).toHaveCount(0);
  hidden=true;
  await page.getByRole("button",{name:"Подробнее"}).click();
  await expect(page.getByText("Тренды временно недоступны. Обновите список.")).toBeVisible();
  await expect(page.getByAltText("Превью тренда")).toHaveCount(0);
  await page.getByRole("button",{name:"Обновить тренды"}).click();
  await expect(page.getByText("Пока нет доступных трендов.")).toBeVisible();
  expect(paths.filter(p=>/generate|payment|run|repeat/.test(p))).toEqual([]);
});
