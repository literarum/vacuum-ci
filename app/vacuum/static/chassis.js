"use strict";
/* v0.46 «Колёса, щётка, мопы и проходимость» (chassis.py): passability mode (sets «Тонкая
   настройка» together), odometry from the robot's track, care by mileage, trouble spots. */
(()=>{
 const card=$("chassis");if(!card)return;
 let data=null,loadedAt=0,busy=false;
 const m=v=>String(v).replace(".",",");
 const km=v=>v>=10?m(Math.round(v))+" км":v>=1?m(v.toFixed(1))+" км":m(Math.round(v*1000))+" м";
 const PART={wheels:"колёса",brush:"щётка",mops:"мопы"};
 function modes(){
  const fs=$("pass-modes");fs.querySelectorAll(".pass-mode").forEach(x=>x.remove());
  for(const x of data.modes){
   const l=el("label",undefined,"pass-mode"+(data.mode===x.id?" is-on":""));
   const r=el("input");r.type="radio";r.name="pass-mode";r.value=x.id;r.checked=data.mode===x.id;r.addEventListener("change",()=>setMode(x.id));
   const t=el("span",undefined,"pass-text");t.append(el("strong",x.label),el("small",x.text));
   l.append(r,t);fs.append(l)}
  $("pass-note").textContent=data.mode?"Датчики безопасности режим не трогает.":"Настройки изменены вручную. Выберите режим, чтобы задать всё сразу.";
 }
 function totals(){
  const t=data.totals,box=$("chassis-totals");box.replaceChildren();
  const tile=(label,value,note)=>{const d=el("div",undefined,"sensing-tile");d.append(el("span",label,"stat-label"),el("strong",value),...(note?[el("small",note[0].toUpperCase()+note.slice(1))]:[]));box.append(d)};
  if(!t.runs){box.append(el("p","Пробег появится после уборки.","muted"));return}
  tile("Колёса проехали",km(t.km),"уборок: "+t.runs);
  tile("За 30 дней",km(t.month_km),"уборок: "+t.month_runs);
  tile("По коврам",km(t.carpet_km),"по слою ковров лидара");
  tile("С мопами",km(t.mops_km),"по датчику мопов");
 }
 function parts(){
  const ul=$("chassis-parts");ul.replaceChildren();
  for(const [id,p] of Object.entries(data.totals.parts)){
   const li=el("li",undefined,"chassis-part"+(p.due?" is-due":""));
   const head=el("div",undefined,"chassis-part-head");head.append(el("strong",p.label),el("span",km(p.km)+(p.limit_km?" из "+m(p.limit_km)+" км":"")+(p.due?" · пора обслужить":"")));
   li.append(head);
   const bits=[];if(p.carpet_km)bits.push("по коврам "+km(p.carpet_km));if(p.errors)bits.push("ошибок: "+p.errors);if(p.stuck)bits.push("застреваний: "+p.stuck);
   bits.push(p.since?"с "+new Date(p.since).toLocaleDateString("ru-RU"):"Обслуживание ещё не отмечали");
   li.append(el("small",bits.join(" · ")),el("p",p.how,"muted"));
   const row=el("div",undefined,"actions");
   const f=el("label",undefined,"chassis-limit");const inp=el("input");inp.type="number";inp.min="0";inp.max="500";inp.step="1";inp.value=p.limit_km||0;inp.id="care-"+id;
   f.append(el("span","Напомнить через, км (0 — не напоминать)"),inp);
   inp.addEventListener("change",saveCare);
   const b=el("button","Обслужил");b.type="button";b.addEventListener("click",()=>done(id));
   row.append(f,b);li.append(row);ul.append(li)}
 }
 function spots(){
  const ul=$("chassis-spots");ul.replaceChildren();
  $("chassis-spots-note").textContent=data.spots.length?"Где робот застревал за 90 дней."+(data.rooms_checked?"":" Комнаты подписаны по координатам Home Assistant — не проверено."):"Робот пока нигде не застревал.";
  for(const s of data.spots){
   const what=Object.entries(s.parts).map(([k,n])=>PART[k]+" "+n).join(", ");
   const li=el("li",undefined,"sensing-item "+(s.no_go?"is-new":"is-thing"));
   li.append(el("strong",(s.room||"Место")+" · "+m((s.center[0]/1000).toFixed(1))+"; "+m((s.center[1]/1000).toFixed(1))+" м"),el("span",s.count+" раз ("+what+")"+(s.codes.length?" · коды "+s.codes.join(", "):"")));
   if(s.no_go)li.append(el("small","Робот застревал здесь "+s.stuck+" раза: отметьте это место запретной зоной в приложении ECOVACS или в «Редакторе карты» — или уберите то, на чём он застревает.","chassis-hint"));
   ul.append(li)}
 }
 function render(){if(!data)return;modes();totals();parts();spots()}
 async function load(force){
  if(!authenticated||(!force&&Date.now()-loadedAt<20000))return;loadedAt=Date.now();
  try{data=await api("/api/chassis");render()}catch(e){$("chassis-totals").replaceChildren(el("p",e.message,"muted"))}
 }
 async function setMode(id){
  if(busy)return;busy=true;
  try{const r=await api("/api/chassis/mode","PUT",{mode:id,key:"pass-"+Math.random().toString(36).slice(2,12)});data=r;render();
   notify("Режим проходимости: «"+data.modes.find(x=>x.id===id).label+"»"+(r.results?.length?"":" — настройки робота применятся, когда он будет на станции"))}
  catch(e){notify(e.message,true);render()}finally{busy=false}
 }
 async function saveCare(){
  const v=k=>Math.max(0,Math.min(500,Number($("care-"+k)?.value)||0));
  try{data=await api("/api/chassis/care","PUT",{wheels_km:v("wheels"),brush_km:v("brush"),mops_km:v("mops")});render();notify("Напоминания сохранены")}catch(e){notify(e.message,true)}
 }
 async function done(part){
  try{data=await api("/api/chassis/care/"+part,"POST");render();notify("Отмечено: счётчик начат заново")}catch(e){notify(e.message,true)}
 }
 document.addEventListener("vacuum:state",()=>{if(page==="maintenance")load()});
 window.addEventListener("hashchange",()=>{if(location.hash==="#maintenance")load(true)});
})();
