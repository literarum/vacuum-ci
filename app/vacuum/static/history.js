/* History journal, event filter, consumables and analytics (split out of app.js, #39).
   Classic script: shares app.js globals ($, el, api, historyData, …); loaded right after it. */
async function loadHistory(){
 if(familyDevice())return;
 const kind=$("event-kind").value;
 const next=await api("/api/history"+(kind?"?kind="+encodeURIComponent(kind):""));renderKinds(next.kinds||{},kind);lastHistoryLoad=Date.now();const signature=JSON.stringify([kind,next.commands[0],next.events[0],next.telemetry[0],next.commands.length,next.events.length,next.telemetry.length]);if(signature===historyFingerprint)return;historyFingerprint=signature;historyData=next;
 rowsOrEmpty("recent",historyData.events.filter(e=>!["login","firmware"].includes(e.kind)).slice(0,6).map(eventItem),"Пока событий нет");
 const trs=historyData.commands.map(r=>{let tr=el("tr");[date(r.at),commandTitle(r),I18N.status(r.status),r.detail?I18N.message(r.detail):"—"].forEach(x=>tr.append(el("td",x)));tr.dataset.status=r.status;return tr});
 if(!trs.length){const tr=el("tr"),td=el("td","Команд пока нет. Здесь появится каждая команда роботу: кто, когда и чем закончилась.");td.colSpan=4;tr.append(td);trs.push(tr)}
 $("command-history").replaceChildren(...trs);
 const showAll=$("event-history").dataset.all==="1";rowsOrEmpty("event-history",historyData.events.slice(0,showAll?200:30).map(eventItem),kind?"Событий этого типа пока нет":"Пока событий нет");
 $("events-more").hidden=showAll||historyData.events.length<=30;
 renderAnalytics();
}
// #48: consumables from the connection (HA lifespan sensors). v0.36.1: a replacement forecast appears
// only after three days of falling readings and is labelled as an estimate.
async function loadConsumables(){
 try{const d=await api("/api/maintenance/consumables"),words={replace:"пора заменить",soon:"скоро замена",ok:"в норме"},care={replace:"пора почистить",soon:"скоро почистить",ok:"в норме"};
  $("consumables-note").textContent=d.reason||(d.source==="home_assistant"?"Данные датчиков Home Assistant.":"");
  $("consumables").replaceChildren(...d.items.map(i=>{const li=el("li",undefined,"consumable "+(i.level||"")),head=el("div");
   // v0.53: name and big figure on one line, the state in words (coloured by level) under the bar.
   head.append(el("strong",i.name),el("span",i.percent!=null?i.percent+"%":"осталось "+i.remaining+" ч","consumable-figure"));li.append(head);
   if(i.percent!=null){const m=document.createElement("meter");m.min=0;m.max=100;m.low=11;m.high=26;m.optimum=100;m.value=i.percent;m.setAttribute("aria-label",i.name+": "+i.percent+"%");li.append(m)}
   const cares=["unit_care","sensors"].includes(i.key),said=(cares?care:words)[i.level];if(said)li.append(el("span",said[0].toUpperCase()+said.slice(1),"consumable-state"));
   if(i.forecast){const f=i.forecast,d=f.days;li.append(el("small",(d<1?"По оценке ресурс на исходе":"По оценке замена примерно через "+d+" "+(d%10===1&&d%100!==11?"день":[2,3,4].includes(d%10)&&![12,13,14].includes(d%100)?"дня":"дней"))+" (расход "+f.per_day+"% в день за "+f.basis_days+" дн. наблюдений)","consumable-forecast"))}
   // Worn out: one click prepares the journal entry for the replacement.
   if(i.level==="replace"||i.level==="soon"){const b=el("button",cares?"Отметить чистку":"Отметить замену");b.type="button";b.className="link-button";b.addEventListener("click",()=>{$("note").value=(cares?"Сделано: ":"Заменено: ")+i.name.toLowerCase();$("note").focus()});li.append(b)}
   return li}));
 }catch(e){$("consumables-note").textContent=e.message}
}
// #35: filter the journal by event type (server-side, up to 200 of one type).
function renderKinds(kinds,selectedKind){
 const sel=$("event-kind"),keys=Object.keys(kinds).sort((a,b)=>I18N.eventTitle(a).localeCompare(I18N.eventTitle(b),"ru"));
 const sig=JSON.stringify(kinds);if(sel.dataset.sig===sig)return;sel.dataset.sig=sig;
 const all=el("option","Все события ("+Object.values(kinds).reduce((a,b)=>a+b,0)+")");all.value="";
 sel.replaceChildren(all,...keys.map(k=>{const o=el("option",I18N.eventTitle(k)+" ("+kinds[k]+")");o.value=k;return o}));
 if(selectedKind&&!kinds[selectedKind]){const o=el("option",I18N.eventTitle(selectedKind)+" (0)");o.value=selectedKind;sel.append(o)}
 sel.value=selectedKind||"";
}
$("event-kind").addEventListener("change",()=>{$("event-history").dataset.all="";historyFingerprint="";loadHistory().catch(e=>notify(e.message,true))});
async function loadInsights(){
 const reasons={finished:"Завершён",error:"Ошибка робота",gap:"Конец не наблюдался",ongoing:"Идёт сейчас"};
 try{
  const [s,c]=await Promise.all([api("/api/analytics/sessions"),api("/api/analytics/charging")]);
  const sum=[["Сеансов",s.total],["Завершено",s.summary.finished],["С ошибкой",s.summary.errors],["Площадь всего",s.summary.area_m2==null?"—":s.summary.area_m2.toLocaleString("ru-RU")+" м²"]];
  $("session-summary").replaceChildren(...sum.map(([k,v])=>{const a=el("article");a.append(el("small",k),el("strong",String(v)));return a}));
  const td=t=>el("td",t);
  $("session-rows").replaceChildren(...(s.sessions.length?s.sessions.map(r=>{const tr=el("tr");tr.append(td(date(r.started)),td(formatDuration(r.duration_seconds)),td(r.area_m2==null?"—":r.area_m2.toLocaleString("ru-RU")+" м²"),td(r.battery_used==null?"—":"−"+r.battery_used+"%"),td(reasons[r.end_reason]||r.end_reason));return tr}):[(()=>{const tr=el("tr"),c=el("td",current.provider==="none"?"Сеансы появятся после подключения робота и первой уборки.":"Сеансов уборки пока не наблюдалось.","muted");c.colSpan=5;tr.append(c);return tr})()]));
  $("charge-forecast").textContent=!c.available?(c.reason==="no_docked_samples"?"Нет наблюдений робота на станции за последний час.":"Пока мало замеров зарядки за последний час."):c.minutes_to_full===0?"Аккумулятор заряжен полностью.":"Заряд "+Math.round(c.battery)+"% · полный ≈ через "+formatDuration(c.minutes_to_full*60)+" (к "+new Date(c.full_at).toLocaleTimeString("ru-RU",{hour:"2-digit",minute:"2-digit"})+") · скорость "+c.rate_per_hour+"%/ч"+(c.basis==="measured_curve"?" · по прошлым зарядкам этого робота":"")+(c.optimistic?". Может занять больше: после 80% зарядка обычно замедляется, а данных о ней пока нет":"");
 }catch(e){$("charge-forecast").textContent="Аналитика недоступна: "+e.message}
}
function renderAnalytics(){
 // One damaged row must not break the whole analytics page.
 const rows=historyData.telemetry.slice().reverse().map(r=>{try{return {at:r.at,...JSON.parse(r.data)}}catch{return {at:r.at}}});
 const values=rows.map(r=>r.battery).filter(v=>typeof v==="number"&&Number.isFinite(v));
 const cards=[["Замеров",rows.length],["Минимум",values.length?Math.round(Math.min(...values))+"%":"—"],["Максимум",values.length?Math.round(Math.max(...values))+"%":"—"],["Команд",historyData.commands.length]];
 $("analytics-metrics").replaceChildren(...cards.map(([k,v])=>{let a=el("article");a.append(el("small",k),el("strong",v));return a}));
 const dest=$("chart");
 // A line needs at least two samples at different times; a lone dot spanning the whole width says nothing.
 const span=rows.length?Date.parse(rows.at(-1).at)-Date.parse(rows[0].at):0;
 if(values.length<2||!(span>0)){dest.replaceChildren(el("p",values.length?"Пока один замер: "+Math.round(values.at(-1))+"%. График появится после следующих замеров: Vacuum записывает заряд в фоне, пока он запущен.":"Недостаточно данных для графика","muted chart-empty"));return}
 // v0.52 (Apple HIG: Charts — «Summarize the main message of your chart»): one line says what the line shows.
 const first=Math.round(values[0]),last=Math.round(values.at(-1)),lo=Math.round(Math.min(...values)),hi=Math.round(Math.max(...values));
 const summary=`Сейчас ${last}%`+(last>first?`, заряд вырос с ${first}%`:last<first?`, заряд снизился с ${first}%`:", без изменений")+(lo===hi?".":`. Диапазон ${lo}–${hi}%.`);
 const v=svg("svg",{viewBox:"0 0 640 230",role:"img","aria-label":"График заряда. "+summary+` С ${date(rows[0].at)} по ${date(rows.at(-1).at)}.`});
 for(let i=0;i<=100;i+=25){let y=195-i*1.75;v.append(svg("line",{x1:40,x2:620,y1:y,y2:y,stroke:"#8292a5","stroke-opacity":.3}),svg("text",{x:3,y:y+4},i+"%"))}
 const start=Date.parse(rows[0].at),end=Date.parse(rows.at(-1).at);let path="",prev=false,prevAt=0;
 for(const r of rows){let t=Date.parse(r.at);if(typeof r.battery!=="number"||!Number.isFinite(r.battery)){prev=false;continue}let x=40+(t-start)/Math.max(1,end-start)*580,y=195-r.battery*1.75;path+=(prev&&t-prevAt<120000?" L":" M")+x+" "+y;v.append(svg("circle",{cx:x,cy:y,r:2,fill:"#55cda1"}));prev=true;prevAt=t}
 v.append(svg("path",{d:path,stroke:"#55cda1","stroke-width":2,fill:"none"}),svg("text",{x:40,y:220},date(rows[0].at)),svg("text",{x:620,y:220,"text-anchor":"end"},date(rows.at(-1).at)));dest.replaceChildren(el("p",summary,"chart-summary"),v)
}
