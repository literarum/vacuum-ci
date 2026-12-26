 "use strict";
const $=id=>document.getElementById(id);
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n};
// Progress of the built-in Home Assistant (download, install, first start): a real bar with a
// percentage; without a number yet it pulses instead of pretending.
function renderProgress(box,st){
 const busy=st&&["installing","starting"].includes(st.state),pct=typeof st?.progress==="number"?Math.max(0,Math.min(100,st.progress)):null;
 box.hidden=!busy;if(!busy)return;
 let bar=box.querySelector(".progress-fill");
 if(!bar){box.className="progress";box.setAttribute("role","progressbar");box.setAttribute("aria-valuemin","0");box.setAttribute("aria-valuemax","100");
  const track=el("div",undefined,"progress-track");bar=el("span",undefined,"progress-fill");track.append(bar);
  const meta=el("div",undefined,"progress-meta");meta.append(el("span","","progress-label"),el("span","","progress-pct"));box.append(track,meta)}
 const label=(st.step_text||"Готовим Home Assistant")+"…";
 box.setAttribute("aria-label",label);box.querySelector(".progress-label").textContent=label;
 box.classList.toggle("indeterminate",pct===null);
 if(pct===null){box.removeAttribute("aria-valuenow");bar.style.width="";box.querySelector(".progress-pct").textContent=""}
 else{box.setAttribute("aria-valuenow",String(pct));bar.style.width=pct+"%";box.querySelector(".progress-pct").textContent=pct+" %"}
}
const fmt=v=>v==null?"—":String(v);
const date=v=>v?new Date(v).toLocaleString("ru-RU"):"—";
const labels={goEmptying:"К опустошению",goWashing:"К промывке",goDrying:"К сушке",goSelfCleaning:"К самоочистке",spinDrying:"Отжим",dewatering:"Слив воды",docked:"На станции",idle:"Ожидание",cleaning:"Уборка",paused:"Пауза",returning:"Возврат",mapping:"Картография",moving:"Ручное движение",selfCleaning:"Самоочистка",unavailable:"Недоступен",unknown:"Нет данных",emptying:"Опустошение",washing:"Промывка",drying:"Сушка",goCharging:"Возврат",error:"Ошибка",servicing:"На станции по ходу уборки"};
let current={state:{},capabilities:{},online:false},mapData={rooms:[]},selected=new Set(),historyData={commands:[],events:[],telemetry:[]},busy=false,pendingIntent=null,refreshing=false,mapLoading=false,page="overview",authenticated=false;
let mapRevision=null,lastMapImage=0,lastHistoryLoad=0,historyFingerprint="";
let noticePage="", commandGeneration=0;
function notify(text,err=false){const n=$("notice");noticePage=page;if(n.textContent===text&&n.classList.contains("error")===err)return;n.textContent=text;n.classList.toggle("error",err);n.tabIndex=text?0:-1;window.experience?.notice(text,err)}
async function api(path,method="GET",body,signal){
 const options={method,headers:{"X-Vacuum-Client":"1"},cache:"no-store"};
 if(body!==undefined){options.headers["Content-Type"]="application/json";options.body=JSON.stringify(body)}
 // Only reads get a client-side timeout. Mutations are never automatically retried.
 const controller=method==="GET"?new AbortController():null;
 const timer=controller?setTimeout(()=>controller.abort(),path==="/api/state"?10000:30000):null;
 if(controller)options.signal=controller.signal;
 else if(signal)options.signal=signal;
 let r;try{r=await fetch(path,options)}catch{const e=Error(method==="GET"?"Нет связи с приложением или превышено время ожидания. Проверьте, запущен ли Vacuum.":"Связь прервана. Результат команды неизвестен — проверьте состояние перед повтором.");e.transport=true;throw e}finally{if(timer)clearTimeout(timer)}
 if(r.status===401&&path!=="/api/login"&&path!=="/api/pair"){authenticated=false;current.online=false;updateControls();window.experience?.update();if(!$("login").open)$("login").showModal();throw Error("Сеанс закончился. Войдите снова.")}
 let d;try{d=await r.json()}catch{throw Error(r.ok?"Сервер вернул неверный формат":"Сервер ответил ошибкой (HTTP "+r.status+"). Перезапустите Vacuum.")}
 if(!r.ok){const detail=typeof d.detail==="string"?d.detail:Array.isArray(d.detail)?d.detail.slice(0,3).map(I18N.validation).join("; "):typeof d.detail?.message==="string"?d.detail.message:"Запрос отклонён";
  const e=Error(I18N.message(detail));e.status=r.status;if(d.detail?.code)e.code=d.detail.code;throw e}
 return d;
}
function supported(action){
 return ["declared","verified","simulated","experimental"].includes(current.capabilities[action]);
}
// The same rule as station.busy(): drying lasts for hours, so a new clean interrupts it instead of waiting.
function isDrying(){return ["drying","spinDrying"].includes(current.state?.station)}
function stationBusy(){return ![null,undefined,"idle"].includes(current.state?.station)&&!isDrying()}
function blockedReason(action,fromRemote=false){
 const st=current.state.status;
 if(!authenticated)return "Войдите в приложение";
 if(!current.online)return "Нет свежих данных от робота";
 if(busy?.action==="stop")return "Ждём ответа на команду остановки";
 if(busy&&action!=="stop")return "Дождитесь ответа на предыдущую команду";
 if(action!=="stop"&&window.remoteControl?.releaseState())return "Проверьте завершение ручного управления на пульте";
 if(!supported(action))return "Функция недоступна в текущем адаптере";
 if((current.drive_active||window.remoteControl?.isActive())&&!["stop","dock"].includes(action))return "Активно ручное управление";
 if(!current.start_pending&&current.confirming_action===action&&action!=="stop")return "Дождитесь ответа робота";
 if((current.station_pending||(page==="dock"&&window.stationCenter?.hasOperation()))&&!["stop","locate"].includes(action))return "Дождитесь, пока станция закончит";
 if(current.workflow_active&&!["stop","dock","pause","resume"].includes(action))return "Выполняется программа уборки";
 if(["start","rooms","spot"].includes(action)){
  if(current.start_pending)return "Дождитесь подтверждения запуска. Повтор пока заблокирован.";
  if(!["idle","docked"].includes(st))return "Робот уже занят";
  if(stationBusy())return "Док-станция занята";
 }
 if(action==="cancel_dock"&&st!=="returning")return "Робот не возвращается на станцию";
 // v0.47: «Стоп» for a robot at rest with nothing running only looked like a working button.
 if(action==="stop"&&!fromRemote&&!window.remoteControl?.releaseState()&&["idle","docked"].includes(st)&&[null,undefined,"idle"].includes(current.state.station)&&!current.drive_active&&!window.remoteControl?.isActive()&&!current.here?.active&&!current.explore?.active&&!current.workflow_active&&!current.start_pending)return "Робот стоит — останавливать нечего";
 if(action==="dock"&&st==="docked")return "Робот уже на станции";
 if(action==="pause"&&st==="servicing")return "Робот на станции по ходу уборки. Прервать её можно кнопкой «Стоп».";
 if(action==="pause"&&st!=="cleaning")return "Нет активной уборки";
 if(action==="resume"&&st!=="paused")return "Уборка не на паузе";
 if(["wash","dry","empty"].includes(action)&&(st!=="docked"||stationBusy()||action==="dry"&&isDrying()||current.start_pending))return action==="dry"&&isDrying()?"Мопы уже сохнут":"Робот должен быть на свободной станции";   // v0.48: null = the station reports no state (T30C)
 return "";
}
function can(action){return !blockedReason(action)}
// v0.49: Apple-style alert instead of the browser's «OK / Отмена». Only for actions that cannot be
// undone (deleting, updating, taking over a running mission); starting a clean never asks, «Стоп»
// is always one tap away. The button names the action; «Отмена» is the default and Esc cancels.
const VERBS=/^(Удалить|Обновить|Вернуть|Завершить|Переключиться|Заменить|Отметить|Установить|Восстановить|Добавить|Разрешить|Отключить|Сбросить|Выйти|Очистить)/;
function ask(text,{yes,danger,info}={}){
 if(typeof window.__vacuumAsk==="function")return Promise.resolve(!!window.__vacuumAsk(text));   // browser tests
 const verb=yes||(String(text).match(VERBS)||[])[1]||"Продолжить";
 const harmful=danger??/^(Удалить|Завершить|Сбросить|Очистить)/.test(verb);
 return new Promise(resolve=>{
  const d=$("ask-dialog"),y=$("ask-yes"),n=$("ask-no");
  $("ask-text").textContent=String(text);y.textContent=verb;y.className=harmful?"danger":"primary";n.hidden=!!info;
  const done=v=>{d.close();resolve(v)};
  y.onclick=()=>done(true);n.onclick=()=>done(false);d.oncancel=e=>{e.preventDefault();done(false)};
  d.showModal();if(info)y.focus();else n.focus();
 });
}
window.ask=ask;
// v0.47: the top bar keeps the everyday buttons on every page; only the ones that make sense now are shown.
function updateQuickbar(){
 const bar=$("quickbar");if(!bar)return;
 const s=current.state||{},st=s.status,none=!authenticated||current.provider==="none"||!current.provider;
 bar.hidden=none;if(none)return;
 const releasing=current.online&&window.remoteControl?.releaseState();
 const manual=!!(releasing||current.drive_active||window.remoteControl?.isActive()),busyMission=!!(current.here?.active||current.explore?.active||current.workflow_active);
 const show={cleaning:st==="cleaning",paused:st==="paused",returning:st==="returning",docked:st==="docked",any:true,
  moving:["cleaning","paused","returning","servicing"].includes(st)||manual||busyMission||current.start_pending,away:st!=="docked"&&st!=="returning"};
 // v0.48: «experimental» counts (on a T30C cancel-return and the station are), and the dock page
 // already has the station buttons, so they are not shown twice there.
 const stopping=busy?.action==="stop"&&current.online;
 const onDock=(location.hash||"").startsWith("#dock");
 for(const b of bar.querySelectorAll("[data-qb]"))b.hidden=stopping||(releasing&&b.dataset.action!=="stop")||!show[b.dataset.qb]||(b.dataset.qb!=="any"&&!["declared","verified","simulated","experimental"].includes(current.capabilities?.[b.dataset.action]))||(onDock&&["empty","wash","dry"].includes(b.dataset.action));
 for(const g of bar.querySelectorAll(".qb-group"))g.hidden=![...g.children].some(b=>!b.hidden);
 bar.classList.toggle("offline",!current.online);
 if(stopping){
  $("qb-text").textContent="Ждём подтверждения остановки";
  bar.scrollLeft=0;
  return;
 }
 if(releasing){
  $("qb-text").textContent=releasing==="unknown"?"Проверьте пульт":"Завершаем сеанс…";
  bar.scrollLeft=0;
  return;
 }
 $("qb-text").textContent=!current.online?"Нет связи":(labels[st]||fmt(st))+(s.battery==null?"":" · "+Math.round(s.battery)+"%")+(st==="docked"&&s.station&&s.station!=="idle"?" · станция: "+(labels[s.station]||fmt(s.station)).toLowerCase():"");
}
// Keep temporary notices below the sticky controls, including a wrapped toolbar.
if(window.ResizeObserver){
 const toolbar=$("quickbar");
 new ResizeObserver(()=>requestAnimationFrame(()=>{
  const top=parseFloat(getComputedStyle(toolbar).top)||0;
  $("notice").style.top=(toolbar.hidden?top+10:top+toolbar.offsetHeight+6)+"px";
 })).observe(toolbar);
}
function renderRobotReply(){
 const box=$("robot-reply"),action=current.confirming_action;
 const pending=!!current.start_pending;
 if(authenticated&&busy?.action==="stop"&&current.online){
  box.hidden=false;
  setText("robot-reply-title","Ждём подтверждения остановки");
  setText("robot-reply-hint","Если робот продолжает движение, остановите его кнопкой на корпусе.");
  setText("start-wait","");
  box.classList.remove("check-needed");
  $("reply-help").hidden=true;
  return;
 }
 box.hidden=!authenticated||(!pending&&!action&&busy?.action!=="stop");
 if(box.hidden)return;
 const expected={cancel_dock:"отмены возврата",stop:"остановки",dock:"возврата на станцию",pause:"паузы",resume:"продолжения уборки"};
 const title=!current.online?"Связь с роботом потеряна":action?"Ждём подтверждения "+(expected[action]||"начала уборки"):"Запуск не подтверждён";
 const hint=!current.online?"Не повторяйте команду. Если нужно остановить робота, нажмите кнопку на самом устройстве.":
  action==="stop"?"Проверьте, прекратил ли робот движение. Если он продолжает ехать, остановите его кнопкой на корпусе.":
  action?"Команду отправили. Ожидаем изменения состояния робота.":
  "Проверьте, начал ли робот уборку. Если он не отвечает, откройте диагностику.";
 setText("robot-reply-title",title);
 setText("robot-reply-hint",hint);
 setText("start-wait",pending?"Повторный запуск заблокирован ещё на "+current.start_wait_seconds+" сек.":"");
 box.classList.toggle("check-needed",!current.online||!action);
 $("reply-help").hidden=!!action&&current.online;
}
function updateControls(){
 renderRobotReply();
 document.querySelectorAll("[data-action]").forEach(b=>{b.disabled=!can(b.dataset.action);b.title=blockedReason(b.dataset.action)});
 document.querySelectorAll("[data-setting]").forEach(b=>{b.disabled=!can(b.dataset.setting);b.title=blockedReason(b.dataset.setting)});
 for(const id of ["power","water","mode"]){const x=$(id);x.disabled=!can(id);x.title=blockedReason(id)}
 const picker=$("room-mode"),away=!selected.size&&window.here?.away();
 const modes=current.state?.mode_options;
 for(const id of ["mode","room-mode"]){
  for(const opt of $(id).options)if(opt.value!=="")opt.disabled=Array.isArray(modes)&&!modes.includes(Number(opt.value));
 }
 if(picker.selectedOptions[0]?.disabled||!supported("mode"))picker.value="";
 picker.disabled=!supported("mode")||!!away;
 setText("room-mode-note",away?"Вне станции используется режим «Уборки с места».":!supported("mode")?"Смена режима недоступна.":"Выбор действует при запуске с карты и из обзора. Чтобы оставить настройки робота, выберите текущий режим.");
 const note=$("ov-mode-note");
 note.hidden=!!away||chosenMode()===null;
 note.textContent=note.hidden?"":"Режим с карты: "+I18N.modes[picker.value];
 // Nothing selected: the same button cleans the whole home, as on the overview.
 {const b=$("clean-rooms"),whole=!selected.size;b.textContent=whole?(away?"Убрать с места":"Убрать весь дом"):"Убрать выбранные · "+selected.size;
  b.disabled=whole?!can("start"):(!can("rooms")||!!mapData.stale);b.title=whole?(blockedReason("start")||""):mapData.stale?"Карта устарела — обновите её":blockedReason("rooms")}
 const area=[...selected].reduce((a,id)=>a+(Number(mapData.rooms?.find(r=>r.id===id)?.area)||0),0);
 $("room-count").textContent=selected.size?"Выбрано комнат: "+selected.size+(area?" · ≈ "+area.toLocaleString("ru-RU")+" м²":""):"";
 const sel=$("preset-selection");if(sel)sel.textContent="Сохранится: "+(selected.size?[...selected].map(roomName).join(", "):"весь дом")+(chosenMode()!==null?", режим: "+(I18N.modes[$("room-mode").value]||"").toLowerCase()+"":"")+". Комнаты выбираются в разделе «Карта робота».";
 $("intent-confirm").disabled=!pendingIntent||!can(pendingIntent.action);
 document.querySelectorAll("[data-preset-run]").forEach(b=>{b.disabled=!can(b.dataset.presetRun)});
 updateQuickbar();
 updateOverviewAction();window.remoteControl?.update();window.experience?.update();window.stationCenter?.update();
}
// v0.54: the ECOVACS app offers «after every room» and 10, 15, 25 minutes; the other values are sent as asked, but the robot may round or refuse them.
function washOptions(select,options){
 const own=options.filter(v=>["by_room","10","15","25"].includes(String(v))),rest=options.filter(v=>!own.includes(v)),name=v=>v==="by_room"?"После каждой комнаты":"Каждые "+v+" мин";
 for(const [label,list] of [["Как в приложении ECOVACS",own],["Другие — робот может не принять",rest]])if(list.length){const g=document.createElement("optgroup");g.label=label;for(const v of list){const o=el("option",name(v));o.value=v;g.append(o)}select.append(g)}
}
function setText(id,v){$(id).textContent=v}
function formatDuration(sec){if(sec==null||!Number.isFinite(Number(sec)))return "—";sec=Math.max(0,Math.floor(sec));const h=Math.floor(sec/3600),m=Math.floor(sec%3600/60),x=sec%60;return h?h+" ч "+m+" мин":m+" мин "+x+" с"}
// Show the robot's last reported value in a setting selector until the user edits it.
function syncSetting(id,value){
 const n=$(id), feedback=$(id+"-feedback");
 if(n.dataset.dirty==="1"){feedback.textContent="Отправляем…";return}
 const options=[...n.options];
 const label=v=>options.find(o=>o.value!==""&&o.value===String(v))?.textContent;
 const requested=current.state?.last_requested?.[id];
 const known=current.online&&supported(id)&&value!=null;
 const dry=id==="water"&&value===0;
 if(!options.some(o=>o.value==="")){
  const empty=new Option("Выберите значение","");empty.disabled=true;n.add(empty,0);
 }
 n.options[0].textContent=known&&dry?"Без воды":"Выберите значение";
 n.value=known&&label(value)?String(value):"";
 feedback.textContent=!current.online?"Нет связи с роботом.":!supported(id)?"Настройка недоступна.":
  known?"Сейчас: "+(dry?"Без воды":label(value)??value):
  requested!=null?"Отправлено: "+(label(requested)??requested)+". Подтверждения нет.":"Робот не передаёт значение.";
}
function roomName(id){return mapData.rooms?.find(r=>r.id===id)?.name||id}
function commandTitle(r){let args={};try{args=JSON.parse(r.args||"{}")}catch{}const name=I18N.action(r.action);if(r.action==="extra"&&args.control)return name+": "+I18N.action(args.control);if(r.action==="rooms"&&Array.isArray(args.rooms))return name+": "+args.rooms.map(roomName).join(", ");if(r.action==="power"&&args.value!=null)return name+": "+I18N.label(I18N.power,args.value);if(r.action==="water"&&args.value!=null)return name+": "+I18N.label(I18N.water,args.value);if(r.action==="mode"&&args.value!=null)return name+": "+I18N.label(I18N.modes,args.value);return name}
function eventItem(r){const t=I18N.eventText(r.kind,r.data,labels);return item(I18N.eventTitle(r.kind),date(r.at)+(t?" · "+t:""))}
let cancellingRun=null,dismissedFailure=null;
$("program-dismiss").addEventListener("click",()=>{
 dismissedFailure=current.workflow_failure?.id;
 $("program-failure").hidden=true;
});
function renderProgram(){
 const run=current.workflow_progress, failure=current.workflow_failure;
 const panel=$("program-failure");
 panel.hidden=!!run||!failure||failure.id===dismissedFailure;
 if(!panel.hidden){
  const reason=I18N.message(failure.detail);
  if($("program-reason").textContent!==reason)setText("program-reason",reason);
 }
 $("program-now").hidden=!run;
 if(!run)return;
 setText("program-name",run.name);
 const next=Math.min(run.step+1,run.total_steps);
 const bar=$("program-progress");
 bar.max=run.total_steps;bar.value=run.step;
 const status=current.state?.status;
 const message=!current.online?"Нет свежих данных о роботе":
  run.awaiting_start?"Ждём подтверждения начала уборки":
  run.status==="queued"?(run.detail?I18N.message(run.detail):run.kind==="wait"?"Ждём по программе":"Подготовка"):
  run.kind==="station"?"Операция на станции":
  ({cleaning:"Идёт уборка",paused:"Уборка на паузе",returning:"Возврат на станцию"})[status]||"Проверяем завершение";
 setText("program-step","Шаг "+next+" из "+run.total_steps+" · "+message);
 const cancel=$("program-cancel");
 cancel.hidden=run.status==="waiting"&&next===run.total_steps;
 cancel.disabled=!!cancellingRun||!!current.transportError;
 cancel.textContent=run.status==="queued"?"Отменить оставшиеся шаги":"Отменить следующие шаги";
 setText("program-note",cancel.hidden?"Это последний шаг программы.":run.status==="queued"?"Можно отменить ещё не начатые шаги.":"Текущий шаг продолжится. Чтобы прервать уборку, нажмите «Стоп».");
}
$("program-cancel").addEventListener("click",async()=>{
 const run=current.workflow_progress;
 if(!run||cancellingRun)return;
 if(!await ask("Отменить оставшиеся шаги программы «"+run.name+"»? Уже начатая уборка продолжится.",{yes:"Отменить шаги"}))return;
 if(current.workflow_progress?.id!==run.id)return notify("Программа уже изменилась. Проверьте её состояние.",true);
 cancellingRun=run.id;renderProgram();
 try{
  const result=await api("/api/workflow-runs/"+encodeURIComponent(run.id)+"/cancel","POST",{});
  notify(result.status==="cancelled"?"Следующие шаги отменены. Команда «Стоп» не отправлялась.":"Программа уже завершилась.");
 }catch(e){notify(e.message,true)}
 finally{await refresh();cancellingRun=null;renderProgram()}
});
function renderState(){
 renderProgram();
 const s=current.state;
 document.querySelectorAll("[data-action=cancel_dock]").forEach(b=>b.hidden=s.status!=="returning");  // only meaningful on the way back
 const statusText=!current.online&&current.observation_age_seconds!=null?"Нет связи":labels[s.status]||fmt(s.status);
 setText("status",statusText);setText("status-tag",statusText);
 setText("battery",s.battery==null?"—":Math.round(s.battery)+"%");if(s.battery==null)$("batterybar").removeAttribute("value");else $("batterybar").value=s.battery;
 const liveNow=["cleaning","paused","returning","servicing"].includes(s.status),nothingYet=!liveNow&&!Number(s.area)&&!Number(s.seconds);
 // "0 м² / 0 мин 0 с" reads like a failed cleaning; before the first one there is simply nothing yet.
 setText("area",s.area==null||nothingYet?"—":Number(s.area).toLocaleString("ru-RU",{maximumFractionDigits:1})+" м²");setText("duration",nothingYet?"—":formatDuration(s.seconds));
 setText("observed",!current.online&&current.observation_age_seconds!=null?"Последние данные · связь потеряна":current.observation_age_seconds!=null?"Данные "+ageText(current.observation_age_seconds):s.observed_at?"Наблюдение: "+date(s.observed_at):"Нет данных");
 setText("station",labels[s.station]||fmt(s.station));setText("side-provider",current.provider?I18N.provider(current.provider):"—");setText("settings-provider",current.provider?I18N.provider(current.provider):"—");setText("ha-event-status",current.provider==="home_assistant"?(current.ha_stream_connected?"Home Assistant WebSocket подключён · REST-проверка":"REST · поток недоступен или отключён"):"Локальные снимки состояния");
 const isDemo=current.provider==="simulator",none=current.provider==="none";renderOverview();setText("robot-title",none?"Робот не подключён":isDemo?"Тестовый симулятор":"Ваш DEEBOT");
 // Explain what "Начать" does for the adapter actually in use, not for all of them at once.
 setText("start-note",({none:"Нажмите «Подключить робота» вверху — после этого здесь появятся карта и управление.",simulator:"Симулятор: настоящий робот не двигается.",home_assistant:s.mode!=null&&I18N.modes[s.mode]?"Сейчас на роботе: "+I18N.modes[s.mode].toLowerCase()+"."+(isDrying()?" Сушка мопов прервётся.":""):"Режим уборки — тот, что выбран на роботе."}[current.provider]||"")+"");
 const onJob=["cleaning","paused","returning","servicing","moving"].includes(s.status);if(onJob)setText("start-note","");
 setText("home-sub",none?"Карта и комнаты появятся после подключения":onJob?"":clickableMap()?"Нажмите на комнату, чтобы выбрать её для уборки":mapData?.rooms?.length?"Выберите комнаты или уберите весь дом":"Комнаты появятся после первой карты робота");
 setText("banner-text",current.transportError?"Сервер Vacuum недоступен":none?"Робот не подключён":(isDemo?"Тестовый симулятор. ":I18N.provider(current.provider)+". ")+(current.online?"Связь доступна":"Нет связи или данные устарели")+(current.quiet_hours_active?". Тихие часы":"")+(!current.online&&current.offline_hint?". Автопроверка: «"+current.offline_hint.title+"»":"")+(current.error?". "+I18N.message(current.error):""));
 $("banner").className="banner "+(current.online?"online":"offline");$("banner-check").hidden=current.online||none||!!current.transportError;setText("ov-station",s.station==null?"—":s.station==="idle"?"Свободна":(labels[s.station]||fmt(s.station)));
 const opts=s.power_options;if(current.provider==="home_assistant"&&Array.isArray(opts)&&opts.length){
  const old=$("power").value;if(JSON.stringify([...$("power").options].map(o=>o.value).filter(Boolean))!==JSON.stringify(opts)){
   $("power").replaceChildren(...opts.map(v=>{let o=el("option",I18N.label(I18N.power,v));o.value=v;return o}));if(opts.includes(old))$("power").value=old;
  }
 }
 // Area/time describe the running session, or the last one once the robot is idle.
 const live=["cleaning","paused","returning","servicing"].includes(s.status);
 $("area").nextElementSibling.textContent=live?"Текущий сеанс":nothingYet?"Уборок ещё не было":"Последний сеанс";
 if(!(s.status==="cleaning"&&etaText))$("duration-note").textContent=live?"Текущий сеанс":nothingYet?"Уборок ещё не было":"Последний сеанс";
 if(s.status==="cleaning")loadEta();else{etaText="";etaAt=0;setTitleEta(null)}
 // v0.49: no empty «—» cards before the first clean (Apple HIG: show content, not placeholders).
 for(const id of ["area","duration"])$(id).closest(".stat").hidden=nothingYet&&!live;
 const diag=[["Подключение",I18N.provider(current.provider)],["Связь",current.online?"Доступна":"Нет актуальных данных"],["Возраст данных",current.observation_age_seconds==null?"—":ageText(current.observation_age_seconds)],["Состояние",labels[s.status]||fmt(s.status)],["Станция",labels[s.station]||fmt(s.station)],["Заряд",s.battery==null?"—":Math.round(s.battery)+"%"],["Ошибка",s.error&&String(s.error)!=="0"?I18N.message(String(s.error)):(current.error?I18N.message(current.error):"Нет")]];
 const dsig=JSON.stringify(diag);if($("diag-summary").dataset.sig!==dsig){$("diag-summary").dataset.sig=dsig;$("diag-summary").replaceChildren(...diag.map(([k,v])=>{const n=el("div",undefined,"telemetry-row");n.append(el("span",k),el("strong",v));return n}))}
 syncSetting("power",s.power);syncSetting("water",s.water);syncSetting("mode",s.mode);
 $("raw").textContent=JSON.stringify(s,null,2);
 const capabilities=$("caps");const signature=JSON.stringify(current.capabilities);if(capabilities.dataset.signature!==signature){capabilities.dataset.signature=signature;capabilities.replaceChildren();
 for(const name of ["start","pause","resume","stop","dock","power","water","mode","rooms","locate","empty","wash","dry","cancel_dock","extra","spot","map","history","map_edit","manual_drive","local_cloud","mqtt","plugins"]){
  const row=el("div",undefined,"item"),value=current.capabilities[name];row.append(el("strong",I18N.action(name)),el("small",value?I18N.label(I18N.capability,value):"Недоступно"));row.classList.toggle("cap-off",!value);capabilities.append(row)
 }}
 updateControls();
}
// #38: the server was updated or restarted with a new version while this page stayed open.
let loadedVersion=null;
function checkVersion(v){if(!v)return;if(!loadedVersion){loadedVersion=v;return}if(v!==loadedVersion&&$("update-notice").hidden){$("update-text").textContent="Vacuum обновлён до версии "+v+". Перезагрузите страницу, чтобы получить новый интерфейс.";$("update-notice").hidden=false}}
$("update-reload").addEventListener("click",()=>location.reload());
let manualRefreshQueued=false;
// v0.57: what the robot does is shown at once even while the map or the journal is still loading:
// one slow panel used to hold back every state for up to 30 seconds.
let stateSeq=0,statePolling=false;
function applyState(d){const recovering=current.transportError;stateSeq++;current=d;current.transportError=false;renderState();document.dispatchEvent(new Event("vacuum:state"));checkVersion(current.version);if(recovering&&current.online)notify("Связь с приложением восстановлена")}
async function pollState(){
 if(statePolling)return;statePolling=true;
 try{const seq=stateSeq,d=await api("/api/state");if(seq===stateSeq)applyState(d)}
 catch(e){current.online=false;current.transportError=!!e.transport;renderState();throw e}
 finally{statePolling=false}
}
async function refresh(snapshot=null){
 if(!authenticated)return;
 const live=snapshot?.provider&&snapshot?.state;
 if(refreshing){if(live)applyState(snapshot);return}
 refreshing=true;
 try{if(live)applyState(snapshot);else await pollState();if(page==="dock")await window.stationCenter?.load();if(page==="map")await loadMap();if(page==="composer")await loadWorkflowRuns();if(["overview","history","analytics"].includes(page)&&Date.now()-lastHistoryLoad>15000)await loadHistory()}catch(e){notify(e.message,true)}finally{
  refreshing=false;
  if(manualRefreshQueued){
   manualRefreshQueued=false;
   lastHistoryLoad=0;
   await refresh();
  }
 }
}
async function send(action,args={},fromRemote=false){
 // v0.41: every manual «start the whole home» (palette, text command, favourites) off the station
 // goes through «Уборка с места», so the robot cleans where it stands instead of hunting for the dock.
 if(action==="start"&&window.here?.away())return window.here.start();
 const reason=blockedReason(action,fromRemote);
 if(reason){notify(reason,true);return}
 if(action==="stop"&&window.remoteControl?.isActive())window.remoteControl.leave();
 const generation=++commandGeneration;
 // Stop may supersede a request after live telemetry has made Stop available.
 // Page navigation also advances commandGeneration, so track request ownership separately.
 const request={action};
 busy=request;updateControls();
 try{
  const key=globalThis.crypto?.randomUUID?.()||Date.now()+"-"+Math.random().toString(36).slice(2);
  const r=await api("/api/commands","POST",{action,args,key});
  const quietNote=r.status==="acknowledged"&&["start","rooms"].includes(action)&&current.quiet_hours_active?" Сейчас тихие часы: они ограничивают только автоматические запуски, вы запустили уборку вручную.":"";
  const watched=r.status==="acknowledged"&&OUTCOME[action];
  if(generation===commandGeneration)notify(watched?OUTCOME[action][0]+quietNote:r.status==="acknowledged"?"Команда принята."+quietNote:r.status==="rejected"?"Команда отклонена. "+I18N.message(r.detail||"Проверьте настройки робота."):"Результат не определён. Проверьте состояние перед повтором.",r.status!=="acknowledged");
  if(watched&&generation===commandGeneration)watchOutcome(key,action,generation);
 }catch(e){
  if(generation===commandGeneration)notify(e.message,true);
 }finally{
  if(busy===request){
   busy=false;
   lastHistoryLoad=0;
   await refresh();
   updateControls();
  }
 }
}
// v0.36: "accepted" is not "done" — the server watches the robot; the page reports what happened.
const OUTCOME={start:["Команда отправлена — ждём, когда робот начнёт уборку…","Робот начал уборку"],rooms:["Команда отправлена — ждём, когда робот начнёт уборку комнат…","Робот начал уборку. Проверьте выбранные комнаты на карте."],
 spot:["Команда отправлена…","Робот начал уборку"],resume:["Продолжаем…","Робот продолжил уборку"],pause:["Ставим на паузу…","Робот на паузе"],
 cancel_dock:["Останавливаем возврат…","Возврат остановлен"],
 stop:["Останавливаем…","Робот остановлен"],dock:["Отправляем на базу…","Робот возвращается или уже на станции"]};
async function watchOutcome(key,action,generation){
 const end=Date.now()+60000;
 while(Date.now()<end){
  await new Promise(r=>setTimeout(r,2000));
  if(generation!==commandGeneration)return;
  let row;try{row=await api("/api/commands/"+encodeURIComponent(key))}
  catch(e){if(generation===commandGeneration)notify("Ответ робота не получен. Проверьте связь и состояние робота перед повтором.",true);return}
  if(generation!==commandGeneration)return;
  if(row.status==="verified"){notify(OUTCOME[action][1]);refresh();return}
  if(["no_effect","uncertain","rejected"].includes(row.status)){
   notify(I18N.message(row.detail||"Проверьте состояние робота перед повтором."),true);refresh();return
  }
 }
 if(generation===commandGeneration)notify("Подтверждения пока нет. Проверьте состояние робота и журнал команд.",true);
}
const svgNS="http://www.w3.org/2000/svg";
function svg(tag,attrs={},text){let n=document.createElementNS(svgNS,tag);Object.entries(attrs).forEach(([k,v])=>n.setAttribute(k,String(v)));if(text!==undefined)n.textContent=text;return n}
function toggleRoom(id){if(mapData.stale||!mapData.rooms?.some(r=>r.id===id&&r.cleanable!==false))return;if(selected.has(id))selected.delete(id);else selected.add(id);renderMap()}
let mapSignature="",overviewSignature="",lastOverviewImage=0;
// v0.54: the order the rooms were picked in is the order they are cleaned in — it is written on the map.
function orderBadges(v,polygons,font){
 v.querySelector(".map-order")?.remove();if(selected.size<2)return;const g=svg("g",{class:"map-order","pointer-events":"none","aria-hidden":"true"});
 [...selected].forEach((id,i)=>{const p=polygons.find(r=>r.id===id)?.polygon;if(!p?.length)return;const x=p.reduce((a,q)=>a+q[0],0)/p.length,y=p.reduce((a,q)=>a+q[1],0)/p.length-font*1.75;
  g.append(svg("circle",{cx:x,cy:y,r:font*.85}),svg("text",{x,y:y+font*.36,"text-anchor":"middle","font-size":font},String(i+1)))});
 v.append(g);
}
// Shared SVG builder for the map page and the overview "home" card.
function clickableMap(){return ["vector","geometry"].includes(mapData?.kind)&&mapData.rooms?.some(r=>r.polygon?.length>=3)||!!overlay?.data?.available}
function mapSvg(rooms,rawPos){
  let viewBox="0 0 "+mapData.width+" "+mapData.height;
  if(mapData.kind==="geometry"){
   const bounds=rooms.flatMap(r=>r.polygon).reduce((b,[x,y])=>[Math.min(b[0],x),Math.min(b[1],y),Math.max(b[2],x),Math.max(b[3],y)],[Infinity,Infinity,-Infinity,-Infinity]);
   const w=Math.max(1,bounds[2]-bounds[0]),h=Math.max(1,bounds[3]-bounds[1]),pad=Math.max(w,h)*.08;
   viewBox=[bounds[0]-pad,bounds[1]-pad,w+pad*2,h+pad*2].join(" ");
  }
  const interactive=rooms.some(r=>r.cleanable!==false)&&!mapData.stale;
  // role=img would hide the selectable room buttons from assistive technology.
  const v=svg("svg",{viewBox,role:interactive?"group":"img","aria-label":mapData.simulated?"Условная карта симулятора":mapData.kind==="geometry"?"Контуры комнат от Home Assistant; масштаб не проверен":"Карта робота"});
  const raw=mapData.kind==="geometry", font=raw?Number(viewBox.split(" ")[2])/50:12;
  for(const r of rooms){const poly=svg("polygon",{points:r.polygon.map(p=>p.join(",")).join(" "),class:"room-shape tint-"+(rooms.indexOf(r)%6)+(selected.has(r.id)?" selected":""),"data-room":r.id});poly.addEventListener("click",()=>toggleRoom(r.id));if(!mapData.stale&&r.cleanable!==false){poly.setAttribute("tabindex","0");poly.setAttribute("role","button");poly.setAttribute("aria-label",r.name);poly.setAttribute("aria-pressed",String(selected.has(r.id)));poly.addEventListener("keydown",e=>{if(e.key===" "||e.key==="Enter"){e.preventDefault();toggleRoom(r.id);document.querySelector(`#map-view [data-room="${CSS.escape(r.id)}"]`)?.focus()}})}v.append(poly);
   const x=r.polygon.reduce((a,p)=>a+p[0],0)/r.polygon.length,y=r.polygon.reduce((a,p)=>a+p[1],0)/r.polygon.length;v.append(svg("text",{x,y,"text-anchor":"middle",...(raw?{"font-size":font}:{})},r.name))}
  if(!raw&&mapData.trace?.length>1)v.append(svg("polyline",{points:mapData.trace.map(p=>p.join(",")).join(" "),fill:"none",class:"map-trace","pointer-events":"none"}));
  // v0.53: markers read at a glance — the dock is a filled tile, the robot a filled accent disc with a white ring and halo.
  if(!raw&&mapData.dock)v.append(svg("rect",{x:mapData.dock[0]-9,y:mapData.dock[1]-9,width:18,height:18,rx:5,class:"map-dock","pointer-events":"none"}));
  if(!raw&&mapData.robot){const [rx,ry]=mapData.robot;v.append(svg("circle",{cx:rx,cy:ry,r:16,class:"map-robot-halo","pointer-events":"none"}),svg("circle",{cx:rx,cy:ry,r:8.5,class:"map-robot","pointer-events":"none"}))}
  if(raw&&$("map-raw-overlay").checked&&!mapData.stale){
   const radius=Number(viewBox.split(" ")[2])/75;
   for(const seg of mapData.trace||[])if(seg.length>1)v.append(svg("polyline",{points:seg.map(p=>p.join(",")).join(" "),fill:"none",stroke:"#f59e0b","stroke-width":2,"stroke-dasharray":"4 3","vector-effect":"non-scaling-stroke","pointer-events":"none"}));
   for(const [k,p] of Object.entries(rawPos))v.append(svg("circle",{cx:p[0],cy:p[1],r:radius,fill:k==="deebot"?"#f59e0b":"#94a3b8",stroke:"currentColor","vector-effect":"non-scaling-stroke","pointer-events":"none"}));
  }
  orderBadges(v,rooms,font);
  return v;
}
// Overview: the same live map plus room chips and one primary action.
let etaText="",etaAt=0,etaBusy=false;const baseTitle=document.title;
function setTitleEta(min){document.title=min?"≈ "+min+" мин · Уборка — "+baseTitle:baseTitle}
// SYS-04: remaining time is an estimate from this home's past finished sessions; refreshed every 30 s.
async function loadEta(){
 if(etaBusy||Date.now()-etaAt<30000)return;etaBusy=true;etaAt=Date.now();
 try{const e=await api("/api/analytics/eta");const n=$("duration-note");
  if(!e.available)etaText=e.reason==="not_enough_history"?"Оценка окончания — после "+e.needed+" завершённых уборок":"";
  else if(e.longer_than_usual)etaText="Дольше обычного";
  else etaText="≈ ещё "+formatDuration(e.minutes_left*60)+" · оценка";
  setTitleEta(e.available&&!e.longer_than_usual?e.minutes_left:null);
  n.textContent=etaText||"Текущий сеанс";
  n.title=e.available?"По "+e.sessions_used+" прошлым уборкам ("+(e.method==="area"?"скорость уборки и обычная площадь":"обычная длительность")+"). Это оценка, а не данные робота.":"";
 }catch{}finally{etaBusy=false}
}
function renderOverview(){
 const rooms=Array.isArray(mapData.rooms)?mapData.rooms:[];const dest=$("overview-map");if(!dest)return;
 const sig=JSON.stringify([current.provider,mapData.revision,mapData.stale,mapData.kind,rooms,mapData.robot,mapData.trace,[...selected]]);
 if(sig!==overviewSignature){overviewSignature=sig;
  if(mapData.kind==="vector"||(mapData.kind==="geometry"&&rooms.length))dest.replaceChildren(mapSvg(rooms,mapData.raw_positions||{}));
  else if(mapData.kind==="image"){if(!dest.querySelector(".map-stack")||Date.now()-lastOverviewImage>60000){mapImage(dest,true);lastOverviewImage=Date.now()}else syncOverlay()}
  else dest.replaceChildren(mapEmpty(mapData.kind==="rooms"?"rooms":current.provider==="none"?"offline":"none",true));
  const focusedChip=document.activeElement?.dataset?.chip;
  $("overview-rooms").replaceChildren(...rooms.map(r=>{const b=el("button",r.name,"room-chip");b.type="button";b.dataset.chip=r.id;b.setAttribute("aria-pressed",String(selected.has(r.id)));b.disabled=!!mapData.stale||r.cleanable===false;b.addEventListener("click",()=>toggleRoom(r.id));return b}));
  // Keyboard users keep their place after toggling a room.
  if(focusedChip)[...$("overview-rooms").children].find(b=>b.dataset.chip===focusedChip)?.focus({preventScroll:true});
 }
 updateOverviewAction();
}
let estimateKey="",estimateBusy=false;
// SYS-04: expected duration before starting, from past cleanings of the same selection.
async function loadEstimate(){
 const n=$("ov-estimate");if(!n)return;
 const key=current.provider+"|"+(current.state?.status||"")+"|"+[...selected].sort().join(",");
 if(key===estimateKey||estimateBusy)return;estimateKey=key;
 if(!current.provider||current.provider==="none"||["cleaning","paused","returning","servicing"].includes(current.state?.status)){n.textContent="";return}
 estimateBusy=true;
 try{const r=await api("/api/analytics/estimate?rooms="+encodeURIComponent([...selected].join(",")));
  n.textContent=r.available?"Обычно ≈ "+formatDuration(r.minutes*60)+" · оценка по "+r.sessions_used+" "+(r.method==="sum_of_rooms"?"уборкам этих комнат по отдельности":"прошлым уборкам"):"";
 }catch{n.textContent=""}finally{estimateBusy=false}
}
function updateOverviewAction(){
 const b=$("ov-clean");if(!b)return;const rooms=selected.size>0;const action=rooms?"rooms":"start";if(authenticated)loadEstimate();
 // v0.41: off the station the same button cleans right where the robot stands (here.js).
 if(authenticated&&!current.online&&current.provider&&current.provider!=="none"){
  b.textContent="Управление недоступно";b.disabled=true;b.title="Проверьте связь с роботом";return
 }
 if(current.start_pending){
  b.textContent=current.confirming_action?"Ждём ответа робота…":"Повторный запуск заблокирован";
  b.disabled=true;b.title=blockedReason(action);
  window.experience?.update?.();return
 }
 if(!rooms&&window.here?.away()){const why=window.here.reason();b.textContent="Начать уборку здесь";b.disabled=!!why;b.title=why||"Робот не на станции: уборка начнётся там, где он стоит, без поиска станции";window.experience?.update?.();return}
 b.textContent=rooms?"Убрать выбранные · "+selected.size:"Убрать весь дом";
 window.experience?.update?.();b.disabled=!can(action)||(rooms&&!!mapData.stale);b.title=b.disabled?(mapData.stale&&rooms?"Карта устарела — обновите её":blockedReason(action)):"";
}
function renderMap(){
 const rooms=Array.isArray(mapData.rooms)?mapData.rooms:[];const dest=$("map-view");
 // The live refresh re-renders every 2 s; rebuilding unchanged SVG would swallow a click in progress.
 const signature=JSON.stringify([clickableMap(),mapData.revision,mapData.stale,mapData.kind,rooms,mapData.robot,mapData.trace,mapData.raw_positions,[...selected],$("map-raw-overlay").checked]);
 renderOverview();
 if(signature===mapSignature&&dest.firstElementChild){updateControls();return}
 mapSignature=signature;
 const rawPos=mapData.raw_positions||{};
 $("map-raw-position").hidden=!Object.keys(rawPos).length;
 $("map-raw-overlay").disabled=mapData.kind!=="geometry"||!!mapData.stale;
 if(mapData.stale||mapData.kind!=="geometry")$("map-raw-overlay").checked=false;
 $("map-position-detail").textContent=Object.entries(rawPos).map(([k,p])=>(k==="deebot"?"Робот":"Станция")+": "+p.join(", ")).join(" · ")+(mapData.map_observed_at?" · получено "+date(mapData.map_observed_at):"")+(mapData.stale?" · устарело":"")+" · сырые координаты; время последнего измерения датчиком неизвестно";
 if(mapData.kind==="vector"||(mapData.kind==="geometry"&&rooms.length)){
  dest.replaceChildren(mapSvg(rooms,rawPos))
 }else if(mapData.kind==="image"){
  if(!dest.querySelector("img,.map-empty")||Date.now()-lastMapImage>60000){mapImage(dest,false);lastMapImage=Date.now()}else syncOverlay()
 }else dest.replaceChildren(mapEmpty(mapData.kind==="rooms"?"rooms":mapData.kind==="geometry"?"geometry":current.provider==="none"?"offline":"none",false));
 const oldFocus=document.activeElement?.dataset?.roomCheck;
 const list=$("rooms");list.replaceChildren();
 for(const r of rooms){const label=el("label",undefined,clickableMap()?"room-check tint-"+(rooms.indexOf(r)%6):"room-check"),c=el("input");c.type="checkbox";c.checked=selected.has(r.id);c.disabled=!!mapData.stale||r.cleanable===false;c.dataset.roomCheck=r.id;c.addEventListener("change",()=>toggleRoom(r.id));label.append(c,el("span",r.name));list.append(label)}
 if(oldFocus){[...list.querySelectorAll("input")].find(x=>x.dataset.roomCheck===oldFocus)?.focus({preventScroll:true})}
 if(!rooms.length)list.append(el("p","Нет доступных комнат","muted"));
 setText("map-info",(mapData.simulated?"Тестовая карта симулятора. ":"")+(mapData.stale?"Данные устарели. ":"")+(mapData.kind==="geometry"?"Контуры из Home Assistant: размеры приблизительные. ":"")+(mapData.kind==="image"&&overlay.data?.available?"Если подпись не совпадает с комнатой, выбирайте в списке. ":"")+(document.documentElement.classList.contains("workspace-simple")?"":"Версия карты: "+fmt(mapData.revision)));updateControls();
}
$("map-raw-overlay").addEventListener("change",renderMap);
// v0.36: no broken-image icon. The picture is loaded first and shown only when it arrived;
// otherwise an explanation and what to do (build the map by a first full cleaning).
// v0.47: the robot's rooms as clickable outlines over the map picture (server matches them, see /api/map/overlay).
const overlay={rev:null,data:null,busy:false};
async function loadOverlay(){
 if(overlay.busy||overlay.rev===mapData.revision)return;overlay.busy=true;const rev=mapData.revision;
 try{overlay.data=await api("/api/map/overlay")}catch{overlay.data=null}finally{overlay.rev=rev;overlay.busy=false}
 document.querySelectorAll(".map-stack").forEach(paintOverlay);
}
function paintOverlay(stack){
 stack.querySelector("svg.room-overlay")?.remove();const d=overlay.data;
 if(!d?.available||mapData.stale)return;
 const [x,y,w,h]=d.view_box,v=svg("svg",{viewBox:[x,y,w,h].join(" "),class:"room-overlay",role:"group","aria-label":"Комнаты на карте"}),font=Math.max(w,h)/38;
 for(const r of d.rooms){
  const poly=svg("polygon",{points:r.polygon.map(p=>p.join(",")).join(" "),class:"room-shape"+(selected.has(r.id)?" selected":""),"data-room":r.id,tabindex:"0",role:"button","aria-label":r.name,"aria-pressed":String(selected.has(r.id))});
  poly.addEventListener("click",()=>toggleRoom(r.id));poly.addEventListener("keydown",e=>{if(e.key===" "||e.key==="Enter"){e.preventDefault();toggleRoom(r.id)}});
  const cx=r.polygon.reduce((a,p)=>a+p[0],0)/r.polygon.length,cy=r.polygon.reduce((a,p)=>a+p[1],0)/r.polygon.length;
  v.append(poly,svg("text",{x:cx,y:cy,"text-anchor":"middle",style:"font-size:"+font+"px;stroke-width:"+(font/5)+"px","pointer-events":"none"},r.name));
 }
 orderBadges(v,d.rooms,font);stack.append(v);
}
function syncOverlay(){document.querySelectorAll(".map-stack svg.room-overlay polygon").forEach(p=>{const on=selected.has(p.dataset.room);p.classList.toggle("selected",on);p.setAttribute("aria-pressed",String(on))});if(overlay.data?.available){const [,,w,h]=overlay.data.view_box;document.querySelectorAll(".map-stack svg.room-overlay").forEach(v=>orderBadges(v,overlay.data.rooms,Math.max(w,h)/38))}if(overlay.rev!==mapData.revision)loadOverlay()}
function mapImage(dest,compact){
 const img=new Image();img.alt="Карта робота";img.decoding="async";
 img.addEventListener("load",()=>{if(img.naturalWidth>1){const stack=el("div",undefined,"map-stack");stack.append(img);dest.replaceChildren(stack);paintOverlay(stack);loadOverlay()}else dest.replaceChildren(mapEmpty("missing",compact))});
 img.addEventListener("error",()=>dest.replaceChildren(mapEmpty("missing",compact)));
 if(!dest.firstElementChild)dest.replaceChildren(mapEmpty("loading",compact));
 img.src="/api/map/image?t="+Date.now();
}
const MAP_EMPTY={
 loading:["Загружаем карту…","Робот передаёт карту через Home Assistant."],
 missing:["Карты пока нет","Проверьте карту в ECOVACS HOME и подключение к Home Assistant."],
 none:["Карты пока нет","Первая полная уборка может помочь построить карту. Для показа в приложении робот должен передавать её через адаптер."],
 offline:["Робот не подключён","Карта появится после подключения робота в разделе «Настройки»."],
 rooms:["Только список комнат","Это подключение передаёт комнаты без рисунка — выберите их ниже."],
 geometry:["Контуры комнат","Геометрия доступна через снимок в Редакторе карты."]};
function mapEmpty(kind,compact){
 const [title,text]=MAP_EMPTY[kind]||MAP_EMPTY.none, box=el("div",undefined,"map-empty"+(compact?" compact":""));
 const icon=svg("svg",{viewBox:"0 0 48 48","aria-hidden":"true",class:"map-empty-icon"});
 icon.append(svg("path",{d:"M6 12l12-4 12 4 12-4v28l-12 4-12-4-12 4z",fill:"none",stroke:"currentColor","stroke-width":"2","stroke-linejoin":"round"}),svg("path",{d:"M18 8v28M30 12v28",fill:"none",stroke:"currentColor","stroke-width":"2","stroke-dasharray":"3 3"}));
 box.append(icon,el("strong",title),el("p",text));
 if(["missing","none"].includes(kind)&&current.provider!=="none"){
  const actions=el("div",undefined,"actions"),build=el("button","Начать уборку для построения карты","primary"),again=el("button","Проверить снова");
  build.type="button";again.type="button";build.disabled=!can("start");
  build.title="Запуск уборки. Доступность карты зависит от модели и подключения.";
  build.addEventListener("click",()=>send("start"));
  again.addEventListener("click",()=>{lastMapImage=0;mapSignature="";overviewSignature="";loadMap()});
  actions.append(build,again);box.append(actions);
 }
 return box;
}
// Sticky feedback stays visible while scrolling; a click or tap dismisses it.
const dismissNotice=()=>{$("notice").textContent="";$("notice").classList.remove("error")};
$("notice").addEventListener("click",dismissNotice);
$("notice").addEventListener("keydown",e=>{if(e.key==="Enter"||e.key===" "||e.key==="Escape"){e.preventDefault();dismissNotice()}});
async function loadMap(){if(mapLoading)return;mapLoading=true;try{const m=await api("/api/map");if(mapRevision!==null&&(mapRevision!==m.revision||mapData.source_frame!==m.source_frame)){selected.clear();$("map-raw-overlay").checked=false}mapRevision=m.revision;mapData=m;selected=new Set([...selected].filter(id=>m.rooms?.some(r=>r.id===id&&r.cleanable!==false)));renderMap()}catch(e){mapData.stale=true;renderMap();notify(e.message,true)}finally{mapLoading=false;document.dispatchEvent(new Event("vacuum:map"))}}
// 24-hour time field independent of the browser locale (native time inputs show AM/PM in en-US).
function normTime(v){const d=String(v).replace(/\D/g,"").slice(0,4);if(!d)return "";const h=d.length<=2?d:d.length===3?d.slice(0,1):d.slice(0,2),m=d.length<=2?"00":d.slice(-2);const H=Number(h),M=Number(m);return H<=23&&M<=59?String(H).padStart(2,"0")+":"+String(M).padStart(2,"0"):null}
function time24(input){
 if(input.dataset.time24)return;input.dataset.time24="1";
 input.addEventListener("input",()=>{const d=input.value.replace(/\D/g,"").slice(0,4);input.value=d.length>2?d.slice(0,2)+":"+d.slice(2):d;input.setCustomValidity("")});
 input.addEventListener("blur",()=>{if(!input.value)return;const n=normTime(input.value);if(n){input.value=n;input.setCustomValidity("")}else input.setCustomValidity("Время в формате ЧЧ:ММ, от 00:00 до 23:59")});
}
document.querySelectorAll("input.time24").forEach(time24);
function item(title,sub,action){const row=el("div",undefined,"item"),d=el("div");d.append(el("strong",title),el("small",sub));row.append(d);if(action)row.append(action);return row}
function ageText(sec){return sec<5?"только что":sec<120?Math.round(sec)+" с назад":Math.round(sec/60)+" мин назад"}
function rowsOrEmpty(id,rows,message){$(id).replaceChildren(...(rows.length?rows:[el("p",message,"muted")]))}
function delButton(path,callback,name){const b=el("button","Удалить","danger");b.addEventListener("click",async()=>{if(!await ask(name?"Удалить «"+String(name).slice(0,80)+"»? Вернуть не получится.":"Удалить запись? Вернуть не получится."))return;try{await api(path,"DELETE");await callback()}catch(e){notify(e.message,true)}});return b}
// The overview's "ready" card names the next scheduled clean (or suggests making one).
function noteNextSchedule(rows){
 const next=rows.filter(r=>r.enabled&&r.next_run).map(r=>({at:new Date(r.next_run),name:r.name})).filter(x=>!isNaN(x.at)).sort((a,b)=>a.at-b.at)[0];
 window.nextScheduled=next?{text:next.at.toLocaleString("ru-RU",{weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"}),name:next.name}:null;
 window.experience?.update?.();
}
async function loadSchedules(){
 if(familyDevice())return;
 api("/api/quiet-hours").then(q=>{const n=$("schedule-quiet");n.hidden=!q.enabled;if(q.enabled)n.textContent="Тихие часы "+q.windows.map(w=>w.start+"–"+w.end+(w.weekdays.length<7?" ("+w.weekdays.map(d=>["Пн","Вт","Ср","Чт","Пт","Сб","Вс"][d]).join(", ")+")":"")).join("; ")+": запуски в это время "+(q.defer?"переносятся на окончание тихих часов":"пропускаются")+". Изменить — в разделе «Настройки»."}).catch(()=>{});
 const rows=await api("/api/schedules"), names=["Пн","Вт","Ср","Чт","Пт","Сб","Вс"];
 noteNextSchedule(rows);
 rowsOrEmpty("schedules",rows.map(r=>{
  const buttons=el("div",undefined,"actions"),toggle=el("button",r.enabled?"Приостановить":"Включить");
  toggle.addEventListener("click",async()=>{toggle.disabled=true;try{await api("/api/schedules/"+r.id,"PATCH",{enabled:!r.enabled});await loadSchedules()}catch(e){notify(e.message,true);toggle.disabled=false}});
  buttons.append(toggle,delButton("/api/schedules/"+r.id,loadSchedules,r.name));
  const row=item(r.name,r.at+" ("+r.timezone+") · "+(r.weekdays.length===7?"ежедневно":r.weekdays.map(d=>names[d]).join(", "))+" · "+(r.enabled?"Активно":"Приостановлено")+" · заряд ≥ "+r.min_battery+"%"+(r.next_run?" · следующий запуск: "+new Date(r.next_run).toLocaleString("ru-RU",{weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"}):"")+(r.last_day?" · обработано расписание: "+new Date(r.last_day+"T12:00:00").toLocaleDateString("ru-RU"):""),buttons);
  if(r.enabled&&r.quiet_blocked_days)row.querySelector("div").append(el("small","Попадает в тихие часы: "+r.quiet_blocked_days+" из ближайших 7 дней","quiet-warn"));
  return row
 }),"Расписаний пока нет — добавьте первое выше.")
}
async function loadPresets(){const rows=await api("/api/presets");rowsOrEmpty("presets",rows.map(r=>{const p=JSON.parse(r.data),act=p.rooms.length?"rooms":"start",b=el("button","Запустить");b.dataset.presetRun=act;b.disabled=!can(act);b.addEventListener("click",()=>send(act,{...(p.rooms.length?{rooms:p.rooms,revision:p.revision}:{}),...(p.mode==null?{}:{mode:p.mode})}));const wrap=el("div");wrap.append(b,delButton("/api/presets/"+r.id,loadPresets,r.name));return item(r.name,(p.rooms.length?p.rooms.map(roomName).join(", "):"Весь дом")+" · "+(p.mode==null?"текущий режим":I18N.modes[p.mode]),wrap)}),"Пока пусто — сохраните выбор комнат.")}
async function loadNotes(){const rows=await api("/api/maintenance");rowsOrEmpty("notes",rows.map(r=>item(r.text,date(r.at),delButton("/api/maintenance/"+r.id,loadNotes,r.text))),"Записей пока нет — отметьте замену выше.")}
// v0.56: a device signed in «только для уборки» (roles.py). The server refuses the rest; here it is not shown.
const familyDevice=()=>window.vacuumAuth?.role==="home";
const subtitles={overview:"Карта, выбор комнат и текущая уборка",recipes:"Готовые уборки: комнаты, порядок и настройки",plans:"Уборка сама: по времени, когда никого нет дома или давно не убирали",robot:"Проверка возможностей и настройки самого робота",trials:"Vacuum выполнит на роботе каждую свою функцию и покажет, что работает, а что нет",map:"Выбор комнат и уборка по карте робота",control:"Ручное движение, уборка, мытьё и настройки робота — по вкладкам",dock:"Станция OMNI: обслуживание, датчики и уход",missions:"Сложные задания, которые робот выполняет сам: пересканирование, несколько проходов, уборка с проверкой",composer:"Своя очерёдность: например, сначала кухня пылесосом, затем ванная с мытьём",studio:"Любимые уборки в одно нажатие и команды словами",automation:"Запуск по условию: «в 9:00, если робот на станции и заряд выше 50%»",schedule:"Регулярная уборка всего дома в выбранные дни и время",mapstudio:"Пересканирование квартиры, точный план, мебель, покрытие и маршруты",analytics:"Заряд и активность робота по дням",history:"Журнал команд и событий",maintenance:"Записи о замене расходников и уходе",diagnostics:"Проверка связи с роботом по шагам и что делать, если она пропала",settings:"Интерфейс, подключение, резервные копии"};
async function navigate(){const previous=page;const hash=location.hash.slice(1);page=/^[a-z]+$/.test(hash)&&document.getElementById(hash)?.classList.contains("page")?hash:"overview";
 if(familyDevice()&&!["overview","recipes"].includes(page))page="overview";
 if(!document.getElementById(page)?.classList.contains("page"))page="overview";
 document.querySelectorAll(".page").forEach(p=>p.hidden=p.id!==page);document.querySelectorAll("#nav a").forEach(a=>{if(a.hash==="#"+page){a.setAttribute("aria-current","page");setText("page-title",a.querySelector("span").textContent);setText("page-subtitle",subtitles[page]||"")}else a.removeAttribute("aria-current")});
 {const h=new Date().getHours(),g=$("greeting");g.hidden=page!=="overview";g.textContent=h<5?"Доброй ночи":h<12?"Доброе утро":h<18?"Добрый день":"Добрый вечер"}$("sidebar").classList.remove("open");$("menu-toggle").setAttribute("aria-expanded","false");
 if(previous==="studio"&&page!=="studio")studioIntent.clear();
 if(previous==="control"&&page!=="control")window.remoteControl?.leave();
 // Page sections double as hash targets; undo the browser's jump to the section so the title stays visible.
 if(previous!==page||hash===page){window.scrollTo(0,0);requestAnimationFrame(()=>window.scrollTo(0,0))}
 if(previous!==page){commandGeneration++;$("page-title").setAttribute("tabindex","-1");$("page-title").focus({preventScroll:true});if(noticePage&&noticePage!==page){$("notice").textContent="";$("notice").classList.remove("error");noticePage=""}}
 window.experience?.navigate();
 if(!authenticated)return;
 try{if(page==="automation"){await window.workspaceCenter?.open();await window.advancedCenter?.open()}if(page==="settings")await window.systemCenter?.open();if(page==="control")await window.remoteControl?.open();if(page==="dock")await window.stationCenter?.open();if(page==="trials")await window.trialsPage?.open();if(page==="missions"){if(!mapData.rooms?.length){try{await loadMap()}catch{}}await window.missionStudio?.open();window.coverageView?.open()}if(page==="map")await loadMap();if(page==="mapstudio"&&window.mapStudio)await window.mapStudio.open();if(page==="schedule")await loadSchedules();if(page==="studio"){await loadMap();await loadPresets()}if(page==="maintenance"){await loadNotes();await loadConsumables()}if(page==="composer"){await loadMap();renderWorkflowSteps();await loadWorkflows();await loadWorkflowRuns()}if(page==="overview"){await loadMap();if(!familyDevice())api("/api/schedules").then(noteNextSchedule).catch(()=>{})}if(page==="analytics")loadInsights();if(page==="diagnostics")window.connectionCheck?.history();if(["overview","analytics","history"].includes(page)){if(page==="history"&&!mapData.rooms?.length){try{await loadMap()}catch{}historyFingerprint=""}await loadHistory()}}catch(e){notify(e.message,true)}
}
function bindForm(id,fn){$(id).addEventListener("submit",async e=>{e.preventDefault();const submit=e.currentTarget.querySelector("button[type=submit],button:not([type])");submit.disabled=true;try{await fn(e);notify("Сохранено")}catch(err){notify(err.message,true)}finally{submit.disabled=false}})}
document.querySelectorAll("[data-action]").forEach(b=>b.addEventListener("click",()=>send(b.dataset.action)));
// "Применить" appears only once a value was changed: 3 settings, not 3 permanent extra buttons.
document.querySelectorAll("[data-setting]").forEach(b=>{b.hidden=true;b.addEventListener("click",async()=>{let a=b.dataset.setting;await send(a,{value:a==="power"?$(a).value:Number($(a).value)});$(a).dataset.dirty="";b.hidden=true})});
// v0.49: a picked value takes effect at once (Apple HIG: settings apply immediately); no «Применить».
for(const id of ["power","water","mode"])$(id).addEventListener("change",async()=>{
 const why=blockedReason(id);if(why){notify(why,true);$(id).dataset.dirty="";syncSetting(id,current.state?.[id]);updateControls();return}
 $(id).dataset.dirty="1";syncSetting(id);try{await send(id,{value:id==="power"?$(id).value:Number($(id).value)})}finally{$(id).dataset.dirty="";syncSetting(id,current.state?.[id])}});
function chosenMode(){
 const v=$("room-mode").value;
 return supported("mode")&&v!==""?Number(v):null;
}
function startSelection(){
 if(!selected.size&&window.here?.away())return window.here.start();
 if(window.clean?.custom())return window.clean.start();
 if(selected.size&&mapData.stale)return notify("Карта устарела. Обновите её перед запуском.",true);
 const mode=chosenMode(),args=mode===null?{}:{mode};
 return selected.size?send("rooms",{...args,rooms:[...selected],revision:mapData.revision}):send("start",args);
}
$("ov-clean").addEventListener("click",startSelection);
$("clean-rooms").addEventListener("click",startSelection);
// v0.48: one «Обновить» in the top bar also reloads the open page's own panels (station,
// robot settings, programs, sessions, notifications); their own buttons are no longer shown.
const PANEL_REFRESH=["map-refresh","station-refresh","extra-refresh","advanced-refresh","sessions-refresh","system-refresh","notification-refresh"];
for(const id of PANEL_REFRESH){const b=$(id);if(b)b.hidden=true}
$("refresh").addEventListener("click",()=>{
 if(refreshing)manualRefreshQueued=true;
 else{lastHistoryLoad=0;refresh()}
 const here=document.getElementById(page);for(const id of PANEL_REFRESH){const b=$(id);if(b&&here?.contains(b))b.click()}});$("map-refresh").addEventListener("click",loadMap);
$("menu-toggle").addEventListener("click",()=>{let open=$("sidebar").classList.toggle("open");$("menu-toggle").setAttribute("aria-expanded",String(open))});
function stored(key){try{return localStorage.getItem(key)}catch{return null}}
function storePref(key,v){try{localStorage.setItem(key,v)}catch{}}
const systemTheme=matchMedia("(prefers-color-scheme: light)");
// v0.52 (Apple HIG: Dark Mode — «Avoid offering an app-specific appearance setting»): the theme always follows the device.
function applyTheme(){document.documentElement.dataset.theme=systemTheme.matches?"light":"dark"}
applyTheme();systemTheme.addEventListener("change",applyTheme);try{localStorage.removeItem("vacuum-theme")}catch{}
$("copy-state").addEventListener("click",async()=>{try{await navigator.clipboard.writeText($("raw").textContent);notify("JSON скопирован")}catch{notify("Копирование недоступно; выделите JSON вручную",true)}});
bindForm("schedule-form",async()=>{const created=await api("/api/schedules","POST",{name:$("schedule-name").value.trim()||"Уборка в "+$("schedule-at").value,at:$("schedule-at").value,min_battery:Number($("schedule-battery").value),timezone:$("schedule-zone").value.trim(),weekdays:[...$("schedule-days").querySelectorAll("input:checked")].map(b=>Number(b.value))});$("schedule-name").value="";await loadSchedules();if(created.quiet_blocked_days)notify("Расписание сохранено, но попадает в тихие часы ("+created.quiet_blocked_days+" из 7 дней): в это время уборка не начнётся. Измените время или тихие часы в «Настройках».",true)});
bindForm("preset-form",async()=>{if(selected.size&&mapData.stale)throw Error("Карта устарела. Обновите карту перед сохранением.");await api("/api/presets","POST",{name:$("preset-name").value,rooms:[...selected],mode:chosenMode(),revision:mapData.revision||null});$("preset-name").value="";await loadPresets()});
// Common replacements are one click away; the text stays editable before saving.
document.querySelectorAll("#intent-examples [data-intent]").forEach(b=>b.addEventListener("click",()=>{$("intent").value=b.dataset.intent;$("intent").dispatchEvent(new Event("input"));$("intent").focus()}));
document.querySelectorAll("#note-quick [data-note]").forEach(b=>b.addEventListener("click",()=>{$("note").value=b.dataset.note;$("note").focus()}));
bindForm("note-form",async()=>{await api("/api/maintenance","POST",{text:$("note").value});$("note").value="";await loadNotes()});

// Lost password: a code shown only on this computer (launcher window / private file) resets it.
$("reset-request").addEventListener("click",async()=>{const b=$("reset-request");b.disabled=true;$("reset-status").textContent="";
 try{const r=await api("/api/setup/password/request","POST",{});$("reset-step").hidden=false;$("reset-status").textContent="Код открыт на экране компьютера, где запущен Vacuum"+(r.file?" (файл "+r.file+")":"")+". Действует "+r.minutes+" минут.";$("reset-code").focus()}
 catch(e){$("reset-status").textContent=e.message}finally{b.disabled=false}});
$("reset-confirm").addEventListener("click",async()=>{const code=$("reset-code").value.trim();if(!/^\d{6}$/.test(code)){$("reset-status").textContent="Введите 6 цифр кода.";return}
 try{const r=await api("/api/setup/password/reset","POST",{code});$("reset-step").hidden=true;$("reset-done").hidden=false;$("reset-password").value=r.password;$("reset-status").textContent="Пароль сброшен. Сохраните новый пароль.";$("reset-copy").focus()}
 catch(e){$("reset-status").textContent=e.message}});
$("reset-code").addEventListener("keydown",e=>{if(e.key==="Enter"){e.preventDefault();$("reset-confirm").click()}});
$("reset-copy").addEventListener("click",async()=>{try{await navigator.clipboard.writeText($("reset-password").value);notify("Пароль скопирован")}catch{$("reset-password").select()}});
$("reset-continue").addEventListener("click",()=>location.reload());
$("login").addEventListener("cancel",e=>e.preventDefault());$("login-form").addEventListener("submit",async e=>{e.preventDefault();
 const code=$("pair-code").value.replace(/\D/g,""),pairing=!$("pair-box").hidden,password=$("token").value;
 if(pairing&&!password&&code.length!==6){setText("login-error","Введите 6 цифр кода с экрана компьютера.");$("pair-code").focus();return}
 if(!pairing&&!password){setText("login-error","Введите пароль.");$("token").focus();return}
 try{if(pairing&&code.length===6)await api("/api/pair","POST",{code});else await api("/api/login","POST",{token:password});
  window.vacuumAuth=await api("/api/auth");configureLogin(window.vacuumAuth);
  $("token").value="";$("pair-code").value="";setText("login-error","");$("login").close();authenticated=true;await refresh();await navigate()}catch(err){setText("login-error",err.message)}});
$("pair-code").addEventListener("input",()=>{const d=$("pair-code").value.replace(/\D/g,"").slice(0,6);$("pair-code").value=d.length>3?d.slice(0,3)+" "+d.slice(3):d;if(d.length===6&&!$("token").value)$("login-form").requestSubmit()});
// Another device signs in with the code from the computer (v0.34); the password stays an option.
function configureLogin(auth){
 const pairing=!!auth.pairing;$("pair-box").hidden=!pairing;$("password-box").hidden=pairing&&!auth.password;
 $("show-password").hidden=$("password-box").hidden;$("reset-box").hidden=!!(auth.remote||auth.pairing);
 $("login-intro").textContent=pairing?"Или войдите паролем Vacuum.":"Введите локальный пароль, заданный при настройке приложения.";
 // «Завершить работу и выйти» exists only on the computer where Vacuum runs.
 document.documentElement.classList.toggle("remote-session",!!(auth.remote||auth.pairing));
 document.documentElement.classList.toggle("family-device",auth.role==="home");$("family-logout").hidden=auth.role!=="home";
}
for(const id of ["logout","family-logout"])$(id).addEventListener("click",async()=>{window.remoteControl?.leave();try{await api("/api/logout","POST");location.reload()}catch(e){notify(e.message,true)}});
window.addEventListener("hashchange",navigate);window.addEventListener("hashchange",updateQuickbar);updateControls();
for(const b of document.querySelectorAll("[data-days]"))b.addEventListener("click",()=>{const days=b.dataset.days.split(",");for(const c of b.closest("fieldset").querySelectorAll("input[type=checkbox]"))c.checked=days.includes(c.value)});
$("events-more").addEventListener("click",()=>{$("event-history").dataset.all="1";historyFingerprint="";loadHistory().catch(e=>notify(e.message,true))});
$("room-mode").addEventListener("change",updateControls);
// Shortcut hint matches the platform; touch-only devices have no keyboard shortcut to advertise.
{const mac=/Mac|iPhone|iPad/.test(navigator.platform||navigator.userAgent);const touch=matchMedia("(pointer: coarse)").matches&&!matchMedia("(pointer: fine)").matches;$("palette-hint").textContent=touch?"":mac?"\u00a0· ⌘K":"\u00a0· Ctrl+K";$("palette-open").title=touch?"Быстрый переход по разделам":"Быстрый переход ("+(mac?"⌘K":"Ctrl+K")+")"}
// Default new schedules to the browser's IANA time zone instead of UTC.
try{const zone=Intl.DateTimeFormat().resolvedOptions().timeZone;if(zone)$("schedule-zone").value=zone}catch{}
// The zone is folded away: its summary says which one is used, so nobody has to open it to check.
const zoneLabel=(input,label)=>{const here=(()=>{try{return Intl.DateTimeFormat().resolvedOptions().timeZone}catch{return ""}})();$(label).textContent=$(input).value===here?here+" (как на этом устройстве)":$(input).value||"не задан"};
for(const [i,l] of [["schedule-zone","schedule-zone-label"],["rule-zone","rule-zone-label"]]){$(i).addEventListener("input",()=>zoneLabel(i,l));$(i).addEventListener("change",()=>zoneLabel(i,l))}
window.addEventListener("DOMContentLoaded",()=>{zoneLabel("schedule-zone","schedule-zone-label");zoneLabel("rule-zone","rule-zone-label")});
let booting=false;
async function bootstrap(){
 if(booting)return;booting=true;
 // The QR code from «На телефоне» opens /#pair=123456: sign in with it, then forget it.
 const pair=/^#pair=(\d{6})$/.exec(location.hash);let pairError="";
 if(pair){history.replaceState(null,"",location.pathname+location.search);try{await api("/api/pair","POST",{code:pair[1]})}catch(e){pairError=e.message}}
 try{const auth=await api("/api/auth");authenticated=auth.authenticated;window.vacuumAuth=auth;configureLogin(auth);if(pairError)setText("login-error",pairError);$("logout").disabled=!auth.required;$("logout").hidden=!auth.required;$("logout-hint").hidden=auth.required;current.transportError=false;if(!authenticated&&!$("login").open)$("login").showModal();await navigate();await refresh()}
 catch(e){current.transportError=!!e.transport;current.online=false;if(e.transport){setText("banner-text","Сервер Vacuum недоступен");$("banner").className="banner offline";const m=$("overview-map");if(m&&!m.querySelector("svg,img"))m.replaceChildren(el("p","Карта появится, когда Vacuum снова будет запущен.","muted"))}window.experience?.update();notify(e.message,true)}
 finally{booting=false}
}
// Every deferred script (history.js, system.js, …) has run before DOMContentLoaded.
// Deferred scripts run while readyState is already interactive.
document.addEventListener("DOMContentLoaded",bootstrap,{once:true});
let liveStream=null,lastStream=0;
function syncLive(){
 if(!authenticated||document.hidden||!globalThis.EventSource){if(liveStream){liveStream.close();liveStream=null}return}
 if(liveStream)return;
 liveStream=new EventSource("/api/state/stream");
 liveStream.addEventListener("state",ev=>{
  if(!authenticated||document.hidden)return;
  // Buffered telemetry cannot prove the HTTP command path has recovered.
  // Keep polling /api/state until a fresh request succeeds.
  if(current.transportError){lastStream=0;return}
  try{const snapshot=JSON.parse(ev.data);lastStream=Date.now();refresh(snapshot)}catch{lastStream=0}
 });
 liveStream.onerror=()=>{lastStream=0;if(!authenticated){liveStream?.close();liveStream=null}};
}
setInterval(()=>{syncLive();if(!document.hidden&&Date.now()-lastStream>5000){if(refreshing)pollState().catch(()=>{});else refresh()}},3000);
document.addEventListener("visibilitychange",syncLive);
document.addEventListener("visibilitychange",()=>{if(!document.hidden){if(authenticated)refresh();else if(current.transportError)bootstrap()}});
window.addEventListener("online",()=>authenticated?refresh():bootstrap());
// UX-07: the interface opens without the server (honest "server unavailable"); data and control need Vacuum running.
if("serviceWorker" in navigator&&window.isSecureContext)navigator.serviceWorker.register("/sw.js").catch(()=>{});
// #36: install as an app. Chromium browsers offer a prompt; Safari on iPhone/iPad only via "Share".
let installPrompt=null;
window.addEventListener("beforeinstallprompt",ev=>{ev.preventDefault();installPrompt=ev;$("pwa-install").hidden=false;$("pwa-hint").hidden=true});
window.addEventListener("appinstalled",()=>{installPrompt=null;$("pwa-install").hidden=true;notify("Vacuum установлен как приложение")});
$("pwa-install").addEventListener("click",async()=>{if(!installPrompt)return;installPrompt.prompt();const r=await installPrompt.userChoice.catch(()=>null);installPrompt=null;$("pwa-install").hidden=true;if(r?.outcome==="dismissed")notify("Установку можно повторить из меню браузера")});
(()=>{const standalone=matchMedia("(display-mode: standalone)").matches||navigator.standalone;const ios=/iPhone|iPad|iPod/.test(navigator.userAgent)||(navigator.platform==="MacIntel"&&navigator.maxTouchPoints>1);
 const hint=$("pwa-hint");if(standalone){hint.textContent="Vacuum открыт как приложение.";hint.hidden=false}
 else if(ios){hint.textContent="На iPhone и iPad: кнопка «Поделиться» → «На экран Домой». Работает только по HTTPS или на этом компьютере.";hint.hidden=false}
 else if(!window.isSecureContext){hint.textContent="Установить как приложение можно только по HTTPS или на этом компьютере (localhost).";hint.hidden=false}
 else{hint.textContent="Значок «Установить» появится в адресной строке браузера (Chrome, Edge). Vacuum откроется отдельным окном.";hint.hidden=false}})();
// Folded blocks remember being opened: an expert who unfolds "Professional tools" once does not
// have to do it on every visit. Keyed by section and summary text (numbers stripped, since some
// summaries carry live counts). Only blocks inside pages; dialogs keep their own defaults.
(()=>{
 const key="vacuum-folds";let open={};try{open=JSON.parse(stored(key)||"{}")||{}}catch{open={}}
 const id=d=>{const s=d.querySelector(":scope>summary");const p=d.closest("section.page");return p&&s?p.id+":"+s.textContent.replace(/\d+/g,"").replace(/\s+/g," ").trim().slice(0,60):null};
 document.querySelectorAll("section.page details").forEach(d=>{
  const k=id(d);if(!k)return;
  if(k in open)d.open=open[k];
  d.addEventListener("toggle",()=>{open[k]=d.open;storePref(key,JSON.stringify(open))});
 });
})();
document.querySelectorAll("#nav a").forEach(a=>{if(!a.title)a.title=a.textContent.trim()});   // names for the narrow icon menu
