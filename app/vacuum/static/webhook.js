// Settings → «Подключение» → «Уведомления в другие сервисы» (v0.36.1, ТЗ DEV-06).
(()=>{
 const $=id=>document.getElementById(id);if(!$("webhook-box"))return;
 const when=t=>new Date(t*1000).toLocaleString("ru-RU",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
 function render(s){
  const last=s.last;
  $("webhook-state").textContent=!s.set?"Не задан.":"Отправляется на "+s.target+(last?(last.ok?" Последняя отправка "+when(last.at)+": доставлено.":" Последняя отправка "+when(last.at)+" не удалась: "+last.detail+"."):"");
  $("webhook-test").hidden=$("webhook-clear").hidden=!s.set;
  $("webhook-mode-row").hidden=!s.set;$("webhook-mode").value=s.mode||"all";
  $("webhook-url").placeholder=s.set?"Новый адрес (текущий скрыт)":"http://192.168.1.10:1880/vacuum";
 }
 const local=()=>authenticated&&!document.documentElement.classList.contains("remote-session");
 async function load(){if(!local()){$("webhook-box").hidden=true;$("webhook-box").previousElementSibling.hidden=true;return}try{render(await api("/api/webhook"))}catch{}}
 $("webhook-save").addEventListener("click",async()=>{const v=$("webhook-url").value.trim();if(!v){$("webhook-url").focus();return}
  try{render(await api("/api/webhook","POST",{url:v}));$("webhook-url").value=""}catch(e){$("webhook-state").textContent=e.message}});
 $("webhook-clear").addEventListener("click",async()=>{try{render(await api("/api/webhook","POST",{url:""}))}catch(e){$("webhook-state").textContent=e.message}});
 $("webhook-mode").addEventListener("change",async e=>{try{render(await api("/api/webhook/mode","POST",{mode:e.target.value}))}catch(err){$("webhook-state").textContent=err.message}});
 $("webhook-test").addEventListener("click",async()=>{const b=$("webhook-test");b.disabled=true;$("webhook-state").textContent="Отправляем проверку…";
  try{await api("/api/webhook/test","POST");render(await api("/api/webhook"))}catch(e){$("webhook-state").textContent=e.message}finally{b.disabled=false}});
 window.addEventListener("hashchange",()=>{if(location.hash==="#settings")load()});
 setTimeout(load,1600);
})();

// Only request configuration state from a local, authenticated settings page.
(()=>{
 const box=$("notify-channels"),url="/api/notifications",names=["telegram","mqtt"];
 const state=(name,text)=>$(name+"-state").textContent=text;
 const local=()=>authenticated&&!document.documentElement.classList.contains("remote-session");
 let version=0;
 function render(name,s){
  $(name+"-test").hidden=!s.enabled;
  $(name+"-clear").hidden=!s.enabled&&!s.invalid;
  $(name+"-mode").value=s.mode||"problems";
  if(s.cleanup_failed)return state(name,"Выключено. Не удалось удалить копию параметров из системного хранилища.");
  const status=s.mode==="problems"?"Только о проблемах.":"Все события робота.";
  const last=s.last?" "+new Date(s.last.at*1000).toLocaleString("ru-RU")+" · "+
   (s.last.ok?"Получение подтверждено.":s.last.kind==="overflow"?"Очередь заполнена. Событие пропущено.":"Нет подтверждения. Проверьте параметры и связь."):"";
  state(name,s.invalid?"Ошибка сохранённых настроек. Введите их заново.":s.enabled?"Включено. "+status+last:"Выключено.");
 }
 async function load(){
  const request=++version;
  box.hidden=!local();
  if(box.hidden)return;
  try{
   const all=await api(url);
   if(request===version)for(const name of names)render(name,all[name]);
  }catch(e){if(request===version)for(const name of names)state(name,e.message)}
 }
 for(const name of names){
  const form=$(name+"-form"),path=url+"/"+name;
  const controls=Array.from(form.elements);
  async function change(action){
   if(!local()||$(name+"-save").disabled)return;
   version++;
   const mode=$(name+"-mode").value;
   const data=name==="telegram"?{mode,token:$("telegram-token").value.trim(),chat:$("telegram-chat").value.trim()}:
    {mode,host:$("mqtt-host").value.trim(),port:Number($("mqtt-port").value),topic:$("mqtt-topic").value,
     tls:$("mqtt-tls").checked,username:$("mqtt-user").value,password:$("mqtt-password").value};
   for(const c of controls)c.disabled=true;
   state(name,action==="test"?"Отправляем проверку…":"Сохраняем…");
   try{
    if(action==="test"){
     const last=await api(path+"/test","POST");
     state(name,last.ok?"Получение подтверждено.":"Нет подтверждения. Проверьте параметры и связь.");
    }else{
     const s=action==="save"?await api(path,"POST",data):await api(path,"DELETE");
     form.reset();render(name,s);
    }
   }catch(e){state(name,e.message)}
   finally{for(const c of controls)c.disabled=false}
  }
  form.addEventListener("submit",e=>{e.preventDefault();change("save")});
  $(name+"-test").addEventListener("click",()=>change("test"));
  $(name+"-clear").addEventListener("click",()=>change("clear"));
 }
 document.querySelector('[data-jump="settings-connection"]').addEventListener("click",load);
 window.addEventListener("hashchange",()=>{
  if(location.hash==="#settings")load();
  else for(const name of names)$(name+"-form").reset();
 });
 document.addEventListener("vacuum:state",()=>{
  if(page==="settings"&&box.hidden&&local())load();
 });
})();
