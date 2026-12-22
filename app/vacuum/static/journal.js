"use strict";
// Connection journal (v0.30): what Vacuum did while installing and starting the built-in Home
// Assistant and while signing in to ECOVACS, step by step, with a plain hint for an error and
// Home Assistant's own log underneath. Only on the computer where Vacuum runs; secrets are
// masked by the server before anything reaches this window.
(()=>{
 const dialog=$("journal-dialog");if(!dialog)return;
 const LEVEL={ok:"Готово",info:"Шаг",warn:"Внимание",error:"Ошибка"};
 const SOURCE={ha:"Home Assistant",ecovacs:"ECOVACS",setup:"Подключение"};
 const STATE={running:["ok","Работает"],installing:["busy","Устанавливается"],starting:["busy","Запускается"],error:["error","Ошибка"],stopped:["idle","Остановлен"],off:["idle","Не запущен"]};
 let data=null,timer=0,opener=null;
 const time=t=>new Date(t*1000).toLocaleTimeString("ru-RU",{hour:"2-digit",minute:"2-digit",second:"2-digit"});
 const day=t=>new Date(t*1000).toLocaleDateString("ru-RU",{day:"numeric",month:"short"});
 function render(){
  const st=data.status||{},[tone,label]=STATE[st.state]||["idle",st.state||"—"];
  const pill=$("journal-pill");pill.className="journal-pill "+tone;pill.textContent=label;
  $("journal-meta").textContent=["Home Assistant "+(st.version||""),{docker:"в Docker",wsl:"в WSL",python:"на этом компьютере"}[st.engine]||"",st.url&&st.state==="running"?st.url.replace("http://",""):""].filter(Boolean).join(" · ");
  renderProgress($("journal-progress"),st);
  const entries=data.entries||[],last=[...entries].reverse().find(e=>e.level==="error"),
   failed=st.state==="error"||last&&entries.indexOf(last)>=entries.length-3&&!entries.slice(entries.indexOf(last)+1).some(e=>e.level==="ok");
  const problem=$("journal-problem");problem.hidden=!failed;
  if(failed){$("journal-problem-title").textContent=st.state==="error"?"Home Assistant не запустился":"Последний шаг не удался";
   $("journal-problem-text").textContent=st.state==="error"?(st.error||"").split(" Журнал:")[0]:last.text;
   $("journal-problem-hint").textContent=(st.state==="error"?st.hint:last.hint)||""}
  const list=$("journal-list");
  if(!entries.length)list.replaceChildren(el("li","Пока записей нет: журнал появится, когда Vacuum начнёт готовить Home Assistant.","empty"));
  else{
   let prev="";const rows=[];
   const shown=failed?(st.state==="error"?entries.findLast(e=>e.level==="error"):last):null;
   entries.slice(-80).reverse().forEach(e=>{
    const d=day(e.t);if(d!==prev){rows.push(el("li",d,"journal-day"));prev=d}
    const li=el("li",undefined,"journal-entry "+e.level),head=el("div",undefined,"journal-line");
    head.append(el("time",time(e.t)),el("span",SOURCE[e.source]||e.source,"journal-source"),el("span",LEVEL[e.level]||"","visually-hidden"));
    li.append(head,el("p",e.text));if(e.hint&&e!==shown)li.append(el("p",e.hint,"journal-hint"));rows.push(li)});
   list.replaceChildren(...rows)}
  $("journal-path").textContent=data.log_path?"Файл: "+data.log_path:"Home Assistant ещё не запускался.";
  $("journal-log").textContent=data.log||"Записей Home Assistant пока нет.";
  $("journal-retry").hidden=!["error","stopped","off"].includes(st.state)||!st.managed&&st.state==="off"&&!entries.length;
 }
 async function load(){
  try{data=await api("/api/setup/local-ha/journal");render()}
  catch(e){$("journal-list").replaceChildren(el("li",e.message||"Журнал доступен только на компьютере, где запущен Vacuum.","empty"));$("journal-problem").hidden=true}
  clearTimeout(timer);if(dialog.open)timer=setTimeout(load,["installing","starting"].includes(data?.status?.state)?2000:6000);
 }
 function report(){
  const st=data?.status||{},lines=["Vacuum "+(data?.vacuum||"")+" · "+(data?.platform||"")+" · Home Assistant "+(st.version||"")+" ("+(st.engine||"движок не выбран")+")",
   "Состояние: "+(STATE[st.state]?.[1]||st.state)+(st.error?" — "+st.error:""),""];
  (data?.entries||[]).forEach(e=>lines.push(day(e.t)+" "+time(e.t)+" ["+(LEVEL[e.level]||e.level)+"] "+(SOURCE[e.source]||e.source)+": "+e.text));
  if(data?.log)lines.push("","--- Журнал Home Assistant (последние строки) ---",data.log);
  return lines.join("\n");
 }
 async function copy(){
  const text=report(),b=$("journal-copy");
  try{await navigator.clipboard.writeText(text)}
  catch{const t=el("textarea");t.value=text;t.setAttribute("readonly","");t.className="visually-hidden";dialog.append(t);t.select();document.execCommand("copy");t.remove()}
  b.textContent="Скопировано";setTimeout(()=>{b.textContent="Скопировать отчёт"},2000);
 }
 window.vacuumJournal={open(from){opener=from||document.activeElement;if(!dialog.open)dialog.showModal();$("journal-title").focus();load()}};
 $("journal-close").addEventListener("click",()=>dialog.close());
 $("journal-copy").addEventListener("click",copy);
 $("journal-retry").addEventListener("click",async()=>{const b=$("journal-retry");b.disabled=true;
  try{await api("/api/setup/local-ha/start","POST",{});await load()}catch(e){notify(e.message,true)}finally{b.disabled=false}});
 dialog.addEventListener("close",()=>{clearTimeout(timer);opener?.focus?.()});
 document.addEventListener("click",e=>{const t=e.target.closest("[data-journal]");if(t){e.preventDefault();window.vacuumJournal.open(t)}});
})();
