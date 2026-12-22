"use strict";
/* v0.44 «Разведка территории» (explore.py). «Найти границы» only reads the map image and shows what
   exploration sees; «Отправить на разведку» sends the robot to every open edge of the map, wave
   after wave, and shows each edge's state. The server owns the session; this page only shows it. */
(()=>{
 const card=$("explore");if(!card)return;
 const canvas=$("explore-canvas"),ctx=canvas.getContext("2d");
 let look=null,looking=false,loadedAt=0,info=null;
 const STATUS={queued:"в очереди",going:"робот едет",done:"разведана",stuck:"дальше не видно"};
 const css=(name,fallback)=>getComputedStyle(document.documentElement).getPropertyValue(name).trim()||fallback;
 const m=v=>String(v).replace(".",",");
 function draw(){
  const p=look?.preview,box=canvas.parentElement.getBoundingClientRect(),dpr=window.devicePixelRatio||1;
  const W=Math.max(200,Math.floor(box.width||480)),H=Math.round(W*(p?Math.min(1.1,Math.max(.45,p.h/p.w)):.62));
  canvas.style.height=H+"px";canvas.width=Math.round(W*dpr);canvas.height=Math.round(H*dpr);ctx.setTransform(dpr,0,0,dpr,0,0);
  ctx.fillStyle=css("--surface-solid",css("--surface2","#f4f6fa"));ctx.fillRect(0,0,W,H);
  if(!p){ctx.fillStyle=css("--muted","#667");ctx.font="14px system-ui";ctx.textAlign="center";ctx.fillText(look&&!look.available?"Карта недоступна для разведки":"Границы ещё не искали",W/2,H/2);return}
  const k=Math.min(W/p.w,H/p.h),ox=(W-p.w*k)/2,oy=(H-p.h*k)/2;
  const col={"1":css("--map-floor","#cfe3ff"),"2":css("--map-wall","#3f6fae"),"3":"#b9c4d6"};
  for(let j=0;j<p.h;j++){const row=p.rows[j];for(let i=0;i<p.w;i++){const c=row[i];if(c==="0")continue;ctx.fillStyle=col[c];ctx.fillRect(ox+i*k,oy+j*k,Math.ceil(k),Math.ceil(k))}}
  const edge={target:"#f08c00",narrow:"#d6336c",unreachable:"#868e96",nogo:"#868e96"};
  for(const e of p.edges){const[x1,y1,x2,y2]=e.box;ctx.strokeStyle=edge[e.kind];ctx.lineWidth=e.kind==="target"?3:2;ctx.setLineDash(e.kind==="target"?[]:[4,3]);
   ctx.strokeRect(ox+x1*k-3,oy+y1*k-3,(x2-x1+1)*k+6,(y2-y1+1)*k+6)}
  ctx.setLineDash([]);
  const dot=(pt,color,r)=>{if(!pt)return;ctx.beginPath();ctx.arc(ox+pt[0]*k,oy+pt[1]*k,r,0,7);ctx.fillStyle=color;ctx.fill();ctx.strokeStyle="#fff";ctx.lineWidth=1.5;ctx.stroke()};
  const same=p.charger&&p.robot&&Math.hypot(p.charger[0]-p.robot[0],p.charger[1]-p.robot[1])<2;
  if(!same)dot(p.robot,"#1c7ed6",5);dot(p.charger,"#2b8a3e",same?6:5);
 }
 function stats(){
  const s=$("explore-stats");
  if(!look){return}
  if(!look.available){s.textContent="Разведка недоступна: "+look.reason+".";return}
  const bits=["Пол "+m(look.floor_m2)+" м²."];
  bits.push(look.targets?"Неизвестных мест: "+look.targets+".":"Карта полная.");
  if(look.narrow)bits.push("Слишком узко: "+look.narrow+".");
  if(look.unreachable)bits.push("За узкими проходами: "+look.unreachable+".");
  if(look.nogo)bits.push("В запретных зонах: "+look.nogo+".");
  if(!look.reach_checked)bits.push("Станции на карте нет.");
  s.textContent=bits.join(" ");
 }
 async function find(quiet){
  if(looking||!authenticated)return;looking=true;const btn=$("explore-look"),label=btn.textContent;btn.disabled=true;btn.setAttribute("aria-busy","true");if(!quiet)btn.textContent="Ищу границы…";
  try{look=await api("/api/explore/look","POST");stats();draw();render();
   // a click always answers, even when the result is the same as before
   if(!quiet)notify(look.available?(look.targets?"Найдено границ: "+look.targets+" — их видно на карте ниже":"Открытых границ нет: карта замкнута"):"Разведка недоступна: "+look.reason,!look.available)}
  catch(e){if(!quiet)notify(e.message,true)}finally{looking=false;btn.disabled=false;btn.removeAttribute("aria-busy");btn.textContent=label}
 }
 function reason(){
  if(!authenticated)return "Войдите в приложение";
  if(!current.online)return "Нет свежих данных от робота";
  const c=current.capabilities?.zone;if(!["declared","verified","simulated","experimental"].includes(c))return "У этого подключения нет зональной уборки";
  if(current.explore?.active)return "Разведка уже идёт";
  if(current.here?.active)return "Идёт уборка с места";
  if(current.drive_active||window.remoteControl?.isActive())return "Активно ручное управление";
  if(current.workflow_active)return "Выполняется программа уборки";
  if(current.station_pending)return "Станция ещё выполняет операцию";
  if(!["idle","docked"].includes(current.state?.status))return "Робот занят";
  const b=current.state?.battery;if(b!=null&&b<40)return "Заряд "+b+"% — для разведки нужно от 40%";
  if(look&&look.available&&!look.targets)return "Открытых границ нет";
  return "";
 }
 async function start(){
  const why=reason();if(why){notify(why,true);return}
  $("explore-start").disabled=true;
  try{info=await api("/api/explore/start","POST",{visits:Number($("explore-visits").value)});notify("Разведка начата: тихо и без мопов, потом на станцию. «Стоп» — вверху.");await refresh()}catch(e){notify(e.message,true)}finally{render()}
 }
 async function stop(){
  $("explore-cancel").disabled=true;
  try{info=await api("/api/explore/cancel","POST");notify("Разведка остановлена");await refresh()}catch(e){notify(e.message,true)}finally{$("explore-cancel").disabled=false;render()}
 }
 async function load(force){
  if(!authenticated||(!force&&Date.now()-loadedAt<10000))return;loadedAt=Date.now();
  try{info=await api("/api/explore");list()}catch{}
 }
 function list(){
  const s=info?.session,l=info?.last,ol=$("explore-targets");ol.replaceChildren();
  const t=(s||l)?.targets||[];
  for(const x of t){const li=document.createElement("li");li.className="explore-target is-"+x.status;
   const b=document.createElement("strong");b.textContent="Граница "+m(x.width_m)+" м · волна "+x.wave;
   const st=document.createElement("span");st.textContent=STATUS[x.status]||x.status;
   li.append(b,st);
   if(x.gain_m2>=.1||x.note){const n=document.createElement("small");n.textContent=x.note||("карта +"+m(x.gain_m2)+" м²");li.append(n)}
   ol.append(li)}
  ol.hidden=!t.length;
  const last=$("explore-last");last.hidden=!(l&&!s);if(l&&!s)last.textContent=l.result||l.note||"";
 }
 function render(){
  const x=current.explore,live=$("explore-live"),act=!!x?.active;
  live.hidden=!act;$("explore-cancel").hidden=!act;$("explore-start").hidden=act;
  if(act){$("explore-title").textContent=x.title;$("explore-note").textContent=x.note;
   $("explore-counts").textContent="Поездок "+x.visits+" из "+x.limit+" · разведано "+x.done+" · в очереди "+x.queued+(x.stuck?" · дальше не видно "+x.stuck:"")}
  const why=reason();const b=$("explore-start");b.disabled=!!why&&!act;b.title=why||"Отправить робота ко всем открытым границам карты";
  if(act||live.dataset.was==="1")load(true);
  if(!act&&live.dataset.was==="1")find(true);          // the session ended: show the grown map
  live.dataset.was=act?"1":"";
 }
 $("explore-look").addEventListener("click",()=>find(false));
 $("explore-start").addEventListener("click",start);
 $("explore-cancel").addEventListener("click",stop);
 document.addEventListener("vacuum:state",()=>{render();if(page==="map"){load();if(!look&&!looking)find(true)}});
 window.addEventListener("resize",()=>{if(page==="map")draw()});
 draw();
})();
