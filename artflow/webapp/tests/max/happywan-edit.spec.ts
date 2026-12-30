import { expect,test } from "@playwright/test";
const signed="auth_date="+Math.floor(Date.now()/1000)+"&query_id=max-qa&user=%7B%22id%22%3A123%7D&hash="+"a".repeat(64);

test("native HappyWan edit inherits source fields and confirms maximum reserve",async({page})=>{
  const id="00000000-0000-4000-8000-000000000022";
  const submitted:any[]=[];const quotes:any[]=[];
  const model={key:"happywan",display_name:"HappyWan",credits:10,native_generation:true,native_omni:true,generate_audio_option:true,
    available_in_studio:true,modes:["text","image","video","audio","edit"],aspect_ratios:["9:16","16:9"],resolution_options:["720p"],
    duration_options:Array.from({length:44},(_,i)=>i+2),counts:[1],max_refs:70,reference_limits:{image:50,video:10,audio:10},is_per_second:true};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/web/**",route=>route.fulfill({status:500,json:{error:"legacy API must not be used"}}));
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(route.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return route.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:1000,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return route.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/models/video")return route.fulfill({json:[model]});
    if(path==="/api/v1/catalog")return route.fulfill({json:{cards:{image:[],video:["HappyWan"],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return route.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/media/reference"){
      expect(route.request().method()).toBe("PUT");expect(route.request().headers()["content-type"]).toBe("video/mp4");
      return route.fulfill({status:201,json:{id,kind:"video"}});
    }
    if(path==="/api/v1/generate/video/quote"){
      const body=route.request().postDataJSON();quotes.push(body);
      if(body.mode==="edit"){
        expect(body).toMatchObject({model:"happywan",mode:"edit",reference_ids:[id]});
        expect(body.duration).toBeUndefined();expect(body.aspect_ratio).toBeUndefined();
        return route.fulfill({json:{quote_revision:4,cost_minor:47250,cost_credits:472.5,balance_credits:1000,can_run:true,billable_duration_us:47250000}});
      }
      return route.fulfill({json:{quote_revision:4,cost_minor:5000,cost_credits:50,balance_credits:1000,can_run:true,billable_duration_us:5000000}});
    }
    if(path.startsWith("/api/v1/generation-intents/"))return route.fulfill({status:404,json:{error:"not found"}});
    if(path==="/api/v1/generate/video"&&route.request().method()==="POST"){
      const body=route.request().postDataJSON();submitted.push(body);
      return route.fulfill({status:202,json:{id:202,model:model.key,gen_type:"video",status:"pending",native_generation:true,publication_allowed:false,prompt:body.prompt}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/app/");
  await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:/Оживить фото/}).first().click();
  await page.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Измени @Video 1");
  await page.getByLabel("Режим HappyWan").selectOption("edit");
  await expect(page.getByLabel("Длительность HappyWan")).toHaveCount(0);
  await expect(page.getByRole("region",{name:"Студия HappyWan"}).getByLabel("Формат",{exact:true})).toHaveCount(0);
  await expect(page.getByRole("complementary").getByRole("button",{name:"Создать видео",exact:true})).toBeDisabled();
  await page.getByLabel("Загрузить видео HappyWan").setInputFiles({name:"ref.mp4",mimeType:"video/mp4",buffer:Buffer.from("synthetic video")});
  await expect(page.getByText("@Video 1",{exact:true})).toBeVisible();
  await expect(page.getByText("47.25 сек в максимальном резерве")).toBeVisible();
  await page.getByRole("complementary").getByRole("button",{name:"Создать видео",exact:true}).click();
  await expect(page.getByText("Видеореференсы: 2.25 сек")).toBeVisible();
  await expect(page.getByText("Максимальный резерв (остаток вернётся):")).toBeVisible();
  expect(submitted).toHaveLength(0);
  await page.getByRole("button",{name:/Зарезервировать 472.5/}).click();
  await expect.poll(()=>submitted.length).toBe(1);
  expect(submitted[0]).toMatchObject({model:"happywan",mode:"edit",prompt:"Измени @Video 1",reference_ids:[id],quoted_minor:47250,quote_revision:4});
  expect(submitted[0].duration).toBeUndefined();expect(submitted[0].aspect_ratio).toBeUndefined();
  expect(quotes.some(q=>q.mode==="edit")).toBe(true);
});
