"use strict";
/* v0.56 «Запуск извне»: an address for iOS Shortcuts, NFC, Home Assistant or Node-RED that does one thing. */
(()=>{
 const box=$("hooks-box");if(!box)return;
 const ACTIONS={clean:"Начать уборку",pause:"Пауза",resume:"Продолжить",stop:"Стоп",dock:"На станцию",away:"Отметить «Все ушли»",home:"Отметить «Мы дома»"};
 const local=()=>authenticated&&!document.documentElement.classList.contains("remote-session"),fail=e=>notify(e.message,true);
 function render(d){
  $("hooks-list").replaceChildren(...(d.hooks.length?d.hooks.map(h=>{
   const n=el("div",undefined,"set-row"),t=el("div",undefined,"set-text"),a=el("div",undefined,"actions"),on=el("input",undefined,"switch"),del=el("button","Удалить","danger");
   t.append(el("span",h.name,"set-name"),el("span",(h.what?"Начать уборку: "+h.what:ACTIONS[h.action])+(h.last_at?". "+date(h.last_at*1000)+" — "+h.last_text:". Ещё не вызывали")+".","muted"));
   on.type="checkbox";on.checked=h.enabled;on.setAttribute("role","switch");on.setAttribute("aria-label",h.name+": включён");
   on.addEventListener("change",async()=>{try{render(await api("/api/hooks/"+h.id,"PUT",{enabled:on.checked}))}catch(e){on.checked=!on.checked;fail(e)}});
   del.type="button";del.setAttribute("aria-label","Удалить адрес «"+h.name+"»");
   del.addEventListener("click",async()=>{if(!await ask("Удалить адрес «"+h.name+"»? Там, где он записан, он перестанет работать."))return;try{render(await api("/api/hooks/"+h.id,"DELETE"))}catch(e){fail(e)}});
   a.append(on,del);n.append(t,a);return n}):[el("p","Адресов пока нет.","muted")]));
  $("hooks-network").textContent=d.network?"Адреса работают в домашней сети.":"Сейчас адреса работают только на этом компьютере. Чтобы вызывать их с телефона, включите «Другие устройства» и создайте адрес после этого.";
 }
 async function load(){
  $("hooks-section").hidden=!local();if(!local())return;
  try{const [d,r]=await Promise.all([api("/api/hooks"),api("/api/recipes")]),old=$("hook-recipe").value;render(d);
   $("hook-recipe").replaceChildren(new Option("Весь дом","whole"),...r.recipes.map(x=>new Option(x.name,x.id)));if([...$("hook-recipe").options].some(o=>o.value===old))$("hook-recipe").value=old}catch{}
 }
 const fields=()=>{$("hook-recipe-row").hidden=$("hook-action").value!=="clean"};
 $("hook-action").addEventListener("change",fields);fields();
 $("hook-form").addEventListener("submit",async e=>{
  e.preventDefault();const action=$("hook-action").value,pick=$("hook-recipe").selectedOptions[0];
  const name=$("hook-name").value.trim()||(action==="clean"?pick.textContent:ACTIONS[action]).slice(0,80);
  try{const r=await api("/api/hooks","POST",{name,action,...(action==="clean"?{recipe:pick.value}:{})});
   $("hook-name").value="";$("hook-url").value=r.url;$("hook-new").hidden=false;$("hook-url").focus();$("hook-url").select();await load()}catch(x){fail(x)}
 });
 $("hook-copy").addEventListener("click",async()=>{const i=$("hook-url");i.select();try{await navigator.clipboard.writeText(i.value);notify("Адрес скопирован.")}catch{notify("Выделите адрес и скопируйте его вручную.")}});
 $("hook-hide").addEventListener("click",()=>{$("hook-url").value="";$("hook-new").hidden=true});
 window.addEventListener("hashchange",()=>{if(location.hash==="#settings")load();else{$("hook-url").value="";$("hook-new").hidden=true}});
 let first=true;document.addEventListener("vacuum:state",()=>{if(first&&page==="settings"){first=false;load()}});
 document.querySelector('[data-jump="settings-connection"]')?.addEventListener("click",load);
})();
