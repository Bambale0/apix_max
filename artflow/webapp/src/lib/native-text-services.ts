import type {GenerationTask,ModelInfo} from "./types";
import type {NativeInput,NativeQuote} from "./max-generation";
export type TextMode="assistant"|"photo"|"video";
export const TEXT_SERVICES = {
  assistant:{kind:"assistant",model:"max-assistant",mode:"text",title:"AI-помощник",instruction:""},
  photo:{kind:"analysis",model:"max-photo-prompt",mode:"image",title:"Фото → промпт",instruction:"Составь подробный промпт по этому фото на русском языке."},
  video:{kind:"analysis",model:"max-video-prompt",mode:"video",title:"Видео → промпт",instruction:"Составь подробный промпт по видимым кадрам этого видео на русском языке."},
} as const;
export type TextTurn={role:"user"|"assistant";content:string};
export function ownServiceTask(task:GenerationTask,mode:TextMode){
  const cfg=TEXT_SERVICES[mode];return task.native_generation===true&&task.model===cfg.model&&task.gen_type===cfg.kind&&Number.isSafeInteger(task.id)&&task.id>0;
}
export function serviceInput(mode:TextMode,model:ModelInfo,message:string,ref:string|null,history:GenerationTask[]):NativeInput{
  const cfg=TEXT_SERVICES[mode];
  if(model.key!==cfg.model||!model.native_generation||!model.modes.includes(cfg.mode))throw new Error("Сервис пока недоступен в MAX.");
  const prompt=Array.from(message.trim()).slice(0,4001).join("");
  if(!prompt||Array.from(prompt).length>4000)throw new Error("Введите текст до 4000 символов.");
  if(mode!=="assistant"&&(!ref||!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(ref)))throw new Error("Выберите исходный файл.");
  if(mode==="assistant"&&ref)throw new Error("Помощник не принимает файл в этом режиме.");
  const input:NativeInput={model:cfg.model,prompt,mode:cfg.mode,count:1,reference_ids:ref?[ref]:[]};
  if(mode==="assistant"){
    const turns:TextTurn[]=[];let budget=20000-Array.from(prompt).length;
    for(const job of [...history].filter(task=>ownServiceTask(task,"assistant")&&task.status==="done"&&task.prompt&&task.result?.text).sort((a,b)=>b.id-a.id).slice(0,5)){
      const user=Array.from(job.prompt!).slice(0,4000).join(""),answer=Array.from(job.result!.text!).slice(0,4000).join("");
      const size=Array.from(user).length+Array.from(answer).length;
      if(size>budget)break;
      budget-=size;turns.unshift({role:"user",content:user},{role:"assistant",content:answer});
    }
    input.conversation=turns;
  }
  return input;
}
export function validServiceQuote(quote:NativeQuote){
  return Number.isSafeInteger(quote.quote_revision)&&quote.quote_revision>=1&&Number.isSafeInteger(quote.cost_minor)&&quote.cost_minor>=0&&quote.cost_credits===quote.cost_minor/100&&Number.isFinite(quote.balance_credits)&&typeof quote.can_run==="boolean";
}
export const terminalServiceTask=(task:GenerationTask)=>task.status==="done"||task.status==="failed";
