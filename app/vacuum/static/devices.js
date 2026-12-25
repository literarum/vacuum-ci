// «На телефоне»: Vacuum on other devices in the same network (v0.34). On this computer the window
// turns access on, shows the address, a QR code (which carries the code) and the code itself; on
// another device it explains how to keep Vacuum on the home screen.
(()=>{
 const $=id=>document.getElementById(id),dialog=$("devices-dialog"),NS="http://www.w3.org/2000/svg";
 let data=null,timer=null,opener=null;
 const spaced=code=>code?code.slice(0,3)+" "+code.slice(3):"";
 function left(){
  if(!data?.code_until)return"";
  const s=Math.max(0,Math.round(data.code_until-Date.now()/1000));
  return s?"Действует ещё "+Math.floor(s/60)+":"+String(s%60).padStart(2,"0"):"Код устарел — нажмите «Новый код»";
 }
 function drawQr(q){
  const svg=$("devices-qr");svg.setAttribute("viewBox","0 0 "+q.size+" "+q.size);
  const bg=document.createElementNS(NS,"rect");bg.setAttribute("width",q.size);bg.setAttribute("height",q.size);bg.setAttribute("class","qr-bg");
  const path=document.createElementNS(NS,"path");path.setAttribute("d",q.path);path.setAttribute("class","qr-dots");
  svg.replaceChildren(bg,path);
 }
 function render(){
  const remote=!!data?.remote;
  $("devices-local").hidden=remote;$("devices-remote").hidden=!remote;
  if(remote)return;
  const on=!!(data.enabled&&data.running&&data.urls?.length);
  $("devices-enabled").checked=!!data.enabled;
  $("devices-on").hidden=!on;
  $("devices-windows").hidden=!(data.enabled&&data.platform==="win32");
  let status="";
  if(data.error)status=data.error;
  else if(data.enabled&&!data.running)status="Включаем…";
  else if(data.enabled&&!data.urls?.length)status="Этот компьютер не подключён к домашней сети: адрес для других устройств не найден. Подключитесь к Wi-Fi или кабелю и откройте окно снова.";
  else if(!data.enabled)status="Выключено: Vacuum доступен только на этом компьютере.";
  else status="Включено. Устройства в этой сети могут войти с кодом.";
  $("devices-status").textContent=status;
  if(on){
   $("devices-url").textContent=data.urls[0];
   $("devices-more").hidden=data.urls.length<2;
   $("devices-more").textContent=data.urls.length>1?"Другие адреса этого компьютера: "+data.urls.slice(1).join(", "):"";
   $("devices-code").textContent=spaced(data.code);$("devices-role").value=data.role;
   $("devices-left").textContent=left();
   if(data.qr)drawQr(data.qr);
  }
 }
 async function load(){
  try{data=await api("/api/lan");render()}
  catch(e){$("devices-status").textContent=e.message}
  clearTimeout(timer);
  if(dialog.open)timer=setTimeout(tick,1000);
 }
 let ticks=0;
 function tick(){
  if(!dialog.open)return;
  ticks++;
  // The address can change (another network): re-read every 15 s; the countdown every second.
  if(ticks%15===0||(data?.code_until&&data.code_until<Date.now()/1000))return load();
  $("devices-left").textContent=left();timer=setTimeout(tick,1000);
 }
 async function toggle(){
  const box=$("devices-enabled"),want=box.checked;box.disabled=true;
  $("devices-status").textContent=want?"Включаем…":"Выключаем…";
  try{data=await api("/api/lan","POST",{enabled:want});render();notify(want?"Вход с других устройств включён":"Вход с других устройств выключен")}
  catch(e){box.checked=!want;$("devices-status").textContent=e.message}
  finally{box.disabled=false}
 }
 window.vacuumDevices={open(from){opener=from||document.activeElement;if(!dialog.open)dialog.showModal();$("devices-title").focus();ticks=0;load()}};
 $("devices-enabled").addEventListener("change",toggle);
 // The choice belongs to the code: another choice is another code, the devices already in keep theirs.
 $("devices-role").addEventListener("change",async()=>{try{data=await api("/api/lan/code","POST",{role:$("devices-role").value});render()}catch(e){$("devices-role").value=data?.role||"full";notify(e.message,true)}});
 $("devices-new-code").addEventListener("click",async()=>{try{data=await api("/api/lan/code","POST",{role:$("devices-role").value});render()}catch(e){notify(e.message,true)}});
 $("devices-copy").addEventListener("click",async()=>{const t=$("devices-url").textContent;
  try{await navigator.clipboard.writeText(t);notify("Адрес скопирован")}catch{const r=document.createRange();r.selectNodeContents($("devices-url"));getSelection().removeAllRanges();getSelection().addRange(r)}});
 for(const id of ["devices-close","devices-done"])$(id).addEventListener("click",()=>dialog.close());
 dialog.addEventListener("close",()=>{clearTimeout(timer);opener?.focus?.()});
 document.addEventListener("click",e=>{const t=e.target.closest("[data-devices]");if(t){e.preventDefault();window.vacuumDevices.open(t)}});
})();
