"use strict";
// Floor washing quality (v0.31): one choice sets water, passes, scrubbing and mop rinsing as far
// as this connection allows; after a wet clean the station can rinse the mops again.
(()=>{
 const box=$("mop-care");if(!box)return;
 const STATUS={applied:"применено",saved:"сохранено",unavailable:"нет в этом подключении",rejected:"не принято",uncertain:"результат неизвестен"};
 const RINSE={waiting:"ждём, пока станция закончит свою промывку",running:"промываем",done:"готово",cancelled:"отменено",failed:"не выполнено",skipped:"пропущено"};
 // Option names come from the robot (Home Assistant); the common ones are shown in Russian.
 const WORDS={standard:"стандартное",normal:"обычное",deep:"глубокое",intensive:"интенсивное",quick:"быстрое",low:"низкая",medium:"средняя",high:"высокая",ultrahigh:"максимальная",ultra:"максимальная",max:"максимальная"};
 const word=v=>WORDS[String(v).toLowerCase().replace(/[\s_-]/g,"")]||v;
 let data=null,chosen=null,timer=0,busy=false;
 const ready=()=>current.online&&["idle","docked","paused"].includes(current.state?.status);
 function render(){
  if(!data)return;
  const list=$("mop-profiles");
  if(!list.children.length)data.profiles.forEach(p=>{
   const label=el("label",undefined,"mop-profile"),input=el("input");input.type="radio";input.name="mop-profile";input.value=p.id;
   input.addEventListener("change",()=>{chosen=p.id;editing=null;render()});
   const body=el("span",undefined,"mop-profile-body");body.append(el("strong",p.label),el("span",p.text));
   label.append(input,body);list.append(label)});
  list.querySelectorAll("input").forEach(i=>{i.checked=i.value===chosen});
  const p=data.profiles.find(x=>x.id===chosen);
  $("mop-plan").replaceChildren(...p.items.map(i=>{const li=el("li",undefined,i.available?"":"off");li.append(el("span",i.label),el("span",i.available?word(i.value):"нет в этом подключении"));return li}));
  editor(p);
  const saved=data.profiles.find(x=>x.id===data.profile);
  $("mop-care-current").textContent=saved?"Применено: "+saved.label.toLowerCase():"Ещё не применялось";
  const r=data.rinsing,active=r&&["waiting","running"].includes(r.status);
  $("mop-rinse-cancel").hidden=!active;
  $("mop-rinse").disabled=busy||active||!current.capabilities?.wash||current.state?.status!=="docked";
  $("mop-apply").disabled=busy||!ready();
  if(r&&!$("mop-status").dataset.result)$("mop-status").textContent="Промывка мопов: "+(RINSE[r.status]||r.status)+(r.cycles?" · "+r.done+" из "+r.cycles:"")+(r.detail?". "+r.detail:"");
  clearTimeout(timer);if(active&&!$("control").hidden)timer=setTimeout(load,3000);
 }
 // v0.39: each of the three levels is the person's own: water, passes (up to 10), scrubbing, mop rinsing.
 const FIELDS=[["water","Подача воды",[[1,"низкая"],[2,"средняя"],[3,"высокая"],[4,"максимальная"]]],["clean_count","Проходов мытья",[...Array(10)].map((_,i)=>[i+1,String(i+1)])],
  ["scrub_mode","Интенсивность мытья пола",[[0,"стандартная"],[1,"глубокая"],[2,"максимальная"]]],["wash_interval","Промывать мопы каждые",[...Array(60)].map((_,i)=>[i+1,(i+1)+" мин"])],
  ["mop_wash_mode","Интенсивность промывки мопов",[[0,"стандартная"],[1,"интенсивная"],[2,"максимальная"]]],["hot_water_wash","Промывка горячей водой",[[false,"выключена"],[true,"включена"]]],
  ["rinse_after","Промывка после уборки",[[0,"нет"],...[...Array(10)].map((_,i)=>[i+1,(i+1)+([1,2,3,4].includes(i+1)?(i?" раза":" раз"):" раз")+" + сушка"])]]];
 let editing=null;
 function editor(p){
  let box=document.getElementById("mop-edit");
  if(!box){box=el("details",undefined,"ms-more mop-edit");box.id="mop-edit";box.append(el("summary",""),el("div",undefined,"mop-edit-grid"),el("p","","fine-print mop-edit-note"));
   const row=el("div",undefined,"actions");const save=el("button","Сохранить уровень","primary");save.type="button";save.id="mop-edit-save";const reset=el("button","Вернуть заводские значения");reset.type="button";reset.id="mop-edit-reset";row.append(save,reset);box.append(row);
   $("mop-plan").after(box);
   save.addEventListener("click",async()=>{const body={};box.querySelectorAll("select[data-key]").forEach(sel=>{body[sel.dataset.key]=JSON.parse(sel.value)});
    try{data=await api("/api/mop-care/profiles/"+chosen,"PUT",body);editing=null;render();notify("Уровень «"+data.profiles.find(x=>x.id===chosen).label+"» сохранён"+(data.profile===chosen?". Нажмите «Применить», чтобы отправить роботу.":""))}catch(e){notify(e.message,true)}});
   reset.addEventListener("click",async()=>{try{data=await api("/api/mop-care/profiles/"+chosen,"DELETE");editing=null;render()}catch(e){notify(e.message,true)}});
  }
  box.querySelector("summary").textContent="Настроить уровень «"+p.label+"»"+(p.custom?" · изменён вами":"");
  document.getElementById("mop-edit-reset").disabled=!p.custom;
  box.querySelector(".mop-edit-note").textContent="T30 обычно делает до 2 проходов мытья. Больше — в «Миссиях», до 10.";
  if(editing===p.id)return;editing=p.id;
  const grid=box.querySelector(".mop-edit-grid");grid.replaceChildren();
  for(const [key,label,opts] of FIELDS){const l=el("label",label),sel=el("select");sel.dataset.key=key;
   for(const [v,t] of opts){const o=el("option",t);o.value=JSON.stringify(v);sel.append(o)}
   const cur=p.values?.[key];if(cur!==undefined){if(![...sel.options].some(o=>o.value===JSON.stringify(cur))){const o=el("option",String(cur));o.value=JSON.stringify(cur);sel.append(o)}sel.value=JSON.stringify(cur)}
   l.append(sel);grid.append(l)}
 }
 async function load(){
  try{data=await api("/api/mop-care");chosen=chosen||data.profile||"thorough";render()}
  catch(e){$("mop-status").textContent=e.message}
 }
 $("mop-apply").addEventListener("click",async()=>{
  busy=true;render();$("mop-status").textContent="Отправляем настройки роботу…";
  try{const r=await api("/api/mop-care","POST",{profile:chosen,key:"mop-"+Math.random().toString(36).slice(2,12)});
   const ok=r.results.filter(x=>["applied","saved"].includes(x.status)),off=r.results.filter(x=>x.status==="unavailable"),bad=r.results.filter(x=>!["applied","saved","unavailable"].includes(x.status));
   const text="Применено "+ok.length+" из "+r.results.length+"."+(off.length?" Нет в этом подключении: "+off.map(x=>x.label.toLowerCase()).join(", ")+".":"")+(bad.length?" Не принято: "+bad.map(x=>x.label.toLowerCase()+" ("+(STATUS[x.status]||x.status)+")").join(", ")+".":"");
   $("mop-status").dataset.result="1";$("mop-status").textContent=text;notify(bad.length?"Часть настроек мытья не принята":"Качество мытья: "+data.profiles.find(x=>x.id===chosen).label.toLowerCase(),!!bad.length);
   setTimeout(()=>{delete $("mop-status").dataset.result},8000)}
  catch(e){$("mop-status").textContent=e.message}
  finally{busy=false;await load()}
 });
 $("mop-rinse").addEventListener("click",async()=>{
  const p=data.profiles.find(x=>x.id===chosen),n=Math.min(10,Math.max(1,p.values?.rinse_after||1));
  busy=true;delete $("mop-status").dataset.result;
  try{data.rinsing=await api("/api/mop-care/rinse","POST",{cycles:n})}catch(e){$("mop-status").textContent=e.message}
  finally{busy=false;render()}
 });
 $("mop-rinse-cancel").addEventListener("click",async()=>{try{data.rinsing=await api("/api/mop-care/rinse","DELETE")}catch(e){notify(e.message,true)}render()});
 const show=()=>{if(location.hash==="#control")load()};
 window.addEventListener("hashchange",show);show();
 setInterval(()=>{if(!$("control").hidden&&data)render()},2000);   // robot state changes enable/disable the buttons
})();
