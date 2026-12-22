"use strict";
/* v0.45 «Датчики и лидар» (sensing.py): lidar map layers and changes, the Wi-Fi coverage map,
   mops on/off and every robot sensor in Home Assistant. Read-only: no robot command is sent. */
(()=>{
 const card=$("sensing");if(!card)return;
 const lc=$("lidar-canvas"),wc=$("wifi-canvas");
 let data=null,wifi=null,loadedAt=0,busy=false;
 const css=(name,fallback)=>getComputedStyle(document.documentElement).getPropertyValue(name).trim()||fallback;
 const m=v=>String(v).replace(".",",");
 const KIND={new:"Появилось препятствие",gone:"Освободилось место",grown:"Карта расширилась",rug_new:"Появился ковёр",rug_gone:"Ковёр убран"};
 const WIFI=["#2b8a3e","#94d82d","#f59f00","#e03131"];
 const level=d=>d>=-60?0:d>=-70?1:d>=-80?2:3;
 function size(canvas,ratio){
  const box=canvas.parentElement.getBoundingClientRect(),dpr=window.devicePixelRatio||1;
  const W=Math.max(200,Math.floor(box.width||420)),H=Math.round(W*Math.min(1.1,Math.max(.45,ratio)));
  canvas.style.height=H+"px";canvas.width=Math.round(W*dpr);canvas.height=Math.round(H*dpr);
  const ctx=canvas.getContext("2d");ctx.setTransform(dpr,0,0,dpr,0,0);
  ctx.fillStyle=css("--surface-solid",css("--surface2","#f4f6fa"));ctx.fillRect(0,0,W,H);return[ctx,W,H];
 }
 function empty(ctx,W,H,text){ctx.fillStyle=css("--muted","#667");ctx.font="14px system-ui";ctx.textAlign="center";ctx.fillText(text,W/2,H/2)}
 function drawLidar(){
  const p=data?.lidar?.layers?.picture;const[ctx,W,H]=size(lc,p?p.h/p.w:.62);
  if(!p){empty(ctx,W,H,"Лидар ещё не читали");return}
  const k=Math.min(W/p.w,H/p.h),ox=(W-p.w*k)/2,oy=(H-p.h*k)/2;
  const col={"1":css("--map-floor","#cfe3ff"),"2":css("--map-wall","#3f6fae"),"3":"#f08c00","4":"#7048e8"};
  for(let j=0;j<p.h;j++){const row=p.rows[j];for(let i=0;i<p.w;i++){const c=row[i];if(c==="0")continue;ctx.fillStyle=col[c];ctx.fillRect(ox+i*k,oy+j*k,Math.ceil(k),Math.ceil(k))}}
  const stroke={new:"#e03131",gone:"#2b8a3e",grown:"#1c7ed6",rug_new:"#7048e8",rug_gone:"#7048e8"};
  for(const x of p.marks){if(!stroke[x.kind])continue;const[x1,y1,x2,y2]=x.box;ctx.strokeStyle=stroke[x.kind];ctx.lineWidth=2.5;ctx.setLineDash(x.kind==="gone"||x.kind==="rug_gone"?[4,3]:[]);
   ctx.strokeRect(ox+x1*k-4,oy+y1*k-4,(x2-x1+1)*k+8,(y2-y1+1)*k+8)}
  ctx.setLineDash([]);
 }
 function drawWifi(){
  const cells=wifi?.cells||[],p=data?.lidar?.layers?.picture,plan=p&&p.mm0;
  if(!cells.length&&!plan){const[ctx,W,H]=size(wc,.55);empty(ctx,W,H,"Замеров Wi-Fi пока нет");return}
  // Extent in robot millimetres: the lidar plan when there is one, else the measured cells.
  const half=(wifi?.cell_mm||500)/2;let x0,x1,y0,y1;
  if(plan){x0=p.mm0[0];x1=x0+p.w*p.mmpp;y1=p.mm0[1];y0=y1-p.h*p.mmpp}
  else{x0=Math.min(...cells.map(c=>c.center[0]))-half;x1=Math.max(...cells.map(c=>c.center[0]))+half;y0=Math.min(...cells.map(c=>c.center[1]))-half;y1=Math.max(...cells.map(c=>c.center[1]))+half}
  const[ctx,W,H]=size(wc,(y1-y0)/Math.max(1,x1-x0));
  const k=Math.min(W/(x1-x0),H/(y1-y0)),ox=(W-(x1-x0)*k)/2,oy=(H-(y1-y0)*k)/2;
  const X=x=>ox+(x-x0)*k,Y=y=>oy+(y1-y)*k;                          // robot y grows up: flip
  if(plan){const s=p.mmpp*k;ctx.globalAlpha=.55;
   for(let j=0;j<p.h;j++){const row=p.rows[j];for(let i=0;i<p.w;i++){const c=row[i];if(c==="0")continue;
    ctx.fillStyle=c==="2"?css("--map-wall","#3f6fae"):css("--map-floor","#cfe3ff");ctx.fillRect(ox+i*s,oy+j*s,Math.ceil(s),Math.ceil(s))}}
   ctx.globalAlpha=1}
  for(const c of cells){ctx.fillStyle=WIFI[level(c.rssi)];ctx.globalAlpha=Math.min(.9,.5+c.n*.08);
   ctx.fillRect(X(c.center[0]-half)+.5,Y(c.center[1]+half)+.5,2*half*k-1,2*half*k-1)}
  ctx.globalAlpha=1;ctx.strokeStyle=css("--text","#111");ctx.lineWidth=2;
  for(const c of wifi?.weak||[])ctx.strokeRect(X(c.center[0]-half)+1,Y(c.center[1]+half)+1,2*half*k-2,2*half*k-2);
  if(!cells.length){ctx.fillStyle=css("--muted","#667");ctx.font="13px system-ui";ctx.textAlign="center";ctx.fillText("Замеров Wi-Fi пока нет",W/2,H-10)}
 }
 const li=(title,note,cls)=>{const x=el("li",undefined,"sensing-item"+(cls?" "+cls:""));x.append(el("strong",title));if(note)x.append(el("span",note));return x};
 function room(x){return x.room?" · "+x.room:""}
 function renderNow(){
  const box=$("sensing-now");box.replaceChildren();
  if(!data)return;
  const tile=(label,value,note)=>{const d=el("div",undefined,"sensing-tile");d.append(el("span",label,"stat-label"),el("strong",value),...(note?[el("small",note[0].toUpperCase()+note.slice(1))]:[]));box.append(d)};
  const b=data.bound||{};
  tile("Wi-Fi робота",data.rssi!=null?data.rssi+" дБм":"—",data.rssi!=null?"сигнал "+data.quality+(data.ssid?" · "+data.ssid:""):b.rssi?"ждём показаний":"датчик не найден");
  tile("Мопы",data.mops===true?"Установлены":data.mops===false?"Сняты":"—",data.mops===false?"робот будет только пылесосить":b.mop_attached?"":"датчик не найден");
  const l=data.lidar?.layers;
  tile("Ковры (лидар)",l?.carpet_m2!=null?m(l.carpet_m2)+" м²":"—",l?(l.carpets.length+" шт."):"снимите показания");
  tile("Возможные препятствия",l?.things?String(l.things.length):"—",l?.things_m2!=null?m(l.things_m2)+" м² в сумме":"");
  const ch=data.channel||{};const notes=ch.notes||[];
  $("sensing-channel").textContent=(ch.status==="enabling"?"Датчик Wi-Fi включён — Home Assistant перезагружает интеграцию, показания появятся через минуту. ":ch.status==="waiting_idle"?"Датчик Wi-Fi включится, когда робот встанет на станцию. ":"")+(notes.length?notes.join("; ")+".":"")+(data.read_error?" Датчики сейчас не читаются.":"");
  $("sensing-bind").hidden=current.provider!=="home_assistant";
 }
 function renderLidar(){
  const r=data?.lidar,s=$("lidar-stats"),chg=$("lidar-changes"),items=$("lidar-items");chg.replaceChildren();items.replaceChildren();
  // v0.53: no snapshot yet — no blank canvas, only the one line that says what to do.
  lc.closest("figure").classList.toggle("is-empty",!r);
  if(!r){chg.hidden=items.hidden=true;$("lidar-carpets").hidden=true;drawLidar();return}
  const l=r.layers,when=new Date(r.at).toLocaleString("ru-RU",{day:"numeric",month:"long",hour:"2-digit",minute:"2-digit"});
  const bits=["Снимок "+when+(r.auto?" (после уборки)":"")+". Пол "+m(l.floor_m2)+" м², стены "+m(l.walls_m)+" м."];
  if(l.carpet_m2!=null)bits.push("Ковры: "+m(l.carpet_m2)+" м².");
  if(l.segments)bits.push("Робот сам раскрасил комнат: около "+l.segments+".");
  if(l.note)bits.push(l.note);
  if(!r.rooms_checked&&(l.carpets.some(x=>x.room)||l.things.some(x=>x.room)))bits.push("Комнаты подписаны по координатам Home Assistant — совпадение с лидаром не проверено.");
  const c=r.changes;
  if(!c)bits.push("Это первый снимок — изменения будут видны со следующего.");
  else if(!c.comparable)bits.push("Сравнить с прошлым снимком нельзя: "+c.reason+".");
  else if(!c.items.length)bits.push("С прошлого снимка ничего не изменилось.");
  s.textContent=bits.join(" ");
  for(const x of c?.items||[])chg.append(li(KIND[x.kind]+room(x),x.kind==="grown"||x.kind.startsWith("rug")?m(x.area_m2)+" м²":x.size_cm[0]+"×"+x.size_cm[1]+" см","is-"+x.kind));
  chg.hidden=!chg.children.length;
  for(const x of l.carpets)items.append(li("Ковёр"+room(x),m(x.area_m2)+" м² · "+x.size_cm[0]+"×"+x.size_cm[1]+" см","is-carpet"));
  for(const x of l.things.slice(0,12))items.append(li("Возможное препятствие"+room(x),x.size_cm[0]+"×"+x.size_cm[1]+" см","is-thing"));
  items.hidden=!items.children.length;
  $("lidar-carpets").hidden=!(l.carpet_rooms||[]).some(x=>x.area_m2>=.5);
  drawLidar();
 }
 function renderWifi(){
  const s=$("wifi-stats"),rooms=$("wifi-rooms"),weak=$("wifi-weak");rooms.replaceChildren();weak.replaceChildren();
  wc.closest("figure").classList.toggle("is-empty",!wifi?.samples);
  if(!wifi?.samples){s.textContent=data?.bound?.rssi?"Замеры появятся во время уборки.":"Замеров нет: датчик уровня Wi-Fi робота не найден.";rooms.hidden=weak.hidden=true;drawWifi();return}
  s.textContent="Замеров: "+wifi.samples+" за 60 дней. Сигнал от "+wifi.min+" до "+wifi.max+" дБм, обычно "+wifi.median+" дБм ("+wifi.quality+")."+(wifi.weak.length?" Слабых мест: "+wifi.weak.length+" — там робот может терять связь с облаком.":" Слабых мест нет.");
  for(const r of wifi.rooms)rooms.append(li(r.name,r.rssi+" дБм · "+r.quality,"is-wifi"+(level(r.rssi)+1)));
  rooms.hidden=!rooms.children.length;
  for(const c of wifi.weak)weak.append(li("Слабый сигнал"+room(c),c.rssi+" дБм · "+m((c.center[0]/1000).toFixed(1))+"; "+m((c.center[1]/1000).toFixed(1))+" м","is-wifi4"));
  weak.hidden=!weak.children.length;
  drawWifi();
 }
 function renderInventory(){
  const tb=$("sensing-inventory");tb.replaceChildren();
  for(const r of data?.inventory||[]){const tr=el("tr");tr.append(el("td",r.name),el("td",r.entity_id),el("td",r.state),el("td",r.use||"—"));tb.append(tr)}
  if(!tb.children.length){const tr=el("tr"),td=el("td","Список датчиков недоступен: нужен Home Assistant с правами администратора.");td.colSpan=4;tr.append(td);tb.append(tr)}
 }
 function render(){renderNow();renderLidar();renderWifi();renderInventory()}
 async function load(force){
  if(!authenticated||(!force&&Date.now()-loadedAt<20000))return;loadedAt=Date.now();
  try{[data,wifi]=await Promise.all([api("/api/sensing"),api("/api/sensing/wifi")]);render()}catch(e){$("sensing-now").replaceChildren(el("p",e.message,"muted"))}
 }
 async function read(){
  if(busy)return;busy=true;$("lidar-read").disabled=true;
  try{const r=await api("/api/sensing/lidar","POST");if(!r.available){notify("Лидар не прочитан: "+r.reason,true)}else{notify("Показания лидара сняты")}await load(true)}catch(e){notify(e.message,true)}finally{busy=false;$("lidar-read").disabled=false}
 }
 async function carpets(){
  try{const r=await api("/api/sensing/carpets","POST");notify("Комнаты с коврами отмечены в «Тонкой настройке»: "+r.added.join(", "))}catch(e){notify(e.message,true)}
 }
 async function bind(){
  $("sensing-bind").disabled=true;
  try{await api("/api/sensing/bind","POST");notify("Датчики проверены");await load(true)}catch(e){notify(e.message,true)}finally{$("sensing-bind").disabled=false}
 }
 $("lidar-read").addEventListener("click",read);
 $("lidar-carpets").addEventListener("click",carpets);
 $("sensing-bind").addEventListener("click",bind);
 document.addEventListener("vacuum:state",()=>{if(page==="diagnostics")load()});
 window.addEventListener("hashchange",()=>{if(location.hash==="#diagnostics")load(true)});
 window.addEventListener("resize",()=>{if(page==="diagnostics"){drawLidar();drawWifi()}});
})();
