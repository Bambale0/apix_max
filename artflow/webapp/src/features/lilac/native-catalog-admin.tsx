import {useEffect,useRef,useState} from "react";
import {Button} from "@/components/ui/button";
import type {MiniAppApi} from "@/lib/api";
import {readStudioActor} from "@/lib/studio-balance";
import {readMaxInitData} from "@/lib/max";
import {creditText,exactPriceChange,tariffFields,type PriceChange,type TariffRow} from "@/lib/catalog-pricing";

export function NativeCatalogAdmin({api,actor}:{api:MiniAppApi;actor:number}){
  const [rows,setRows]=useState<TariffRow[]>([]),[query,setQuery]=useState(""),[selected,setSelected]=useState<string|null>(null),[draft,setDraft]=useState<Record<string,string>>({});
  const [confirm,setConfirm]=useState<PriceChange|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState(""),[refreshRequired,setRefreshRequired]=useState(false);
  const active=useRef(false),auth=useRef(""),ctrl=useRef<AbortController|null>(null);
  const safe=()=>active.current&&readStudioActor()===actor&&!!auth.current&&readMaxInitData()===auth.current;
  const current=rows.find(r=>r.key===selected);
  const fields=current?tariffFields(current):null;
  const mapped=current?exactPriceChange(current,draft):null;
  const load=()=>void(async()=>{
    if(!safe()||ctrl.current)return;
    const c=new AbortController();ctrl.current=c;setBusy(true);setError("");setNotice("");setConfirm(null);
    const timer=window.setTimeout(()=>c.abort(),15000);
    try{
      const data=await api.request<TariffRow[]>("/max-admin/catalog",{method:"GET",cache:"no-store",redirect:"error"},c.signal);
      if(!safe())return;
      if(c.signal.aborted)throw Error("Загрузка прервана");
      if(!Array.isArray(data)||data.length>500||data.some(r=>typeof r.key!=="string"||!Number.isSafeInteger(r.revision)||!r.contract||typeof r.contract.display_name!=="string"||typeof r.enabled!=="boolean"))throw Error("Некорректный каталог");
      setRows(data);setSelected(null);setDraft({});setRefreshRequired(false);
    }catch{if(safe())setError("Не удалось загрузить каталог. Обновите данные.");}
    finally{window.clearTimeout(timer);if(ctrl.current===c){ctrl.current=null;if(safe())setBusy(false);}}
  })();
  useEffect(()=>{active.current=true;auth.current=readMaxInitData();load();return()=>{active.current=false;ctrl.current?.abort();ctrl.current=null;};},[api,actor]);
  const choose=(row:TariffRow)=>{if(busy||refreshRequired)return;setSelected(row.key);setDraft(tariffFields(row).values);setConfirm(null);setError("");setNotice("");};
  const save=()=>void(async()=>{
    if(!safe()||ctrl.current||!current||!confirm||refreshRequired||JSON.stringify(mapped)!==JSON.stringify(confirm))return;
    const row=current,change=confirm,c=new AbortController();ctrl.current=c;setBusy(true);setError("");setNotice("");
    const timer=window.setTimeout(()=>c.abort(),15000);
    try{
      const updated=await api.request<Omit<TariffRow,"kind">>("/max-admin/catalog/"+encodeURIComponent(row.key),{method:"PATCH",body:JSON.stringify(change),redirect:"error",cache:"no-store"},c.signal);
      if(!safe())return;
      if(c.signal.aborted||updated.key!==row.key||updated.revision!==row.revision+1||updated.enabled!==row.enabled||updated.contract?.credits_minor!==change.credits_minor)throw Error("Не подтверждено");
      if(fields?.dimension&&JSON.stringify(updated.contract.generation?.[fields.dimension])!==JSON.stringify(change[fields.dimension])){
        // Compare tiers independently of JSON key order.
        const actual=updated.contract.generation?.[fields.dimension],expected=change[fields.dimension];
        if(!actual||!expected||Object.keys(actual).length!==Object.keys(expected).length||Object.keys(expected).some(k=>actual[k]!==expected[k]))throw Error("Тариф не подтверждён");
      }
      const merged={...updated,kind:row.kind};setRows(previous=>previous.map(r=>r.key===row.key?merged:r));setDraft(tariffFields(merged).values);setConfirm(null);setNotice("Тариф сохранён. Доступность модели не изменена.");
    }catch{if(safe()){setError("Сохранение не подтверждено. Обновите каталог, прежде чем повторять.");setRefreshRequired(true);setConfirm(null);}}
    finally{window.clearTimeout(timer);if(ctrl.current===c){ctrl.current=null;if(safe())setBusy(false);}}
  })();
  const shown=rows.filter(r=>(r.contract.display_name+" "+r.key).toLowerCase().includes(query.toLowerCase().trim()));
  return <div className="lilac-page"><header className="lilac-title"><p>Управление APIX MAX</p><h1>Тарифы моделей</h1><span>Цены в кредитах. Сохранение тарифа не включает генерацию.</span></header>
    <section className="lilac-panel grid gap-2"><label htmlFor="catalog-search">Найти модель</label><input id="catalog-search" className="w-full rounded-md border bg-background p-2" value={query} onChange={e=>setQuery(e.target.value)} placeholder="Название модели" disabled={busy}/>
      <Button variant="outline" disabled={busy} onClick={load}>Обновить каталог</Button>
      <p className="text-sm">{shown.length} позиций</p>
      {!current&&<div className="grid gap-1">{shown.map(r=><Button key={r.key} type="button" className="h-auto min-h-11 w-full justify-start whitespace-normal text-left" variant={selected===r.key?"default":"outline"} disabled={busy||refreshRequired} onClick={()=>choose(r)}><span className="min-w-0 break-words">{r.contract.display_name}<small className="block">{r.contract.pending_price?"Тариф не задан":r.enabled?"Включена":"Отключена"}{r.contract.credits_minor!==null?" · от "+creditText(r.contract.credits_minor)+" кр.":""}</small></span></Button>)}</div>}
      {!busy&&!current&&!shown.length&&<p>Модели не найдены.</p>}
    </section>
    {current&&fields&&<section className="lilac-panel grid gap-2"><Button variant="outline" disabled={busy||refreshRequired} onClick={()=>{setSelected(null);setDraft({});setConfirm(null);setNotice("");}}>Назад к списку</Button><h2>{current.contract.display_name}</h2><p>{current.contract.pending_price?"Нужны все тарифы.":current.enabled?"Изменение применяется к новым расчётам.":"Модель остаётся отключённой."}</p>
      {!fields.editable?<p>Лимит бесплатного режима настраивается отдельно.</p>:<>{fields.tiers.map((t,i)=><label key={t} className="grid gap-1" htmlFor={"model-tier-"+i}>{t==="base"?"Цена":t} ({fields.unit})
        <input id={"model-tier-"+i} className="rounded-md border bg-background p-2" type="text" inputMode="decimal" value={draft[t]??""} disabled={busy||refreshRequired||!!confirm} onChange={e=>{setDraft(previous=>({...previous,[t]:e.target.value}));setNotice("");}} />
        {current.contract.pending_price?.upstream_public_rub?.[t]&&<small>Публичная себестоимость: {current.contract.pending_price.upstream_public_rub[t]} ₽{current.contract.pending_price.unit==="second"?" / сек":""}</small>}</label>)}
        {confirm?<><p>Подтвердите новый тариф: {Object.entries(confirm[fields.dimension||"quality_price_minor"]??{"Цена":confirm.credits_minor}).map(([k,v])=>k+": "+creditText(v)).join(" · ")} {fields.unit}</p><Button disabled={busy||refreshRequired} onClick={save}>Подтвердить тариф</Button><Button variant="outline" disabled={busy} onClick={()=>setConfirm(null)}>Вернуться к редактированию</Button></>:<Button disabled={busy||refreshRequired||!mapped} onClick={()=>setConfirm(mapped)}>Проверить тариф</Button>}</>}
    </section>}
    {busy&&<p role="status">Загрузка…</p>}{notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}
  </div>;
}
