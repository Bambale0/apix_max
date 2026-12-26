import {useState} from "react";
import {savePrivateMedia} from "@/lib/private-media";

export function PrivatePreviewStatus({source,status}:{source:string;status:"idle"|"loading"|"ready"|"too_large"|"unavailable"}){
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  if(status==="idle"||status==="loading")return <span role="status">Загрузка превью…</span>;
  return <div className="grid gap-1">
    <span role="status">{status==="too_large"?"Файл сохранён. Предпросмотр файлов больше 20 МиБ недоступен.":"Превью недоступно. Референс остаётся в черновике."}</span>
    <button type="button" className="underline" disabled={busy} onClick={async()=>{setBusy(true);setError("");try{await savePrivateMedia(source,0);}catch{setError("Не удалось скачать оригинал.");}finally{setBusy(false);}}}>{busy?"Скачивание…":"Скачать оригинал"}</button>
    {error&&<span role="alert">{error}</span>}
  </div>;
}
