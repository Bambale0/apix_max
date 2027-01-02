import {expect,test} from "@playwright/test";
const signed="auth_date="+Math.floor(Date.now()/1000)+"&query_id=max-qa&user=%7B%22id%22%3A123%7D&hash="+"a".repeat(64);
for(const model of [{key:"gpt-image-2-text-to-image",label:"GPT Image 2",quality:"2K",limit:4000,bytes:16000},{key:"gpt-image-2.5-sunburst",label:"GPT Image 2.5 Sunburst",quality:"2K",limit:4000,bytes:16000}]){
  test(model.label+" accepts exact reviewed Unicode prompt, no automatic admission",async({page})=>{
    const revision="b".repeat(64),variantId="c".repeat(64),id="a41bda6b-1c58-4c12-9872-9ddaa51e5000";
    let quotes=0,admissions=0,completed=false;
    const intent={id,status:"quoted",model:model.key,kind:"image",job_id:null,credits:"1.25",expires_at:new Date(Date.now()+300000).toISOString(),recovery_required:false,delivery:"none",media_available:false,error_code:null};
    await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
    await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
    await page.route("**/api/**",async route=>{
      const path=new URL(route.request().url()).pathname;
      if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
      if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
      expect(route.request().headers()["x-max-init-data"]).toBe(signed);
      if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:true,photo_pilot_enabled:true,catalog_read_enabled:true,credits:"125.5",referral_balance_rub:"5",legacy_max_credits_minor:1000,legacy_max_debt_minor:0}});
      if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[],next_cursor:null}});
      if(path==="/api/v1/canonical/generations/active")return route.fulfill({json:null});
      if(path==="/api/v1/canonical/generations/history")return route.fulfill({json:[]});
      if(path==="/api/v1/canonical/catalog")return route.fulfill({json:{revision,items:[{model_key:model.key,kind:"image",contract_revision:"reviewed",variants:[{variant_id:variantId,mode:"text",settings:{quality:model.quality,aspect_ratio:"1:1",count:1},max_prompt_bytes:model.bytes,max_prompt_chars:model.limit}]}]}});
      if(path==="/api/v1/canonical/generations/quote"){quotes++;expect(route.request().postDataJSON()).toEqual({model_key:model.key,prompt:"😀".repeat(model.limit),catalog_revision:revision,variant_id:variantId});return route.fulfill({status:201,json:intent});}
      if(path==="/api/v1/canonical/generations/"+id+"/admit"){admissions++;completed=true;return route.fulfill({status:202,json:{...intent,status:"done",media_available:true,delivery:"app_only"}});}
      if(path==="/api/v1/canonical/generations/"+id)return route.fulfill({json:{...intent,status:completed?"done":"quoted",media_available:completed,delivery:completed?"app_only":"none"}});
      if(path==="/api/v1/canonical/generations/"+id+"/media")return route.fulfill({contentType:"image/png",body:Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a0yQAAAAASUVORK5CYII=","base64")});
      throw Error("Unexpected route "+path);
    });
    await page.goto("/app/");
    await expect(page.getByRole("heading",{name:"Создать фото · "+model.label})).toBeVisible({timeout:15000});
    const prompt=page.getByLabel("Промпт",{exact:true});
    await prompt.fill("😀".repeat(model.limit+1));await page.getByRole("button",{name:"Рассчитать стоимость"}).click();
    await expect(page.getByText("Промпт превышает допустимый объём модели.")).toBeVisible();expect(quotes).toBe(0);
    await prompt.fill("😀".repeat(model.limit));await page.getByRole("button",{name:"Рассчитать стоимость"}).click();
    await expect(page.getByText("Стоимость: 1.25 кредитов")).toBeVisible();await expect(page.getByText(model.label+" · 2K · 1:1 · 1 фото")).toBeVisible();
    expect(quotes).toBe(1);expect(admissions).toBe(0);
    await page.getByRole("button",{name:"Запустить фото"}).click();await page.getByRole("button",{name:"Открыть готовое фото"}).click();
    await expect(page.getByRole("link",{name:"Скачать фото"})).toHaveAttribute("download","canonical-result.png");expect(admissions).toBe(1);
  });
}
