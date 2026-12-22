"use strict";
/* v0.42 «Тонкая настройка уборки» (tuning.py) and «Состояние систем» (robot_errors.py).
   Every choice saves at once (no «Сохранить»): the server keeps it and sends the firmware part when
   the robot is free. Levels describe themselves in one line; what the robot really gets is listed
   under «Что именно получит робот», with the settings this connection does not have said so. */
(()=>{
 const panel=$("tune");if(!panel)return;
 let data=null,saving=null,loaded=0,inflight=0;   // inflight: a save not answered yet — a background load must not overwrite it
 const GUARD=[[0,"Выкл."],[1,"Спокойно"],[2,"Обычно"],[3,"Чутко"]];
 function segmented(id,options,value,onPick){
  const box=$(id);box.replaceChildren();
  for(const [v,label] of options){
   const l=el("label"),r=el("input");r.type="radio";r.name=id;r.value=String(v);r.checked=v===value;
   r.addEventListener("change",()=>onPick(v));l.append(r,document.createTextNode(label));box.append(l);
  }
 }
 const DETECT=[["app","Как в приложении"],["standard","Стандартное"],["sensitive","Чувствительное"]];
 const FLOOR=[["app","Как в приложении"],["on","Вдоль досок"],["off","Как решит робот"]];
 function chips(id,key,off){
  const box=$(id),s=data.settings;box.replaceChildren();
  for(const r of data.rooms){
   const b=el("button",r.name);b.type="button";b.setAttribute("aria-pressed",String(s[key].includes(r.id)));b.disabled=off;
   b.addEventListener("click",()=>{s[key]=s[key].includes(r.id)?s[key].filter(x=>x!==r.id):[...s[key],r.id];save()});
   box.append(b);
  }
 }
 function levels(kind){return Object.entries(data.levels[kind]).map(([k,v])=>[Number(k),v[0]])}
 function render(){
  if(!data)return;const s=data.settings;
  for(const kind of ["edges","carpet","reach","perimeter","scrub"]){
   segmented("tune-"+kind,levels(kind),s[kind],v=>{s[kind]=v;save()});
   const [name,text]=data.levels[kind][String(s[kind])];$("tune-"+kind+"-name").textContent=name;$("tune-"+kind+"-text").textContent=text;
  }
  segmented("tune-guard",GUARD,s.guard,v=>{s.guard=v;save()});
  $("tune-guard-name").textContent=GUARD.find(x=>x[0]===s.guard)[1];
  $("tune-guard-timeout").value=String(s.guard_timeout_min);$("tune-guard-default").value=s.guard_default;
  $("tune-guard-timeout").disabled=$("tune-guard-default").disabled=!s.guard;
  $("tune-carpet-first").checked=!!s.carpet_first;
  chips("tune-carpet-rooms","carpet_rooms",s.carpet<2||!data.can.rooms);
  chips("tune-perimeter-rooms","perimeter_rooms",!s.perimeter||!data.can.zone);
  chips("tune-scrub-rooms","scrub_rooms",!s.scrub||!data.can.rooms);
  segmented("tune-carpet-detect",DETECT,s.carpet_detect,v=>{s.carpet_detect=v;save()});
  segmented("tune-floor",FLOOR,s.floor_direction,v=>{s.floor_direction=v;save()});
  $("tune-floor-name").textContent=FLOOR.find(x=>x[0]===s.floor_direction)[1];
  $("tune-perimeter-note").textContent=!data.can.zone?"У этого подключения нет зональной уборки: проход вдоль стен недоступен.":
   s.perimeter?(s.perimeter_rooms.length?"Только отмеченные комнаты.":"Все комнаты. Отметьте комнаты, чтобы ограничить проход.")+" Полосы в запретных зонах и на порогах пропускаются.":"";
  $("tune-scrub-note").textContent=!data.can.rooms?"У этого подключения нет уборки по комнатам: дожим недоступен.":
   s.scrub&&!s.scrub_rooms.length?"Отметьте комнаты для дожима — кухню, прихожую.":"Силу прижима мопа прошивка менять не даёт: дожим — это больше воды, глубокое оттирание и лишние проходы только мытьём.";
  $("tune-carpet-rooms-note").textContent=!data.rooms.length?"Комнаты появятся, когда у робота будет карта.":!data.can.rooms?"У этого подключения нет уборки по комнатам: отдельный проход по коврам недоступен.":
   s.carpet<2?"Отдельный проход по ковровым комнатам — на уровнях «Глубоко» и «Максимум».":"Отметьте комнаты с коврами: по ним пройдёт отдельный проход пылесосом. Мокрую уборку ковров робот обходит сам — мопы поднимает прошивка.";
  const plan=$("tune-plan");plan.replaceChildren();
  for(const p of data.plan){const li=el("li",undefined,p.available?"":"is-off");li.append(el("span",p.label[0].toUpperCase()+p.label.slice(1)),el("strong",p.available?String(p.shown):"нет у подключения"));plan.append(li)}
  const extra=[];if(s.reach||s.edges===3)extra.push(data.can.zone?"после уборки — доуборка пропусков по треку робота":"доуборка пропусков недоступна: нет зональной уборки");
  if(s.carpet>=2&&s.carpet_rooms.length)extra.push("после уборки — проход по коврам ("+s.carpet_rooms.length+")");
  if(s.scrub&&s.scrub_rooms.length&&data.can.rooms)extra.push("дожим мытьём ("+s.scrub+" × "+s.scrub_rooms.length+" комн.)");
  if(s.perimeter&&data.can.zone)extra.push("плинтусный проход ("+s.perimeter+" × "+(s.perimeter_rooms.length||"все")+(s.perimeter_rooms.length?" комн.":" комнаты")+")");
  const f=data.follow;
  $("tune-follow").textContent=(extra.length?"Vacuum добавит: "+extra.join("; ")+". ":"")+(f?"Последняя доуборка: "+(f.note||f.status)+".":"");
  const safe=$("tune-safety");safe.replaceChildren(...data.safety.map(t=>el("li",t)));
  $("tune-state").textContent=["Бережно","Обычно","Плотно","Вплотную"][s.edges]+" · "+data.levels.reach[String(s.reach)][0].toLowerCase();
 }
 function save(){
  render();$("tune-status").textContent="Сохраняю…";inflight++;
  clearTimeout(saving);saving=setTimeout(async()=>{
   const mine=inflight;
   try{const r=await api("/api/tuning","PUT",{settings:data.settings,key:"tune-"+Math.random().toString(36).slice(2,12)});
    const res=r.results||[];if(mine===inflight){data=r;render()}
    const bad=res.filter(x=>!["applied","unavailable"].includes(x.status));
    $("tune-status").textContent=res.length?"Сохранено и отправлено роботу"+(bad.length?"; не принято: "+bad.map(x=>x.label).join(", "):"")+".":"Сохранено. Роботу отправлю, когда он будет свободен.";
   }catch(e){$("tune-status").textContent=e.message}
   finally{if(mine===inflight)inflight=0}
  },350);
 }
 async function load(force){
  if(!authenticated||(!force&&Date.now()-loaded<30000))return;loaded=Date.now();
  if(inflight)return;
  try{const d=await api("/api/tuning");if(!inflight){data=d;render()}}catch(e){$("tune-status").textContent=e.message}
 }
 $("tune-guard-timeout").addEventListener("change",()=>{data.settings.guard_timeout_min=Number($("tune-guard-timeout").value);save()});
 $("tune-guard-default").addEventListener("change",()=>{data.settings.guard_default=$("tune-guard-default").value;save()});
 $("tune-carpet-first").addEventListener("change",()=>{data.settings.carpet_first=$("tune-carpet-first").checked;save()});

 // «Состояние систем» on the diagnostics page.
 let hadProblems=null;
 async function systems(){
  if(!authenticated)return;
  try{
   const r=await api("/api/systems");const bad=r.systems.filter(s=>s.status==="problem").length+(r.other?1:0);
   // v0.50: one headline (Apple: say the state, details on request); the list opens itself on a problem.
   $("systems-channel").textContent=!r.channel.ok?r.channel.text+".":bad?"Неполадки: "+bad:"Всё в порядке";
   if(hadProblems===null||bad&&!hadProblems)$("systems-more").open=bad>0;
   hadProblems=bad>0;
   const ul=$("systems");ul.replaceChildren();
   for(const s of r.systems){
    const li=el("li",undefined,"system is-"+s.status+(s.level?" is-"+s.level:""));
    li.append(el("span","","system-dot"),el("strong",s.label),el("span",s.status==="problem"?s.title+". "+s.hint:s.status==="ok"?"В порядке":"Нет данных","system-note"));
    ul.append(li);
   }
   if(r.other){const li=el("li",undefined,"system is-problem");li.append(el("span","","system-dot"),el("strong","Другое"),el("span",r.other.title+". "+r.other.hint,"system-note"));ul.append(li)}
  }catch(e){$("systems-channel").textContent=e.message}
 }
 // «Скрытые возможности прошивки» (firmware.py).
 const FW_VALUE={true:"включено",false:"выключено",standard:"стандартная",deep:"глубокая",eco:"экономная",by_room:"после каждой комнаты",quiet:"тихая",sensitive:"чувствительное"};
 let fwLoaded=0;
 function fwText(r,values){
  const st=r.status?{ok:r.via==="read"?"Читается":"Работает",refused:"Прошивка не поддерживает",silent:"Робот не ответил"}[r.status]:
   r.readable?"Не проверено":"Проверится при первом изменении";
  return st+(r.code&&r.status==="refused"?" (код "+r.code+")":"");
 }
 function fwRender(d){
  $("fw-channel").textContent=d.can_read?(d.checked_at?"Последняя проверка: "+new Date(d.checked_at*1000).toLocaleString("ru-RU")+".":"Робот ещё не проверялся — нажмите «Проверить робота»."):
   "Ответы робота читаются только через встроенный Home Assistant Vacuum. С вашим Home Assistant настройки отправляются без подтверждения.";
  if(d.note)$("fw-channel").textContent+=" "+d.note;
  $("fw-check").disabled=!d.can_read||d.busy;
  const ul=$("fw-rows");ul.replaceChildren();
  const vals=d.values||{};
  for(const r of d.rows.filter(x=>x.kind==="set")){
   const li=el("li",undefined,"fw-row is-"+(r.status||"unknown"));
   const v=vals[r.id];
   const shown=v===undefined?"":r.id==="water_flow"?v+" из 50":r.id==="drying_duration"?(Number(v)/60)+" ч":r.id==="wash_interval"&&/^\d+$/.test(String(v))?"каждые "+v+" мин":(FW_VALUE[String(v)]||String(v));
   li.append(el("span","","fw-dot"),el("strong",r.label),el("span",shown,"fw-value"),el("span",fwText(r,vals),"fw-status"));ul.append(li);
  }
  const dis=$("fw-discover");dis.replaceChildren();
  for(const r of d.rows.filter(x=>x.kind==="discover")){
   const li=el("li",undefined,"fw-row is-"+(r.status||"unknown"));
   li.append(el("span","","fw-dot"),el("strong",r.label),el("span","","fw-value"),el("span",r.status==="ok"?"Есть":r.status==="refused"?"Нет в этой прошивке":r.status==="silent"?"Робот не ответил":"Не проверено","fw-status"));dis.append(li);
  }
  const sc=$("fw-scenarios");sc.replaceChildren();
  for(const x of d.scenarios||[]){
   const li=el("li",undefined,"fw-row"),b=el("button","Запустить");b.type="button";
   b.addEventListener("click",async()=>{b.disabled=true;try{const r=await api("/api/firmware/scenario","POST",{qcid:x.qcid});notify("Сценарий «"+r.started+"» запущен")}catch(e){notify(e.message,true)}finally{b.disabled=false}});
   li.append(el("span","","fw-dot"),el("strong",x.name),el("span","","fw-value"),b);sc.append(li);
  }
  if(!(d.scenarios||[]).length)sc.append(el("li",d.checked_at?"В приложении ECOVACS сценариев нет.":"Появятся после проверки робота.","muted"));
 }
 async function fwLoad(force){
  if(!authenticated||(!force&&Date.now()-fwLoaded<30000))return;fwLoaded=Date.now();
  try{fwRender(await api("/api/firmware"))}catch(e){$("fw-channel").textContent=e.message}
 }
 $("fw-check").addEventListener("click",async()=>{
  $("fw-check").disabled=true;$("fw-channel").textContent="Спрашиваю робота… (до минуты)";
  try{fwRender(await api("/api/firmware/check","POST"));load(true)}catch(e){$("fw-channel").textContent=e.message;$("fw-check").disabled=false}
 });
 document.addEventListener("vacuum:state",()=>{if(page==="control"){load();fwLoad()}if(page==="diagnostics")systems()});
 window.addEventListener("hashchange",()=>{if(location.hash==="#control"){load(true);fwLoad(true)}if(location.hash==="#diagnostics")systems()});
 if(location.hash==="#control"){load(true);fwLoad(true)}
})();
