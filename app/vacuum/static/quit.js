// «Завершить работу и выйти» (v0.34.1): stops the server, the built-in Home Assistant, access from
// other devices and every process Vacuum started, then closes this panel. The desktop window and
// the tray icon close themselves when the server is gone (native_window.py, tray.py).
(()=>{
 const $=id=>document.getElementById(id),dialog=$("quit-dialog");
 let force=false,opener=null,running=false;
 const sleep=ms=>new Promise(r=>setTimeout(r,ms));
 function reset(){
  force=false;running=false;$("quit-busy").hidden=true;$("quit-progress").hidden=true;
  $("quit-go").textContent="Завершить и выйти";$("quit-go").disabled=false;$("quit-cancel").disabled=false;
 }
 function open(from){
  if(document.documentElement.classList.contains("remote-session"))return;
  opener=from||document.activeElement;reset();
  document.querySelectorAll("dialog[open]").forEach(d=>{if(d!==dialog)d.close()});
  if(!dialog.open)dialog.showModal();$("quit-title").focus();
 }
 async function alive(){
  try{const r=await fetch("/api/health",{cache:"no-store"});return r.ok}catch{return false}
 }
 function finished(stopped){
  const ha=stopped?.includes("home_assistant");
  dialog.close();
  const page=document.createElement("main");page.className="quit-page";page.setAttribute("role","main");
  const h=document.createElement("h1");h.textContent="Vacuum выключен";
  const p=document.createElement("p");p.className="muted";
  p.textContent="Сервер"+(ha?", встроенный Home Assistant":"")+" и все процессы Vacuum завершены. Снова включить — двойной щелчок по «Запустить Vacuum».";
  const hint=document.createElement("p");hint.className="quit-hint";hint.id="quit-hint";
  const b=document.createElement("button");b.type="button";b.className="primary";b.id="quit-close";b.textContent="Закрыть вкладку";
  b.addEventListener("click",()=>{window.close();setTimeout(()=>{hint.textContent="Браузер не дал закрыть вкладку сам — закройте её крестиком или клавишами "+(/Mac/.test(navigator.platform)?"⌘W":"Ctrl+W")+"."},300)});
  page.append(h,p,b,hint);
  // The panel stays in the page (its timers still find their elements) but is hidden: only this shows.
  document.body.append(page);document.documentElement.classList.add("vacuum-off");document.title="Vacuum выключен";b.focus();
  // A tab opened by Vacuum itself, or the desktop window, closes; an ordinary tab cannot be closed by a page.
  window.close();
 }
 async function go(){
  if(running)return;running=true;
  $("quit-go").disabled=true;$("quit-cancel").disabled=true;$("quit-busy").hidden=true;
  $("quit-progress").hidden=false;$("quit-progress-text").textContent="Останавливаем Home Assistant, доступ с телефона и сервер… Это может занять до минуты.";
  let result=null;
  try{result=await api("/api/system/quit","POST",{force})}
  catch(e){
   if(e.status===409){
    running=false;force=true;$("quit-progress").hidden=true;$("quit-cancel").disabled=false;$("quit-go").disabled=false;
    $("quit-busy").hidden=false;$("quit-busy").textContent="Оставшиеся шаги программы отменятся, ручное управление остановится. Начатая уборка продолжится.";
    $("quit-go").textContent="Завершить всё равно";$("quit-go").focus();return;
   }
   if(!e.transport){running=false;reset();$("quit-busy").hidden=false;$("quit-busy").textContent=e.message;return}
   // The connection broke: the server may already be stopping. The check below decides.
  }
  $("quit-progress-text").textContent="Сервер завершает работу…";
  for(let i=0;i<180&&await alive();i++)await sleep(500);
  if(await alive()){running=false;reset();$("quit-busy").hidden=false;$("quit-busy").textContent="Сервер всё ещё отвечает. Попробуйте ещё раз через минуту.";return}
  finished(result?.stopped);
 }
 $("quit-go").addEventListener("click",go);
 $("quit-cancel").addEventListener("click",()=>dialog.close());
 dialog.addEventListener("cancel",e=>{if(running)e.preventDefault()});
 dialog.addEventListener("close",()=>{if(!running)opener?.focus?.()});
 document.addEventListener("click",e=>{const t=e.target.closest("[data-quit]");if(t){e.preventDefault();open(t)}});
 window.vacuumQuit={open};
})();
