/* Deterministic workspace; no external AI services or model calls. */
(()=>{
"use strict";
const nav=[...document.querySelectorAll("#nav a")].map(a=>({id:a.hash.slice(1),name:a.querySelector("span").textContent}));
// Suggested shortcuts follow the menu: everyday sections in the short menu, power tools in the full one.
const defaults=()=>prefs.mode==="simple"?["map","plans","dock","history"]:["map","missions","mapstudio","automation"];
const readPrefs=()=>{try{const x=JSON.parse(stored("vacuum-workspace")||"{}");return x&&typeof x==="object"?x:{}}catch{return {}}};
let editing=null;
// A first visit starts with the short menu; people who already used Vacuum keep what they had.
let prefs=stored("vacuum-workspace")===null?{mode:"simple"}:readPrefs(), notificationRows=[], timerBusy=false, last=0, ruleFingerprint="";
const pins=()=>Array.isArray(prefs.pins)?prefs.pins.filter(x=>nav.some(n=>n.id===x)).slice(0,8):defaults();
function save(){storePref("vacuum-workspace",JSON.stringify(prefs));apply();window.experience?.navigate()}
function apply(){
 document.documentElement.classList.toggle("workspace-large",!!prefs.large);
 document.documentElement.classList.toggle("workspace-motion",!!prefs.motion);
 document.documentElement.classList.toggle("workspace-simple",prefs.mode==="simple");
 $("workspace-mode").value=prefs.mode==="simple"?"simple":"expert";
 $("nav-more").textContent=prefs.mode==="simple"?"Показать все разделы":"Только основные разделы";
 $("workspace-large").checked=!!prefs.large;$("workspace-motion").checked=!!prefs.motion;$("workspace-restore").checked=!!prefs.restore;
 $("workspace-links").replaceChildren(...pins().map(id=>{const a=el("a",nav.find(n=>n.id===id).name);a.href="#"+id;return a}));
 if(!pins().length)$("workspace-links").append(el("p","Закрепите нужные разделы","muted"));
}
for(const [id,key] of [["workspace-large","large"],["workspace-motion","motion"],["workspace-restore","restore"]])$(id).addEventListener("change",()=>{prefs[key]=$(id).checked;save()});
$("workspace-mode").addEventListener("change",()=>{prefs.mode=$("workspace-mode").value;save()});
$("nav-more").addEventListener("click",()=>{prefs.mode=prefs.mode==="simple"?"expert":"simple";save();$("nav-more").focus()});
$("workspace-edit").addEventListener("click",()=>{const root=$("workspace-options");root.replaceChildren(...nav.map(n=>{const l=el("label",undefined,"room-check"),c=el("input");c.type="checkbox";c.checked=pins().includes(n.id);c.addEventListener("change",()=>{if(c.checked&&pins().length>=8){c.checked=false;$("workspace-hint").textContent="Уже закреплено 8 разделов — снимите один, чтобы выбрать другой.";return}$("workspace-hint").textContent="Можно закрепить до 8 разделов.";prefs.pins=c.checked?[...pins(),n.id]:pins().filter(x=>x!==n.id);save()});l.append(c,el("span",n.name));return l}));$("workspace-dialog").showModal()});
$("workspace-done").addEventListener("click",()=>$("workspace-dialog").close());
const eventName=r=>I18N.eventTitle(r.kind), eventDetail=r=>I18N.eventText(r.kind,r.data,labels);
function readId(){return Number(stored("vacuum-notice-"+(current.provider||"unknown")))||0}
function nativeEnabled(){return !!prefs.native&&"Notification" in window&&Notification.permission==="granted"}
function nativeButton(){const b=$("notification-native");b.disabled=!("Notification" in window);b.setAttribute("aria-pressed",String(nativeEnabled()));b.textContent=nativeEnabled()?"Системные уведомления включены":"Включить системные уведомления"}
function nativeEvents(rows,provider){
 if(!nativeEnabled())return;
 const key="vacuum-native-"+provider,raw=stored(key),lastId=raw===null||raw===undefined||raw===""?null:Number(raw);
 if(!rows.length)return;
 const maxId=Math.max(...rows.map(r=>r.id));
 if(lastId===null||!Number.isFinite(lastId)||lastId>maxId){storePref(key,String(maxId));return}
 const fresh=rows.filter(r=>r.id>lastId&&["state","connection","workflow","automation","schedule","plan","cleaning_job"].includes(r.kind));
 storePref(key,String(maxId));
 if(!fresh.length)return;
 // One aggregated notification, no map/credentials/room details in lock-screen preview.
 try{const n=new Notification("Vacuum",{body:fresh.length+" новых событий. Откройте центр событий.",tag:"vacuum-events"});n.onclick=()=>{window.focus();n.close()}}catch{}
}
$("notification-native").addEventListener("click",async()=>{
 if(nativeEnabled()){prefs.native=false;save();nativeButton();return}
 if(!("Notification" in window))return;
 try{if(await Notification.requestPermission()==="granted"){prefs.native=true;const k="vacuum-native-"+(current.provider||"unknown");if(notificationRows.length)storePref(k,String(Math.max(...notificationRows.map(r=>r.id))));save()}else{prefs.native=false;save()}}catch{}nativeButton();
});
function renderNotices(){nativeButton();
 const count=notificationRows.filter(r=>r.id>readId()).length;
 $("notification-count").textContent=count?String(count):"";$("notification-open").setAttribute("aria-label",count?`События ${count} — непрочитанные уведомления`:"События: центр уведомлений");
 $("notification-list").replaceChildren(...notificationRows.map(r=>item((r.id>readId()?"• ":"")+eventName(r),date(r.at)+" · "+eventDetail(r))));
 if(!notificationRows.length)$("notification-list").append(el("p","Пока нет событий","muted"))
}
async function update(){
 if(!authenticated||familyDevice()||!current.provider||timerBusy||(document.hidden&&!nativeEnabled()))return;timerBusy=true;
 try{const provider=current.provider;const rows=await api("/api/automation/notifications");if(provider!==current.provider||!authenticated)return;notificationRows=rows;nativeEvents(rows,provider);renderNotices();if(page==="overview"){const a=await api("/api/automation/advice");$("workspace-advice").replaceChildren(...(a.items.length?a.items.map(r=>{const a=el("a","Открыть");a.href="#"+r.page;return item(r.title,r.detail,a)}):[el("p","Сейчас всё в порядке: советов нет.","muted")]))}}catch(e){if($("notification-dialog").open)$("notification-list").replaceChildren(el("p",e.message,"muted"))}finally{timerBusy=false}
}
$("notification-open").addEventListener("click",()=>{if(!authenticated||document.querySelector("dialog[open]")||current.drive_active||window.remoteControl?.isActive())return;$("notification-dialog").showModal();update()});
$("notification-close").addEventListener("click",()=>$("notification-dialog").close());
$("notification-refresh").addEventListener("click",update);
$("notification-read").addEventListener("click",()=>{if(notificationRows.length)storePref("vacuum-notice-"+current.provider,String(Math.max(...notificationRows.map(r=>r.id))));renderNotices()});
function ruleSpec(){return {name:$("rule-name").value.trim()||"Правило на "+$("rule-time").value,at:$("rule-time").value,timezone:$("rule-zone").value,weekdays:[...$("rule-days").querySelectorAll("input:checked")].map(x=>Number(x.value)),min_battery:Number($("rule-battery").value),condition:$("rule-condition").value,action:$("rule-action").value,enabled:false}}
const feedback=t=>$("rule-feedback").textContent=t;
async function loadRules(){
 if(!authenticated||page!=="automation")return;
 try{const data=await api("/api/automation/rules");const signature=JSON.stringify(data);if(signature===ruleFingerprint)return;ruleFingerprint=signature;$("rule-list").replaceChildren(...data.rules.map(r=>{const controls=el("div",undefined,"actions"),b=el("button",r.enabled?"Выключить":"Включить"),del=el("button","Удалить","danger"),edit=el("button","Изменить"),dup=el("button","Копировать");b.type=del.type=edit.type=dup.type="button";edit.addEventListener("click",()=>beginEdit(r));dup.addEventListener("click",async()=>{dup.disabled=true;try{await api("/api/automation/rules/"+r.id+"/duplicate","POST",{});feedback("Копия сохранена выключенной.");await loadRules()}catch(e){feedback(e.message)}finally{dup.disabled=false}});b.addEventListener("click",async()=>{if(!r.enabled&&r.action==="start"&&!await ask("Разрешить автоматический запуск робота по этому правилу?"))return;b.disabled=true;try{await api("/api/automation/rules/"+r.id,"PATCH",{enabled:!r.enabled});await loadRules()}catch(e){feedback(e.message)}finally{b.disabled=false}});del.addEventListener("click",async()=>{if(!await ask("Удалить правило «"+r.name+"»? История выполнений сохранится."))return;try{await api("/api/automation/rules/"+r.id,"DELETE");await loadRules()}catch(e){feedback(e.message)}});controls.append(b,edit,dup,del);return item(r.name,`${r.enabled?"Включено":"Выключено"} · ${r.at} ${r.timezone} · заряд ≥ ${r.min_battery}% · ${r.action==="start"?"Запуск":"Уведомление"}`,controls)}));if(!data.rules.length)$("rule-list").append(el("p","Правил пока нет — создайте первое выше.","muted"));$("rule-runs").replaceChildren(...data.runs.map(r=>item((data.rules.find(x=>x.id===r.rule_id)?.name||"Удалённое правило")+" · "+I18N.message(r.result),date(r.at))));if(!data.runs.length)$("rule-runs").append(el("p","Правила ещё не срабатывали.","muted"))}catch(e){feedback(e.message)}
}
function beginEdit(r){
 editing={id:r.id,revision:r.revision};for(const [id,key] of [["rule-name","name"],["rule-time","at"],["rule-zone","timezone"],["rule-battery","min_battery"],["rule-condition","condition"],["rule-action","action"]])$(id).value=r[key];
 for(const box of $("rule-days").querySelectorAll("input"))box.checked=r.weekdays.includes(Number(box.value));
 $("rule-save").textContent="Сохранить изменения";$("rule-cancel-edit").hidden=false;$("rule-edit-note").hidden=false;$("rule-edit-note").textContent="После сохранения правило будет выключено. История запусков сохраняется.";$("rule-upcoming").replaceChildren();$("rule-name").focus();$("rule-form").scrollIntoView({block:"start"});
}
function endEdit(){editing=null;$("rule-save").textContent="Сохранить правило";$("rule-cancel-edit").hidden=true;$("rule-edit-note").hidden=true;$("rule-upcoming").replaceChildren()}
$("rule-cancel-edit").addEventListener("click",()=>{endEdit();$("rule-form").reset();$("rule-zone").value=Intl.DateTimeFormat().resolvedOptions().timeZone||"UTC";feedback("Редактирование отменено")});
$("rule-form").addEventListener("input",()=>$("rule-upcoming").replaceChildren());
$("rule-form").addEventListener("submit",async e=>{e.preventDefault();const b=e.currentTarget.querySelector("button[type=submit]");b.disabled=true;try{if(editing)await api("/api/automation/rules/"+editing.id,"PUT",{rule:ruleSpec(),revision:editing.revision});else await api("/api/automation/rules","POST",ruleSpec());endEdit();feedback("Правило сохранено выключенным.");await loadRules()}catch(e){feedback(e.message)}finally{b.disabled=false}});
$("rule-preview").addEventListener("click",async()=>{if(!$("rule-form").reportValidity())return;try{const spec=ruleSpec();const r=await api("/api/automation/preview","POST",spec);if(JSON.stringify(spec)!==JSON.stringify(ruleSpec()))return;feedback(r.blockers.length?r.blockers.join(" · "):"Сейчас условия выполнены. Команда не отправлена.");$("rule-upcoming").replaceChildren(el("strong","Следующие возможные запуски (если правило включено)"),...r.upcoming.map(x=>el("p",x.local+" · UTC "+x.utc,"muted")))}catch(e){feedback(e.message)}});
$("rule-zone").value=Intl.DateTimeFormat().resolvedOptions().timeZone||"UTC";
window.addEventListener("hashchange",()=>{if(prefs.restore){prefs.last=location.hash.slice(1);storePref("vacuum-workspace",JSON.stringify(prefs))}loadRules()});
if(!location.hash&&prefs.restore&&nav.some(n=>n.id===prefs.last))location.hash=prefs.last;
setInterval(()=>{update();if(page==="automation"&&authenticated&&Date.now()-last>15000){last=Date.now();loadRules()}},15000);
window.workspaceCenter={open:loadRules,update};apply();nativeButton();update();
})();
