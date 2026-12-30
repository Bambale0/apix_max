import {expect,test} from "@playwright/test";
const signed="auth_date="+Math.floor(Date.now()/1000)+"&query_id=max-qa&user=%7B%22id%22%3A123%7D&hash="+"a".repeat(64);

test("native Seedance 2.5 admits 10 private audio-only refs at selected output price",async({page})=>{
  const submitted:any[]=[],quotes:any[]=[],uploads:string[]=[];
  const ids=Array.from({length:10},(_,i)=>"00000000-0000-4000-8000-"+String(i+1).padStart(12,"0"));
  const model={key:"bytedance/seedance-2-5",display_name:"Seedance 2.5",credits:7,native_generation:true,native_omni:true,native_typed_references:true,require_billed_duration:true,generate_audio_option:true,
    available_in_studio:true,modes:["text","image","audio"],aspect_ratios:["16:9","9:16"],resolution_options:["720p"],duration_options:[5],counts:[1],max_refs:40,reference_limits:{image:30,audio:10},is_per_second:true,resolution_credits_per_sec:{"720p":7},price_table:{"720p":{"5":35}},max_prompt:15000};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  await page.route("**/api/web/**",r=>r.fulfill({status:500,json:{error:"legacy API must not be used"}}));
  await page.route("**/api/v1/**",async r=>{
    const path=new URL(r.request().url()).pathname;
    if(path==="/api/v1/auth/config")return r.fulfill({json:{bot_username:"test_max_bot"}});
    if(path==="/api/v1/theme/winter")return r.fulfill({json:{enabled:false}});
    expect(r.request().headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/me")return r.fulfill({json:{id:1,max_user_id:"123",full_name:"MAX QA",credits:1000,language:"ru",miniapp_ux2_available:true,is_admin:false}});
    if(path==="/api/v1/studio/preview")return r.fulfill({json:{allowed:true,ui_version:3}});
    if(path==="/api/v1/models/video")return r.fulfill({json:[model]});
    if(path==="/api/v1/catalog")return r.fulfill({json:{cards:{image:[],video:["Seedance 2.5"],music:[]},variants:[],generation_enabled:true}});
    if(path==="/api/v1/payment-options")return r.fulfill({json:{lava_plan_keys:[]}});
    if(path==="/api/v1/media/reference"){
      expect(r.request().method()).toBe("PUT");expect(r.request().headers()["content-type"]).toBe("audio/wav");
      const id=ids[uploads.length];uploads.push(id);return r.fulfill({status:201,json:{id,kind:"audio"}});
    }
    if(path==="/api/v1/generate/video/quote"){quotes.push(r.request().postDataJSON());return r.fulfill({json:{quote_revision:4,cost_minor:3500,cost_credits:35,balance_credits:1000,can_run:true,billable_duration_us:5000000}});}
    if(path.startsWith("/api/v1/generation-intents/"))return r.fulfill({status:404,json:{error:"not found"}});
    if(path==="/api/v1/generate/video"&&r.request().method()==="POST"){const body=r.request().postDataJSON();submitted.push(body);return r.fulfill({status:202,json:{id:999,model:model.key,gen_type:"video",status:"pending",native_generation:true,prompt:body.prompt}});}
    return r.fulfill({json:[]});
  });
  await page.goto("/app/");await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible({timeout:15000});
  await page.getByRole("button",{name:/Оживить фото/}).first().click();
  await page.getByRole("button",{name:"Аудио",exact:true}).click();
  const panel=page.getByLabel("Референсы MAX",{exact:true}),photoInput=panel.getByLabel("Загрузить фото MAX"),audioInput=panel.getByLabel("Загрузить аудио MAX");
  await expect(photoInput).toBeDisabled();await expect(audioInput).toBeEnabled();
  await expect(panel.getByText(/MP3\/WAV, до 15 МБ/)).toBeVisible();
  await audioInput.setInputFiles(ids.map((_,i)=>({name:"voice"+i+".wav",mimeType:"audio/wav",buffer:Buffer.from("synthetic audio")})));
  await expect(panel.getByText("@Audio 10",{exact:true})).toBeVisible();
  await expect(audioInput).toBeDisabled();
  await page.getByPlaceholder("Сцена, стиль, свет, движение, детали").fill("Animate @Audio 10");
  await page.getByLabel("Видео со звуком").uncheck();
  await page.getByRole("complementary").getByRole("button",{name:"Создать",exact:true}).click();
  await expect(page.getByRole("button",{name:/Запустить за 35/})).toBeVisible();expect(submitted).toHaveLength(0);
  await page.getByRole("button",{name:/Запустить за 35/}).click();await expect.poll(()=>submitted.length).toBe(1);
  expect(uploads).toEqual(ids);expect(submitted[0]).toMatchObject({model:model.key,mode:"audio",reference_ids:ids,prompt:"Animate @Audio 10",duration:5,generate_audio:false,quoted_minor:3500});
  expect(quotes[0]).toMatchObject({mode:"audio",duration:5,reference_ids:ids});
});
