"use strict";
(() => {
 const buttons=[...document.querySelectorAll("[data-drive]")];
 // Physical key codes, not characters: WASD must work in the Russian layout (ЦФЫВ) too.
 // v0.47: W/S drive, A/D turn on the spot, Q/E forward arcs, Z/C reverse arcs.
 const keys={ArrowUp:"forward",ArrowDown:"backward",ArrowLeft:"left",ArrowRight:"right",KeyW:"forward",KeyS:"backward",KeyA:"left",KeyD:"right",KeyQ:"forward_left",KeyE:"forward_right",KeyZ:"backward_left",KeyC:"backward_right"};
 let experimental=false,lastDriveError=null,active=null,generation=0,lease=null,seq=0,timer=null,source=null,available=null,loadGeneration=0,telemetrySignature="",gamepadBlocked=true;
 let releaseState="",arming=null,motion=null;
 function releaseFeedback(state){
   releaseState=state;
   const hint=$("drive-release-status");
   hint.hidden=!state;
   hint.textContent=state==="waiting"?"Завершаем ручное управление. Если робот продолжает ехать, нажмите кнопку на корпусе.":state==="checking"?"Проверяем состояние…":
    state?"Завершение сеанса не подтверждено. Если робот едет, нажмите кнопку на корпусе. Затем проверьте состояние.":"";
   $("drive-recheck").hidden=state!=="unknown";
   updateControls();
 }
 async function releaseLease(id){
   releaseFeedback("waiting");
   // A lost reply must not leave the user waiting indefinitely. Never replay release.
   const controller=new AbortController();
   const timeout=setTimeout(()=>controller.abort(),10000);
   let confirmed=false;
   try{
     const r=await fetch("/api/drive/release",{method:"POST",headers:{"X-Vacuum-Client":"1","Content-Type":"application/json"},body:JSON.stringify({lease:id}),keepalive:true,cache:"no-store",signal:controller.signal});
     confirmed=r.ok&&(await r.json()).released===true;
   }catch{confirmed=false}finally{clearTimeout(timeout)}
   releaseFeedback(confirmed?"":"unknown");
 }
 $("drive-recheck").addEventListener("click",async()=>{
   if(releaseState!=="unknown")return;
   releaseFeedback("checking");
   try{
     const d=await api("/api/drive");
     display(d);
     releaseFeedback(d.active===false?"":"unknown");
     await refresh();
   }catch(e){releaseFeedback("unknown");notify(e.message,true)}
 });
 function display(d){
   available=d.supported;experimental=!!d.experimental;
   // simulator, or a real robot through ECOVACS' manual-control command (v0.36, experimental); the position panel stays
   $("drive-panel").hidden=!d.supported;$("drive-unavailable").hidden=!!d.supported;
   $("drive-speed-box").hidden=!!d.experimental;$("drive-arc-note").hidden=!d.experimental;      // ECOVACS moves have no speed
   setText("drive-state",d.supported?(d.active?"Ручной сеанс":d.experimental?"Настоящий робот · экспериментально":"Только в симуляторе"):"Недоступно для этого подключения");
   const err=$("drive-error");if(err){err.hidden=!d.error;err.textContent=d.error||""}
   if(d.error&&lastDriveError!==d.error){lastDriveError=d.error;notify(d.error,true)}
   pose(d);
   setText("drive-pose-tag",d.pose_source==="simulator"?"Симулятор":d.pose_source==="robot"?"От робота":"Нет данных");
   update();
 }
 // v0.47 «Положение и курс»: the robot on the real map — the simulator's rooms, or the robot's own map
 // picture (deebot-client draws a point x, y mm at x/50, −y/50); without a picture a compass only.
 let frame=null,frameKey="",frameBusy=false,trail=[];const mm=v=>(v/1000).toFixed(2).replace(".",",");
 async function loadFrame(){
  if(frameBusy)return;frameBusy=true;
  try{
   const m=await api("/api/map"),key=current.provider+":"+m.kind+":"+m.revision;if(key===frameKey)return;
   const g=$("drive-map");g.replaceChildren();trail=[];
   if(current.provider==="simulator"&&Array.isArray(m.rooms)){
    // v0.53: the frame hugs the rooms (centred, no empty third), each room in its map tint.
    const pts=m.rooms.flatMap(r=>r.polygon||[]),pad=16;
    frame={kind:"sim",vb:pts.length?(([x0,y0,x1,y1])=>[x0-pad,y0-pad,x1-x0+pad*2,y1-y0+pad*2])(pts.reduce((b,[x,y])=>[Math.min(b[0],x),Math.min(b[1],y),Math.max(b[2],x),Math.max(b[3],y)],[Infinity,Infinity,-Infinity,-Infinity])):[0,0,Math.max(470,m.width||0),Math.max(305,m.height||0)]};
    m.rooms.forEach((r,i)=>{if(r.polygon?.length>2)g.append(svg("polygon",{points:r.polygon.map(q=>q.join(",")).join(" "),class:"drive-room room-shape tint-"+(i%6)}))});
   }else if(m.kind==="image"){
    const o=await api("/api/map/overlay");
    if(o.view_box&&[0,90,180,270].includes(Number(o.rotation)||0)){
     const [x,y,w,h]=o.view_box;frame={kind:"robot",vb:o.view_box,rot:Number(o.rotation)||0};
     g.append(svg("image",{href:"/api/map/image?t="+Date.now(),x,y,width:w,height:h,preserveAspectRatio:"xMidYMid meet"}));
    }else frame=null;
   }else frame=null;
   frameKey=key;
   const vb=frame?.vb||[0,0,470,305],bg=$("drive-bg");$("drive-preview").setAttribute("viewBox",vb.join(" "));
   bg.setAttribute("x",vb[0]);bg.setAttribute("y",vb[1]);bg.setAttribute("width",vb[2]);bg.setAttribute("height",vb[3]);bg.setAttribute("rx",vb[2]/50);
  }catch{frame=null}finally{frameBusy=false}
 }
 function place(p){
  if(!frame)return null;
  if(frame.kind==="sim")return [p.x,p.y];
  const x=p.x/50,y=p.y/50;return {0:[x,-y],90:[y,x],180:[-x,y],270:[-y,-x]}[frame.rot];
 }
 function pose(d){
  const marker=$("drive-marker"),body=$("drive-marker-body"),p=d.pose;
  if(page==="control")loadFrame();
  if(!p){marker.setAttribute("visibility","hidden");setText("drive-pose",d.pose_error||"Положение недоступно");setText("drive-pose-note","");return}
  const sim=d.pose_source==="simulator",at=place(p),vb=frame?.vb||[0,0,470,305],k=vb[2]/470*(frame?.kind==="sim"?.8:1.15);
  const heading=p.heading==null?0:(sim?p.heading:-p.heading);
  marker.setAttribute("visibility","visible");
  marker.setAttribute("transform",at?`translate(${at[0]} ${at[1]}) scale(${k})`:`translate(${vb[0]+vb[2]/2} ${vb[1]+vb[3]/2}) scale(${k*1.6})`);
  body.setAttribute("transform",`rotate(${heading})`);
  if(at&&!p.invalid){const last=trail[trail.length-1];if(!last||Math.hypot(last[0]-at[0],last[1]-at[1])>vb[2]/400){trail.push(at);if(trail.length>400)trail.shift()}}
  $("drive-trail").setAttribute("points",trail.map(q=>q.join(",")).join(" "));
  setText("drive-pose",sim?`X ${Math.round(p.x)}, Y ${Math.round(p.y)} · курс ${Math.round(p.heading)}° · ${p.moving?"едет":"стоит"}`:
   `X ${mm(p.x)} м, Y ${mm(p.y)} м`+(p.heading==null?"":` · курс ${Math.round(p.heading)}°`)+(d.pose_age_s!=null?` · ${d.pose_age_s<5?"только что":d.pose_age_s+" с назад"}`:"")+(p.invalid?" · робот не уверен, где он: нужна перелокализация":""));
  setText("drive-pose-note",sim?"Линия — путь робота.":at?"Линия — путь робота.":"Карта робота недоступна, поэтому показан только курс: стрелка — куда смотрит робот.");
 }
 function driveReason(){
   const s=current.state;
   if(!current.online)return "Нет свежих данных от робота. Проверьте связь.";
   if(releaseState)return "Новое движение доступно после завершения сеанса.";
   if(current.drive_active)return "Уже идёт ручное управление. Завершите текущий сеанс.";
   if(current.start_pending)return "Запуск уборки не подтверждён. Дождитесь ответа робота. Если он поехал, нажмите «Стоп».";
   if(available===null)return "Проверяем, доступно ли ручное управление…";
   if(!available)return "Ручное управление недоступно для этого подключения.";
   if(current.workflow_active)return "Выполняется программа уборки. Дождитесь её завершения или остановите робота.";
   if(current.station_pending||!(s.station==="idle"||(experimental&&s.station==null)))return "Дождитесь, пока станция освободится.";
   if(!["idle","docked"].includes(s.status))return "Робот занят. Дождитесь завершения задачи или нажмите «Стоп».";
   if(s.battery==null&&!experimental)return "Нет данных о заряде. Обновите состояние робота.";
   if(s.battery!=null&&s.battery<20)return "Низкий заряд. Зарядите робота хотя бы до 20%.";
   if(busy)return "Дождитесь ответа на предыдущую команду.";
   return "";
 }
 function update(){
   const reason=driveReason();
   const hint=$("drive-hint");
   const instruction=experimental?"Удерживайте стрелку для движения. Возможна задержка около секунды. Держите робота в поле зрения.":"Удерживайте стрелку для движения. Отпустите, чтобы остановиться.";
   const text=active?instruction:reason||instruction;
   if(hint.textContent!==text)hint.textContent=text;
   const ready=!reason;
   // A held control stays enabled until the release event; other tabs cannot take ownership.
   // The adapter alternates straight moves and turns for arcs on ECOVACS.
   buttons.forEach(b=>{b.disabled=!active&&!ready;b.setAttribute("aria-pressed",String(active===b.dataset.drive))});
   $("drive-release").disabled=!active&&!lease;
   $("remote-stop").disabled=!!blockedReason("stop",true);
   const t=current.state, vals=[["Состояние",labels[t.status]||fmt(t.status)],["Заряд",t.battery==null?"—":Math.round(t.battery)+"%"],["Станция",labels[t.station]||fmt(t.station)],["Мощность",I18N.label(I18N.power,t.power)],["Вода",I18N.label(I18N.water,t.water)],["Режим",I18N.label(I18N.modes,t.mode)],["Ошибка",t.error?I18N.message(String(t.error)):"Нет"],["Связь",current.online?"Доступна":"Устарела"]];
   const sig=JSON.stringify(vals);if(sig!==telemetrySignature){telemetrySignature=sig;rowsOrEmpty("remote-telemetry",vals.map(([k,v])=>{const row=el("div",undefined,"telemetry-row");row.append(el("span",k),el("strong",v));return row}),"Нет данных")}

   document.querySelectorAll("[data-extra-apply]").forEach(b=>{const status=current.state.status;b.disabled=!can("extra")||(b.dataset.dock==="true"&&(status!=="docked"||current.state.station!=="idle"||current.start_pending))||(b.dataset.idle==="true"&&!["idle","docked"].includes(status))});
 }
 function halt(){
   generation++;active=null;source=null;gamepadBlocked=true;clearTimeout(timer);timer=null;const old=lease;lease=null;seq=0;
   // Cancel the local wait immediately. The server still needs an explicit
   // release because it may already have received this movement pulse.
   motion?.abort();motion=null;
   const request=arming;arming=null;
   if(old)return releaseLease(old);
   if(request){
     // Key up before arm replied: relinquish that session without ever sending a pulse.
     releaseFeedback("waiting");
     return request.then(d=>releaseLease(d.lease),()=>releaseFeedback("unknown"));
   }
   updateControls();return Promise.resolve();
 }
 async function stopAndRefresh(){
   const released=halt(),gen=generation;
   await released;
   if(gen!==generation)return;
   try{
     const d=await api("/api/drive");
     await refresh();
     if(gen===generation)display(d);
   }catch(e){notify(e.message,true)}
 }
 function driveOpen(){
   return page==="control"&&!$("ctl-drive").hidden&&!document.hidden&&!document.querySelector("dialog[open]");
 }
 async function begin(direction,owner){
   if(releaseState||active||!available||!driveOpen())return;
   if(!buttons.find(b=>b.dataset.drive===direction)||buttons.find(b=>b.dataset.drive===direction).disabled)return;
   active=direction;source=owner;const gen=++generation;updateControls();
   const arm=()=>{arming=api("/api/drive/arm","POST",{});return arming};
   try{
     let armed;
     try{armed=await arm()}
     catch(e){if(gen!==generation)return;arming=null;if(!/Another manual/.test(e.raw||"")&&!/другом окне/.test(e.message))throw e;await new Promise(r=>setTimeout(r,700));if(gen!==generation)return;armed=await arm()}
     if(gen!==generation)return;
     arming=null;
     lease=armed.lease;seq=0;
     const pulse=async()=>{
       if(gen!==generation||!active||!lease)return;
       if(!driveOpen()){halt();return}
       try{
         motion=new AbortController();
         const d=await api("/api/drive/pulse","POST",{lease,seq:++seq,direction:active,speed:Number($("drive-speed").value),duration_ms:350},motion.signal);
         if(gen!==generation)return;
         motion=null;display(d);
         timer=setTimeout(pulse,200);
       }catch(e){if(gen===generation){halt();notify(e.message,true)}}
     };await pulse();
   }catch(e){if(gen===generation){arming=null;halt();notify(e.message,true)}}
 }
 for(const b of buttons){
   b.addEventListener("pointerdown",e=>{if(e.button!==0)return;e.preventDefault();b.setPointerCapture(e.pointerId);begin(b.dataset.drive,`pointer:${e.pointerId}`)});
   for(const name of ["pointerup","pointercancel","lostpointercapture"])b.addEventListener(name,e=>{if(source===`pointer:${e.pointerId}`)stopAndRefresh()});
   b.addEventListener("keydown",e=>{if([" ","Enter"].includes(e.key)&&!e.repeat){e.preventDefault();begin(b.dataset.drive,`key:${e.code}`)}});
 }
 document.addEventListener("keydown",e=>{
   if(!driveOpen()||e.defaultPrevented||e.repeat)return;
   if(e.key==="Escape"){stopAndRefresh();return}
   if(e.ctrlKey||e.altKey||e.metaKey||e.shiftKey||e.isComposing||e.target.isContentEditable||
      e.target.closest?.("input,textarea,select,[role=tablist],[role=slider]"))return;
   if(!$("drive-keyboard").checked)return;
   const d=keys[e.code];if(d){e.preventDefault();begin(d,`key:${e.code}`)}
 });
 // A dialog takes over input even if it closes before the next pulse.
 document.addEventListener("focusin",e=>{if(active&&e.target.closest?.("dialog[open]"))halt()});
 document.addEventListener("keyup",e=>{if(source===`key:${e.code}`){e.preventDefault();stopAndRefresh()}});
 for(const name of ["blur","pagehide"])window.addEventListener(name,()=>{gamepadBlocked=true;halt()});
 document.addEventListener("visibilitychange",()=>{if(document.hidden){gamepadBlocked=true;halt()}});
 $("drive-keyboard").addEventListener("change",()=>{if(!$("drive-keyboard").checked&&source?.startsWith("key:"))stopAndRefresh()});
 $("drive-release").addEventListener("click",stopAndRefresh);
 $("drive-speed").addEventListener("input",()=>setText("drive-speed-value",$("drive-speed").value+"%"));
 // The dedicated remote Stop remains available even if telemetry still says idle.
 $("remote-stop").addEventListener("click",()=>send("stop",{},true));
 // A direct link to the remote opens before the initial state request.
 // Wait for capabilities so mode and water are shown in exactly one tab.
 let waitingForCapabilities=false;
 document.addEventListener("vacuum:state",()=>{
   if(waitingForCapabilities&&page==="control"&&current.provider)extras();
 });
 async function extras(){
   waitingForCapabilities=!current.provider;
   if(waitingForCapabilities)return;
   // v0.37: «Настройки уборки» — one row per setting (name and hint left, control right), applied
   // as soon as it is changed, like system settings. Rows that cannot work say why.
   const gen=++loadGeneration, dest=$("extra-controls");$("extra-refresh").disabled=true;
   const optionText=v=>({standard:"Стандартная",deep:"Глубокая",eco:"Экономная",by_room:"После каждой комнаты","120":"2 часа","180":"3 часа","240":"4 часа",quiet:"Тихая"})[v]||I18N.option(v);
   const minutes=(key,v)=>key==="wash_interval"&&/^\d+$/.test(String(v))?"Каждые "+v+" мин":optionText(v);
   try{
     // v0.48: one place per setting. Station operations and station settings live on «Док-станция»
     // (and in the quick actions); work mode and water level are the «Робот» tab's own fields.
     const elsewhere=new Set(["empty","wash","dry","clean_base","wash_interval","empty_frequency","auto_empty",...(current.capabilities.mode?["work_mode"]:[]),...(current.capabilities.water?["water_flow"]:[])]);
     const rows=(await api("/api/controls")).filter(d=>!elsewhere.has(d.key));if(gen!==loadGeneration)return;
     const order=["water_flow","scrub_mode","work_mode","clean_count","mop_wash_mode","wash_interval","hot_water_wash","drying_duration","dry_mop","mop_expand","carpet_first","carpet_boost","floor_direction","dust_power","auto_empty","empty_frequency","efficiency","continuous","border_spin","border_switch","clean_preference","child_lock","volume","advanced","true_detect","move_up_warning","cross_map_border_warning","safe_protect","active_map","relocate","clean_base","reset_filter","reset_brush","reset_side_brush","reset_mop"];
     rows.sort((a,b)=>(order.indexOf(a.key)+1||99)-(order.indexOf(b.key)+1||99));
     const items=rows.map(d=>{
       const row=el("div",undefined,"set-row extra-row"),text=el("div",undefined,"set-text"),ctl=el("div",undefined,"set-control");
       text.append(el("span",d.label,"set-name"));
       const note=el("span","","set-desc");text.append(note);row.append(text,ctl);
       if(d.status==="unavailable"){note.textContent="Недоступно: Home Assistant не отдаёт эту настройку для вашего робота.";row.classList.add("is-off");return row}
       note.textContent=d.hint||(d.status==="declared"?"Значение прочитано у робота":d.status==="simulated"?"Тестовый симулятор":"");
       if(d.status==="command"&&d.value==null)note.textContent=(d.hint?d.hint+". ":"")+"Робот не сообщает текущее значение — выберите нужное, и Vacuum отправит его.";
       if(d.status==="command"&&d.value!=null)note.textContent=(d.hint?d.hint+". ":"")+"Отправлено роботу.";
       let input;
       if(d.kind==="select"){input=el("select");if(d.value==null){const o=el("option","Выберите…");o.value="";o.disabled=true;o.selected=true;input.append(o)}for(const v of d.options){const o=el("option",minutes(d.key,v));o.value=v;input.append(o)}if(d.value!=null)input.value=d.value}
       if(d.kind==="number"){input=el("input");input.type="range";input.min=d.min;input.max=d.max;input.step=d.step;input.value=d.value??Math.round((d.min+d.max)/2);const out=el("output",d.value==null?"—":String(d.value),"range-value");input.addEventListener("input",()=>out.textContent=input.value);ctl.append(out)}
       if(d.kind==="switch"){input=el("input");input.type="checkbox";input.className="switch";input.checked=!!d.value;if(d.value==null)input.indeterminate=true}
       const apply=async()=>{
         const value=d.kind==="number"?Number(input.value):d.kind==="switch"?input.checked:input.value;
         if(d.kind==="select"&&!value)return;
         input.disabled=true;note.textContent="Отправляем…";
         try{await send("extra",{control:d.key,value})}finally{input.disabled=false}
         await extras();
       };
       if(input){input.setAttribute("aria-label",d.label);input.dataset.extraApply=d.key;input.dataset.dock=String(d.dock_only);input.dataset.idle=String(d.idle_only);
         input.addEventListener("change",apply);ctl.append(input);return row}
       const b=el("button",d.label.startsWith("Сброс")?"Сбросить":"Выполнить");b.type="button";b.dataset.extraApply=d.key;b.dataset.dock=String(d.dock_only);b.dataset.idle=String(d.idle_only);
       if(d.dock_only)note.textContent="Только когда робот на станции";
       b.addEventListener("click",async()=>{await send("extra",{control:d.key,value:null});await extras()});
       ctl.append(b);return row;
     });
     // v0.39: grouped by what they change, two readable columns instead of a cramped grid.
     const GROUPS=[["Мытьё пола",["water_flow","scrub_mode","work_mode","clean_count","mop_expand","floor_direction"]],["Мопы и станция",["mop_wash_mode","wash_interval","hot_water_wash","drying_duration","dry_mop","auto_empty","empty_frequency","clean_base"]],["Пылесос и ковры",["carpet_first","carpet_boost","dust_power","efficiency","border_spin","border_switch"]],["Поведение робота",["continuous","clean_preference","true_detect","child_lock","volume","advanced","move_up_warning","cross_map_border_warning","safe_protect","active_map","relocate"]],["Обслуживание",["reset_filter","reset_brush","reset_side_brush","reset_mop"]]];
     const byKey=new Map(rows.map((d,i)=>[d.key,items[i]])),used=new Set(),blocks=[];
     for(const [title,keys] of [...GROUPS,["Другое",rows.map(d=>d.key)]]){
       const list=keys.filter(k=>byKey.has(k)&&!used.has(k));if(!list.length)continue;list.forEach(k=>used.add(k));
       const g=el("section",undefined,"extra-group"),l=el("div",undefined,"extra-group-list");g.append(el("h3",title),l);l.append(...list.map(k=>byKey.get(k)));blocks.push(g);
     }
     dest.replaceChildren(...(blocks.length?blocks:[el("p","Ваше подключение не отдаёт настроек уборки. Для робота ECOVACS через встроенный Home Assistant они появятся здесь автоматически.","muted")]));
     update();
   }catch(e){if(gen===loadGeneration)notify(e.message,true)}finally{if(gen===loadGeneration)$("extra-refresh").disabled=false}
 }
 $("drive-gamepad").addEventListener("change",()=>{gamepadBlocked=true;if(source==="gamepad")stopAndRefresh();setText("drive-gamepad-state",$("drive-gamepad").checked?"Отпустите LB для активации":"Выключен")});
 // Standard mapping only. A lost controller/held stick after focus change cannot re-arm.
 setInterval(()=>{
   if(!$("drive-gamepad").checked||!driveOpen()||!document.hasFocus()||!available){if(source==="gamepad")halt();gamepadBlocked=true;return}
   const pads=navigator.getGamepads?.()||[],g=[...pads].find(x=>x?.connected&&x.mapping==="standard");
   if(!g){setText("drive-gamepad-state","Нет стандартного геймпада");if(source==="gamepad")halt();gamepadBlocked=true;return}
   const held=!!g.buttons[4]?.pressed,x=g.axes[0]||0,y=g.axes[1]||0;
   if(!held){gamepadBlocked=false;if(source==="gamepad")stopAndRefresh();setText("drive-gamepad-state","Готов · удерживайте LB");return}
   if(gamepadBlocked)return;
   const h=x>.35?"right":x<-.35?"left":"",v=y>.35?"backward":y<-.35?"forward":"";
   const d=v&&h?v+"_"+h:v||h;
   if(!d){if(source==="gamepad")stopAndRefresh();return}
   if(source==="gamepad"&&active!==d){gamepadBlocked=true;stopAndRefresh();setText("drive-gamepad-state","Отпустите LB для смены направления");return}
   if(!active)begin(d,"gamepad");
 },80);
 $("extra-refresh").addEventListener("click",extras);
 // v0.39: «Положение и курс» stays current while the Pult is open (every 3 s; the server asks the robot at most that often).
 setInterval(()=>{if(page==="control"&&!active&&!releaseState&&!document.hidden)readDrive().catch(()=>{})},3000);
 // v0.47: the Pult in four tabs instead of one long page; the last chosen tab is remembered.
 const tabs=[...document.querySelectorAll("[data-ctl]")];
 function tab(name,focus){
  if(!tabs.some(t=>t.dataset.ctl===name))name="drive";
  if(name!=="drive"&&active)stopAndRefresh();
  for(const t of tabs){const on=t.dataset.ctl===name;t.setAttribute("aria-selected",String(on));t.tabIndex=on?0:-1;$("ctl-"+t.dataset.ctl).hidden=!on;if(on&&focus)t.focus()}
  try{localStorage.setItem("vacuum-ctl-tab",name)}catch{}
 }
 tabs.forEach((t,i)=>{t.addEventListener("click",()=>tab(t.dataset.ctl));t.addEventListener("keydown",e=>{const k={ArrowRight:1,ArrowLeft:-1}[e.key];if(k){e.preventDefault();tab(tabs[(i+k+tabs.length)%tabs.length].dataset.ctl,true)}else if(e.key==="Home"||e.key==="End"){e.preventDefault();tab(tabs[e.key==="Home"?0:tabs.length-1].dataset.ctl,true)}})});
 try{tab(localStorage.getItem("vacuum-ctl-tab")||"drive")}catch{tab("drive")}
 window.controlTab=tab;
 async function readDrive(){
   const gen=generation,d=await api("/api/drive");
   if(gen===generation&&!active)display(d);
 }
 window.remoteControl={releaseState:()=>releaseState,isActive:()=>!!active,update,leave:()=>{gamepadBlocked=true;halt()},open:async()=>{try{await readDrive();await extras()}catch(e){notify(e.message,true)}}};
 update();
})();
