import {expect,test} from "@playwright/test";
const signed="auth_date="+Math.floor(Date.now()/1000)+"&query_id=av-refs&user=%7B%22id%22%3A123%7D&hash="+"a".repeat(64);

test("signed owner AV upload and explicit original transfer, no generation",async({page})=>{
  const sid="00000000-0000-4000-8000-000000000001",id="00000000-0000-4000-8000-000000000002",mid="00000000-0000-4000-8000-000000000003";
  const wav=Buffer.alloc(60);wav.write("RIFF",0);wav.writeUInt32LE(52,4);wav.write("WAVEfmt ",8);wav.writeUInt32LE(16,16);wav.writeUInt16LE(1,20);wav.writeUInt16LE(1,22);wav.writeUInt32LE(8000,24);wav.writeUInt32LE(16000,28);wav.writeUInt16LE(2,32);wav.writeUInt16LE(16,34);wav.write("data",36);wav.writeUInt32LE(16,40);
  let uploads=0,steps=0,downloads=0,chosen=false;
  const pending={id,source_id:sid,state:"pending",selected:true,kind:"audio",size_bytes:wav.length,mime:"audio/wav",received_count:0,chunk_count:1,error_code:null,media:null};
  await page.route("https://st.max.ru/js/max-web-app.js",r=>r.fulfill({body:"",contentType:"application/javascript"}));
  await page.addInitScript(raw=>{(window as any).WebApp={initData:raw,BackButton:{onClick(){},offClick(){}}};},signed);
  const base="/api/v1/canonical/av-refs";
  await page.route("**/api/**",async route=>{
    const req=route.request(),path=new URL(req.url()).pathname;
    if(path==="/api/v1/auth/config")return route.fulfill({json:{bot_username:"test_max_bot",canonical_read:true}});
    if(path==="/api/v1/theme/winter")return route.fulfill({json:{enabled:false}});
    expect(req.headers()["x-max-init-data"]).toBe(signed);
    if(path==="/api/v1/canonical/me")return route.fulfill({json:{linked:true,credits:"3",referral_balance_rub:"0",legacy_max_credits_minor:0,legacy_max_debt_minor:0,av_ref_kinds:["audio"]}});
    if(path==="/api/v1/canonical/feed")return route.fulfill({json:{items:[],next_cursor:null}});
    if(path===base+"/audio/upload"){
      expect(req.headers()["content-type"]).toMatch(/^multipart\/form-data; boundary=/);
      expect(req.postDataBuffer()?.includes(wav)).toBe(true);
      uploads++;return route.fulfill({status:201,json:{source_id:sid}});
    }
    if(path===base+"/sources")return route.fulfill({json:{items:uploads?[{id:sid,filename:"silent.wav",kind:"audio",mime:"audio/wav",size_bytes:wav.length}]:[]}});
    if(path===base)return route.fulfill({json:{items:chosen?[pending]:[]}});
    if(path===base+"/select"){expect(req.postDataJSON()).toEqual({source_id:sid});chosen=true;return route.fulfill({json:pending});}
    if(path===base+"/"+id+"/advance"){steps++;return route.fulfill({json:steps===1?{...pending,state:"held",error_code:"canonical_media_unavailable"}:
      {...pending,state:"complete",received_count:1,media:{media_id:mid,kind:"audio",mime:"audio/wav",size_bytes:wav.length,width:null,height:null,duration_ms:1,metadata_version:2,sha256:"a".repeat(64)}}});}
    if(path===base+"/"+id+"/download"){downloads++;return route.fulfill({body:wav,contentType:"audio/wav"});}
    if(path===base+"/clear"){chosen=false;return route.fulfill({json:{selected:[]}});}
    throw Error("Unexpected route "+path);
  });
  await page.goto("/app/");
  await expect(page.getByLabel("Загрузить аудио")).toBeVisible({timeout:15000});
  await expect(page.getByLabel("Загрузить видео")).toHaveCount(0);
  await page.getByLabel("Загрузить аудио").setInputFiles({name:"silent.wav",mimeType:"audio/wav",buffer:wav});
  await page.getByRole("button",{name:"Выбрать silent.wav · 1 КБ"}).click();
  await expect(page.getByText("Продолжите перенос вручную")).toBeVisible();expect(steps).toBe(1);
  await page.getByRole("button",{name:"Продолжить перенос"}).click();
  await expect(page.getByText("Оригинал перенесён")).toBeVisible();expect(steps).toBe(2);expect(downloads).toBe(0);
  await page.getByRole("button",{name:"Открыть оригинал"}).click();
  await expect(page.getByLabel("Перенесённое аудио")).toBeVisible();expect(downloads).toBe(1);
  await expect(page.getByRole("link",{name:"Скачать оригинал"})).toBeVisible();
  await page.getByRole("button",{name:"Очистить выбор видео/аудио"}).click();
  await expect(page.getByLabel("Перенесённое аудио")).toHaveCount(0);
});
