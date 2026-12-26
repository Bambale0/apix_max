import {useState} from "react";
import {Button} from "@/components/ui/button";
import type {MiniAppApi} from "@/lib/api";
import {NativeUserAdmin} from "./native-user-admin";
import {NativeOperationsAdmin} from "./native-operations-admin";
export function NativeAdminHome({api,actor,users,operations}:{api:MiniAppApi;actor:number;users:boolean;operations:boolean}){
  const [active,setActive]=useState(users?"users":"operations");
  const section=active==="users"&&users?"users":operations?"operations":users?"users":null;
  return <>{users&&operations&&<div className="flex flex-wrap gap-2 p-2"><Button variant={section==="users"?"default":"outline"} onClick={()=>setActive("users")}>Пользователи</Button><Button variant={section==="operations"?"default":"outline"} onClick={()=>setActive("operations")}>Задачи</Button></div>}
    {section==="users"?<NativeUserAdmin api={api} actor={actor}/>:section==="operations"?<NativeOperationsAdmin api={api} actor={actor}/>:null}</>;
}
