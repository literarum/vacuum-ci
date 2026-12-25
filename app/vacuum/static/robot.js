"use strict";
/* v0.54 «Мой робот»: what this robot really does (passport), and what is stored on it: floors,
   its own zones, its quiet time, its log, its firmware. */
(()=>{
 const {btn,plural}=window.clean;
 let pass=null,at=0;
 const MARK={verified:"ok",accepted:"part",failed:"bad",unsupported:"none",unknown:"none"};
 async function passport(quiet){
  try{pass=await api("/api/passport")}catch(e){if(!quiet)notify(e.message,true);return}
  draw();
 }
 const next=()=>pass?.checks.find(c=>!c.passive&&["unknown","accepted"].includes(c.status));
 function draw(){
  if(!pass||page!=="robot")return;
  $("pass-count").textContent="Проверено "+pass.verified+" из "+pass.total;$("pass-bar").max=pass.total;$("pass-bar").value=pass.verified;
  $("passport-note").textContent=pass.simulated?"Это симулятор: проверки покажут, как идёт мастер, но не то, что умеет ваш робот.":pass.can_read?"":"Это подключение не возвращает ответы робота, поэтому часть проверок опирается только на ваши глаза.";
  const active=pass.active&&pass.checks.find(c=>c.id===pass.active.id),step=$("pass-step"),n=next();
  const nodes=[];
  if(active){
   nodes.push(el("h3",active.name),el("p",active.what+(pass.active.rooms?.length?" Комнаты: "+pass.active.rooms.join(", ")+".":"")),el("p",active.ask,"pass-ask"));
   const a=el("div",undefined,"actions");for(const [v,t,c] of [["yes","Да","primary"],["no","Нет",""],["unsure","Не понял",""]])a.append(btn(t,()=>answer(v),c));nodes.push(a);
   if(active.moves)nodes.push(el("p","После ответа робот вернётся на станцию.","muted"));
  }else if(n){
   nodes.push(el("h3","Дальше: "+n.name.toLowerCase()),el("p",n.what));
   const l=el("label",undefined,"here-check"),c=el("input");c.type="checkbox";c.id="pass-beside";c.checked=beside;c.addEventListener("change",()=>{beside=c.checked;go.disabled=!beside});l.append(c,"Я рядом с роботом и вижу его");
   const go=btn("Проверить",()=>begin(n.id),"primary");go.id="pass-go";go.disabled=!beside;const a=el("div",undefined,"actions");a.append(go,btn("Пропустить",()=>{skipped.add(n.id);reorder()}));nodes.push(l,a);
  }else nodes.push(el("h3","Все проверки пройдены"),el("p","Повторить любую можно в списке ниже: например, после обновления прошивки."));
  step.replaceChildren(...nodes);
  $("pass-list").replaceChildren(...pass.checks.map(c=>{
   const li=el("li",undefined,"pass-row "+MARK[c.status]),d=el("div");d.append(el("strong",c.name),el("small",c.text+(c.at?", "+new Date(c.at*1000).toLocaleDateString("ru-RU"):"")));if(c.detail)d.append(el("small",c.detail));li.append(d);
   if(!c.passive&&!pass.active)li.append(btn(c.status==="unknown"?"Проверить":"Ещё раз",async()=>{if(!beside&&!await ask(c.what+" Вы рядом с роботом?",{yes:"Да, проверить"}))return;begin(c.id)},"link-button"));return li}));
 }
 let beside=false;const skipped=new Set();
 function reorder(){pass.checks.sort((a,b)=>skipped.has(a.id)-skipped.has(b.id));draw()}
 async function begin(id){try{pass=await api("/api/passport/check/"+id,"POST",{beside:true});draw();refresh()}catch(e){notify(e.message,true);passport(true)}}
 async function answer(result){try{pass=await api("/api/passport/answer","POST",{result});draw();refresh()}catch(e){notify(e.message,true);passport(true)}}

 /* ---- quiet time, firmware ---- */
 async function side(){
  try{const d=await api("/api/robot/dnd");$("dnd-on").checked=d.enable;$("dnd-start").value=d.start||"22:00";$("dnd-end").value=d.end||"08:00";$("dnd-form").hidden=false;$("dnd-note").textContent=""}catch(e){$("dnd-form").hidden=true;$("dnd-note").textContent=e.message}
  try{const s=await api("/api/robot/security");$("fw-facts").replaceChildren(...[["Модель",s.model||"НЕТ ДАННЫХ"],["Прошивка",s.firmware||"НЕТ ДАННЫХ"]].flatMap(([k,v])=>[el("dt",k),el("dd",v)]));$("fw-text").replaceChildren(el("p",s.advisory),el("p",s.applies),el("p",s.advice))}catch(e){$("fw-text").replaceChildren(el("p",e.message))}
 }
 $("dnd-form").addEventListener("submit",async e=>{e.preventDefault();try{await api("/api/robot/dnd","PUT",{enable:$("dnd-on").checked,start:$("dnd-start").value,end:$("dnd-end").value});notify("Робот подтвердил: "+($("dnd-on").checked?"не беспокоить с "+$("dnd-start").value+" до "+$("dnd-end").value:"режим «Не беспокоить» выключен")+".")}catch(x){notify(x.message,true);side()}});

 /* ---- the map page: floors and the robot's own zones ---- */
 let zones=[],kinds={},things=[];
 // Furniture and carpets from the robot's own map: the outline, and a clean around (or of) it.
 async function robotThings(){
  try{things=(await api("/api/robot/things")).things}catch{things=[]}
  $("things-box").hidden=!things.length;
  $("things-list").replaceChildren(...things.map(t=>{const x=t.points.map(p=>p[0]),y=t.points.map(p=>p[1]),m=t.carpet?0:500,rect=[Math.min(...x)-m,Math.min(...y)-m,Math.max(...x)+m,Math.max(...y)+m];
   const name=t.carpet?"Ковёр":"Вокруг: "+t.name.toLowerCase(),b=btn(t.carpet?"Убрать ковёр":"Убрать вокруг",()=>window.clean.launch("/api/recipes/now",{recipe:{name,zones:[{name,rect}]}},name));b.disabled=!supported("spot");
   return item(t.name,size(t),b)}));paintZones();
 }
 async function floors(){
  try{const r=await api("/api/robot/floors");showFloors(r.floors)}catch(e){$("floors-list").replaceChildren(el("p",e.message,"muted"))}
 }
 function showFloors(rows){$("floors-list").replaceChildren(...(rows.length?rows.map(f=>{const b=f.using?el("span","Сейчас","tag"):btn("Перейти",async()=>{if(!await ask("Переключить робота на карту «"+f.name+"»? Перенесите робота на этот этаж.",{yes:"Переключить"}))return;try{showFloors((await api("/api/robot/floors","POST",{mid:f.mid})).floors);notify("Робот перешёл на карту «"+f.name+"».");selected.clear();await loadMap();robotZones();robotThings()}catch(e){notify(e.message,true)}});return item(f.name,"",b)}):[el("p","Робот не назвал ни одной карты.","muted")]))}
 async function robotZones(){
  $("rz-add").disabled=true;
  try{const r=await api("/api/robot/zones");zones=r.zones;kinds=r.kinds;$("rz-add").disabled=false;$("rz-note").textContent=""}catch(e){zones=[];$("rz-note").textContent=e.message}
  showZones();
 }
 const size=z=>{const x=z.points.map(p=>p[0]),y=z.points.map(p=>p[1]),f=v=>(v/1000).toFixed(1).replace(".",",");return z.line?"линия "+f(Math.hypot(x[1]-x[0],y[1]-y[0]))+" м":f(Math.max(...x)-Math.min(...x))+" × "+f(Math.max(...y)-Math.min(...y))+" м"};
 function showZones(){
  $("rz-list").replaceChildren(...(zones.length?zones.map(z=>item(kinds[z.kind]||z.kind,size(z),btn("Удалить",async()=>{if(!await ask("Удалить с робота: "+(kinds[z.kind]||"зона").toLowerCase()+", "+size(z)+"?",{yes:"Удалить",danger:true}))return;try{zones=(await api("/api/robot/zones/"+z.kind+"/"+encodeURIComponent(z.id),"DELETE")).zones;showZones();notify("Зона удалена, робот это подтвердил.")}catch(e){notify(e.message,true)}},"danger"))):$("rz-note").textContent?[]:[el("p","На роботе нет запретных зон.","muted")]));
  paintZones();
 }
 // The robot's own zones are drawn on its map where the drawing is in the robot's coordinates.
 function paintZones(){
  const v=document.querySelector("#map-view svg");v?.querySelector(".robot-zones")?.remove();
  if(!v||!(zones.length||things.length)||!rectable())return;const k=unit(),g=svg("g",{class:"robot-zones","pointer-events":"none","aria-hidden":"true"});
  for(const t of things)g.append(svg("polygon",{points:t.points.map(p=>p.map(x=>x/k).join(",")).join(" "),class:"robot-thing"+(t.carpet?" carpet":"")}));
  for(const z of zones)g.append(svg("polygon",{points:z.points.map(p=>p.map(x=>x/k).join(",")).join(" "),class:"robot-zone "+z.kind}));
  v.append(g);
 }
 document.addEventListener("vacuum:map",()=>paintZones());
 $("rz-add").addEventListener("click",async()=>{const z=await pickRect("Новая зона на роботе",{kinds:true});if(!z)return;const [a,b,c,d]=z.rect;try{const r=await api("/api/robot/zones","POST",{kind:z.kind,points:[[a,b],[c,b],[c,d],[a,d]]});zones=r.zones;showZones();notify("Зона записана на робота и прочитана обратно.")}catch(e){notify(e.message,true)}});

 /* ---- drawing a rectangle in the robot's millimetres ---- */
 const dialog=$("rect-dialog");let resolveRect=null;
 const unit=()=>mapData.simulated?20:1;
 const rectable=()=>["vector","geometry"].includes(mapData.kind)&&mapData.rooms?.some(r=>r.polygon?.length>=3);
 // v0.57: the robot's own picture has known coordinates too (the remote places the robot on it), so a zone
 // is drawn on it; typing millimetres stays for a map without a picture.
 const BACK={0:([u,v])=>[u,-v],90:([u,v])=>[v,u],180:([u,v])=>[-u,v],270:([u,v])=>[-v,-u]},ON={0:([x,y])=>[x,-y],90:([x,y])=>[y,x],180:([x,y])=>[-x,y],270:([x,y])=>[-y,-x]};
 async function picture(){
  if(mapData.kind!=="image")return null;
  try{const o=await api("/api/map/overlay"),rot=Number(o.rotation)||0;if(!o.view_box||!BACK[rot])return null;
   const [x,y,width,height]=o.view_box,v=svg("svg",{viewBox:o.view_box.join(" "),role:"img","aria-label":"Карта робота: проведите от угла до угла зоны"});
   v.append(svg("image",{href:"/api/map/image?t="+Date.now(),x,y,width,height,preserveAspectRatio:"xMidYMid meet"}));
   return {v,k:50,to:p=>BACK[rot](p).map(n=>n*50),from:p=>ON[rot](p.map(n=>n/50)),line:width/200}}catch{return null}
 }
 async function pickRect(title,{kinds:withKind=false}={}){
  const pic=rectable()?null:await picture(),drawable=rectable()||!!pic;
  $("rect-title").textContent=title;$("rect-kind-row").hidden=!withKind;$("rect-name-row").hidden=withKind;$("rect-name").value="";$("rect-error").textContent="";
  const box=$("rect-map"),k=unit(),to=pic?pic.to:p=>p.map(n=>n*k),from=pic?pic.from:p=>p.map(n=>n/k);box.replaceChildren();box.hidden=!drawable;$("rect-form").querySelector("details").open=!drawable;$("rect-hint").textContent=drawable?"Проведите по карте от угла до угла. Точные размеры можно поправить ниже.":"Рисунок этой карты не привязан к координатам робота, поэтому зона задаётся числами в миллиметрах от станции.";
  const put=r=>["rect-x1","rect-y1","rect-x2","rect-y2"].forEach((id,i)=>$(id).value=Math.round(r[i]));
  const pos=mapData.raw_positions?.deebot;if(pos)put([pos[0]-750,pos[1]-750,pos[0]+750,pos[1]+750]);else for(const id of ["rect-x1","rect-y1","rect-x2","rect-y2"])$(id).value="";
  if(drawable){
   const v=pic?.v||mapSvg(mapData.rooms,{});v.querySelectorAll("polygon").forEach(p=>{const c=p.cloneNode();c.removeAttribute("role");c.removeAttribute("tabindex");c.classList.remove("selected");p.replaceWith(c)});
   for(const z of zones)v.append(svg("polygon",{points:z.points.map(p=>from(p).join(",")).join(" "),class:"robot-zone "+z.kind}));
   const r=svg("rect",{class:"rect-draw",width:0,height:0});if(pic)r.style.strokeWidth=pic.line;v.append(r);box.append(v);let start=null;
   const point=e=>{const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(v.getScreenCTM().inverse());return [p.x,p.y]};
   v.addEventListener("pointerdown",e=>{e.preventDefault();start=point(e);v.setPointerCapture(e.pointerId)});
   v.addEventListener("pointermove",e=>{if(!start)return;const p=point(e),x=Math.min(p[0],start[0]),y=Math.min(p[1],start[1]),w=Math.abs(p[0]-start[0]),h=Math.abs(p[1]-start[1]),a=to([x,y]),b=to([x+w,y+h]);r.setAttribute("x",x);r.setAttribute("y",y);r.setAttribute("width",w);r.setAttribute("height",h);put([Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[0],b[0]),Math.max(a[1],b[1])])});
   v.addEventListener("pointerup",()=>start=null);
  }
  dialog.showModal();return new Promise(r=>resolveRect=r);
 }
 const done=v=>{const r=resolveRect;resolveRect=null;if(dialog.open)dialog.close();r?.(v)};
 $("rect-close").addEventListener("click",()=>done(null));dialog.addEventListener("cancel",e=>{e.preventDefault();done(null)});
 $("rect-form").addEventListener("submit",e=>{e.preventDefault();const v=["rect-x1","rect-y1","rect-x2","rect-y2"].map(id=>Math.round(Number($(id).value)));const rect=[Math.min(v[0],v[2]),Math.min(v[1],v[3]),Math.max(v[0],v[2]),Math.max(v[1],v[3])];
  if(v.some(x=>!Number.isFinite(x))||rect[2]-rect[0]<200||rect[3]-rect[1]<200){$("rect-error").textContent="Зона должна быть не меньше 20 × 20 см.";return}
  done({rect,name:$("rect-name").value.trim(),kind:$("rect-kind").value})});
 window.pickRect=pickRect;

 /* ---- ECOVACS log on the history page ---- */
 async function logs(){
  try{const r=await api("/api/robot/logs"),rows=r.logs;$("eco-logs").replaceChildren(...(rows.length?rows.slice(0,30).map(x=>item(new Date(x.at*1000).toLocaleString("ru-RU",{day:"numeric",month:"long",hour:"2-digit",minute:"2-digit"}),[x.area!=null?x.area+" м²":"",x.seconds!=null?formatDuration(x.seconds):"",x.reason||""].filter(Boolean).join(" · "))):[el("p",r.reason||"Робот ещё не записал ни одной уборки.","muted")]))}catch(e){$("eco-logs").replaceChildren(el("p",e.message,"muted"))}
 }

 /* ---- the station: state, time, next step, stop ---- */
 const LINE={washing:["Моет мопы","wash"],drying:["Сушит мопы","dry"],spinDrying:["Отжимает мопы","dry"],emptying:["Забирает пыль","empty"],selfCleaning:["Моет себя",null],goWashing:["Готовится к промывке",null],goDrying:["Готовится к сушке",null],goEmptying:["Готовится опустошать",null]};
 let since=null,sinceState=null;
 function station(){
  const s=current.state||{},now=LINE[s.station],box=$("station-now");if(!box)return;
  if(s.station!==sinceState){sinceState=s.station;since=since===null?null:Date.now();since??=0}
  box.hidden=!now||!current.online;
  if(!box.hidden){
   const op=window.stationCenter?.active?.(),from=op?Date.parse(op.started):since||null,mins=from?Math.max(0,Math.floor((Date.now()-from)/60000)):null;
   $("station-now-title").textContent=now[0];
   $("station-now-time").textContent=mins==null?"Когда началось, неизвестно":mins?"уже "+mins+" мин":"только что началось";
   const run=current.run?.live&&current.run.steps.find(x=>x.state==="next");
   $("station-now-next").textContent=s.status==="servicing"?"Потом робот продолжит уборку.":run?"Потом: "+run.title.toLowerCase()+".":s.station==="washing"?"Обычно после промывки станция сушит мопы.":"После этого станция свободна.";
   $("station-stop").hidden=!now[1];$("station-stop").textContent=now[1]==="dry"?"Остановить сушку":now[1]==="wash"?"Остановить промывку":"Остановить";
  }
  document.querySelector(".station-art")?.setAttribute("data-state",current.online?s.station||"":"");
 }
 $("station-stop").addEventListener("click",async()=>{const b=$("station-stop");b.disabled=true;try{await api("/api/robot/station/stop","POST",{});notify("Станция остановлена.");await refresh();await window.stationCenter?.load()}catch(e){notify(e.message,true)}finally{b.disabled=false}});

 function open(){if(!authenticated)return;if(page==="robot"){passport();side()}if(page==="map"){floors();robotZones();robotThings()}if(page==="history")logs()}
 window.addEventListener("hashchange",()=>setTimeout(open));
 let first=true;document.addEventListener("vacuum:state",()=>{station();if(first){first=false;open()}if(page==="robot"&&Date.now()-at>5000){at=Date.now();if(document.activeElement?.id!=="pass-beside")passport(true)}});
 window.robotSide={open,pickRect};
})();
