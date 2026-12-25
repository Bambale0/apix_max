export type PaymentQuote = {plan_key:string;provider:string;label:string;credits_minor:number;price_rub_minor:number;currency:"RUB";quote:string};
export type InvoiceStatus = "pending_create"|"creating"|"awaiting_payment"|"unknown_create"|"unknown_payment"|"paid"|"refunded"|"failed"|"cancelled"|"expired";
export type PaymentInvoice = {id:string;plan_key:string;label:string;provider:string;credits_minor:number;price_rub_minor:number;currency:"RUB";status:InvoiceStatus;active:boolean;created_at?:string;expires_at:string;checkout_url:string|null;can_cancel:boolean;refunded_minor?:number;refunded_credits_minor?:number;refund_review?:string|null};
const statuses:InvoiceStatus[]=["pending_create","creating","awaiting_payment","unknown_create","unknown_payment","paid","refunded","failed","cancelled","expired"];
const terminal=["paid","refunded","failed","cancelled","expired"];
const uuid=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/;
function validAmount(x:unknown):x is number{return Number.isSafeInteger(x)&&Number(x)>0&&Number(x)<=1e12;}
function object(x:unknown):Record<string,unknown>{return x&&typeof x==="object"&&!Array.isArray(x)?x as Record<string,unknown>:{};}
function base(x:Record<string,unknown>){return typeof x.plan_key==="string"&&x.plan_key.length>0&&x.plan_key.length<=64&&typeof x.label==="string"&&(x.provider==="lava"||x.provider==="tbank")&&x.currency==="RUB"&&validAmount(x.credits_minor)&&validAmount(x.price_rub_minor);}
export function readQuote(value:unknown):PaymentQuote {
  const x=object(value);if(!base(x)||typeof x.quote!=="string"||!/^[a-f0-9]{64}$/.test(x.quote))throw Error("Условия оплаты недоступны.");
  return x as PaymentQuote;
}
export function readInvoice(value:unknown):PaymentInvoice {
  const x=object(value);
  if(!base(x)||typeof x.id!=="string"||!uuid.test(x.id)||!statuses.includes(x.status as InvoiceStatus)||
     typeof x.active!=="boolean"||x.active===terminal.includes(String(x.status))||typeof x.can_cancel!=="boolean"||x.can_cancel!==(x.status==="pending_create")||
     (x.refunded_minor!==undefined&&(!Number.isSafeInteger(x.refunded_minor)||Number(x.refunded_minor)<0||Number(x.refunded_minor)>Number(x.price_rub_minor)))||
     (x.refunded_credits_minor!==undefined&&(!Number.isSafeInteger(x.refunded_credits_minor)||Number(x.refunded_credits_minor)<0||Number(x.refunded_credits_minor)>Number(x.credits_minor)))||
     typeof x.expires_at!=="string"||!Number.isFinite(Date.parse(x.expires_at))||!(x.checkout_url===null||typeof x.checkout_url==="string"))
    throw Error("Статус счёта не подтверждён.");
  return x as PaymentInvoice;
}
export function checkoutLink(invoice:PaymentInvoice,at=Date.now()):string|null {
  if(!invoice.active||invoice.status!=="awaiting_payment"||Date.parse(invoice.expires_at)<=at||!invoice.checkout_url)return null;
  try {const url=new URL(invoice.checkout_url);return url.protocol==="https:"&&!url.username&&!url.password&&!url.port&&!url.hash?url.href:null;}catch{return null;}
}
export function exactMoney(minor:number){return (minor/100).toLocaleString("ru-RU",{minimumFractionDigits:minor%100?2:0,maximumFractionDigits:2});}
export const intentStorageKey=(actor:number)=>"apix:max:payment-intent:"+actor;
export function readIntent(storage:Storage,actor:number):string|null {
  const key=storage.getItem(intentStorageKey(actor));
  if(key!==null&&!uuid.test(key))throw Error("Не удалось восстановить номер попытки.");
  return key;
}
export function claimIntent(storage:Storage,actor:number,create=()=>crypto.randomUUID()):string {
  const existing=readIntent(storage,actor);if(existing)return existing;
  const key=create();if(!uuid.test(key))throw Error("Не удалось создать номер попытки.");
  storage.setItem(intentStorageKey(actor),key);
  if(readIntent(storage,actor)!==key)throw Error("Пополнение уже открыто в другом окне.");
  return key;
}
export function clearIntent(storage:Storage,actor:number,expected:string){if(readIntent(storage,actor)===expected)storage.removeItem(intentStorageKey(actor));}
