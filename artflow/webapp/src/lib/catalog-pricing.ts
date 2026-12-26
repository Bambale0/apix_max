export type Dimension="quality_price_minor"|"resolution_price_minor";
export type TariffRow={key:string;kind:string;enabled:boolean;revision:number;contract:{
  display_name:string;credits_minor:number|null;generation?:{pricing?:string;quality_price_minor?:Record<string,number>;resolution_price_minor?:Record<string,number>;sponsored_actor_limit?:number};
  pending_price?:{dimension:Dimension;tiers:string[];upstream_public_rub?:Record<string,string>;unit?:string};
}};
export type PriceChange={expected_revision:number;credits_minor:number;quality_price_minor?:Record<string,number>;resolution_price_minor?:Record<string,number>};
export function parseCreditMinor(value:string):number|null{
  const match=/^(\d{1,11})(?:[.,](\d{1,2}))?$/.exec(value.trim());
  if(!match)return null;
  const n=Number(match[1])*100+Number((match[2]||"").padEnd(2,"0"));
  return Number.isSafeInteger(n)&&n>=1&&n<=1e12?n:null;
}
export function creditText(n:number|null|undefined):string{
  return typeof n==="number"&&Number.isSafeInteger(n)&&n>=0?(n/100).toFixed(2):"";
}
export function tariffFields(row:TariffRow):{dimension:Dimension|null;tiers:string[];values:Record<string,string>;unit:string;editable:boolean}{
  const c=row.contract,p=c.pending_price,g=c.generation;
  if((p&&p.dimension!=="quality_price_minor"&&p.dimension!=="resolution_price_minor")||g?.sponsored_actor_limit)return {dimension:null,tiers:[],values:{},unit:"",editable:false};
  const dim=p?.dimension??(g?.quality_price_minor&&Object.keys(g.quality_price_minor).length?"quality_price_minor":g?.resolution_price_minor&&Object.keys(g.resolution_price_minor).length?"resolution_price_minor":null);
  const old=dim?g?.[dim]:undefined;
  const tiers=p?.tiers??(dim?Object.keys(old||{}):["base"]);
  const values=Object.fromEntries(tiers.map(t=>[t,creditText(dim?old?.[t]:c.credits_minor)]));
  return {dimension:dim,tiers,values,unit:p?.unit==="second"||g?.pricing?.startsWith("per_second")?"кр. / сек":"кр.",editable:tiers.length>0&&tiers.length<=100&&new Set(tiers).size===tiers.length&&tiers.every(t=>/^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$/.test(t))};
}
export function exactPriceChange(row:TariffRow,values:Record<string,string>):PriceChange|null{
  const f=tariffFields(row);if(!f.editable||Object.keys(values).length!==f.tiers.length)return null;
  const prices:Record<string,number>={};
  for(const t of f.tiers){const n=parseCreditMinor(values[t]??"");if(n===null)return null;prices[t]=n;}
  const result:PriceChange={expected_revision:row.revision,credits_minor:Math.min(...Object.values(prices))};
  if(f.dimension)result[f.dimension]=prices;
  return result;
}
