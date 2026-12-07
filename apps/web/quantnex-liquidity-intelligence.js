(() => {
"use strict";
const $=id=>document.getElementById(id);
const fmt=(v,d=4)=>Number.isFinite(Number(v))?Number(v).toLocaleString(undefined,{maximumFractionDigits:d}):"—";
const active=()=>!document.hidden&&document.querySelector(".workspace-view:not([hidden])")?.dataset.workspaceView==="quantnex-advanced";
let timer=null,busy=false,lastSignature="",previousWalls={bid:null,ask:null},latest=null;
const setStatus=(s,state)=>{const e=$("qaLiquidityStatus");if(e){e.textContent=s;e.dataset.state=state;}};
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
function normalize(data,market){
 const spot=market==="BINANCE_SPOT",liq=spot?data.liquidity:null,flow=spot?data.trade_flow:data.trade_flow_60s;
 const bids=spot?liq?.bids:data.bids,asks=spot?liq?.asks:data.asks;
 const clean=rows=>(Array.isArray(rows)?rows:[]).map(x=>({price:Number(x.price),quantity:Number(x.quantity)})).filter(x=>Number.isFinite(x.price)&&x.price>0&&Number.isFinite(x.quantity)&&x.quantity>0);
 const bidRows=clean(bids),askRows=clean(asks);
 const buy=Number(flow?.buy_volume),sell=Number(flow?.sell_volume),delta=Number(flow?.delta);
 const depthReady=spot?data.depth_ready===true:(data.depth_ready===true&&data.sequence_valid===true);\n const ready=depthReady&&(spot?data.trade_flow_ready===true:data.trade_flow_ready===true);
 return {symbol:data.symbol,market,ready,depthReady,bids:bidRows,asks:askRows,buy,sell,delta,tradeCount:Number(flow?.trade_count),tradeAge:Number(spot?flow?.trade_data_age_seconds:data.trade_age_seconds),depthAge:Number(spot?liq?.depth_age_seconds:data.depth_age_seconds),mid:spot&&liq?.best_bid&&liq?.best_ask?(Number(liq.best_bid)+Number(liq.best_ask))/2:Number(data.mark_price)||((bidRows[0]?.price||0)+(askRows[0]?.price||0))/2,scope:flow?.session_delta_scope||flow?.cvd_scope||flow?.coverage||"OBSERVED WINDOW"};
}
function median(a){if(!a.length)return 0;const b=[...a].sort((x,y)=>x-y);return b[Math.floor(b.length/2)]||0;}
function walls(rows,threshold){const med=median(rows.map(x=>x.quantity));return rows.map(x=>({...x,notional:x.price*x.quantity,large:med>0&&x.quantity>=med*threshold})).sort((a,b)=>b.notional-a.notional);}
function table(id,rows){const el=$(id);if(!el)return;el.replaceChildren();if(!rows.length){const tr=document.createElement("tr"),td=document.createElement("td");td.colSpan=3;td.className="empty-row";td.textContent="No validated visible walls.";tr.append(td);el.append(tr);return;}rows.slice(0,6).forEach(x=>{const tr=document.createElement("tr");[fmt(x.price,8),fmt(x.quantity,5),fmt(x.notional,2)].forEach(v=>{const td=document.createElement("td");td.textContent=v;tr.append(td);});el.append(tr);});}
function renderSetup(d,bids,asks){
 const root=$("qaLiquiditySetups"),note=$("qaLiquiditySetupNote");if(!root)return;
 const bid=bids.find(x=>x.large),ask=asks.find(x=>x.large),mid=d.mid;
 const near=(wall)=>wall&&mid>0&&Math.abs(mid-wall.price)/mid<=0.0015;
 const bidHeld=near(bid)&&d.delta<0&&d.sell>d.buy*1.25&&d.tradeCount>=8&&mid>=bid.price;
 const askHeld=near(ask)&&d.delta>0&&d.buy>d.sell*1.25&&d.tradeCount>=8&&mid<=ask.price;
 const current={bid:bidHeld?bid:null,ask:askHeld?ask:null};
 const persisted=(side,wall)=>{const prev=previousWalls[side];return !!wall&&!!prev&&Math.abs(prev.price-wall.price)/wall.price<0.00015&&wall.quantity>=prev.quantity*.7;};
 const candidates=[];
 if(d.ready&&bidHeld&&persisted("bid",bid))candidates.push({side:"BUY",wall:bid,reason:"Large bid wall persisted while aggressive sell flow was absorbed; price held above the wall."});
 if(d.ready&&askHeld&&persisted("ask",ask))candidates.push({side:"SELL",wall:ask,reason:"Large ask wall persisted while aggressive buy flow was absorbed; price held below the wall."});
 previousWalls={bid:bid?{price:bid.price,quantity:bid.quantity}:null,ask:ask?{price:ask.price,quantity:ask.quantity}:null};
 root.replaceChildren();
 if(!candidates.length){root.innerHTML='<div class="p7-empty">WAIT · No multi-confirmation scalp candidate. A wall alone is not an entry.</div>';if(note)note.textContent="Requires a large persistent wall, nearby price, opposing aggressor delta and a fresh sequence-valid stream.";return;}
 candidates.forEach(c=>{
  const risk=Math.max(Math.abs(mid-c.wall.price)*.35,mid*.00035),entry=mid,sl=c.side==="BUY"?c.wall.price-risk:c.wall.price+risk,sign=c.side==="BUY"?1:-1;
  const card=document.createElement("article");card.className="qa-liquidity-setup";card.dataset.side=c.side;
  const rr=[1,2,3].map(n=>fmt(entry+sign*risk*n,8));
  card.innerHTML='<span class="qa-setup-side">'+c.side+' · CANDIDATE</span><div><strong>Absorption-based scalp watch</strong><small>'+esc(c.reason)+'</small><small>Entry reference '+fmt(entry,8)+' · invalidation / SL '+fmt(sl,8)+'</small><small>TP1 '+rr[0]+' · TP2 '+rr[1]+' · TP3 '+rr[2]+' · R:R 1:1 / 1:2 / 1:3</small><small>Evidence: '+(persisted(c.side==="BUY"?"bid":"ask",c.wall)?"persistent wall":"wall")+' + opposing delta + price hold. Not a win probability or trade instruction.</small></div>';
  root.append(card);
 });
 if(note)note.textContent="Candidate only. Check spread, fees, volatility and candle confirmation before any discretionary decision.";
}
function render(data){
 latest=data;const threshold=Number($("qaLiquidityThreshold")?.value)||3;
 const bids=walls(data.bids,threshold),asks=walls(data.asks,threshold);
 table("qaLiquidityBidWalls",bids.filter(x=>x.large));table("qaLiquidityAskWalls",asks.filter(x=>x.large));
 const maxBid=bids[0],maxAsk=asks[0],k=$("qaLiquidityKpis");
 if(k){k.replaceChildren();[["Largest bid wall",maxBid?fmt(maxBid.price,8)+" · "+fmt(maxBid.quantity,5):"—"],["Largest ask wall",maxAsk?fmt(maxAsk.price,8)+" · "+fmt(maxAsk.quantity,5):"—"],["Observed delta",Number.isFinite(data.delta)?(data.delta>0?"+":"")+fmt(data.delta,5):"—"],["Absorption",data.ready?"SCANNING":"NOT READY"]].forEach(([a,b])=>{const art=document.createElement("article"),s=document.createElement("span"),v=document.createElement("strong");s.textContent=a;v.textContent=b;art.append(s,v);k.append(art);});}
 const overlay={symbol:data.symbol,market:data.market,ready:data.depthReady,bids:data.bids,asks:data.asks,threshold,intensity:Number($("qaLiquidityIntensity")?.value)||3,showWalls:$("qaLiquidityWalls")?.checked!==false};
 window.quantnexAdvancedSetLiquidityOverlay?.(overlay);
 renderSetup(data,bids,asks);
 const prov=$("qaLiquidityProvenance");if(prov)prov.textContent=(data.ready?"LIVE · sequence-validated depth + observed aggregate trades":"DATA NOT READY · "+(data.reason||"stream warming up"))+" · "+data.scope+" · depth age "+fmt(data.depthAge,2)+"s · trade age "+fmt(data.tradeAge,2)+"s. Displayed orders are not executed volume.";
}
async function poll(){
 if(busy||!active()||typeof apiRequest!=="function")return;busy=true;
 try{
  const symbol=$("qaSymbol")?.value||"BTCUSDT",market=$("qaMarketType")?.value||"BINANCE_SPOT";
  if(symbol==="XAUUSD"){setStatus("UNSUPPORTED · NO EXCHANGE ORDER BOOK","error");window.quantnexAdvancedSetLiquidityOverlay?.(null);return;}
  const route=market==="BINANCE_USDM_FUTURES"?"/api/v1/order-flow/futures/":"/api/v1/order-flow/spot/";
  const raw=await apiRequest(route+encodeURIComponent(symbol));
  if(symbol!==($("qaSymbol")?.value||"BTCUSDT")||market!==($("qaMarketType")?.value||"BINANCE_SPOT"))return;
  const data=normalize(raw,market);data.reason=raw.reason||raw.last_error||raw.status;
  if(!data.bids.length||!data.asks.length||!Number.isFinite(data.mid)||data.mid<=0){setStatus("WAITING · VALIDATED DEPTH NOT READY","loading");window.quantnexAdvancedSetLiquidityOverlay?.(null);return;}
  if(!data.depthReady){setStatus("DEPTH NOT READY · "+String(data.reason||"WAITING FOR SEQUENCE").replaceAll("_"," "),"error");}else if(!data.ready){setStatus("LIVE DEPTH · TRADE FLOW WARMING","loading");}else setStatus("LIVE · SEQUENCE-VALIDATED "+(market==="BINANCE_SPOT"?"SPOT":"USDⓈ-M"),"live");
  render(data);
 }catch(error){setStatus("FEED UNAVAILABLE · "+String(error.message||error).slice(0,70),"error");window.quantnexAdvancedSetLiquidityOverlay?.(null);}
 finally{busy=false;}
}
function start(){if(timer)clearInterval(timer);poll();timer=setInterval(poll,1500);}
["qaLiquidityIntensity","qaLiquidityThreshold","qaLiquidityWalls","qaLiquidityHeatmap"].forEach(id=>$(id)?.addEventListener("change",()=>{if(latest)render(latest);}));
$("qaMarketType")?.addEventListener("change",()=>{previousWalls={bid:null,ask:null};start();});
$("qaSymbol")?.addEventListener("change",()=>{previousWalls={bid:null,ask:null};start();});
window.addEventListener("quantnex:view-changed",e=>{if(e.detail?.view==="quantnex-advanced")start();else if(timer){clearInterval(timer);timer=null;}});
document.addEventListener("visibilitychange",()=>{if(document.hidden){if(timer){clearInterval(timer);timer=null;}}else start();});
start();
})();
