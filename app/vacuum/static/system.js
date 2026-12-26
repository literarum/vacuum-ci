/* Local navigation and private database exports. No device commands. */
(() => {
"use strict";
const dialog=$("palette-dialog"), query=$("palette-query"), results=$("palette-results");
const aliases={recipes:"уборки рецепт сценарий комнаты порядок проходы мощность вода запустить",plans:"план расписание по времени ушли из дома присутствие неделя автоматизация датчики тихие часы",robot:"проверка возможности паспорт не беспокоить прошивка безопасность",overview:"главная dashboard статус заряд",map:"комнаты уборка карта",mapstudio:"редактировать план мебель стены препятствия 3d измерения площадь сканирование",control:"пульт джойстик ручное управление",dock:"мопы сушка промывка станция",studio:"пресеты команды",composer:"программа этапы проходы",missions:"миссии обследование генеральная",schedule:"календарь автоматизация время",analytics:"графики статистика площадь",history:"журнал события",maintenance:"расходники фильтр щетки",diagnostics:"ошибки состояние json",trials:"диагностика тест всех команд отчёт архив не слушается ошибки робота проверить всё",settings:"конфигурация резервная копия бэкап backup экспорт"};
const entries=[...document.querySelectorAll("#nav a")].map(a=>({hash:a.hash,title:a.querySelector("span").textContent,aliases:aliases[a.hash.slice(1)]||""}));
// Settings sections are found by name too and open on their own tab.
[["view-group","Настройки: вид","тема темная светлая крупный текст анимации интерфейс"],["settings-connection","Настройки: подключение","робот home assistant подключить телефон устройства qr"],
 ["sessions-group","Настройки: вход и безопасность","пароль выйти сеансы ключи хранилище"],["quiet-group","Настройки: тихие часы","ночь тишина не беспокоить"],
 ["settings-backup","Настройки: данные","резервная копия бэкап восстановить автозапуск"],["settings-update","Настройки: обновление","версия github новая выйти завершить"]]
 .forEach(([tab,title,words])=>entries.push({hash:"#settings",tab,title,aliases:words}));
let index=0, filtered=[], previousFocus=null;
function normalize(s){return s.toLowerCase().replaceAll("ё","е").trim()}
function draw(){
 const words=normalize(query.value).split(/\s+/).filter(Boolean);
 filtered=entries.filter(e=>words.every(w=>normalize(e.title+" "+e.aliases).includes(w)));
 index=Math.min(index,Math.max(0,filtered.length-1));
 results.replaceChildren(...filtered.map((e,i)=>{
  const b=el("button",e.title,"palette-option");b.type="button";b.dataset.paletteIndex=String(i);
  b.addEventListener("click",()=>go(i));return b;
 }));
 if(!filtered.length)results.append(el("p","Ничего не найдено","muted"));mark();
}
function mark(scroll=false){[...results.querySelectorAll("button")].forEach((b,i)=>b.classList.toggle("palette-selected",i===index));if(scroll)results.querySelector(".palette-selected")?.scrollIntoView({block:"nearest"})}
function go(i){const e=filtered[i];if(!e)return;dialog.close();if(e.tab)window.settingsTab?.(e.tab,false);location.hash=e.hash}
function open(){
 if(familyDevice()||$("login").open||dialog.open||document.querySelector("dialog[open]")||window.remoteControl?.isActive()||current.drive_active)return;
 previousFocus=document.activeElement;query.value="";index=0;draw();dialog.showModal();query.focus()
}
$("palette-open").addEventListener("click",open);
$("palette-close").addEventListener("click",()=>dialog.close());
dialog.addEventListener("close",()=>previousFocus?.focus());
query.addEventListener("input",()=>{index=0;draw()});
query.addEventListener("keydown",e=>{
 if(e.key==="ArrowDown"||e.key==="ArrowUp"){e.preventDefault();if(filtered.length){index=(index+(e.key==="ArrowDown"?1:-1)+filtered.length)%filtered.length;mark(true)}}
 if(e.key==="Enter"){e.preventDefault();go(index)}
});
document.addEventListener("keydown",e=>{if((e.ctrlKey||e.metaKey)&&e.code==="KeyK"&&!e.repeat){if(!window.remoteControl?.isActive()&&!current.drive_active){e.preventDefault();open()}}});
const names={commands:"Команды",events:"События",observations:"Замеры состояния",schedules:"Расписания",presets:"Избранные уборки",programs:"Программы",maintenance:"Записи обслуживания",plans:"Планы",versions:"Версии карт",missions:"Миссии",station_operations:"Операции станции",station_maintenance:"Отметки ухода за станцией"};
async function summary(){
 const d=await api("/api/system/overview");
 const auto=await api("/api/system/auto-backup");$("auto-backup").checked=auto.enabled;$("auto-backup").disabled=!auto.available;$("auto-backup-info").textContent=auto.available?"Папка "+auto.location+" · последние "+auto.retention+" копий. Только при работающем Vacuum.":"Недоступно для базы в памяти.";
 const rows=[["Версия",d.version],["Адаптер",I18N.provider(d.provider)],["База данных",(d.database_bytes/1048576).toFixed(2)+" МиБ"],...Object.entries(d.counts).map(([k,v])=>[names[k]||k,String(v)])];
 $("system-summary").replaceChildren(...rows.map(([k,v])=>{const n=el("div",undefined,"telemetry-row");n.append(el("span",k),el("strong",v));return n}));
}
async function update(){try{await summary();$("system-status").textContent=""}catch(e){$("system-status").textContent=e.message}}
$("system-refresh").addEventListener("click",update);
$("system-backup").addEventListener("click",async()=>{
 const b=$("system-backup");if(b.disabled)return;b.disabled=true;$("system-status").textContent="Создаётся согласованный снимок SQLite…";
 try{
  const response=await fetch("/api/system/backup",{cache:"no-store",headers:{"X-Vacuum-Client":"1"}});
  if(!response.ok){let detail="";try{detail=(await response.json()).detail}catch{}throw Error(typeof detail==="string"&&detail?I18N.message(detail):"Не удалось создать копию (HTTP "+response.status+")")}
  const blob=await response.blob(),url=URL.createObjectURL(blob),a=el("a");
  const match=/filename="?([a-zA-Z0-9.-]+)"?/.exec(response.headers.get("Content-Disposition")||"");
  a.href=url;a.download=match?.[1]||"vacuum-backup.sqlite3";document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);
  $("system-status").textContent="Снимок готов. Проверьте сохранение файла в браузере.";
 }catch(e){$("system-status").textContent=e.message}finally{b.disabled=false}
});
$("auto-backup").addEventListener("change",async()=>{const c=$("auto-backup"),value=c.checked;c.disabled=true;try{await api("/api/system/auto-backup","POST",{enabled:value});await update()}catch(e){c.checked=!value;c.disabled=false;$("system-status").textContent=e.message}});
$("device-discover").addEventListener("click",async()=>{const b=$("device-discover");b.disabled=true;const out=$("device-results");out.replaceChildren(el("p","Поиск в настроенном источнике…"));try{const d=await api("/api/system/devices");out.replaceChildren(...d.devices.map(x=>{const card=el("div",undefined,"stack");card.append(el("strong",x.name),el("p",x.id+(x.selected?" · активный":x.ambiguous?" · неоднозначное имя":" · доступен в источнике"),"muted"));return card}));if(!d.devices.length)out.append(el("p","Устройства не найдены","muted"))}catch(e){out.replaceChildren(el("p",e.message,"error"))}finally{b.disabled=false}});
const zone=()=>Intl.DateTimeFormat().resolvedOptions().timeZone||"UTC";
const dayNames=["Пн","Вт","Ср","Чт","Пт","Сб","Вс"];
function windowRow(w,n){
 const row=el("div",undefined,"quiet-window");row.dataset.window=String(n);
 const mk=(label,val,cls)=>{const l=el("label",label),i=el("input");i.className="time24 "+cls;i.type="text";i.inputMode="numeric";i.maxLength=5;i.placeholder="ЧЧ:ММ";i.required=true;i.pattern="([01][0-9]|2[0-3]):[0-5][0-9]";i.value=val;i.autocomplete="off";time24(i);l.append(" ",i);return l};
 const days=el("div",undefined,"weekday-picker");days.setAttribute("role","group");days.setAttribute("aria-label","Дни окна "+(n+1));
 dayNames.forEach((d,k)=>{const l=el("label"),c=el("input");c.type="checkbox";c.value=String(k);c.checked=w.weekdays.includes(k);l.append(c," "+d);days.append(l)});
 const del=el("button","Удалить","quiet-remove");del.type="button";del.setAttribute("aria-label","Удалить окно "+(n+1));del.addEventListener("click",()=>{row.remove();if(!$("quiet-windows").children.length)$("quiet-windows").append(windowRow({start:"22:00",end:"08:00",weekdays:[0,1,2,3,4,5,6]},0))});
 const times=el("div",undefined,"input-row");times.append(mk("С",w.start,"q-start"),mk("До",w.end,"q-end"),del);
 row.append(times,days);return row;
}
function renderWindows(ws){$("quiet-windows").replaceChildren(...ws.map(windowRow))}
function quietText(q){
 if(!q.enabled)return "Выключены: расписания и правила работают круглосуточно.";
 if(q.active)return "Сейчас тихие часы: автоматические запуски "+(q.defer?"переносятся":"отложены")+(q.until?" до "+q.until:"")+".";
 return "Тихие часы: "+q.windows.map(w=>w.start===w.end?"весь день":w.start+"–"+w.end).join(", ")+" ("+q.timezone+"). Сейчас не действуют.";
}
async function loadQuiet(){try{const q=await api("/api/quiet-hours");$("quiet-enabled").checked=q.enabled;$("quiet-defer").checked=q.defer;renderWindows(q.windows);$("quiet-status").textContent=quietText(q)}catch(e){$("quiet-status").textContent=e.message}}
$("quiet-add").addEventListener("click",()=>{const box=$("quiet-windows");if(box.children.length>=8)return;box.append(windowRow({start:"13:00",end:"15:00",weekdays:[5,6]},box.children.length));box.lastElementChild.querySelector("input").focus()});
$("quiet-save").addEventListener("click",async()=>{
 const b=$("quiet-save"),windows=[];
 for(const row of $("quiet-windows").children){
  const start=normTime(row.querySelector(".q-start").value),end=normTime(row.querySelector(".q-end").value),weekdays=[...row.querySelectorAll(".weekday-picker input:checked")].map(c=>Number(c.value));
  if(!start||!end){$("quiet-status").textContent="Укажите время в формате ЧЧ:ММ, например 22:00.";row.querySelector(start?".q-end":".q-start").focus();return}
  if(!weekdays.length){$("quiet-status").textContent="Выберите хотя бы один день для каждого окна.";return}
  windows.push({start,end,weekdays});
 }
 b.disabled=true;
 try{const q=await api("/api/quiet-hours","PUT",{enabled:$("quiet-enabled").checked,windows,defer:$("quiet-defer").checked,timezone:zone()});renderWindows(q.windows);$("quiet-status").textContent="Сохранено. "+quietText(q)}
 catch(e){$("quiet-status").textContent=e.message}finally{b.disabled=false}
});
// DEV-05: layered connection check; the first broken link carries the advice.
async function runCheck(){
 const b=$("check-run"),list=$("check-layers");if(b.disabled)return;b.disabled=true;$("check-summary").textContent="Проверяем… обычно до 15 секунд.";
 list.replaceChildren(el("li","Проверка выполняется","wait"));
 try{const r=await api("/api/system/check");
  const word={ok:"Готово",warn:"Внимание",fail:"Ошибка",skip:"Не проверялось"};
  list.replaceChildren(...r.layers.map(x=>{const li=el("li",undefined,x.status),body=el("div");body.append(el("strong",x.title+" — "+word[x.status]),el("span"," "+x.detail));if(typeof x.ms==="number")body.append(el("small"," · "+(x.ms<1000?x.ms+" мс":(x.ms/1000).toFixed(1)+" с"),"latency"));if(x.advice)body.append(el("small",x.advice,"advice"));
   // The fix for a missing or rejected connection is one click away.
   if((["adapter","service"].includes(x.id)&&x.status!=="ok"||x.advice?.includes("«Подключить робота»"))&&window.vacuumSetup){const fix=el("button","Подключить робота","check-fix");fix.type="button";fix.addEventListener("click",()=>window.vacuumSetup.open());body.append(fix)}
   li.append(body);return li}));
  const first=r.layers.find(x=>x.id===r.first_problem);
  // #34: move focus to the first problem so keyboard and screen-reader users land on the advice.
  const bad=r.first_problem&&[...list.children][r.layers.findIndex(x=>x.id===r.first_problem)];
  if(bad){bad.tabIndex=-1;bad.focus({preventScroll:false})}
  $("check-summary").textContent=r.ok?(first?"Связь есть. Есть замечание: "+first.title.toLowerCase()+".":"Всё в порядке: робот на связи."):"Связь прервана на шаге «"+first.title+"». Совет ниже.";
 }catch(e){list.replaceChildren();$("check-summary").textContent=e.message}finally{b.disabled=false}
}
$("check-run").addEventListener("click",runCheck);
$("banner-check").addEventListener("click",()=>{if(location.hash!=="#diagnostics")location.hash="#diagnostics";setTimeout(runCheck,50)});
window.connectionCheck={run:runCheck,history:loadUptime};
// #24/#25: connection history and the redacted support report.
const dur=s=>s<90?Math.round(s)+" с":s<5400?Math.round(s/60)+" мин":(s/3600).toFixed(1)+" ч";
const when=t=>t?new Date(t+(t.endsWith("Z")?"":"Z")).toLocaleString("ru-RU",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"}):"";
async function loadUptime(){
 const box=$("uptime"),list=$("outages");
 try{const u=await api("/api/system/uptime");
  const cell=(label,x)=>{const d=el("div");d.append(el("span",label,"muted"),el("strong",x.percent==null?"мало данных":x.percent+"% на связи"),el("small",x.percent==null?"Vacuum наблюдал "+dur(x.observed_seconds):"обрывов: "+x.disconnects+" · без связи "+dur(x.offline_seconds)+(x.coverage<0.9?" · наблюдение "+Math.round(x.coverage*100)+"%":""),"muted"));return d};
  box.replaceChildren(cell("За 24 часа",u.day),cell("За 7 дней",u.week));
  list.replaceChildren(...u.outages.slice(0,5).map(o=>el("li","Нет связи: "+when(o.from)+" — "+(o.to?when(o.to):"до сих пор"))));
 }catch(e){box.replaceChildren(el("p",e.message,"muted"))}
}
$("report-download").addEventListener("click",async()=>{const b=$("report-download");b.disabled=true;b.textContent="Готовим отчёт…";
 try{const r=await fetch("/api/system/report",{credentials:"same-origin"});if(!r.ok)throw new Error(I18N.message("Report unavailable"));
  const blob=await r.blob(),name=(r.headers.get("content-disposition")||"").match(/filename="([^"]+)"/)?.[1]||"vacuum-report.json";
  const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1000);notify("Отчёт сохранён: "+name)}
 catch(e){notify(e.message,true)}finally{b.disabled=false;b.textContent="Скачать отчёт для поддержки"}});
// #28: active sessions.
async function loadSessions(){
 const list=$("sessions-list");
 try{const d=await api("/api/sessions");const shown=d.password||d.network;$("sessions-box").hidden=!shown;if(!shown)return;
  list.replaceChildren(...d.sessions.map(x=>{const li=el("li"),info=el("div");
   info.append(el("strong",x.browser+(x.current?" · этот браузер":"")+(x.role==="home"?" · только уборка":"")),el("small",(x.address||"адрес неизвестен")+" · вход "+(x.created?new Date(x.created*1000).toLocaleString("ru-RU",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"}):"—")+" · активность "+(x.seen?new Date(x.seen*1000).toLocaleTimeString("ru-RU",{hour:"2-digit",minute:"2-digit"}):"—"),"muted"));
   const b=el("button",x.current?"Выйти":"Завершить");b.type="button";b.setAttribute("aria-label",(x.current?"Выйти в этом браузере":"Завершить сеанс "+x.browser));
   b.addEventListener("click",async()=>{b.disabled=true;try{const r=await api("/api/sessions/revoke","POST",{id:x.id});if(r.current_ended){location.reload();return}$("sessions-status").textContent="Сеанс завершён.";await loadSessions()}catch(e){$("sessions-status").textContent=e.message;b.disabled=false}});
   li.append(info,b);return li}));
  $("sessions-others").disabled=d.sessions.length<2;
 }catch(e){$("sessions-status").textContent=e.message}
}
$("sessions-refresh").addEventListener("click",loadSessions);
$("sessions-others").addEventListener("click",async()=>{if(!await ask("Завершить все сеансы, кроме этого браузера?"))return;try{const r=await api("/api/sessions/revoke","POST",{others:true});$("sessions-status").textContent="Завершено сеансов: "+r.ended+".";await loadSessions()}catch(e){$("sessions-status").textContent=e.message}});
// #30: secrets in the OS keychain (only on this computer).
async function loadSecretStore(){
 try{const d=await api("/api/setup/secret-store");$("secret-group").hidden=false;const c=$("secret-keyring");c.checked=d.store==="keyring";c.disabled=!d.available&&d.store!=="keyring";
  $("secret-status").textContent=d.store==="keyring"?"Сейчас: хранилище паролей системы.":d.available?"Сейчас: файл .env.":"Сейчас: файл .env. Чтобы включить, установите компонент: python install_optional.py keyring (при остановленном Vacuum)."}
 catch{$("secret-group").hidden=true}   // not on this computer, or setup disabled
}
$("secret-keyring").addEventListener("change",async()=>{const c=$("secret-keyring"),v=c.checked;c.disabled=true;try{await api("/api/setup/secret-store","POST",{keyring:v});await loadSecretStore()}catch(e){c.checked=!v;$("secret-status").textContent=e.message;c.disabled=false}});
// #49: restore a backup (this computer only); #50: start with the computer.
$("restore-file").addEventListener("change",()=>{$("restore-run").disabled=!$("restore-file").files.length;$("restore-status").textContent=""});
$("restore-run").addEventListener("click",async()=>{
 const f=$("restore-file").files[0],b=$("restore-run");if(!f)return;
 if(!await ask("Переключиться на копию «"+f.name+"»? Текущая база останется без изменений, расписания и правила в копии будут выключены."))return;
 b.disabled=true;$("restore-status").textContent="Проверяем копию…";
 try{const r=await fetch("/api/system/restore",{method:"POST",credentials:"same-origin",headers:{"X-Vacuum-Client":"1","Content-Type":"application/octet-stream"},body:f});
  const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(I18N.message(d.detail||"Restore failed"));
  $("restore-status").textContent="Готово: работаем с копией "+d.database+". Прежняя база: "+d.previous+(d.remembered?".":" (не удалось запомнить выбор в .env — после перезапуска откроется прежняя база).");
  notify("Копия восстановлена. Проверьте расписания и правила — они выключены.");setTimeout(()=>location.reload(),2500)}
 catch(e){$("restore-status").textContent=e.message;b.disabled=false}
});
async function loadLocalOps(){
 try{const a=await api("/api/system/autostart");$("restore-box").hidden=false;$("autostart-box").hidden=false;const c=$("autostart");c.checked=a.enabled;c.disabled=!a.available;
  $("autostart-status").textContent=a.available?(a.enabled?"Включено. Сервер и робот сами не запускаются — открывается только центр запуска.":"Выключено.")+(a.tray?" Значок в трее доступен из центра запуска.":""):a.reason}
 catch{$("restore-box").hidden=true;$("autostart-box").hidden=true}   // only on this computer
}
$("autostart").addEventListener("change",async()=>{const c=$("autostart"),v=c.checked;c.disabled=true;try{await api("/api/system/autostart","POST",{enabled:v});await loadLocalOps()}catch(e){c.checked=!v;$("autostart-status").textContent=e.message;c.disabled=false}});
// Built-in Home Assistant (v0.26): status, its own sign-in, restart. Only on this computer.
async function loadLocalHa(){
 const card=$("local-ha-card");
 let st;try{st=await api("/api/setup/local-ha")}catch{card.hidden=true;return}
 card.hidden=!st.managed;if(!st.managed)return;
 const text={running:"Работает в фоне"+(st.since?" с "+new Date(st.since*1000).toLocaleString("ru-RU",{hour:"2-digit",minute:"2-digit",day:"numeric",month:"short"}):"")+". Запускается и выключается вместе с Vacuum.",
  installing:"Устанавливается в фоне. "+(st.detail||""),starting:"Запускается в фоне. "+(st.detail||""),
  error:"Не запустился: "+(st.error||"причина неизвестна"),stopped:"Остановлен.",off:"Ещё не запущен."}[st.state]||st.state;
 $("local-ha-state").textContent=text+" Версия "+st.version+({docker:" · в Docker",wsl:" · в WSL"}[st.engine]||"")+".";
 renderProgress($("local-ha-progress"),st);
 if(["installing","starting"].includes(st.state)){clearTimeout(loadLocalHa.t);loadLocalHa.t=setTimeout(()=>{if(!$("settings").hidden)loadLocalHa()},2000)}
 $("local-ha-open").hidden=st.state!=="running";if(st.url)$("local-ha-open").href=st.url;
 $("local-ha-restart").disabled=["installing","starting"].includes(st.state);
}
$("local-ha-login").addEventListener("click",async()=>{
 const p=$("local-ha-cred");
 if(!p.hidden){p.hidden=true;$("local-ha-login").textContent="Показать вход";return}
 try{const r=await api("/api/setup/local-ha/login");p.replaceChildren("Логин: ",el("code",r.username)," · пароль: ",el("code",r.password||"не задан"));p.hidden=false;$("local-ha-login").textContent="Скрыть вход"}
 catch(e){notify(e.message,true)}
});
$("local-ha-restart").addEventListener("click",async()=>{
 const b=$("local-ha-restart");b.disabled=true;
 try{await api("/api/setup/local-ha/start","POST",{});notify("Home Assistant запускается");setTimeout(loadLocalHa,1500)}catch(e){notify(e.message,true);b.disabled=false}
});
// «Завершить работу и выйти»: quit.js (v0.34.1) handles every [data-quit] button.
window.systemCenter={open:async()=>{await update();await loadQuiet();await loadSessions();await loadSecretStore();await loadLocalOps();await loadLocalHa()}};
if(page==="settings"&&authenticated)window.systemCenter.open();
})();
// Settings (v0.36.0): one section at a time, like the system settings of an OS. The tabs keep
// their place between visits; #settings/quiet style links open a section directly.
(()=>{
 const tabs=[...document.querySelectorAll(".settings-tabs [data-jump]")],KEY="vacuum.settings.tab";
 const show=(id,focus)=>{
  const t=tabs.find(b=>b.dataset.jump===id)||tabs[0];
  for(const b of tabs){const on=b===t;b.setAttribute("aria-current",on?"true":"false");document.getElementById(b.dataset.jump).hidden=!on}
  try{localStorage.setItem(KEY,t.dataset.jump)}catch{}
  if(focus)document.getElementById(t.dataset.jump).focus({preventScroll:true});
 };
 tabs.forEach(b=>b.addEventListener("click",()=>show(b.dataset.jump,true)));
 window.settingsTab=show;
 let saved=null;try{saved=localStorage.getItem(KEY)}catch{}
 show(saved||"view-group",false);
})();
