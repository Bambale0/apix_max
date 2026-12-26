import {useState} from "react";
import {Button} from "@/components/ui/button";
import type {MiniAppApi} from "@/lib/api";
import {NativeUserAdmin} from "./native-user-admin";
import {NativeOperationsAdmin} from "./native-operations-admin";
import {NativeFinanceAdmin} from "./native-finance-admin";
import {NativeManualCredit} from "./native-manual-credit";
export function NativeAdminHome({api,actor,users,operations,manual,finance}:{api:MiniAppApi;actor:number;users:boolean;operations:boolean;manual:boolean;finance:boolean}){
  const [active,setActive]=useState(users?"users":operations?"operations":manual?"manual":"finance");
  const section=active==="users"&&users?"users":active==="operations"&&operations?"operations":active==="manual"&&manual?"manual":active==="finance"&&finance?"finance":users?"users":operations?"operations":manual?"manual":finance?"finance":null;
  return <>{[users,operations,manual,finance].filter(Boolean).length>1&&<div className="flex flex-wrap gap-2 p-2">{users&&<Button variant={section==="users"?"default":"outline"} onClick={()=>setActive("users")}>Пользователи</Button>}{operations&&<Button variant={section==="operations"?"default":"outline"} onClick={()=>setActive("operations")}>Задачи</Button>}{finance&&<Button variant={section==="finance"?"default":"outline"} onClick={()=>setActive("finance")}>Финансы</Button>}{manual&&<Button variant={section==="manual"?"default":"outline"} onClick={()=>setActive("manual")}>Корректировка</Button>}</div>}
    {section==="users"?<NativeUserAdmin api={api} actor={actor}/>:section==="operations"?<NativeOperationsAdmin api={api} actor={actor}/>:section==="manual"?<NativeManualCredit api={api} actor={actor}/>:section==="finance"?<NativeFinanceAdmin api={api} actor={actor}/>:null}</>;
}
