"use strict";
/* v0.54 «План»: when a clean starts by itself, who is at home, and the week ahead with every reason. */
(()=>{
 const {btn,plural}=window.clean,DAYS=["Пн","Вт","Ср","Чт","Пт","Сб","Вс"];
 const zone=(()=>{try{return Intl.DateTimeFormat().resolvedOptions().timeZone||"UTC"}catch{return "UTC"}})();
 const ACTIONS={clean:"Начать уборку",pause:"Поставить уборку на паузу",dock:"Отправить на станцию",notify:"Только напомнить"};
 const OPS={is:"равно",not:"не равно",above:"больше",below:"меньше"};
 let data={plans:[],week:[],runs:[]},senses={people:[],rooms:{}},entities=null,editing=null,conditions=[];
 const names=()=>Object.fromEntries([["whole","Весь дом"],...window.clean.info().recipes.map(r=>[r.id,r.name])]);
 const days=w=>w.length===7?"каждый день":w.join()==="0,1,2,3,4"?"по будням":w.join()==="5,6"?"по выходным":w.map(d=>DAYS[d]).join(", ");
 function when(p){const w=p.when,win=w.since==="00:00"&&w.until==="23:59"?"":", с "+w.since+" до "+w.until;
  return ({time:()=>"В "+w.at,finish_by:()=>"Закончить к "+w.at,away:()=>"Когда все ушли"+(w.minutes===0?"":", через "+(w.minutes??10)+" мин")+win,arrive:()=>"Когда кто-то вернулся"+win,
   overdue:()=>"Если комнаты не убирались "+w.days+" "+plural(w.days,"день","дня","дней")+win,sensor:()=>"Когда "+w.sensor.entity+" "+OPS[w.sensor.op]+" «"+w.sensor.value+"»"+(w.minutes?" уже "+w.minutes+" мин":"")+win})[w.kind]()+", "+days(p.weekdays)}
 const STATE={done:"Выполнено",skipped:"Пропущено",waiting:"Ждёт",failed:"Не выполнено",uncertain:"Прервано"};
 function toggle(on,label,fn){const c=el("input",undefined,"switch");c.type="checkbox";c.checked=on;c.setAttribute("role","switch");c.setAttribute("aria-label",label);c.addEventListener("change",()=>fn(c));return c}
 const strip=p=>Object.fromEntries(Object.entries(p).filter(([k])=>!["id","last","duration"].includes(k)));
 async function save(p,change,control){try{await api("/api/plans/"+p.id,"PUT",{...strip(p),...change});await load()}catch(e){if(control)control.checked=!control.checked;notify(e.message,true)}}

 function render(){
  const root=$("plans-list");
  root.replaceChildren(...(data.plans.length?data.plans.map(p=>{
   const n=el("article",undefined,"recipe-card"),d=el("div",undefined,"recipe-text"),head=el("div",undefined,"plan-head");
   head.append(el("h3",p.name),toggle(p.enabled,p.name+": включён",c=>save(p,{enabled:c.checked},c)));d.append(head,el("p",when(p),"recipe-what"));
   d.append(el("small",[p.action==="clean"?names()[p.recipe]||"Уборка удалена":ACTIONS[p.action],p.nobody_home?"только если никого нет дома":"",p.only_if.length?"условий: "+p.only_if.length:"",p.duration?.seconds?"длительность "+window.clean.minutes(p.duration.seconds)+" ("+p.duration.basis+")":""].filter(Boolean).join(" · ")));
   if(p.last)d.append(el("small",date(p.last.at*1000)+" — "+p.last.result,["skipped","failed"].includes(p.last.status)?"station-issue":""));
   const a=el("div",undefined,"actions");a.append(btn("Почему не сейчас?",()=>why(p)),btn("Изменить",()=>edit(p)),btn("Удалить",async()=>{if(!await ask("Удалить план «"+p.name+"»? Вернуть не получится."))return;try{await api("/api/plans/"+p.id,"DELETE");await load()}catch(e){notify(e.message,true)}},"danger"));
   n.append(d,a);return n}):[el("p","Планов пока нет. Робот убирает, только когда вы его запускаете.","muted")]));
  week();
  $("plans-runs").replaceChildren(...(data.runs.length?data.runs.slice(0,25).map(r=>{const p=data.plans.find(x=>x.id===r.plan);return item((p?.name||"Удалённый план")+" · "+STATE[r.status],date(r.at*1000)+" — "+r.result)}):[el("p","Здесь появится каждое решение: запустил, отложил или пропустил — и почему.","muted")]));
  const old=data.week.some(w=>w.source==="schedule");$("plans-import").hidden=!old;
 }
 async function why(p){try{const r=await api("/api/plans/"+p.id+"/why");await ask("«"+p.name+"». "+r.text,{yes:"Понятно",info:true})}catch(e){notify(e.message,true)}}
 function week(){
  const by={};for(const w of data.week)(by[w.utc.slice(0,0)+new Date(w.utc).toDateString()]||=[]).push(w);
  const cols=[];for(let i=0;i<7;i++){const day=new Date();day.setHours(12,0,0,0);day.setDate(day.getDate()+i);
   const c=el("li",undefined,"week-day"+(i?"":" today")),rows=by[day.toDateString()]||[];
   c.append(el("strong",i===0?"Сегодня":i===1?"Завтра":day.toLocaleDateString("ru-RU",{weekday:"short",day:"numeric",month:"short"})));
   for(const w of rows){const n=el("div",undefined,"week-item"+(w.blocked||/^Не запустится/.test(w.note||"")?" blocked":""));n.append(el("b",new Date(w.utc).toLocaleTimeString("ru-RU",{hour:"2-digit",minute:"2-digit"})),el("span",w.what));if(w.name!==w.what)n.append(el("small",w.name));if(w.note)n.append(el("small",w.note,"station-issue"));c.append(n)}
   if(!rows.length)c.append(el("small","—","muted"));cols.push(c)}
  $("plans-week").replaceChildren(...cols);
  const free=data.plans.filter(p=>p.enabled&&!["time","finish_by"].includes(p.when.kind)).length;
  $("plans-week-note").textContent=free?"Ещё "+free+" "+plural(free,"план сработает","плана сработают","планов сработают")+" по событию — времени у "+(free===1?"него":"них")+" нет.":"";
 }
 function presence(){
  const a=senses.away,byPeople=senses.source==="people";
  for(const b of document.querySelectorAll("[data-presence]")){b.setAttribute("aria-pressed",String(!byPeople&&a!=null&&(b.dataset.presence==="away")===a));b.disabled=byPeople}
  $("presence-text").textContent=a==null?"Vacuum не знает, есть ли кто-то дома. Отметьте сами или выберите людей из Home Assistant.":senses.text+(byPeople?" — по данным Home Assistant.":" — отмечено вами.");
  $("senses-box").hidden=!senses.supported;
 }
 for(const b of document.querySelectorAll("[data-presence]"))b.addEventListener("click",async()=>{const v=b.dataset.presence==="away",same=b.getAttribute("aria-pressed")==="true";try{senses=await api("/api/senses/presence","PUT",{away:same?null:v});presence()}catch(e){notify(e.message,true)}});

 /* ---- Home Assistant: people and room sensors ---- */
 async function pickers(){
  if(!entities){try{entities=(await api("/api/senses/entities")).entities}catch(e){notify(e.message,true);return}}
  $("entity-list").replaceChildren(...entities.map(e=>{const o=el("option");o.value=e.id;o.label=e.name||e.id;return o}));
  const people=entities.filter(e=>/^(person|device_tracker|group)\./.test(e.id));
  $("senses-people").replaceChildren(...(people.length?people.slice(0,40).map(p=>{const l=el("label",undefined,"room-check"),c=el("input");c.type="checkbox";c.value=p.id;c.checked=senses.people.includes(p.id);l.append(c,el("span",p.name||p.id));return l}):[el("p","В этом Home Assistant нет людей. Пользуйтесь переключателем «Все ушли».","muted")]));
  $("senses-rooms").replaceChildren(...(mapData.rooms||[]).map(r=>{const l=el("label",undefined,"field"),i=el("input");i.setAttribute("list","entity-list");i.placeholder="binary_sensor.…";i.value=senses.rooms[r.id]||"";i.dataset.room=r.id;l.append(el("span",r.name),i);return l}));
 }
 $("senses-box").addEventListener("toggle",()=>{if($("senses-box").open)pickers()});
 $("senses-save").addEventListener("click",async()=>{
  try{senses=await api("/api/senses","PUT",{people:[...$("senses-people").querySelectorAll("input:checked")].map(x=>x.value),rooms:Object.fromEntries([...$("senses-rooms").querySelectorAll("input")].filter(x=>x.value.trim()).map(x=>[x.dataset.room,x.value.trim()]))});presence();notify("Сохранено.")}catch(e){notify(e.message,true)}});

 /* ---- editor ---- */
 const dialog=$("plan-dialog"),val=id=>$(id).value;
 function fields(){const k=val("plan-kind"),a=val("plan-action");
  for(const n of dialog.querySelectorAll("[data-for]"))n.hidden=!n.dataset.for.split(" ").includes(k);
  for(const n of dialog.querySelectorAll("[data-action-for]"))n.hidden=!n.dataset.actionFor.split(" ").includes(a);
  $("plan-minutes-label").textContent=k==="away"?"Подождать после ухода, минут":k==="finish_by"?"Длительность, минут (пусто — по прошлым уборкам)":"Состояние держится, минут";
  $("plan-at-label").textContent=k==="finish_by"?"Закончить к":"Время";
  for(const id of ["plan-at","plan-sensor","plan-value"]){const n=$(id);n.required=!n.closest("[data-for]").hidden}
 }
 $("plan-kind").addEventListener("change",()=>{$("plan-minutes").value=val("plan-kind")==="away"?"10":"";fields()});$("plan-action").addEventListener("change",fields);
 function drawConditions(){
  $("plan-conditions").replaceChildren(...conditions.map((c,i)=>{
   const n=el("div",undefined,"plan-condition"),ent=el("input"),op=el("select"),v=el("input");ent.setAttribute("list","entity-list");ent.placeholder="binary_sensor.window";ent.value=c.entity;ent.setAttribute("aria-label","Датчик");ent.required=true;
   for(const [k,t] of Object.entries(OPS))op.add(new Option(t,k));op.value=c.op;op.setAttribute("aria-label","Сравнение");v.value=c.value;v.placeholder="off";v.setAttribute("aria-label","Значение");v.required=true;
   ent.addEventListener("input",()=>c.entity=ent.value.trim());op.addEventListener("change",()=>c.op=op.value);v.addEventListener("input",()=>c.value=v.value.trim());
   const x=btn("",()=>{conditions.splice(i,1);drawConditions()},"icon-button","minus");x.setAttribute("aria-label","Убрать условие");n.append(ent,op,v,x);return n}));
 }
 $("plan-condition-add").addEventListener("click",()=>{if(conditions.length<6){conditions.push({entity:"",op:"is",value:"off"});drawConditions()}});
 async function edit(p,preset={}){
  editing=p;if(!window.clean.info().recipes.length)await window.clean.load();if(senses.supported&&!entities)pickers();
  $("plan-title").textContent=p?"Изменить план":"Новый план";$("plan-error").textContent="";
  $("plan-recipe").replaceChildren(...Object.entries(names()).map(([v,t])=>new Option(t,v)));
  const w=p?.when||{kind:"time",at:"10:00",since:"08:00",until:"21:00"};
  $("plan-name").value=p?.name||"";$("plan-kind").value=w.kind;$("plan-at").value=w.at||"10:00";$("plan-since").value=w.since;$("plan-until").value=w.until;$("plan-minutes").value=w.minutes??(w.kind==="away"?10:"");$("plan-days").value=w.days||3;$("plan-perday").value=p?.per_day||1;
  $("plan-sensor").value=w.sensor?.entity||"";$("plan-op").value=w.sensor?.op||"is";$("plan-value").value=w.sensor?.value||"on";
  $("plan-action").value=p?.action||"clean";$("plan-recipe").value=p?.recipe||preset.recipe||"whole";$("plan-nobody").checked=!!p?.nobody_home;$("plan-catch").checked=p?p.catch_up:true;
  for(const c of $("plan-weekdays").querySelectorAll("input"))c.checked=p?p.weekdays.includes(Number(c.value)):true;
  $("plan-sensor-condition").hidden=!senses.supported;conditions=structuredClone(p?.only_if||[]);drawConditions();
  for(const o of $("plan-kind").options)if(o.value==="sensor")o.disabled=!senses.supported;
  fields();dialog.showModal();
 }
 $("plan-new").addEventListener("click",()=>edit(null));$("plan-close").addEventListener("click",()=>dialog.close());
 $("plan-form").addEventListener("submit",async e=>{
  e.preventDefault();const k=val("plan-kind"),m=val("plan-minutes"),w={kind:k};
  if(["time","finish_by"].includes(k))w.at=val("plan-at");else{w.since=val("plan-since")||"00:00";w.until=val("plan-until")||"23:59"}
  if(["away","finish_by","sensor"].includes(k)&&m!=="")w.minutes=Number(m);
  if(k==="overdue")w.days=Number(val("plan-days"));if(k==="sensor")w.sensor={entity:val("plan-sensor").trim(),op:val("plan-op"),value:val("plan-value").trim()};
  const action=val("plan-action"),recipe=action==="clean"?val("plan-recipe"):"whole";
  const body={when:w,action,recipe,only_if:conditions,nobody_home:$("plan-nobody").checked,catch_up:$("plan-catch").checked,weekdays:[...$("plan-weekdays").querySelectorAll("input:checked")].map(x=>Number(x.value)),timezone:editing?.timezone||zone,enabled:editing?.enabled??true,per_day:["away","arrive","sensor"].includes(k)?Number(val("plan-perday"))||1:1};
  body.name=val("plan-name").trim()||(action==="clean"?names()[recipe]:ACTIONS[action]).slice(0,80);
  if(!body.weekdays.length){$("plan-error").textContent="Выберите хотя бы один день недели.";return}
  try{await api("/api/plans"+(editing?"/"+editing.id:""),editing?"PUT":"POST",body);dialog.close();notify("План сохранён.");if(page!=="plans")location.hash="#plans";await load()}catch(x){$("plan-error").textContent=x.message}
 });
 $("plans-import-go").addEventListener("click",async()=>{try{const r=await api("/api/plans/import","POST",{});notify("Перенесено расписаний: "+r.imported+". Старые выключены, но не удалены.");await load()}catch(e){notify(e.message,true)}});
 async function load(){
  if(!authenticated||familyDevice())return;
  try{[data,senses]=await Promise.all([api("/api/plans"),api("/api/senses")]);
   const next=data.week.find(w=>!w.blocked&&!/^Не запустится/.test(w.note||""));
   window.nextScheduled=next?{text:new Date(next.utc).toLocaleString("ru-RU",{weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"}),name:next.name}:null;window.experience?.update?.();
   if(page==="plans"){if(!window.clean.info().recipes.length)await window.clean.load();render();presence()}
  }catch(e){if(page==="plans")notify(e.message,true)}
 }
 let at=0;
 window.addEventListener("hashchange",()=>{if(location.hash==="#plans")load()});
 document.addEventListener("vacuum:state",()=>{if(!at||Date.now()-at>(page==="plans"?20000:120000)){at=Date.now();if(!dialog.open&&!(page==="plans"&&document.activeElement?.closest?.("#senses-box")))load()}});
 window.plans={edit,load};
})();
