"use strict";
/* v0.41 «Уборка с места». When the robot is not on its station, the overview's main button becomes
   «Начать уборку здесь»: the server starts cleaning right where the robot stands with the settings
   below, surveys new ground first so the map can grow, and stops the robot instead of letting it
   wander in search of a station it cannot reach (anywhere.py). */
(()=>{
 const panel=$("here-panel");if(!panel)return;
 const ids=["mode","power","water","passes","finish","area"],box=id=>$("here-"+id);
 let settings=null,loaded=0,saving=null;
 function away(){
  const st=current.state?.status;
  return !!current.provider&&current.provider!=="none"&&["idle","error","returning"].includes(st)&&!current.here?.active;
 }
 function reason(){
  if(!authenticated)return "Войдите в приложение";
  if(!current.online)return "Нет свежих данных от робота";
  if(busy||window.remoteControl?.releaseState())return blockedReason("start");
  if(!["declared","verified","simulated","experimental"].includes(current.capabilities?.start))return "Это подключение не умеет запускать уборку";
  if(current.here?.active)return "Уборка с места уже идёт";
  if(current.drive_active||window.remoteControl?.isActive())return "Активно ручное управление";
  if(current.start_pending)return "Дождитесь подтверждения предыдущего запуска";
  if(current.station_pending)return "Станция ещё выполняет операцию";
  if(current.workflow_active)return "Выполняется программа уборки";
  const b=current.state?.battery;if(b!=null&&b<20)return "Заряд "+b+"% — меньше 20%: поставьте робота на станцию";
  return "";
 }
 let edited=0,pending=false;
 function fill(){
  if(!settings)return;
  box("mode").value=String(settings.mode);box("power").value=settings.power;box("water").value=String(settings.water);
  box("passes").value=String(settings.passes);box("finish").value=settings.finish;box("area").value=String(settings.area_m);
  $("here-extend").checked=!!settings.extend;box("water").disabled=settings.mode===1;$("here-remote").value=settings.remote_extend||"auto";
 }
 function read(){
  return {mode:Number(box("mode").value),power:box("power").value,water:Number(box("water").value),passes:Number(box("passes").value),
          finish:box("finish").value,area_m:Number(box("area").value),extend:$("here-extend").checked,remote_extend:$("here-remote").value};
 }
 async function load(force){
  if(!authenticated||(!force&&Date.now()-loaded<60000))return;loaded=Date.now();
  // v0.47: a choice made while this request was on its way wins over the stored one.
  const asked=Date.now();
  try{const r=await api("/api/here");if(edited<asked&&!pending){settings=r.settings;fill()}last(r.last)}catch{}
 }
 function last(l){
  const p=$("here-last");if(!p)return;
  p.textContent=l?.result?"Прошлая уборка с места: "+l.result:"";p.hidden=!l?.result;
 }
 async function save(){
  settings=read();edited=Date.now();box("water").disabled=settings.mode===1;
  pending=true;clearTimeout(saving);saving=setTimeout(async()=>{const body=read();try{await api("/api/here/settings","PUT",body)}catch(e){notify(e.message,true)}finally{pending=false;edited=Date.now()}},300);
 }
 async function start(){
  const why=reason();if(why){notify(why,true);return}
  const body={settings:settings?read():undefined};
  try{
   let s;
   try{s=await api("/api/here/start","POST",body)}catch(e){if(e.code!=="autopilot_busy"||!await ask(e.message))throw e;s=await api("/api/here/start","POST",{...body,takeover:true})}
   notify("Уборка с места: "+(s.note||s.title));await refresh();
  }catch(e){notify(e.message,true)}
 }
 function render(){
  const h=current.here,live=$("here-live");
  live.hidden=!h?.active;
  if(h?.active){
   $("here-title").textContent=h.title+(h.phase==="clean"&&h.passes>1?" · проход "+Math.max(1,h.pass)+" из "+h.passes:"");
   $("here-note").textContent=(h.place?"Робот "+h.place_text+". ":"")+(h.note||"");
  }else if(live.dataset.was==="1"){loaded=0;load(true)}
  live.dataset.was=h?.active?"1":"";
  $("here-stop").disabled=!h?.active;
  offer();
  const rh=$("remote-here");if(rh){const why=away()?reason():"Робот на станции — обычный запуск на Обзоре";rh.disabled=!!why;rh.title=why||"Начать уборку там, куда вы привели робота пультом"}
 }
 // v0.42: ground driven with the Pult (remote.py) — joined to the map by a survey of exactly that ground.
 function offer(){
  const o=current.remote_offer;
  for(const card of document.querySelectorAll("[data-offer]")){
   card.hidden=!o;if(!o)continue;
   card.querySelector("[data-offer-title]").textContent="Новая местность: "+String(o.new_m).replace(".",",")+" м из "+String(o.length_m).replace(".",",")+" м пути";
   card.querySelector("[data-offer-note]").textContent=o.in_s!=null?"Через "+o.in_s+" с робот подробно обследует участок, по которому вы его провели, и присоединит его к карте. Робот останется там, где закончит.":
    o.waiting?"Дополню карту, когда скажете ("+o.waiting+").":o.paused?"Вы снова взяли пульт — обследование подождёт.":"Робот подробно обследует участок, по которому вы его провели, и присоединит его к карте.";
   const go=card.querySelector("[data-offer-go]");go.disabled=!!current.here?.active||!!current.drive_active;
  }
 }
 async function extendNow(){try{const s=await api("/api/here/extend","POST");notify("Карта: "+(s.note||s.title));await refresh()}catch(e){notify(e.message,true)}}
 async function dismiss(){try{await api("/api/here/extend/dismiss","POST");current.remote_offer=null;offer()}catch(e){notify(e.message,true)}}
 for(const card of document.querySelectorAll("[data-offer]")){card.querySelector("[data-offer-go]").addEventListener("click",extendNow);card.querySelector("[data-offer-no]").addEventListener("click",dismiss)}
 $("remote-here")?.addEventListener("click",()=>{if(window.remoteControl?.isActive())window.remoteControl.leave();start()});
 ids.forEach(id=>box(id).addEventListener("change",save));$("here-extend").addEventListener("change",save);$("here-remote").addEventListener("change",save);
 $("here-stop").addEventListener("click",async()=>{
  $("here-stop").disabled=true;
  try{const s=await api("/api/here/cancel","POST");notify(s.result||"Уборка с места остановлена");await refresh()}catch(e){notify(e.message,true)}finally{render()}
 });
 $("here-settings").addEventListener("toggle",()=>{if($("here-settings").open)load(true)});
 document.addEventListener("vacuum:state",()=>{render();if(page==="overview"||page==="remote")load()});
 window.here={away,reason,start};
})();
