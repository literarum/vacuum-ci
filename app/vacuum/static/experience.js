/* UX shell: read-only guidance and explicit user-triggered actions. */
(() => {
"use strict";
// Message translations live in i18n.js (shared by every module).
let noticeTimer=null, next=null;
function update(){
 window.onboarding?.update();
 const state=current.state||{},online=authenticated&&current.online,sim=current.provider==="simulator";
 $("connection-help").hidden=online||(!authenticated&&!current.transportError);
 const none=!current.transportError&&current.provider==="none";
 $("connection-connect").hidden=!none;$("connection-retry").hidden=none;$("connection-journal").hidden=!(localHa?.managed&&["installing","starting","error"].includes(localHa.state));$("connection-help").classList.toggle("info",none);
 $("connection-message").textContent=current.transportError?"Сервер Vacuum недоступен. Дважды щёлкните «Запустить Vacuum» в папке приложения.":none?"Войдите аккаунтом ECOVACS — карта, комнаты и заряд появятся сами.":localHaText()||"Приложение работает, но нет актуальных данных робота. Проверьте питание, сеть и подключение.";
 if(!online&&current.provider==="home_assistant")pollLocalHa();
 // Idle: starting is already the big button under the map, so this card points to the next habit instead.
 const ready=online&&["idle","docked"].includes(state.status);
 const suggestions={cleaning:["pause","Приостановить уборку"],paused:["resume","Продолжить уборку"],returning:["cancel_dock","Отменить возврат"],moving:["stop","Остановить движение"]};
 const choice=suggestions[state.status];
 next=choice?.[0]||null;
 const here=current.here?.active,away=ready&&!selected.size&&state.status!=="docked"&&!!window.here?.away();
 $("next-action-title").textContent=current.provider==="none"?"Подключить робота":here?"Идёт уборка с места":away?"Робот не на станции":ready?(selected.size?"Комнаты выбраны":window.nextScheduled?"Следующая уборка":"Пусть робот убирает сам"):!online?"Проверить подключение":choice?.[1]||"Проверьте состояние";
 $("next-action-detail").textContent=current.provider==="none"?"Два шага прямо здесь: выберите способ подключения и найдите робота в своём аккаунте.":here?(current.here.note||"Vacuum ведёт уборку сам; ход — под картой."):away?"«Начать уборку здесь» — робот уберёт там, где стоит.":ready?(selected.size?"Выбрано комнат: "+selected.size+". Нажмите «Убрать выбранные» под картой.":(window.nextScheduled?"Следующая уборка по расписанию: "+window.nextScheduled.text+" («"+window.nextScheduled.name+"»).":"Задайте дни и время.")):!online?"Управление отключено до получения актуального состояния.":next?(blockedReason(next)||({pause:"Робот остановится и сможет продолжить с этого места.",resume:"Уборка продолжится с места паузы.",cancel_dock:"Робот остановится там, где он сейчас.",stop:"Робот остановится."}[next]||"")):"Используйте доступные команды или дождитесь завершения операции.";
 const notConnected=current.provider==="none";
 // v0.47: with rooms chosen the card's button cleans them — same as the button under the map.
 const picked=ready&&!away&&selected.size>0;
 $("next-action").textContent=notConnected?"Как подключить":away?"Начать уборку здесь":picked?"Убрать выбранные · "+selected.size:ready?(window.nextScheduled?"Открыть план":"Составить план"):choice?.[1]||"Нет действия";
 $("next-action").disabled=away?!!window.here.reason():picked?$("ov-clean").disabled:notConnected||ready?false:!next||!can(next);
 $("next-action").dataset.go=ready&&!away&&!picked?"plans":"";$("next-action").dataset.clean=picked?"1":"";$("next-action").dataset.here=away?"1":"";
 if(online&&busy?.action==="stop"){
  $("next-action-title").textContent="Остановка запрошена";
  $("next-action-detail").textContent="Проверьте, остановился ли робот. Если он продолжает движение, нажмите кнопку на корпусе.";
  const b=$("next-action");b.textContent="Открыть журнал";b.disabled=false;
  b.dataset.go="history";b.dataset.clean="";b.dataset.here="";
 }else if(online&&current.start_pending){
  $("next-action-title").textContent="Проверьте состояние робота";
  $("next-action-detail").textContent="Если уборка уже началась, повторять команду не нужно.";
  const b=$("next-action");b.textContent="Открыть журнал";b.disabled=false;
  b.dataset.go="history";b.dataset.clean="";b.dataset.here="";
 }
 if(!online&&!notConnected){
  const b=$("next-action");b.textContent="Проверить подключение";b.disabled=false;
  b.dataset.go="diagnostics";b.dataset.clean="";b.dataset.here="";
 }
 $("control-reason").textContent=current.start_pending&&online?$("start-wait").textContent:current.provider==="none"?"":online?(["cleaning","paused","returning","servicing","moving"].includes(state.status)?"":blockedReason("start")||""): "Команды недоступны до восстановления связи.";
 $("rooms-all").disabled=!authenticated||!current.online||!!mapData.stale||!mapData.rooms?.some(r=>r.cleanable!==false);
 $("rooms-none").disabled=!selected.size;
}
// While the built-in Home Assistant starts (up to a minute after launch), say so instead of "no data".
let localHa=null,localHaAt=0;
function localHaText(){
 if(!localHa?.managed||current.provider!=="home_assistant")return "";
 if(["installing","starting"].includes(localHa.state))return "Встроенный Home Assistant запускается в фоне ("+(localHa.step_text||"подготовка").toLowerCase()+(typeof localHa.progress==="number"?", "+localHa.progress+" %":"")+"). Данные робота появятся, как только он будет готов.";
 if(localHa.state==="error")return "Встроенный Home Assistant не запустился: "+(localHa.error||"")+" Откройте «Подключить робота» — мастер попробует снова.";
 return "";
}
async function pollLocalHa(){
 if(Date.now()-localHaAt<5000)return;localHaAt=Date.now();
 try{localHa=await api("/api/setup/local-ha");update()}catch{localHa=null}
}
function navigate(){
 // v0.54: five sections; the pages of the open one are listed in the menu (computer) or as tabs (phone).
 const group=document.querySelector(`#nav a[href="#${page}"]`)?.closest(".nav-group");
 document.querySelectorAll("#nav .nav-group").forEach(g=>g.classList.toggle("open",g===group));
 document.querySelectorAll("[data-bottom]").forEach(a=>{if(a.dataset.bottom===group?.dataset.group)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current")});
 const tabs=$("section-tabs"),links=[...(group?.querySelectorAll("a")||[])].filter(a=>!a.hasAttribute("data-advanced")||a.hash==="#"+page||!document.documentElement.classList.contains("workspace-simple"));
 tabs.hidden=links.length<2;
 tabs.replaceChildren(...links.map(l=>{const a=el("a",l.querySelector("span").textContent);a.href=l.hash;if(l.hash==="#"+page)a.setAttribute("aria-current","page");return a}));
 tabs.querySelector("[aria-current]")?.scrollIntoView({block:"nearest",inline:"center"});
 update();
}
function notice(text,err){
 clearTimeout(noticeTimer);
 if(!err&&text)noticeTimer=setTimeout(()=>{if($("notice").textContent===text)$("notice").textContent=""},7000);
}
$("next-action").addEventListener("click",()=>{if(current.provider==="none")window.vacuumSetup?.open();else if($("next-action").dataset.here)window.here?.start();else if($("next-action").dataset.clean)$("ov-clean").click();else if($("next-action").dataset.go)location.hash="#"+$("next-action").dataset.go;else if(next&&can(next))send(next)});
$("connection-retry").addEventListener("click",()=>{if(!authenticated){bootstrap();return}refresh()});
$("rooms-all").addEventListener("click",()=>{if(!current.online||mapData.stale)return;selected=new Set(mapData.rooms.filter(r=>r.cleanable!==false).map(r=>r.id));renderMap()});
$("rooms-none").addEventListener("click",()=>{selected.clear();renderMap()});
document.querySelector(".skip-link").addEventListener("click",e=>{e.preventDefault();$("main-content").focus()});
$("show-password").addEventListener("click",()=>{const showing=$("token").type==="password";$("token").type=showing?"text":"password";$("show-password").textContent=showing?"Скрыть пароль":"Показать пароль";$("show-password").setAttribute("aria-pressed",String(showing))});
$("login").addEventListener("close",()=>{$("token").type="password";$("show-password").textContent="Показать пароль";$("show-password").setAttribute("aria-pressed","false")});
function toggleMapFocus(){const focused=$("mapstudio").classList.toggle("map-focus");$("ms-focus").setAttribute("aria-pressed",String(focused));$("ms-focus").textContent=focused?"Выйти из фокуса":"Режим фокусировки";$("ms-focus-exit").hidden=!focused;if(focused){document.querySelector(".ms-canvas-panel").scrollIntoView({block:"start"});$("ms-focus-exit").focus({preventScroll:true})}else{$("ms-focus").focus()}}
$("ms-focus").addEventListener("click",toggleMapFocus);
$("ms-focus-exit").addEventListener("click",toggleMapFocus);
$("ms-help").addEventListener("click",()=>{if(!document.querySelector("dialog[open]"))$("map-help-dialog").showModal()});
$("map-help-close").addEventListener("click",()=>$("map-help-dialog").close());
$("map-help-done").addEventListener("click",()=>$("map-help-dialog").close());
/* v0.52 (Apple HIG: Tab bars): a tap on the tab of the page you are on brings you back to its top,
   as on iPhone — the browser would otherwise jump to the page's anchor and hide its title. */
document.addEventListener("click",e=>{
 const a=e.target.closest?.('a[href^="#"]');if(!a||e.defaultPrevented||e.button||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
 const id=a.getAttribute("href").slice(1);
 if(!document.getElementById(id)?.classList.contains("page"))return;
 // Close the drawer during activation, before the browser schedules hashchange.
 $("sidebar").classList.remove("open");
 $("menu-toggle").setAttribute("aria-expanded","false");
 if(id!==page)return;
 e.preventDefault();
 window.scrollTo({top:0,behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth"});
});
/* v0.52 (Apple HIG: Typography, minimum 11 pt): map labels are drawn in the map's own units, so on a phone
   a 12-unit name could shrink to 4 px. Each label is kept at least 11 px on screen, whatever the scale. */
const MIN_LABEL=11;let labelFrame=0;
function legible(){labelFrame=0;
 for(const v of document.querySelectorAll("main svg")){if(!v.querySelector("text"))continue;const m=v.getScreenCTM?.();const k=m?Math.hypot(m.a,m.b):0;if(!k)continue;
  for(const t of v.querySelectorAll("text")){if(!t.dataset.fs)t.dataset.fs=String(parseFloat(getComputedStyle(t).fontSize)||12);const base=Number(t.dataset.fs),need=MIN_LABEL/k;t.style.fontSize=base<need?need+"px":""}}
}
const legibleSoon=()=>{if(!labelFrame)labelFrame=requestAnimationFrame(legible)};
new MutationObserver(legibleSoon).observe($("main-content"),{childList:true,subtree:true,attributes:true,attributeFilter:["hidden","viewBox"]});
window.addEventListener("resize",legibleSoon);legibleSoon();
// The sidebar list scrolls without a bar (v0.37); when sections are hidden below, its edge fades.
{const n=document.querySelector("#sidebar>nav");const hint=()=>n.classList.toggle("more-below",n.scrollHeight-n.scrollTop-n.clientHeight>4);
 n.addEventListener("scroll",hint,{passive:true});const ro=new ResizeObserver(()=>requestAnimationFrame(hint));ro.observe(n);n.querySelectorAll(".nav-group").forEach(g=>ro.observe(g));hint()}
window.experience={update,navigate,notice,translate:v=>I18N.message(v)};
navigate();
})();
