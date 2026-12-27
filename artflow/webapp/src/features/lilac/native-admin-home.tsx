import {useState} from "react";
import {Button} from "@/components/ui/button";
import type {MiniAppApi} from "@/lib/api";
import {NativeUserAdmin} from "./native-user-admin";
import {NativeOperationsAdmin} from "./native-operations-admin";
import {NativeFinanceAdmin} from "./native-finance-admin";
import {NativeCatalogAdmin} from "./native-catalog-admin";
import {NativeManualCredit} from "./native-manual-credit";
export function NativeAdminHome({api,actor,users,operations,manual,finance,catalog,preprodOwnerId}:{api:MiniAppApi;actor:number;users:boolean;operations:boolean;manual:boolean;finance:boolean;catalog:boolean;preprodOwnerId?:string}){
  const [active,setActive]=useState(users?"users":operations?"operations":manual?"manual":finance?"finance":"catalog");
  const section=active==="users"&&users?"users":active==="operations"&&operations?"operations":active==="manual"&&manual?"manual":active==="finance"&&finance?"finance":active==="catalog"&&catalog?"catalog":users?"users":operations?"operations":manual?"manual":finance?"finance":catalog?"catalog":null;
  return <>{[users,operations,manual,finance,catalog].filter(Boolean).length>1&&<div className="flex flex-wrap gap-2 p-2">{users&&<Button variant={section==="users"?"default":"outline"} onClick={()=>setActive("users")}>Пользователи</Button>}{operations&&<Button variant={section==="operations"?"default":"outline"} onClick={()=>setActive("operations")}>Задачи</Button>}{finance&&<Button variant={section==="finance"?"default":"outline"} onClick={()=>setActive("finance")}>Финансы</Button>}{catalog&&<Button variant={section==="catalog"?"default":"outline"} onClick={()=>setActive("catalog")}>Тарифы моделей</Button>}{manual&&<Button variant={section==="manual"?"default":"outline"} onClick={()=>setActive("manual")}>{preprodOwnerId?"Тестовый баланс":"Корректировка"}</Button>}</div>}
    {section==="users"?<NativeUserAdmin api={api} actor={actor}/>:section==="operations"?<NativeOperationsAdmin api={api} actor={actor}/>:section==="manual"?<NativeManualCredit api={api} actor={actor} preprodOwnerId={preprodOwnerId}/>:section==="finance"?<NativeFinanceAdmin api={api} actor={actor}/>:section==="catalog"?<NativeCatalogAdmin api={api} actor={actor}/>:null}</>;
}
