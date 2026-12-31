import {expect,test} from "@playwright/test";
const signed="auth_date="+Math.floor(Date.now()/1000)+"&query_id=canonical-feed-qa&user=%7B%22id%22%3A123%7D&hash="+"a".repeat(64);

test("linked pilot uses central actor state, explicit desired likes and owned work publication revision",async({page})=>{
  const writes:{path:string;body:unknown}[]=[];
  let liked=true,count=7,published=true,revision=3,conflict=true,failLike=false;
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  const img=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a9j0AAAAASUVORK5CYII=","base64");
  await page.route("**/api/**",async route=>{
    const req=route.request(),path=new URL(req.url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(req.headers()["x-max-init-data"]).toBe(signed);
    if(req.method()==="PUT")writes.push({path,body:req.postDataJSON()});
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:true,credits:"100.0",referral_balance_rub:"0",legacy_max_credits_minor:0,legacy_max_debt_minor:0,feed_write_enabled:true,works_read_enabled:true}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:published?[{id:"1234",kind:"image",model:"nano-banana",likes:count,shares:2,repeat_count:3,can_repeat:false,media:[{handle:"public.signed",type:"image"}]}]:[],next_cursor:null}});
    if(path==="/api/v1/canonical/feed/1234/like"){
      if(req.method()==="PUT"){
        if(failLike){failLike=false;return route.fulfill({status:503,json:{detail:"unavailable"}});}
        const desired=req.postDataJSON().liked;expect(typeof desired).toBe("boolean");
        if(desired!==liked){liked=desired;count+=liked?1:-1;}
      }
      return route.fulfill({json:{id:"1234",liked,likes_count:count}});
    }
    if(path==="/api/v1/canonical/works")return route.fulfill({json:{items:[{work_id:"1234",kind:"image",model:"nano-banana",status:"done",credits:"1.0",created_at:"2026-12-30T00:00:00Z",finished_at:"2026-12-30T00:00:00Z",is_public:published,can_publish:true,publication_revision:revision,media:[{handle:"private.signed",type:"image"}]}],next_cursor:null}});
    if(path==="/api/v1/canonical/works/media"){expect(req.postDataJSON()).toEqual({handle:"private.signed"});return route.fulfill({body:img,contentType:"image/png"});}
    if(path==="/api/v1/canonical/feed/1234/publication"){
      if(req.method()==="PUT"){
        if(conflict){conflict=false;revision++;return route.fulfill({status:409,json:{detail:"revision conflict"}});}
        const body=req.postDataJSON();expect(body.expected_revision).toBe(revision);published=body.published;revision++;
      }
      return route.fulfill({json:{id:"1234",published,revision}});
    }
    throw Error("Unexpected route "+path);
  });
  await page.goto("/app/");
  await expect(page.getByRole("heading",{name:"APIX · общий аккаунт"})).toBeVisible({timeout:15000});
  await expect(page.getByRole("button",{name:"Проверить реакцию"})).toBeVisible();
  expect(writes).toHaveLength(0);
  await page.getByRole("button",{name:"Проверить реакцию"}).click();
  await expect(page.getByRole("button",{name:"Убрать лайк"})).toBeVisible();
  await page.getByRole("button",{name:"Убрать лайк"}).click();
  await expect(page.getByRole("button",{name:"Поставить лайк"})).toBeVisible();
  await expect(page.getByText(/♡ 6/)).toBeVisible();
  failLike=true;
  await page.getByRole("button",{name:"Поставить лайк"}).click();
  await expect(page.getByText("Не удалось подтвердить реакцию. Проверьте текущее состояние.")).toBeVisible();
  await expect(page.getByRole("button",{name:"Проверить реакцию"})).toBeVisible();
  expect(writes).toHaveLength(2); // no retry on unknown result
  await page.getByRole("button",{name:"Показать мои работы"}).click();
  await expect(page.getByRole("button",{name:"Проверить публикацию"})).toBeVisible();
  const work=page.locator("article").filter({has:page.getByText("Кредиты: 1.0")});
  await work.getByRole("button",{name:"Показать фото"}).click();
  await expect(work.getByAltText("Моя работа")).toBeVisible();
  await page.getByRole("button",{name:"Проверить публикацию"}).click();
  await page.getByRole("button",{name:"Убрать из ленты"}).click();
  await expect(page.getByText("Состояние публикации не подтверждено. Проверьте его заново.")).toBeVisible();
  await page.getByRole("button",{name:"Проверить публикацию"}).click();
  await page.getByRole("button",{name:"Убрать из ленты"}).click();
  await expect(page.getByText("Не опубликована")).toBeVisible();
  await expect(page.getByRole("button",{name:"Проверить реакцию"})).toHaveCount(0);
  await expect(page.getByRole("button",{name:/^Поделиться$|^Повторить$/})).toHaveCount(0);
  expect(writes.map(x=>x.body)).toEqual([{liked:false},{liked:true},{published:false,expected_revision:3},{published:false,expected_revision:4}]);
});
