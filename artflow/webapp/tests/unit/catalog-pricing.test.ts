import test from "node:test";
import assert from "node:assert/strict";
import {parseCreditMinor,exactPriceChange,tariffFields,type TariffRow} from "../../src/lib/catalog-pricing.ts";
test("credit prices are exact positive minor units",()=>{
  for(const [text,minor] of [["1",100],["0,01",1],["2.34",234],["10.1",1010],["10000000000",1000000000000]] as const)assert.equal(parseCreditMinor(text),minor);
  for(const input of ["","0","0.00","-1","1.005","1e3","NaN","10000000000.01","12,3,4"])assert.equal(parseCreditMinor(input),null);
});
const row:TariffRow={key:"seedream-5.5",kind:"image",enabled:false,revision:1,contract:{display_name:"Seedream 5.5",credits_minor:null,pending_price:{dimension:"quality_price_minor",tiers:["1K","2K"],upstream_public_rub:{"1K":"2.28","2K":"3.99"}}}};
test("pending prices require all tiers independently, no activation",()=>{
  assert.deepEqual(tariffFields(row).values,{"1K":"","2K":""});
  assert.equal(exactPriceChange(row,{"1K":"1.00"}),null);
  assert.equal(exactPriceChange(row,{"1K":"1.00","2K":"0"}),null);
  assert.deepEqual(exactPriceChange(row,{"1K":"1.25","2K":"2,10"}),{expected_revision:1,credits_minor:125,quality_price_minor:{"1K":125,"2K":210}});
});
test("source flat prices and sponsored limitations",()=>{
  const base={...row,contract:{display_name:"Old",credits_minor:100}};
  assert.deepEqual(exactPriceChange(base,{base:"2"}),{expected_revision:1,credits_minor:200});
  assert.equal(exactPriceChange({...base,contract:{...base.contract,generation:{sponsored_actor_limit:1}}},{base:"2"}),null);
});
