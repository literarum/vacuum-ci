/* Missions v0.39: choose a task (and rooms) → the plan builds itself → the autopilot does every
   stage: settings, passes, waiting, coverage, gap fill, doors, map layers, restoring settings and
   the report. The person is asked only for what no robot can do: open a closed door. */
(() => {
"use strict";
let roomsMap=null,lastCoverage="",catalog=[], active=null, map=null, previewSpec=null, working=false, plans=[], chosen=null, previewTimer=null, poll=null, previewSeq=0;
const bools=["scan","objects","merge","edge","scrub","coverage","dock"];
// Short names, icons and one-line descriptions for the template cards. The server keeps the full spec.
const CARDS={
 rescan:["scan","Пересканировать квартиру","Без мытья, на минимальной тяге: объезд всего дома, доезд до каждого пропуска, двери, комнаты и препятствия, новая карта."],
 survey_clean:["sparkle","Обследовать и убрать","Новая карта, соединение со старой и тщательная уборка в три прохода."],
 deep:["droplet","Глубокая уборка","Сухой проход, затем два влажных; внимание к стенам."],
 survey:["search","Обследовать пространство","Только карта: объезд без мытья, комнаты, двери, препятствия."],
 edge:["edge","Вдоль стен","Два комбинированных прохода с вниманием к периметру."],
 wet:["droplet","Двойное мытьё","Два влажных прохода со средней подачей воды."],
 dry:["wind","Сухая уборка","Два прохода на максимальной мощности: пыль и шерсть."],
 quiet:["quiet","Тихая уборка","Один тихий сухой проход."],
 audit:["check","Найти пропуски","Сверить трек последней уборки и найти неубранные места."],
 new_room:["layers_plus","Добавить комнату","Дополнить существующую карту новым помещением."],
 mixed:["route","Три прохода","Три комбинированных прохода по выбранным комнатам."],
};
const AUTO_KINDS=new Set(["command","sequence","sequence_verify","capture","align","verify","verify_dock","baseline","tune","coverage","gapfill","check","restore","rooms_check","analyze","report","scope","manual"]);
const statusLabels={ready:"Выполняется",blocked:"Остановлена: нужен осмотр",completed:"Завершена",cancelled:"Отменена"};
const who=st=>st.kind==="manual"?"В приложении ECOVACS":st.kind==="command"||st.kind==="gapfill"?"Команда роботу":st.kind==="tune"||st.kind==="restore"?"Настройки робота":st.kind==="verify"||st.kind==="verify_dock"?"Наблюдение":st.kind==="rooms_check"?"Комнаты и двери":"Автоматически";
function readSpec(){
 return {name:$("mission-name").value.trim(),request:$("mission-text").value,scope:$("mission-scope").value,floor:$("mission-floor").value.trim(),passes:Number($("mission-passes").value),strategy:$("mission-strategy").value,power:$("mission-power").value||null,water:$("mission-water").value?Number($("mission-water").value):null,min_battery:Number($("mission-battery").value),rescan:!!chosen?.spec.rescan,rooms:$("mission-scope").value==="selected"?[...document.querySelectorAll("#mission-rooms input:checked")].map(c=>c.value):[],...Object.fromEntries(bools.map(k=>[k,$("mission-"+k).checked]))};
}
function setGo(ok){
 const spec=readSpec(),noRooms=spec.scope==="selected"&&spec.strategy!=="none"&&!spec.rescan&&!spec.rooms.length;
 for(const id of ["mission-run","mission-create"]){const b=$(id);b.disabled=!ok||working||noRooms;b.dataset.why=noRooms?"Отметьте комнаты, которые нужно убрать, — или выберите «Весь дом».":ok?"":"План ещё строится или параметры заполнены неверно — проверьте поля в «Изменить параметры»."}
}
// Rooms of the robot's current map, chosen right here: the autopilot never stops to ask.
async function roomPicker(){
 const box=$("mission-rooms"),cleaning=$("mission-strategy").value!=="none"&&!chosen?.spec.rescan,selected=cleaning&&$("mission-scope").value==="selected";
 $("mission-scope-quick").value=$("mission-scope").value;
 $("mission-rooms-box").hidden=!cleaning;box.hidden=!selected;if(!selected)return;
 if(!roomsMap){try{roomsMap=await api("/api/map")}catch(e){roomsMap={rooms:[],error:e.message}}}
 if(box.dataset.rev===String(roomsMap.revision)&&box.children.length)return;
 box.dataset.rev=String(roomsMap.revision);box.replaceChildren();
 const rooms=(roomsMap.rooms||[]).filter(r=>r.cleanable!==false);
 if(!rooms.length){box.append(el("p",roomsMap.error||"В карте робота нет комнат, которые можно убирать отдельно. Выберите «Весь дом» или постройте карту — задача «Пересканировать квартиру».","muted"));return}
 // All rooms ticked to start with: «clean everything» is the usual wish; untick what to skip.
 for(const r of rooms){const l=el("label",undefined,"room-check"),cb=el("input");cb.type="checkbox";cb.value=r.id;cb.checked=true;cb.addEventListener("change",()=>{summarize();schedulePreview()});l.append(cb,el("span",r.name));box.append(l)}
 summarize();schedulePreview();
}
function apply(spec,keepText=false){
 for(const k of ["name","scope","floor","passes","strategy","power","water","min_battery"]){
  const field=$("mission-"+(k==="min_battery"?"battery":k));field.value=spec[k]??"";
 }
 for(const k of bools)$("mission-"+k).checked=!!spec[k];
 if(!keepText)$("mission-text").value=spec.request||"";
 // A rescan always covers the whole floor: the scope field is fixed for it.
 $("mission-scope").disabled=!!spec.rescan;$("mission-scope").dataset.why=spec.rescan?"Пересканирование всегда охватывает весь дом.":"";
 roomPicker();summarize();schedulePreview();
}
function pick(id){
 chosen=catalog.find(t=>t.id===id)||null;
 document.querySelectorAll("#mission-cards [role=radio]").forEach(c=>{const on=c.dataset.id===id;c.setAttribute("aria-checked",String(on));c.tabIndex=on?0:-1});
 if(chosen){apply(chosen.spec,true);$("mission-warning").textContent=""}
}
function cards(){
 const root=$("mission-cards");root.replaceChildren();
 for(const t of catalog){
  const [ic,title,text]=CARDS[t.id]||["missions",t.spec.name,""];
  const b=el("button",undefined,"mx-card"+(t.id==="rescan"?" mx-card-hero":""));b.type="button";b.setAttribute("role","radio");b.dataset.id=t.id;b.setAttribute("aria-checked","false");b.tabIndex=-1;
  const body=el("span",undefined,"mx-card-text");body.append(el("strong",title),el("small",text));
  b.append(icon(ic,"mx-card-icon"),body);
  b.addEventListener("click",()=>pick(t.id));
  b.addEventListener("keydown",e=>{
   const list=[...root.querySelectorAll("[role=radio]")],i=list.indexOf(b),step={ArrowRight:1,ArrowDown:1,ArrowLeft:-1,ArrowUp:-1}[e.key];
   if(step){e.preventDefault();const n=list[(i+step+list.length)%list.length];pick(n.dataset.id);n.focus()}
  });
  root.append(b);
 }
}
// One line that says what the mission will do, so the parameters can stay folded.
function summarize(){
 const opt=id=>{const n=$(id);return n.options[n.selectedIndex]?.textContent||""};
 const passes=$("mission-passes").value;
 const picked=[...document.querySelectorAll("#mission-rooms input:checked")].map(c=>c.nextSibling.textContent);
 const parts=chosen?.spec.rescan?["Весь дом","объезд без мытья","двери и комнаты","новая версия карты"]:[$("mission-scope").value==="selected"&&picked.length?picked.join(", "):opt("mission-scope"),opt("mission-strategy"),passes+" "+({1:"проход",2:"прохода",3:"прохода",4:"прохода"}[passes]||"проходов"),
  $("mission-power").value?"мощность: "+opt("mission-power").toLowerCase():"",$("mission-water").value&&$("mission-strategy").value!=="dry"?"вода: "+opt("mission-water").toLowerCase():"","заряд от "+$("mission-battery").value+"%"].filter(Boolean);
 $("mission-summary").replaceChildren(...parts.map(t=>el("span",t[0].toUpperCase()+t.slice(1))));
}
function stepRow(st,i,state){
 const li=el("li",undefined,"mx-step is-"+state);
 const mark=el("span",undefined,"mx-mark");mark.append(state==="done"?icon("check"):document.createTextNode(String(i+1)));
 const text=el("div",undefined,"mx-step-text");
 const head=el("div",undefined,"mx-step-head");head.append(el("strong",st.title),el("span",who(st),"mx-who"+(st.kind==="manual"?" is-you":"")));
 text.append(head);
 if(state==="current"||state==="blocked")text.append(el("p",st.detail,"muted"));
 li.append(mark,text);return li;
}
// Invalidate the previous response immediately, including during the debounce interval.
function schedulePreview(){previewSeq++;clearTimeout(previewTimer);previewSpec=null;setGo(false);previewTimer=setTimeout(preview,250)}
async function preview(){
 const seq=++previewSeq,spec=readSpec();
 if(!spec.name){$("mission-preview-list").replaceChildren(el("li","Укажите название в «Изменить параметры».","muted"));return}
 try{
  const r=await api("/api/missions/preview","POST",spec);
  if(seq!==previewSeq)return;
  previewSpec=spec;
  const list=$("mission-preview-list");list.replaceChildren(...r.stages.map((s,i)=>stepRow(s,i,"preview")));
  $("mission-preview-sum").textContent="Все шаги плана: "+r.stages.length;
  const yours=r.stages.filter(s=>s.kind==="manual").length;
  $("mission-go-note").textContent=(r.online?"":"Сейчас нет связи с роботом — запуск подождёт связь. ")+`Шагов: ${r.stages.length}, всё сделает автопилот.`+(yours?` Начните в ECOVACS HOME: ${yours}.`:"");
  setGo(true);
 }catch(e){if(seq===previewSeq){$("mission-preview-list").replaceChildren(el("li",e.message,"muted"));setGo(false)}}
}
function message(t){$("mission-status").textContent=t}
// One request at a time; a click made during a background refresh waits for it instead of being lost.
let queue=Promise.resolve();
function exclusive(fn){
 queue=queue.then(async()=>{working=true;buttons();try{await fn()}catch(e){message(e.message);notify(e.message,true)}finally{working=false;buttons()}});
 return queue;
}
function buttons(){
 const st=active?.stages[active.step],ready=active?.status==="ready"&&!!st;
 const autoHandles=ready&&active.context.auto&&(AUTO_KINDS.has(st.kind)||st.ack);
 const adv=$("mission-advance");
 adv.disabled=working||!ready||autoHandles;adv.hidden=!!autoHandles||(!!active&&!ready);
 adv.dataset.why=!active?"Сначала запустите или откройте миссию.":!ready?"Миссия не выполняется: она завершена, отменена или остановлена.":autoHandles?"Этот шаг автопилот выполнит сам. Чтобы сделать его вручную, выключите автопилот.":"";
 $("mission-check").disabled=working||!active;
 $("mission-cancel").disabled=working||!active||!["ready","blocked"].includes(active.status);
 $("mission-cancel").dataset.why=active?"Миссия уже завершена или отменена.":"Нет открытой миссии.";
 const auto=$("mission-auto");auto.disabled=!ready;if(!working)auto.checked=!!active?.context.auto;
 auto.dataset.why=!active?"Сначала запустите или откройте миссию.":"Автопилот работает только у выполняющейся миссии.";
 setGo(!!previewSpec);
}
function advanceLabel(st){
 return st.kind==="check"?"Проверить":st.kind==="restore"?"Вернуть настройки":st.kind==="rooms_check"?"Проверить комнаты":st.kind==="analyze"?"Разобрать карту":st.kind==="report"?"Завершить":st.kind==="command"?"Отправить команду":st.kind==="sequence"?"Запустить проходы":st.kind==="scope"?"Зафиксировать комнаты":st.kind==="capture"?"Сохранить снимок":st.kind==="align"?"Сравнить карты":st.kind==="baseline"?"Выбрать план":st.kind==="tune"?"Настроить робота":st.kind==="coverage"?"Проанализировать трек":st.kind==="gapfill"?"Пропустить дочистку":"Готово";
}
let showAll=false;
async function renderActive(){
 const root=$("mission-active"),rooms=$("mission-room-select");
 root.replaceChildren();rooms.replaceChildren();map=null;plans=[];
 $("mission-empty").hidden=!!active;$("mission-actions").hidden=!active;$("mission-progress").hidden=!active;$("mission-log-box").hidden=!active;
 $("mission-active-title").textContent=active?.spec.name||"Выполнение";
 const note=$("mission-auto-note");
 if(!active){$("mission-active-sub").textContent="Миссия не выбрана";note.hidden=true;buttons();schedulePoll();return}
 $("mission-active-sub").textContent=(statusLabels[active.status]||active.status)+` · шаг ${Math.min(active.step+1,active.stages.length)} из ${active.stages.length}`;
 $("mission-progress").max=active.stages.length;$("mission-progress").value=active.step;
 const c=active.context,text=c.auto_note?c.auto_note+(c.auto_reason?" "+I18N.message(c.auto_reason):""):(c.auto&&active.status==="ready"?"Автопилот ведёт миссию.":"");
 note.hidden=!text;note.textContent=text;note.classList.toggle("is-stop",/остановлен/i.test(text));
 const state=i=>i<active.step?"done":i===active.step&&active.status==="ready"?"current":active.status==="blocked"&&i===active.step?"blocked":"todo";
 // A long plan stays readable: finished steps fold into one line, only the next few are listed.
 const n=active.stages.length,cur=Math.min(active.step,n-1),from=showAll||n<=9?0:Math.max(0,cur-1),to=showAll||n<=9?n:Math.min(n,cur+5);
 const fold=(text,on)=>{const b=el("button",text,"mx-fold");b.type="button";b.addEventListener("click",()=>{showAll=on;renderActive()});const li=el("li",undefined,"mx-fold-row");li.append(b);return li};
 if(from>0)root.append(fold("Выполнено шагов: "+from+" — показать",true));
 for(let i=from;i<to;i++)root.append(stepRow(active.stages[i],i,state(i)));
 if(to<n)root.append(fold("Ещё шагов: "+(n-to)+" — показать все",true));
 else if(showAll&&n>9)root.append(fold("Свернуть список",false));
 if(c.door_wait&&active.status==="ready"){
  const box=el("div",undefined,"mx-door");box.append(el("p","Робот не заезжал в "+c.door_wait.names+". Откройте дверь — он поедет туда сам.","mx-door-text"));
  const go=el("button","Дверь открыта","primary");go.type="button";go.addEventListener("click",()=>exclusive(async()=>{active=await api("/api/missions/"+active.id+"/door","POST",{action:"open"});await renderActive()}));
  const skip=el("button","Пропустить комнату");skip.type="button";skip.addEventListener("click",()=>exclusive(async()=>{active=await api("/api/missions/"+active.id+"/door","POST",{action:"skip"});await renderActive()}));
  const row=el("div",undefined,"mx-go");row.append(go,skip);box.append(row);root.before(box);
 }
 if(c.report&&active.status==="completed"){
  const box=el("div",undefined,"mx-report");box.append(el("strong","Итог"),el("p",c.report));
  if(c.scan_id){const a=el("a","Посмотреть новую карту");a.href="#mapstudio";box.append(a)}
  root.before(box);
 }
 if(c.registration){
  const g=c.registration,reg=el("p",`Сравнение карт: новых комнат ${g.new_rooms??0}`+(g.rms_m!=null?`, расхождение ${(g.rms_m*100).toFixed(1)} см`:"")+".","mx-note");root.append(reg);
 }
 if(c.coverage){
  const a=c.coverage,b=c.coverage_after;
  const text=`Покрытие: ${a.coverage_pct}%`+(b?` → ${b.coverage_pct}% после дочистки`:"")+`; пропусков найдено ${a.gaps.length}`+(c.gap_i?`, дочищено ${Math.min(c.gap_i,a.gaps.length)}`:"")+(b?.unreachable?.length?`; недоступно роботу мест: ${b.unreachable.length}`:"")+".";
  root.append(el("p",text,"mx-note"));
  if(text!==lastCoverage){lastCoverage=text;window.coverageView?.open()}
 }
 const st=active.stages[active.step];
 if(active.status==="ready"&&st){
  $("mission-advance").textContent=advanceLabel(st);
  if(["baseline","capture","align"].includes(st.kind)&&!c.auto){
   try{
    plans=(await api("/api/map-studio/plans")).filter(p=>p.floor===active.spec.floor && (st.kind==="baseline"||p.id!==c.base_id) && (st.kind!=="align"||p.id!==c.scan_id));
    const label=el("label",st.kind==="baseline"?"Исходный план":"Другой план (необязательно)");const sel=el("select");sel.dataset.missionPlan="1";
    const o=el("option",st.kind==="baseline"?"— Выберите —":st.kind==="capture"?"Снять карту робота автоматически":"Сравнить автоматически");o.value="";sel.append(o);
    for(const p of plans){const op=el("option",p.name+" · версия "+p.revision);op.value=p.id;sel.append(op)}
    label.append(sel);rooms.append(label);
   }catch(e){rooms.append(el("p",e.message,"muted"))}
  }
  if(st.kind==="scope"&&!active.spec.rooms?.length){
   try{
    map=(await api("/api/map-studio/refresh-source","POST",{})).source;
    if(!Array.isArray(map.rooms)||map.stale||!map.revision)throw Error("Карта робота сейчас недоступна. Обновите её в разделе «Карта и комнаты».");
    rooms.append(el("p","Отметьте комнаты для уборки:"));
    for(const r of map.rooms){
     const label=el("label",undefined,"room-check"),cb=el("input");cb.type="checkbox";cb.value=r.id;cb.disabled=r.cleanable===false;if(cb.disabled)cb.dataset.why="Робот сообщает, что эту комнату убирать нельзя.";label.append(cb,el("span",r.name));rooms.append(label);
    }
   }catch(e){rooms.append(el("p",e.message,"muted"))}
  }
 }else if(active.status==="blocked"){message("Команда не подтвердилась. Повторно она не отправляется: осмотрите робота, затем отмените миссию или создайте новую.")}
 $("mission-log").replaceChildren(...active.history.map(h=>el("li",`${h.step+1}. ${h.detail} · ${date(h.at)}`)));
 buttons();schedulePoll();
}
// While the autopilot works, the page follows it every 4 s (only while the page is open and visible).
function schedulePoll(){
 clearTimeout(poll);
 if(active?.status==="ready"&&active.context.auto&&page==="missions"&&!document.hidden)
  poll=setTimeout(()=>{if(working){schedulePoll();return}exclusive(async()=>{if(!active)return;active=await api("/api/missions/"+active.id);await renderActive();if(active.status!=="ready")await list()})},4000);
}
document.addEventListener("visibilitychange",schedulePoll);
async function list(){
 const rows=await api("/api/missions");
 $("mission-list").replaceChildren();
 if(!rows.length)$("mission-list").append(el("p","Миссий пока нет — выберите задачу выше.","muted"));
 for(const m of rows.slice(0,12)){
  const b=el("button","Открыть");b.type="button";b.addEventListener("click",()=>exclusive(async()=>{active=await api("/api/missions/"+m.id);await renderActive();message("")}));
  const row=el("div",undefined,"item"+(active?.id===m.id?" is-open":""));const t=el("div");
  t.append(el("strong",m.spec.name),el("p",(m.context.auto&&m.status==="ready"?"Автопилот · ":"")+(statusLabels[m.status]||m.status)+` · ${Math.min(m.step,m.stages.length)}/${m.stages.length}`,"muted"));row.append(t,b);$("mission-list").append(row);
 }
}
// Switch the autopilot on; if another mission has it, offer to take it over (one autopilot at a time).
async function arm(id){
 try{return await api("/api/missions/"+id+"/autopilot","POST",{on:true})}
 catch(e){
  if(e.code!=="autopilot_busy")throw e;
  if(!await ask(e.message+"\n\nТа миссия будет отменена; если робот сейчас выполняет её, он остановится."))return await api("/api/missions/"+id);
  return await api("/api/missions/"+id+"/autopilot","POST",{on:true,takeover:true});
 }
}
async function launch(auto){
 if(!previewSpec||JSON.stringify(previewSpec)!==JSON.stringify(readSpec()))throw Error("План обновляется — нажмите ещё раз через секунду.");
 active=await api("/api/missions","POST",previewSpec);
 if(auto)active=await arm(active.id);
 await list();await renderActive();
 message(auto?"Миссия запущена.":"Миссия сохранена. Команды не отправлялись.");
 $("mission-active-title").scrollIntoView({block:"nearest",behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth"});
}
$("mission-form").addEventListener("input",()=>{summarize();schedulePreview()});$("mission-form").addEventListener("change",e=>{if(e.target.id==="mission-scope"||e.target.id==="mission-strategy")roomPicker();summarize();schedulePreview()});
$("mission-scope-quick").addEventListener("change",e=>{e.stopPropagation();$("mission-scope").value=e.target.value;roomPicker();summarize();schedulePreview()});
$("mission-text").addEventListener("input",()=>{$("mission-suggest").disabled=!$("mission-text").value.trim()});
$("mission-suggest").disabled=!$("mission-text").value.trim();
$("mission-suggest").dataset.why="Сначала напишите задачу.";
$("mission-suggest").addEventListener("click",()=>exclusive(async()=>{
 const r=await api("/api/missions/draft","POST",{text:$("mission-text").value});
 const match=catalog.find(t=>t.spec.name===r.spec.name&&!!t.spec.rescan===!!r.spec.rescan);
 if(match)pick(match.id);apply(r.spec,true);$("mission-warning").textContent=r.warning;
}));
$("mission-form").addEventListener("submit",e=>{e.preventDefault();exclusive(()=>launch(true))});
$("mission-create").addEventListener("click",()=>exclusive(()=>launch(false)));
$("mission-reload").addEventListener("click",()=>exclusive(list));
$("mission-check").addEventListener("click",()=>exclusive(async()=>{if(active){active=await api("/api/missions/"+active.id);await renderActive();await list()}}));
$("mission-auto").addEventListener("change",e=>{const on=e.target.checked;exclusive(async()=>{
 if(!active)return;
 try{active=on?await arm(active.id):await api("/api/missions/"+active.id+"/autopilot","POST",{on})}
 finally{await renderActive();await list()}
})});
$("mission-cancel").addEventListener("click",()=>exclusive(async()=>{
 if(!active)return;
 active=await api("/api/missions/"+active.id+"/cancel","POST",{});await renderActive();await list();
}));
$("mission-advance").addEventListener("click",()=>exclusive(async()=>{
 if(!active)return;const st=active.stages[active.step];if(!st)return;
 const body={step:active.step,confirm:true};
 if(["baseline","capture","align"].includes(st.kind)){
  const selected=$("mission-room-select").querySelector("select[data-mission-plan]")?.value;
  if(st.kind==="baseline"&&!selected)throw Error("Выберите исходный план");
  const p=plans.find(p=>p.id===selected);if(p){body.plan_id=p.id;body.plan_revision=p.revision}
 }
 if(st.kind==="scope"){body.rooms=[...$("mission-room-select").querySelectorAll("input:checked")].map(c=>c.value);body.revision=map?.revision||null;if(!body.rooms.length)throw Error("Отметьте хотя бы одну комнату")}
 active=await api("/api/missions/"+active.id+"/advance","POST",body);
 if(active.context.auto&&active.status==="ready")active=await api("/api/missions/"+active.id);
 await renderActive();await list();message(active.status==="blocked"?"Миссия остановлена: проверьте результат.":"");
}));
async function load(){roomsMap=null;if(!catalog.length){catalog=await api("/api/missions/templates");cards();pick(catalog[0].id)}else roomPicker()}
window.missionStudio={
 open:async()=>{await exclusive(async()=>{await load();await list();
  if(!active){const run=(await api("/api/missions")).find(m=>m.status==="ready"&&m.context.auto)||null;active=run}
  if(active)active=await api("/api/missions/"+active.id);await renderActive()})},
 // «Пересканировать квартиру» from the map editor: same mission, launched with the autopilot.
 rescan:async()=>{
  await load();const t=catalog.find(x=>x.id==="rescan");
  const m=await api("/api/missions","POST",t.spec);active=await arm(m.id);
  location.hash="#missions";return true;
 },
};
})();
