"use strict";
(()=>{
 const path="/api/station", actions={empty:"Опустошение",wash:"Промывка",dry:"Сушка",clean_base:"Самоочистка"},
 states={pending:"Ожидание начала",active:"Наблюдается работа",uncertain:"Требуется проверка",ended:"Станция снова свободна",rejected:"Отклонено",reviewed:"Проверено пользователем"},
 signals={off:"Выключено",running:"Работает",done:"Сообщено завершение",lid_open:"Открыта крышка",bag_missing:"Мешок отсутствует",bag_full:"Мешок заполнен"};
 let data=null, loading=false, settingsLoading=false, diagLoading=false, lastSignature="", careSignature="", careExpanded=false;
 const message=t=>el("p",t,"muted");
 const button=(t,fn)=>{const b=el("button",t);b.type="button";b.addEventListener("click",fn);return b};
 $("station-bind").addEventListener("click",()=>window.vacuumSetup?.openBindings());
 // v0.36.0: Vacuum binds the station by itself in the background; this line says what it found.
 const PARTS={empty:"опустошение",wash:"промывка",dry:"сушка",clean_base:"самоочистка"};
 let bindInfo=null,bindAt=0;
 async function binding(){
  const hint=$("station-bind-hint");
  if(current.provider!=="home_assistant"){hint.hidden=true;return}
  if(Date.now()-bindAt>20000){bindAt=Date.now();try{bindInfo=await api("/api/setup/ha-bindings/summary")}catch{bindInfo=null}}
  if(!bindInfo){hint.hidden=true;return}
  const local=!document.documentElement.classList.contains("remote-session");
  let text;
  if(!bindInfo.bound){text="Ищем станцию — обычно это занимает пару минут.";$("station-bind").textContent="Выбрать вручную"}
  else{const parts=bindInfo.actions.map(k=>PARTS[k]).filter(Boolean);if(bindInfo.battery)parts.push("заряд");if(bindInfo.station)parts.push("состояние станции");
   const extra=bindInfo.bound-parts.length;
   text=(bindInfo.manual?"Станция настроена":"Станция настроена автоматически")+": "+(parts.join(", ")||"датчики")+(extra>0?" и ещё "+extra+" "+(extra%10===1&&extra%100!==11?"параметр":extra%10>=2&&extra%10<=4&&(extra%100<12||extra%100>14)?"параметра":"параметров"):"")+".";
   $("station-bind").textContent="Изменить"}
  $("station-bind-text").textContent=text;$("station-bind").hidden=!local;hint.hidden=false;
 }
 function update(){
  if(page!=="dock")return;
  const s=current.state||{};
  binding();
  setText("station-source",current.provider==="simulator"?"Тестовый симулятор":current.provider==="none"?"Робот не подключён":current.provider==="home_assistant"?"":"Нет подключения");
  if(!current.online)setText("station","Нет актуальных данных");
  setText("station-dock-status",current.online?"Робот: "+(labels[s.status]||fmt(s.status))+(s.station==null?" · состояние станции неизвестно":""):"Нет актуальной связи");
  if(current.online)setText("station",s.station==="idle"?"Станция свободна":"Станция: "+(labels[s.station]||fmt(s.station)));
  $("station-battery").value=s.battery??0;
  if(s.battery==null||!current.online)$("station-battery").removeAttribute("value");
  setText("station-battery-text",current.online&&s.battery!=null?Math.round(s.battery)+"%":"Нет актуального значения");
  // Only a reason why a button is off; an available button needs no caption.
  for(const n of document.querySelectorAll("[data-station-reason]"))n.textContent=current.online&&s.status!=="docked"?"":blockedReason(n.dataset.stationReason)||"";
  $("station-reconcile").hidden=data?.active?.status!=="uncertain";
  $("station-reconcile").disabled=!current.online||s.station!=="idle"||!["idle","docked"].includes(s.status)||loading;
  for(const b of document.querySelectorAll("[data-station-setting]")){
   const dockOnly=b.dataset.dock==="true";
   b.disabled=!can("extra")||(dockOnly&&(s.status!=="docked"||s.station!=="idle"||current.start_pending));
  }
 }
 function operation(r){
  const n=el("div",undefined,"item"),d=el("div");
  d.append(el("strong",(actions[r.action]||r.action)+" · "+(states[r.status]||r.status)),
     el("small",date(r.started)+" · "+date(r.updated)));
  if(r.status==="uncertain")d.append(el("p","Проверьте станцию физически. Автоматического повторения не будет.","station-issue"));
  if(r.status==="ended")d.append(el("small","Наблюдался переход к простою; качество операции не подтверждено."));
  n.append(d);return n;
 }
 function render(d){
  data=d;
  const sig=JSON.stringify([d.active,d.history,d.maintenance_log]);
  if(sig!==lastSignature){
   lastSignature=sig;
   $("station-operation").replaceChildren(...(d.active?[operation(d.active)]:[]));
   $("station-history").replaceChildren(...(d.history.length?d.history.map(operation):[message("Команд пока не было.")]));
   $("station-recent").replaceChildren(...(d.history.length?d.history.slice(0,3).map(operation):[message("Операций пока не было.")]));
   // v0.39: the hero tells at a glance when the station last did each job and what care is due.
   const last=a=>d.history.find(r=>r.action===a),fact=(k,v)=>[el("dt",k),el("dd",v)];
   const due=(d.maintenance||[]).filter(r=>r.overdue).length;
   $("station-facts").replaceChildren(...fact("Опустошение",last("empty")?date(last("empty").started):"Ещё не было"),...fact("Промывка мопов",last("wash")?date(last("wash").started):"Ещё не было"),...fact("Сушка",last("dry")?date(last("dry").started):"Ещё не было"),...fact("Уход руками",due?"Пора: "+due:"Всё в срок"));
   $("station-care-history").replaceChildren(...(d.maintenance_log.length?d.maintenance_log.map(r=>{
    const t=d.maintenance.find(x=>x.task===r.task),n=el("div",undefined,"item");n.append(el("strong",t?.label||r.task),el("small",date(r.at)+(r.note?" · "+r.note:"")));return n
   }):[message("Нет отметок о ручном уходе.")]));
  }
  const cs=JSON.stringify(d.maintenance);
  if(cs!==careSignature){
   careSignature=cs;
   // What is due comes first; never-done items next; the rest by the next due date.
   const order=r=>r.overdue?0:!r.last_done?1:2;
   const rows=[...d.maintenance].sort((a,b)=>order(a)-order(b)||String(a.due_at||"").localeCompare(String(b.due_at||"")));
   $("station-maintenance").replaceChildren(...rows.map(r=>{
    const n=el("div",undefined,"station-maint-row"),title=el("strong",r.label),desc=el("p",r.last_done?"Последний уход: "+date(r.last_done)+" · "+(r.overdue?"срок напоминания наступил":"следующая проверка "+date(r.due_at)):"Ещё не отмечено",r.overdue?"station-issue":"muted");
    const l=el("label","Интервал, дней "),i=el("input");i.type="number";i.min=1;i.max=365;i.step=1;i.required=true;i.value=r.interval_days;l.append(i);
    const note=el("input");note.placeholder="Примечание (необязательно)";note.maxLength=400;note.setAttribute("aria-label",r.label+" — примечание");
    const row=el("div",undefined,"actions");
    let saving=false;
    const save=async done=>{if(saving||!i.reportValidity())return;if(done&&!await ask("Отметить как выполненное: «"+r.label+"»?"))return;saving=true;try{await api(path+"/maintenance/"+r.task,"POST",{interval_days:Number(i.value),done,note:done?note.value:""});careSignature="";await load()}catch(e){notify(e.message,true)}finally{saving=false}};
    const keep=button("Сохранить интервал",()=>save(false));keep.hidden=true;
    // The interval button is only meaningful after the value actually changes, so it appears then.
    i.addEventListener("input",()=>{keep.hidden=String(i.value)===String(r.interval_days)});
    row.append(keep,button("Выполнено",()=>save(true)));
    // The note is optional: a small link opens it instead of nine empty fields on the page.
    note.hidden=true;const addNote=button("Примечание",()=>{note.hidden=false;addNote.hidden=true;note.focus()});addNote.className="link-button";
    row.append(addNote);
    n.classList.toggle("due",!!r.overdue);
    n.append(title,desc,l,note,row);return n
   }));
   // Nine cards are a wall on a phone: show what is due (at least four), the rest on request.
   const cards=[...$("station-maintenance").children],shown=Math.max(4,rows.filter(r=>r.overdue).length),rest=cards.length-shown;
   if(rest>0&&!careExpanded){
    cards.slice(shown).forEach(c=>c.hidden=true);
    const more=button("Показать остальные задачи ("+rest+")",()=>{careExpanded=true;cards.forEach(c=>c.hidden=false);more.remove()});more.id="station-care-more";more.className="link-button care-more";
    $("station-maintenance").append(more);
   }
  }
  update();
 }
 async function load(){
  if(loading||!authenticated||page!=="dock")return;
  bindAt=0;
  loading=true;
  try{const d=await api(path);if(page==="dock")render(d)}catch(e){notify(e.message,true)}finally{loading=false;if(page==="dock")updateControls()}
 }
 async function settings(){
  if(settingsLoading||!authenticated)return;settingsLoading=true;
  try{
   const rows=(await api("/api/controls")).filter(d=>["clean_base","wash_interval","empty_frequency","auto_empty"].includes(d.key));
   const root=$("station-settings");root.replaceChildren(...(rows.length?rows.map(d=>{
    const n=el("div",undefined,"setting-row");n.append(el("span",d.label,"setting-name"));
    if(!d.kind){n.append(el("span","Недоступно","muted"));return n}
    let input;
    if(d.kind==="switch"){input=el("input");input.type="checkbox";input.className="switch";input.setAttribute("role","switch");input.checked=!!d.value;if(d.value==null)input.indeterminate=true}
    else if(d.key==="wash_interval"&&d.kind==="select"){input=el("select");if(d.value==null){const o=el("option","Робот не сообщает");o.value="";o.disabled=true;input.append(o)}washOptions(input,d.options);input.value=d.value??""}
    else if(d.kind==="select"){
     input=el("select");for(const v of d.options){const o=el("option",I18N.option(v));o.value=v;input.append(o)}input.value=String(d.value);
    }else if(d.kind==="number"){input=el("input");input.type="number";input.min=d.min;input.max=d.max;input.step=d.step;input.required=true;input.value=d.value}
    if(input){input.setAttribute("aria-label",d.label);n.append(input)}
    // v0.49: a value takes effect as soon as it is picked or typed (Enter / leaving the field), like
    // the robot settings; only an action («Запустить») is a button.
    const go=async()=>{if(input&&input.type!=="checkbox"&&(!input.reportValidity()||String(input.value)===String(d.value)))return;await send("extra",{control:d.key,value:!input?null:d.kind==="number"?Number(input.value):d.kind==="switch"?input.checked:input.value});await settings()};
    const target=input||button("Запустить",go);
    target.dataset.stationSetting=d.key;target.dataset.dock=String(d.dock_only);
    if(input)input.addEventListener("change",go);else n.append(target);
    return n
   }):[message("Подключение не передаёт настройки станции.")]));
  }catch(e){notify(e.message,true)}finally{settingsLoading=false;update()}
 }
 async function diagnostics(){
  if(diagLoading||!authenticated)return;diagLoading=true;$("station-diagnostics").disabled=true;
  try{const rows=await api(path+"/diagnostics");$("station-sensors").replaceChildren(...(rows.length?rows.map(r=>{
    const n=el("div",undefined,"item"),d=el("div");d.append(el("strong",r.label),el("small",r.source+" · прочитано "+new Date().toLocaleTimeString("ru-RU")));n.append(d,el("strong",r.available?(signals[r.value]||String(r.value))+(r.unit?" "+r.unit:""):"Нет данных"));return n
   }):[message("Уровни воды и мешка видны на самой станции.")]))
  }catch(e){$("station-sensors").replaceChildren(message("Не удалось прочитать датчики. Данные неизвестны."));notify(e.message,true)}finally{diagLoading=false;$("station-diagnostics").disabled=false}
 }
 $("station-refresh").addEventListener("click",async()=>{await refresh();await Promise.all([load(),settings(),diagnostics()])});
 $("station-diagnostics").addEventListener("click",diagnostics);
 $("station-reconcile").addEventListener("click",async()=>{
  const key=data?.active?.key;if(!key||!await ask("Вы физически проверили станцию и робот, а операция больше не выполняется? Это не подтверждает её успешное завершение."))return;
  $("station-reconcile").disabled=true;
  try{await api(path+"/reconcile","POST",{key,inspected:true});await refresh();await load()}catch(e){notify(e.message,true)}finally{update()}
 });
 async function stats(){
  try{
   const r=await api(path+"/analytics");
   const td=t=>el("td",t);
   $("station-stats").replaceChildren(...(r.actions.length?r.actions.map(a=>{const tr=el("tr");const name=td(actions[a.action]||a.action);if(a.repeated_uncertain)name.append(el("small"," · проверьте станцию","station-issue"));tr.append(name,td(String(a.total)),td(String(a.ended)),td(String(a.uncertain+a.rejected)),td(a.median_seconds==null?"—":formatDuration(a.median_seconds)),td(date(a.last)));return tr}):[(()=>{const tr=el("tr"),c=el("td","Операций станции ещё не было.","muted");c.colSpan=6;tr.append(c);return tr})()]));
  }catch(e){$("station-stats").replaceChildren()}
 }
 window.stationCenter={update,load,hasOperation:()=>!!data?.active,active:()=>data?.active,open:async()=>{if(!authenticated)return;await Promise.all([load(),settings(),diagnostics(),stats()])}};
})();
