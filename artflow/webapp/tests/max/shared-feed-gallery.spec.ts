import {expect,test} from "@playwright/test";
const user={id:1,tg_id:123,max_user_id:"123",username:"synthetic",full_name:"Synthetic",credits:100,referral_code:"REF",referral_link:"https://max.ru/test",referral_balance:0,referral_withdraw_min_rub:500,language:"ru",canonical_feed_shared:true,miniapp_ux2_available:true};
const photo={id:"101",kind:"image",model:"nano-banana-pro",likes:5,shares:2,repeat_count:3,media:[{handle:"photo.synthetic",type:"image"}]};
const video={id:"102",kind:"video",model:"happywan",likes:4,shares:0,repeat_count:1,media:[{handle:"video.synthetic",type:"video"}]};
const next={...photo,id:"103",model:"nano-banana-2.1",media:[{handle:"next.synthetic",type:"image"}]};
const png=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jZ1sAAAAASUVORK5CYII=","base64");
test("shared gallery previews without linking, pages safely, and shows home sample",async({page})=>{
  const media:string[]=[], writes:string[]=[];
  const raw=new URLSearchParams({auth_date:String(Math.floor(Date.now()/1000)),query_id:"shared-gallery-qa",user:JSON.stringify({id:123}),hash:"a".repeat(64)}).toString();
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},raw);
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.route("**/api/v1/**",async route=>{
    const url=new URL(route.request().url()),path=url.pathname,method=route.request().method();
    if(path.endsWith("/auth/config"))return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path.endsWith("/canonical/feed")){
      expect(route.request().headers()["x-max-init-data"]).toBe(raw);
      return route.fulfill({json:url.searchParams.has("cursor")?{items:[next],next_cursor:null}:{items:[photo,video],next_cursor:"cursor.synthetic"}});
    }
    if(path.endsWith("/canonical/media")){
      expect(route.request().headers()["x-max-init-data"]).toBe(raw);
      const handle=route.request().postDataJSON().handle;media.push(handle);
      return handle==="video.synthetic"?route.fulfill({status:503,body:"Unavailable"}):route.fulfill({contentType:"image/png",body:png});
    }
    if(method!=="GET")writes.push(path);
    if(path.endsWith("/me"))return route.fulfill({json:user});
    if(path.endsWith("/studio/preview"))return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path.endsWith("/theme/winter"))return route.fulfill({json:{enabled:true}});
    return route.fulfill({json:[]});
  });
  await page.goto("/app/?startapp=section_feed&ux=3");
  await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await expect(page.getByRole("heading",{name:"Лента",exact:true})).toBeVisible();
  await expect(page.locator("article").filter({hasText:"nano-banana-pro"}).locator("img")).toBeVisible();
  expect(media).toContain("photo.synthetic");
  expect(media).not.toContain("video.synthetic");
  await page.getByRole("button",{name:"Открыть работу 101",exact:true}).click();
  await expect(page.getByRole("dialog",{name:"Просмотр работы"})).toBeVisible();
  await page.getByRole("button",{name:"Закрыть",exact:true}).click();
  await page.getByRole("button",{name:"Видео",exact:true}).click();
  await expect(page.locator("article").filter({hasText:"happywan"})).toBeVisible();
  await page.getByRole("button",{name:"Открыть работу 102",exact:true}).click();
  await expect(page.getByText("Медиа недоступно")).toBeVisible();
  expect(media).toContain("video.synthetic");
  await page.getByRole("button",{name:"Закрыть",exact:true}).click();
  await page.getByRole("button",{name:"Все",exact:true}).click();
  await page.getByRole("button",{name:"Загрузить ещё",exact:true}).click();
  await expect(page.locator("article").filter({hasText:"nano-banana-2.1"})).toBeVisible();
  await page.getByRole("navigation",{name:"Основная навигация"}).getByRole("tab",{name:"Главная"}).click();
  await expect(page.getByRole("heading",{name:"Работы из общей ленты"})).toBeVisible();
  await expect(page.getByRole("button",{name:"Открыть работу 101",exact:true})).toBeVisible();
  expect(writes).toEqual([]);
});
