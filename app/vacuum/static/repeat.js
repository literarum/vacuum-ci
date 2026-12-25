"use strict";
/* v0.40 «Просто убрать»: next to «Убрать весь дом», one button repeats the latest mission that
   finished on its own (same rooms, passes and settings); the autopilot does the rest. */
(()=>{
 const b=$("ov-repeat");if(!b)return;
 let last=null,asked=0;
 async function load(){
  if(familyDevice()||Date.now()-asked<30000)return;asked=Date.now();
  try{last=await api("/api/missions/last-good")}catch{last=null}
  update();
 }
 function update(){
  const ok=last&&last.id;b.hidden=!ok;if(!ok)return;
  b.textContent="Повторить «"+last.name+"»";
  const st=current.state?.status,free=current.online&&["idle","docked"].includes(st);
  b.disabled=!free;
  b.title=free?"Та же миссия ещё раз.":"Робот занят или нет связи — повторить можно, когда он свободен";
 }
 async function go(takeover){
  return api("/api/missions/"+last.id+"/repeat","POST",{takeover});
 }
 b.addEventListener("click",async()=>{
  if(!last?.id)return;
  b.disabled=true;
  try{
   try{await go(false)}catch(e){if(e.code!=="autopilot_busy"||!await ask(e.message))throw e;await go(true)}
   notify("Миссия «"+last.name+"» запущена заново — ход виден в Миссиях");asked=0;location.hash="#missions";
  }catch(e){notify(e.message,true)}finally{update()}
 });
 document.addEventListener("vacuum:state",()=>{if(page==="overview")load();update()});
 window.addEventListener("hashchange",()=>{if(location.hash==="#overview"||!location.hash){asked=0;load()}});
})();
