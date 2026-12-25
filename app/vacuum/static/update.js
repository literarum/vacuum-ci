// Settings → «Обновление» (v0.36.0): one button instead of «delete the folder, download, unpack».
// Vacuum checks GitHub once a day on its own and says so in the notice line when a new version exists.
(()=>{
 const $=id=>document.getElementById(id),box=$("update-box");
 if(!box)return;
 const DAY=24*3600*1000,KEY="vacuum.update.checked";
 let state=null,offer=null;
 const ago=at=>{const m=Math.round((Date.now()/1000-at)/60);return m<1?"только что":m<60?m+" мин назад":Math.round(m/60)+" ч назад"};
 function render(){
  if(!state)return;
  $("update-current").textContent=state.current;
  const last=state.last,pend=state.pending,c=offer||state.check;
  let line="",tone="";
  if(last&&last.status==="failed"&&!pend){line="Прошлое обновление не установилось: "+(last.error||"неизвестная причина")+". Работает прежняя версия.";tone="bad"}
  else if(pend)line="Версия "+pend.version+" скачана и установится при следующем запуске Vacuum.";
  else if(c?.status==="access_required"||c?.status==="check_failed"){line=c.message;tone="bad"}
  else if(c&&c.available)line="Доступна версия "+c.latest+(c.source==="branch"?" (основная ветка на GitHub)":"")+".";
  else if(c)line="Установлена последняя версия."+(state.checked_at?" Проверено "+ago(state.checked_at)+".":"");
  else if(last&&last.status==="installed"&&last.version===state.current)line="Обновлено с версии "+last.from+" "+(last.at||"")+".";
  else line="Vacuum сам проверяет GitHub раз в день. Можно проверить сейчас.";
  $("update-line").textContent=line;$("update-line").className="update-line "+tone;
  const install=$("update-install");
  install.hidden=!(c&&c.available)||!!pend;install.textContent=c&&c.available?"Обновить до "+c.latest:"Обновить";
  install.disabled=!state.can_restart||state.busy;
  $("update-restart-hint").hidden=state.can_restart||install.hidden;
  $("update-notes").hidden=!(c&&c.available&&c.notes);$("update-notes-text").textContent=c?.notes||"";
  $("update-link").hidden=!c?.link;if(c?.link)$("update-link").href=c.link;
  $("update-token-state").textContent=state.token_set?"Ключ сохранён.":"Ключ не задан.";
  $("update-token-clear").hidden=!state.token_set;$("update-token-box").hidden=!state.token_set&&c?.status!=="access_required";
  const back=$("update-rollback");back.hidden=!state.previous||state.previous===state.current||!!pend;
  back.textContent="Вернуть версию "+(state.previous||"");back.disabled=!state.can_restart||state.busy;
 }
 const allowed=()=>authenticated&&!document.documentElement.classList.contains("remote-session");
 async function load(){if(!allowed())return;try{state=await api("/api/update");render()}catch{}}
 async function check(force,quiet){
  const b=$("update-check");b.disabled=true;if(!quiet)$("update-line").textContent="Проверяем GitHub…";
  try{offer=await api("/api/update/check","POST",{force,background:quiet});if(offer.status!=="access_required"&&offer.status!=="check_failed")localStorage.setItem(KEY,String(Date.now()));await load();
   if(offer.available&&quiet)notify("Доступна новая версия Vacuum "+offer.latest+". Обновить — «Настройки» → «Обновление».");
   if(!quiet)$("update-line").focus?.()}
  catch(e){if(!quiet){$("update-line").textContent=e.message;$("update-line").className="update-line bad"}}
  finally{b.disabled=false}
 }
 async function waitBack(){
  // The new version starts on a new address: the launcher opens it in a new tab.
  const p=$("update-line");let n=0;
  const tick=async()=>{n++;try{const r=await fetch("/api/health",{cache:"no-store"});if(r.ok&&n<5){setTimeout(tick,1500);return}}catch{}
   p.textContent="Перезапуск с новой версией. Новая вкладка откроется сама."};
  setTimeout(tick,1500);
 }
 $("update-check").addEventListener("click",()=>check(true,false));
 $("update-install").addEventListener("click",async()=>{
  const v=offer?.latest||state?.check?.latest;
  if(!await ask("Обновить Vacuum до версии "+v+"?\n\nVacuum скачает новую версию с GitHub, закроется и запустится заново (1–3 минуты). Настройки, карты, история и вход в ECOVACS сохранятся. Уборка, уже идущая на роботе, не прервётся."))return;
  const b=$("update-install");b.disabled=true;$("update-check").disabled=true;$("update-line").className="update-line";
  $("update-line").textContent="Скачиваем версию "+v+"…";
  try{await api("/api/update/install","POST");waitBack()}
  catch(e){$("update-line").textContent=e.message;$("update-line").className="update-line bad";b.disabled=false;$("update-check").disabled=false}
 });
 $("update-rollback").addEventListener("click",async()=>{
  if(!await ask("Вернуть Vacuum к версии "+state.previous+"?\n\nVacuum закроется и запустится с прежней версией. Настройки, карты и история сохранятся."))return;
  $("update-rollback").disabled=true;$("update-line").className="update-line";$("update-line").textContent="Возвращаем версию "+state.previous+"…";
  try{await api("/api/update/rollback","POST");waitBack()}catch(e){$("update-line").textContent=e.message;$("update-line").className="update-line bad";$("update-rollback").disabled=false}
 });
 $("update-token-save").addEventListener("click",async()=>{
  const v=$("update-token").value.trim();if(!v){$("update-token").focus();return}
  try{await api("/api/update/token","POST",{token:v});$("update-token").value="";offer=null;await load();check(true,false)}
  catch(e){$("update-token-state").textContent=e.message}
 });
 $("update-token-clear").addEventListener("click",async()=>{try{await api("/api/update/token","POST",{token:""});await load()}catch(e){$("update-token-state").textContent=e.message}});
 // Once a day, quietly, after the page has settled.
 setTimeout(async()=>{await load();if(allowed()&&Date.now()-Number(localStorage.getItem(KEY)||0)>DAY&&state&&!state.pending)check(false,true)},8000);
 window.addEventListener("hashchange",()=>{if(location.hash==="#settings")load()});
 setTimeout(load,1500);
})();
