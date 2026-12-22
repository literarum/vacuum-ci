/* In-app connection setup and first robot run. Talks only to /api/setup on this computer. */
"use strict";
(()=>{
 const dialog=$("setup-dialog"), steps=[...dialog.querySelectorAll("[data-setup-step]")];
 const order=steps.map(s=>s.dataset.setupStep);
 const titles={scan:"Подключение робота",details:"Вход в аккаунт ECOVACS",check:"Проверка связи",done:"Готово"};
 // Two ways only (v0.27): the ECOVACS account (Home Assistant run by Vacuum itself) or the person's own Home Assistant.
 let index=0, info=null, devices=[], chosen="", busy=false, tested=false, returnFocus=null, cert="", probed=false, haSigned="", loginTimer=0;
 // Automatic path: the server tells which situation we are in (setup_auto.py), the wizard
 // opens the step that matters and moves on by itself when there is only one sensible choice.
 let scanData=null, scanning=false, autoTimer=0, typingTimer=0;
 const providerName={account:"аккаунт ECOVACS",home_assistant:"свой Home Assistant"};
 let way="account";
 const setProvider=v=>{way=v==="home_assistant"?"home_assistant":"account"};
 const provider=()=>way;
 // "Аккаунт ECOVACS" is Home Assistant run by Vacuum itself: the server-side API is the same.
 const apiProvider=()=>"home_assistant";
 let localUrl="", localStatus=null, localTimer=0, localWanted=false, localBusy=false, localSigned=false, localError="";
  const error=t=>{$("setup-error").textContent=t?I18N.message(t):""};

 function values(){
  const p=provider();
  if(p==="account")return {HA_URL:localUrl,...(chosen?{HA_ENTITY:chosen}:{}),HA_MAP_ENTITY:$("setup-map").value};
  return {HA_URL:$("setup-ha-url").value,HA_TOKEN:$("setup-ha-token").value,...(chosen?{HA_ENTITY:chosen}:{}),HA_MAP_ENTITY:$("setup-map").value,...(cert?{HA_TLS_CERT:cert}:{})};
 }
 function credentialsReady(){
  const p=provider();
  if(p==="account")return !!localUrl&&localSigned;
  return !!$("setup-ha-url").value.trim()&&!!($("setup-ha-token").value.trim()||info?.secrets?.HA_TOKEN||haSigned===haUrl());
 }
 const haUrl=()=>$("setup-ha-url").value.trim().replace(/\/+$/,"");
 function signedIn(){clearInterval(loginTimer);haSigned=haUrl();$("setup-ha-login-status").textContent="Вход выполнен: Vacuum получил собственный токен Home Assistant. Ищем робота…";$("setup-ha-token").placeholder="Получен через вход в Home Assistant";updateNext();discover()}
 function haLogin(){
  const url=haUrl();if(!url){$("setup-ha-login-status").textContent="Сначала укажите адрес Home Assistant.";$("setup-ha-url").focus();return}
  const w=window.open("/api/setup/ha-login?url="+encodeURIComponent(url)+(cert?"&cert="+encodeURIComponent(cert):""),"vacuum-ha-login","width=520,height=720");
  $("setup-ha-login-status").textContent=w?"Войдите в открывшемся окне Home Assistant…":"Браузер заблокировал окно входа — разрешите всплывающие окна для Vacuum.";
  clearInterval(loginTimer);const until=Date.now()+600000;
  loginTimer=setInterval(async()=>{if(Date.now()>until||!dialog.open){clearInterval(loginTimer);return}
   try{const r=await api("/api/setup/ha-login/status?url="+encodeURIComponent(url));if(r.ready)signedIn();else if(r.failed){clearInterval(loginTimer);$("setup-ha-login-status").textContent="Home Assistant не выдал доступ. Попробуйте ещё раз или вставьте токен вручную."}}catch{}},2000);
 }
 window.addEventListener("message",e=>{if(e.origin===location.origin&&e.data?.type==="vacuum-ha-login"&&dialog.open)api("/api/setup/ha-login/status?url="+encodeURIComponent(haUrl())).then(r=>{if(r.ready)signedIn()}).catch(()=>{})});
 function show(i){
  index=Math.max(0,Math.min(order.length-1,i));const name=order[index];
  steps.forEach((s,n)=>s.hidden=n!==index);
  $("setup-title").textContent=name==="scan"&&scanData?.scenario==="repair"?"Восстановление связи":name==="details"&&way==="home_assistant"?"Свой Home Assistant":titles[name];
  const at=index-1; // "scan" is a quick look around, not a step the person takes
  $("setup-step-label").textContent=at<0?"Подключение":"Шаг "+(at+1)+" из "+(order.length-1);
  dialog.querySelector(".setup-progress").hidden=at<0;
  dialog.querySelectorAll(".setup-progress li").forEach((li,n)=>{li.classList.toggle("on",n===at);li.classList.toggle("done",n<at)});
  for(const el of dialog.querySelectorAll("[data-setup-for]"))el.hidden=el.dataset.setupFor!==provider();
  $("setup-back").hidden=index===0||name==="done"||(name==="details"&&scanData?.scenario==="fresh");
  $("setup-finish").hidden=name!=="done";
  dialog.querySelector(".setup-alt").hidden=name==="check"||name==="done"||name==="scan";
  clearTimeout(autoTimer);
  error("");updateNext();
  $("setup-title").focus({preventScroll:true});
  if(name==="check")runTest();
  if(name==="details"&&provider()==="home_assistant"&&!$("setup-ha-url").value&&!probed)probeHa();
  $("setup-discover").hidden=name==="details"&&provider()==="account";
  if(name==="details"&&provider()==="account")startLocal();else stopLocalPoll();
 }
 function updateNext(){
  const name=order[index],b=$("setup-next");
  if(name==="scan"){
   b.hidden=false;const sc=scanData?.scenario,rec=scanData?.recommended;
   b.textContent=scanning?"Ищем…":sc==="repair"?"Исправить":sc==="connected"?(scanData.hint==="map"?"Выбрать карту":"Изменить подключение"):rec?"Продолжить: "+providerName[rec.provider]:"Далее";
   b.disabled=scanning||!scanData||sc==="blocked";$("setup-discover").disabled=busy;return}
  // Signing in finds the robot and moves on by itself; the button is only for several robots.
  b.hidden=name==="done"||(name==="details"&&way==="account"&&!(localSigned&&devices.length>1));
  b.textContent=name==="details"?"Проверить подключение":name==="check"?(busy?"Подключаем…":"Проверить ещё раз"):"Далее";
  b.disabled=busy||(name==="details"&&(!credentialsReady()||!chosen));
  $("setup-discover").disabled=busy||!credentialsReady();
 }
 function renderDevices(list,maps){
  devices=list;const box=$("setup-devices");
  box.replaceChildren(el("legend",list.length>1?"Выберите робота":"Найден робот"));
  if(!list.some(d=>d.id===chosen))chosen=list.filter(d=>!d.ambiguous).length===1?list.find(d=>!d.ambiguous).id:"";
  for(const d of list){
   const label=el("label",undefined,"choice"),r=el("input");r.type="radio";r.name="setup-device";r.value=d.id;r.checked=d.id===chosen;r.disabled=!!d.ambiguous;
   r.addEventListener("change",()=>{chosen=d.id;tested=false;updateNext()});
   const text=el("span"),meta=[d.model,d.state&&"сейчас: "+(labels[d.state]||d.state),d.battery!=null&&"заряд "+Math.round(d.battery)+"%"].filter(Boolean).join(" · ");
   text.append(el("strong",d.name),el("small",d.ambiguous?"Имя совпадает с частью имени другого робота"+(d.conflicts?.length?" («"+d.conflicts.join("», «")+"»)":"")+": облако ECOVACS ищет робота по похожему имени и может перепутать их. Переименуйте одного в приложении ECOVACS HOME и нажмите «Найти роботов» снова.":meta||d.id));
   label.append(r,text);box.append(label);
  }
  box.hidden=!list.length;
  const mapField=$("setup-map-field");mapField.hidden=apiProvider()!=="home_assistant"||!maps?.length;
  if(maps?.length){const sel=$("setup-map"),keep=sel.value||info?.values?.HA_MAP_ENTITY;sel.replaceChildren(new Option("Без карты — только список комнат",""),...maps.map(m=>new Option(m.name+" ("+m.id+")",m.id)));sel.value=maps.some(m=>m.id===keep)?keep:maps[0].id}
  updateNext();
 }
 async function probeHa(force=false){
  probed=true;$("setup-discover-status").textContent="Ищем Home Assistant в домашней сети…";
  try{const r=await api("/api/setup/ha-probe","POST",{});
   if(r.url&&(force||!$("setup-ha-url").value)){$("setup-ha-url").value=r.url;cert="";$("setup-discover-status").textContent="Найден Home Assistant: "+r.url+"."+(credentialsReady()?"":" Нажмите «Войти через Home Assistant».");if(credentialsReady())discover();else $("setup-ha-login").focus()}
   else if(force||!$("setup-ha-url").value)$("setup-discover-status").textContent="Home Assistant по обычным адресам не найден — введите адрес вручную (его видно в строке браузера, когда открыт Home Assistant).";
  }catch{$("setup-discover-status").textContent=""}
  updateNext();
 }
 async function discover(){
  if(busy||!credentialsReady())return;busy=true;updateNext();error("");
  $("setup-discover-status").textContent="Ищем роботов в вашем аккаунте…";
  try{
   $("setup-cert").hidden=true;
   const r=await api("/api/setup/discover","POST",{provider:apiProvider(),values:values()});
   if(r.certificate){$("setup-cert-fp").textContent=r.certificate.fingerprint;$("setup-cert").hidden=false;$("setup-cert").dataset.der=r.certificate.der;$("setup-discover-status").textContent="";renderDevices([],[]);$("setup-cert-trust").focus();return}
   if(r.url&&r.url!==haUrl()){$("setup-ha-url").value=r.url;$("setup-discover-status").dataset.fixed="Адрес уточнён: "+r.url+"."}else delete $("setup-discover-status").dataset.fixed;
   $("setup-discover-status").textContent=r.devices.length?"Найдено роботов: "+r.devices.length+".":"В Home Assistant нет сущностей vacuum.… Добавьте интеграцию ECOVACS в Home Assistant.";
   renderDevices(r.devices,r.maps);
   if($("setup-discover-status").dataset.fixed)$("setup-discover-status").textContent+=" "+$("setup-discover-status").dataset.fixed;
   const usable=r.devices.filter(d=>!d.ambiguous);
   if(scanData?.hint==="map"&&r.maps?.length){$("setup-discover-status").textContent+=" Выберите карту в списке.";$("setup-map").focus()}
   else if(usable.length===1&&r.devices.length===1&&order[index]==="details"){
    // One robot, nothing to choose: go straight to the connection test.
    $("setup-discover-status").textContent+=" Проверяем связь с «"+usable[0].name+"»…";
    autoTimer=setTimeout(()=>{if(dialog.open&&order[index]==="details"&&chosen===usable[0].id)show(order.indexOf("check"))},900);
   }
  }catch(e){$("setup-discover-status").textContent="";error(e.message);renderDevices([],[]);
   if(/отклонил токен/.test(e.message)){$("setup-ha-login").focus()}
   else if(/не отвечает по этому адресу|не Home Assistant/.test(e.message)){$("setup-find-ha").hidden=false}}
  finally{busy=false;updateNext()}
 }
 // ---- "Аккаунт ECOVACS": built-in Home Assistant, prepared while the person types --------
 const COUNTRIES="AE AL AM AR AT AU AZ BA BE BG BR BY CA CH CL CN CO CY CZ DE DK EE EG ES FI FR GB GE GR HK HR HU ID IE IL IN IS IT JP KG KR KZ LT LU LV MA MD ME MK MN MT MX MY NL NO NZ PE PH PK PL PT RO RS RU SA SE SG SI SK TH TJ TM TR TW UA US UZ VN ZA".split(" ");
 function fillCountries(){
  const sel=$("setup-acc-country");if(sel.options.length)return;
  let dn=null;try{dn=new Intl.DisplayNames(["ru"],{type:"region"})}catch{}
  const list=COUNTRIES.map(c=>[c,dn?.of(c)||c]).sort((a,b)=>a[1].localeCompare(b[1],"ru"));
  sel.append(...list.map(([c,n])=>new Option(n,c)));
  const guess=(navigator.languages||[navigator.language]).map(l=>String(l).split("-")[1]).find(Boolean)?.toUpperCase();
  sel.value=COUNTRIES.includes(guess)?guess:"RU";
 }
 function renderLocal(){
  const st=localStatus,list=$("setup-local-steps"),rows=[];
  if(!st)rows.push(check("wait","Готовим Home Assistant…"));
  else if(st.state==="running")rows.push(check("ok","Home Assistant готов","Работает в фоне на этом компьютере"));
  else if(st.state==="error")rows.push(check("fail","Home Assistant не запустился",st.error||""));
  else rows.push(check("wait",localWanted?"Войдём в аккаунт сразу, как только всё будет готово":"Можно пока ввести данные аккаунта",st.detail||"Всё работает в фоне — окна открывать не нужно."));
  if(localBusy)rows.push(check("wait","Входим в аккаунт ECOVACS…","Обычно 10–30 секунд"));
  else if(localSigned)rows.push(check("ok","Вход в ECOVACS выполнен"));
  else if(localError)rows.push(check("fail","Вход в ECOVACS не выполнен",localError));
  if(localSigned)rows.push(check(devices.length?"ok":"warn",devices.length?"Найдено роботов: "+devices.length:"Роботов в аккаунте не найдено",devices.length?"":"Проверьте, что робот добавлен в ECOVACS HOME этим же аккаунтом, и нажмите «Войти и найти робота» ещё раз."));
  list.replaceChildren(...rows);
  renderProgress($("setup-local-progress"),st);
  $("setup-acc-go").disabled=localBusy||st?.state==="error";
  $("setup-local-again").hidden=st?.state!=="error";
  $("setup-acc-go").textContent=localBusy?"Входим…":localWanted&&st?.state!=="running"?"Войдём, когда всё будет готово":"Войти и найти робота";
 }
 function stopLocalPoll(){clearInterval(localTimer);localTimer=0}
 async function pollLocal(){
  if(!dialog.open||provider()!=="account"||order[index]!=="details"){stopLocalPoll();return}
  try{localStatus=await api("/api/setup/local-ha")}catch{return}
  renderLocal();
  if(localStatus.state==="running"&&localWanted&&!localBusy)signInAccount();
  if(["running","error"].includes(localStatus.state)&&!localWanted)stopLocalPoll();
 }
 async function startLocal(){
  fillCountries();$("setup-local-blocked").hidden=true;
  try{localStatus=await api("/api/setup/local-ha?engines=1")}catch(e){localStatus=null;error(e.message);return}
  const eng=localStatus.engines||{};
  if(localStatus.state!=="running"&&!eng.python?.available&&!eng.docker?.available&&!eng.wsl?.available){
   // Windows without WSL and Docker: one button turns WSL on (Windows asks once, then a restart).
   $("setup-local-blocked-title").textContent="Нужен один компонент Windows";
   $("setup-local-blocked-text").textContent="Нужна «Подсистема Windows для Linux». Windows спросит разрешение и перезагрузится, затем запустите Vacuum снова.";
   $("setup-enable-wsl").hidden=false;
   $("setup-local-blocked").hidden=false;$("setup-local-steps").replaceChildren();$("setup-acc-go").disabled=true;return}
  if(!["running","installing","starting"].includes(localStatus.state)){try{localStatus=await api("/api/setup/local-ha/start","POST",{})}catch(e){error(e.message)}}
  renderLocal();
  if(!localTimer)localTimer=setInterval(pollLocal,2000);
  if(!$("setup-acc-user").value)$("setup-acc-user").focus();
 }
 async function signInAccount(){
  const user=$("setup-acc-user").value.trim(),pass=$("setup-acc-pass").value;
  if(!user){$("setup-acc-user").focus();error("Введите e-mail или телефон аккаунта ECOVACS.");return}
  if(!pass){$("setup-acc-pass").focus();error("Введите пароль аккаунта ECOVACS.");return}
  error("");localWanted=true;localError="";
  if(localStatus?.state!=="running"){renderLocal();if(!localTimer)localTimer=setInterval(pollLocal,2000);return}
  localBusy=true;busy=true;renderLocal();updateNext();
  try{
   const r=await api("/api/setup/local-ha/ecovacs","POST",{username:user,password:pass,country:$("setup-acc-country").value});
   if(r.verification){askCode(r.email);return}
   signedIn(r);
  }catch(e){
   if(e.code==="not_ready"){localStatus={...(localStatus||{}),state:"starting"};if(!localTimer)localTimer=setInterval(pollLocal,2000)}
   else{localWanted=false;localError=e.message;if(e.code==="invalid_auth")$("setup-acc-pass").select()}
  }
  finally{localBusy=false;busy=false;renderLocal();updateNext()}
 }
 function signedIn(r){
  localUrl=r.url;localSigned=true;localWanted=false;$("setup-acc-pass").value="";$("setup-acc-code-box").hidden=true;$("setup-acc-code").value="";
  renderDevices(r.robots.map(x=>({id:x.id,name:x.name,state:x.state})),r.maps.map(m=>({id:m,name:m.replace(/^image\./,"")})));
  const one=r.robots.length===1;
  $("setup-discover-status").textContent=one?"Проверяем связь с «"+r.robots[0].name+"»…":r.robots.length?"Выберите робота и нажмите «Проверить подключение».":"";
  if(one)autoTimer=setTimeout(()=>{if(dialog.open&&order[index]==="details"&&chosen===r.robots[0].id)show(order.indexOf("check"))},900);
 }
 // ECOVACS asks to confirm a new device (its answer 1013) with a code sent by e-mail.
 function askCode(email){
  localWanted=false;
  $("setup-acc-code-text").textContent="ECOVACS просит подтвердить вход с нового устройства и отправил код на "+email+". Письмо обычно приходит за минуту; проверьте и папку «Спам».";
  $("setup-acc-code-box").hidden=false;$("setup-acc-code").value="";$("setup-acc-code").focus();
 }
 async function sendCode(){
  const code=$("setup-acc-code").value.replace(/\s+/g,"");
  if(code.length<3){$("setup-acc-code").focus();error("Введите код из письма ECOVACS.");return}
  error("");localError="";localBusy=true;busy=true;renderLocal();updateNext();$("setup-acc-code-go").disabled=true;
  try{signedIn(await api("/api/setup/local-ha/ecovacs/verify","POST",{code}))}
  catch(e){
   if(e.code==="code_expired"){$("setup-acc-code-box").hidden=true}
   localError=e.message;$("setup-acc-code").select();
  }
  finally{localBusy=false;busy=false;$("setup-acc-code-go").disabled=false;renderLocal();updateNext()}
 }
 $("setup-acc-code-go").addEventListener("click",sendCode);
 $("setup-acc-code").addEventListener("keydown",e=>{if(e.key==="Enter"){e.preventDefault();sendCode()}});
 $("setup-acc-code-again").addEventListener("click",()=>{$("setup-acc-code-box").hidden=true;signInAccount()});
 $("setup-account-form").addEventListener("submit",e=>{e.preventDefault();signInAccount()});
 $("setup-local-retry").addEventListener("click",startLocal);
 $("setup-local-again").addEventListener("click",()=>{localStatus=null;renderLocal();startLocal()});
 $("setup-enable-wsl").addEventListener("click",async()=>{
  const b=$("setup-enable-wsl");b.disabled=true;b.textContent="Ждём разрешения Windows…";error("");
  try{const r=await api("/api/setup/local-ha/enable-wsl","POST",{});
   if(r.restart){$("setup-local-blocked-title").textContent="Осталось перезагрузить компьютер";$("setup-local-blocked-text").textContent="Компонент установлен. Перезагрузите компьютер и снова запустите Vacuum: установка Home Assistant продолжится сама.";b.hidden=true}
   else startLocal()}
  catch(e){error(e.message)}finally{b.disabled=false;if(!b.hidden)b.textContent="Разрешить и установить"}
 });
 function check(cls,title,detail){const li=el("li",undefined,cls);li.append(el("span",title));if(detail)li.lastChild.append(el("small",detail));return li}
 async function runTest(){
  tested=false;busy=true;updateNext();const list=$("setup-checks");
  list.replaceChildren(check("wait","Связываемся с "+(provider()==="account"?"роботом через аккаунт ECOVACS":"Home Assistant")+"…"));
  let ok=false;
  try{
   const r=await api("/api/setup/test","POST",{provider:apiProvider(),values:values()}),s=r.state;
   list.replaceChildren(
    check("ok",provider()==="account"?"Аккаунт ECOVACS на связи":"Home Assistant ответил"),
    check("ok","Робот на связи",[labels[s.status]||s.status,s.battery!=null&&"заряд "+Math.round(s.battery)+"%"].filter(Boolean).join(" · ")),
    s.rooms?check("ok","Комнаты получены: "+s.rooms):check("warn","Комнаты не получены","Уборка всего дома всё равно доступна. Комнаты появятся, когда робот построит карту."),
    check(s.status==="docked"?"ok":"warn",s.status==="docked"?"Робот на станции":"Робот не на станции",s.status==="docked"?"":"Для первой уборки лучше начать со станции.")
   );
   tested=true;ok=true;
   list.append(check("wait","Сохраняем настройки…"));
  }catch(e){list.replaceChildren(check("fail","Проверка не пройдена",I18N.message(e.message)));error("Ничего не сохранено. Проверьте робота и нажмите «Проверить ещё раз» или вернитесь назад.")}
  finally{busy=false;updateNext()}
  // The check passed: save straight away, there is nothing left to decide.
  if(ok&&dialog.open&&order[index]==="check")applySetup();
 }
 async function applySetup(){
  busy=true;updateNext();error("");
  try{
   const r=await api("/api/setup/apply","POST",{provider:apiProvider(),values:values()});
   await refresh();try{await loadMap()}catch{}
   $("setup-password").hidden=!r.password;if(r.password)$("setup-password-value").value=r.password;
   $("setup-done-lead").textContent="Робот подключён. Всё сохранено на этом компьютере. В следующий раз просто запустите Vacuum.";
   busy=false;show(order.indexOf("done"));renderReady();
  }catch(e){error(e.message);busy=false;updateNext()}
 }
 // The ready list follows the robot: capabilities and state arrive a moment after the settings are applied.
 document.addEventListener("vacuum:state",()=>{if($("setup-ready").offsetParent)renderReady()});
 function renderReady(){
  const s=current.state||{},rooms=mapData.rooms?.length||0,list=$("setup-ready");
  list.replaceChildren(
   check(current.online?"ok":"fail",current.online?"Связь с роботом есть":"Связи пока нет","Данные обновляются каждые несколько секунд."),
   check(s.status==="docked"?"ok":"warn",s.status==="docked"?"Робот на станции":"Робот не на станции",s.status==="docked"?"":"Поставьте робота на станцию или нажмите «На станцию» на главной."),
   check(s.battery==null?"warn":s.battery>=20?"ok":"fail",s.battery==null?"Заряд неизвестен":"Заряд "+Math.round(s.battery)+"%",s.battery!=null&&s.battery<20?"Дайте роботу зарядиться: уборка запускается от 20%.":""),
   check(rooms?"ok":"warn",rooms?"Комнат на карте: "+rooms:"Комнат пока нет","Без карты робот уберёт весь дом и построит её сам.")
  );
  $("setup-locate").hidden=!can("locate");
  $("setup-bindings").hidden=current.provider!=="home_assistant"||!!current.local_ha;   // the account way binds the station itself
  const rs=Array.isArray(mapData.rooms)?mapData.rooms.filter(r=>r.cleanable!==false):[];
  $("setup-room-field").hidden=!rs.length||!can("rooms");
  $("setup-first-room").replaceChildren(new Option("Весь дом",""),...rs.map(r=>new Option(r.name,r.id)));
 }
 async function runScan(){
  scanning=true;scanData=null;updateNext();
  $("setup-scan").replaceChildren(check("wait","Смотрим, что уже есть…"));
  $("setup-reco").hidden=true;$("setup-rescan").hidden=true;$("setup-retired").hidden=true;
  $("setup-scan-lead").textContent="Смотрим, что уже есть на этом компьютере и в домашней сети…";
  try{scanData=await api("/api/setup/scan","POST",{})}
  catch(e){scanData={scenario:"fresh",findings:[],recommended:{provider:"account",values:{},why:""}};error(e.message)}
  scanning=false;renderScan();updateNext();
  // Nothing to repair: open the sign-in at once instead of asking to press «Продолжить».
  if(scanData.scenario==="fresh"&&dialog.open&&order[index]==="scan")applyScan();
 }
 function renderScan(){
  const d=scanData,sc=d.scenario,cls={ok:"ok",warn:"warn",fail:"fail",skip:"skip"};
  if(order[index]==="scan")$("setup-title").textContent=sc==="repair"?"Восстановление связи":titles.scan;
  $("setup-scan").replaceChildren(...(d.findings||[]).map(f=>check(cls[f.status]||"skip",f.title,f.detail)));
  const lead={fresh:"Робот ещё не подключён.",
   connected:"Подключение работает — проверка прошла по всем шагам.",repair:"Подключение сохранено, но не работает. Вот где разрыв:",blocked:""}[sc];
  $("setup-scan-lead").textContent=lead||"";
  const reco=$("setup-reco");reco.hidden=false;reco.classList.toggle("problem",sc==="repair");$("setup-reco-advice").hidden=true;
  if(sc==="repair"){
   const pr=d.problem||{},fixText={local_ha:"Встроенный Home Assistant не отвечает — запустим его снова. Это займёт до минуты.",token:"Откроем вход в Home Assistant — войдите заново, токен Vacuum получит сам.",
    address:d.recommended?.values?.HA_URL?"Home Assistant теперь отвечает по адресу "+d.recommended.values.HA_URL+" — подставим его и проверим.":"Откроем адрес Home Assistant и поищем его в сети.",
    robot:"Заново найдём роботов в аккаунте — выберите нужного.",network:"Проверьте интернет на этом компьютере, затем нажмите «Исправить».",robot_power:"Повторим проверку связи с роботом после того, как вы его проверите.",map:"Найдём карту робота в Home Assistant."}[pr.fix]||"";
   $("setup-reco-title").textContent="Что сломалось: "+(pr.title||"связь с роботом").toLowerCase();
   $("setup-reco-why").textContent=fixText;
   if(pr.advice){$("setup-reco-advice").textContent=pr.advice;$("setup-reco-advice").hidden=false}
  }else if(sc==="connected"){
   $("setup-reco-title").textContent="Всё работает";
   $("setup-reco-why").textContent=d.hint==="map"?"Осталось выбрать карту робота: без неё доступна только уборка всего дома. Нажмите «Выбрать карту».":"Можно закрыть окно. Чтобы подключить другого робота — нажмите «Изменить подключение».";
  }else if(d.recommended){
   $("setup-reco-title").textContent="Рекомендуем: "+providerName[d.recommended.provider];$("setup-reco-why").textContent=d.recommended.why||"";
  }else reco.hidden=true;
  $("setup-rescan").hidden=false;
  // A broken own Home Assistant: the account sign-in is the simple way out.
  $("setup-use-account").hidden=!(sc==="repair"&&d.problem?.fix!=="local_ha");
 }
 function goDetails(prov,vals={}){
  setProvider(prov);
  if(vals.HA_URL){$("setup-ha-url").value=vals.HA_URL;cert=""}
  probed=true; // autoStart below searches the network itself when the address is empty
  show(order.indexOf("details"));autoStart();
 }
 function autoStart(){
  // Do the next obvious thing without a click: search with saved credentials, or point at the one missing input.
  if(credentialsReady()){discover();return}
  if(provider()==="home_assistant"){
   if(!$("setup-ha-url").value){probeHa(true);return}
   $("setup-discover-status").textContent="Нажмите «Войти через Home Assistant» — токен Vacuum получит сам.";$("setup-ha-login").focus();
  }else $("setup-acc-user").focus();
 }
 function applyScan(){
  const d=scanData;if(!d)return;const rec=d.recommended||{};
  if(d.scenario==="connected"){goDetails(info?.local_ha?"account":"home_assistant");return}
  if(d.scenario==="repair"){
   const fix=d.problem?.fix;setProvider(d.provider);
   if(fix==="robot_power"){show(order.indexOf("check"));return}
   if(fix==="local_ha"){goDetails("account");return}
   if(fix==="token"){haSigned="";show(order.indexOf("details"));$("setup-ha-login").focus();error("Сохранённый токен Home Assistant отклонён. Войдите заново.");return}
   goDetails(d.provider,rec.values||{});return;
  }
  $("setup-retired").hidden=!d.retired;
  $("setup-retired").textContent=d.retired==="official"?"Вход по ключу ECOVACS Open API больше не поддерживается. Войдите аккаунтом — это проще.":d.retired?"Демо-режима больше нет. Войдите аккаунтом ECOVACS, чтобы подключить робота.":"";
  goDetails(rec.provider||"account",rec.values||{});
 }
 function switchWay(v){setProvider(v);chosen="";localError="";tested=false;renderDevices([],[]);$("setup-discover-status").textContent="";goDetails(v)}
 $("setup-own-ha").addEventListener("click",()=>{switchWay("home_assistant");$("setup-ha-url").focus()});
 $("setup-to-account").addEventListener("click",()=>switchWay("account"));
 $("setup-use-account").addEventListener("click",()=>goDetails("account"));
 $("setup-rescan").addEventListener("click",runScan);
 $("setup-find-ha").addEventListener("click",()=>probeHa(true));
 async function open(){
  if(dialog.open)return;
  if(document.querySelector("dialog[open]"))document.querySelector("dialog[open]").close();
  returnFocus=document.activeElement;error("");tested=false;
  try{info=await api("/api/setup")}catch(e){info=null;error(e.message)}
  const blocked=info&&!info.allowed;
  $("setup-blocked").hidden=!blocked;
  if(blocked){$("setup-blocked").textContent=I18N.message(info.reason)+". Используйте мастер на компьютере — инструкция ниже.";dialog.querySelector(".setup-alt").open=true}
  dialog.classList.toggle("blocked",!!blocked);
  if(info){
   const v=info.values;
   const local=info.provider==="home_assistant"&&info.local_ha;
   setProvider(info.provider==="home_assistant"&&!local?"home_assistant":"account");
   if(local){localUrl=v.HA_URL||"";localSigned=!!localUrl}
   cert=info.provider==="home_assistant"?(v.HA_TLS_CERT||""):"";
   $("setup-ha-url").value=local?"":v.HA_URL||"";chosen=info.provider==="home_assistant"?v.HA_ENTITY:"";
   $("setup-ha-token").placeholder=info.secrets.HA_TOKEN?"Сохранён — оставьте пустым, чтобы не менять":"";
   if(chosen)renderDevices([{id:chosen,name:chosen,model:"текущий робот"}],[]);
  }
  dialog.showModal();scanData=null;show(0);
  if(blocked){steps.forEach(s=>s.hidden=true);dialog.querySelector(".setup-alt").hidden=false;return}
  runScan();
 }
 dialog.addEventListener("close",()=>{if(returnFocus?.isConnected)returnFocus.focus({preventScroll:true})});
 $("setup-close").addEventListener("click",()=>dialog.close());
 $("setup-finish").addEventListener("click",()=>dialog.close());
 $("setup-back").addEventListener("click",()=>show(index-1));
 $("setup-next").addEventListener("click",()=>{
  const name=order[index];
  if(name==="scan"){applyScan();return}
  if(name==="details")show(index+1);
  else if(name==="check")runTest();
 });
 $("setup-discover").addEventListener("click",discover);
 $("setup-ha-login").addEventListener("click",haLogin);
 for(const id of ["setup-ha-url","setup-ha-token"]){
  $(id).addEventListener("input",()=>{tested=false;updateNext();clearTimeout(typingTimer);
   // A pasted key or token starts the search by itself; an address waits until it looks complete.
   const v=$(id).value.trim(),ready=id==="setup-ha-url"?/^https?:\/\/[^/]+\.?[^/]*(:\d+)?\/?$/.test(v)||/^[\w.-]+:\d+$/.test(v):v.length>=20;
   if(ready&&credentialsReady())typingTimer=setTimeout(discover,700)});
  $(id).addEventListener("keydown",e=>{if(e.key==="Enter"){e.preventDefault();discover()}});
 }
 $("setup-ha-url").addEventListener("change",()=>{cert="";$("setup-cert").hidden=true});
  dialog.querySelectorAll("[data-reveal]").forEach(b=>b.addEventListener("click",()=>{const i=$(b.dataset.reveal),on=i.type==="password";i.type=on?"text":"password";b.textContent=on?"Скрыть":"Показать";b.setAttribute("aria-pressed",String(on))}));
 $("setup-password-copy").addEventListener("click",async()=>{try{await navigator.clipboard.writeText($("setup-password-value").value);notify("Пароль скопирован")}catch{$("setup-password-value").select()}});
 $("setup-locate").addEventListener("click",async()=>{
  $("setup-locate").disabled=true;
  try{await send("locate");$("setup-locate-result").textContent="Если робот подал звуковой сигнал — управление работает. Результат команды показан в уведомлении."}
  finally{$("setup-locate").disabled=false}
 });
 $("setup-first-clean").addEventListener("click",()=>{
  const room=$("setup-room-field").hidden?"":$("setup-first-room").value;dialog.close();location.hash="#overview";
  setTimeout(()=>{
   if(room&&!selected.has(room))toggleRoom(room);
   $("ov-clean")?.focus();
   notify(room?"Выбрана комната «"+$("setup-first-room").selectedOptions[0].text+"». Нажмите «Убрать выбранные»":mapData.rooms?.length?"Выберите комнаты на карте или нажмите «Убрать весь дом»":"Нажмите «Убрать весь дом» — робот уберёт дом и построит карту")
  },300)});
 $("setup-cert-trust").addEventListener("click",()=>{cert=$("setup-cert").dataset.der||"";$("setup-cert").hidden=true;discover()});
 $("setup-bindings").addEventListener("click",()=>{dialog.close();openBindings()});
 $("setup-learn").addEventListener("click",()=>{dialog.close();window.onboarding?.openWizard()});
 // Station bindings for Home Assistant: suggestions by entity name, confirmed by the user.
 const bd=$("bindings-dialog");let bindingKeys=[];
 async function openBindings(){
  if(bd.open)return;document.querySelector("dialog[open]")?.close();
  const box=$("bindings-fields");box.replaceChildren(el("p","Загружаем сущности Home Assistant…","muted"));$("bindings-status").textContent="";bd.showModal();$("bindings-title").focus();
  try{
   const r=await api("/api/setup/ha-bindings"),sug=r.suggested,cur=r.current;
   bindingKeys=Object.keys(sug.labels);box.replaceChildren();
   const auto=new Set(r.auto||[]),manual=new Set(r.manual||[]);
   const HINT={"control:empty":"Кнопка, которая выгружает мусор из робота в мешок","control:wash":"Кнопка промывки мопов","control:dry":"Кнопка сушки мопов","control:clean_base":"Кнопка самоочистки станции",
    station:"Что сейчас делает станция: свободна, моет, сушит","battery":"Заряд робота в процентах","sensor:clean_water":"Уровень в баке чистой воды","sensor:dirty_water":"Уровень в баке грязной воды","sensor:dust_bag":"Заполнен ли мешок для пыли"};
   const MAIN=["control:empty","control:wash","control:dry","control:clean_base","station","battery","sensor:clean_water","sensor:dirty_water","sensor:dust_bag"];
   const groups=[["Кнопки станции",MAIN.filter(k=>k.startsWith("control:")&&bindingKeys.includes(k)),true],["Состояние и датчики",MAIN.filter(k=>!k.startsWith("control:")&&bindingKeys.includes(k)),true],
    ["Остальные параметры",bindingKeys.filter(k=>!MAIN.includes(k)),false]];
   for(const [title,keys,open] of groups){
    if(!keys.length)continue;
    const fs=el(open?"fieldset":"details",undefined,"bindings-group");
    if(open)fs.append(el("legend",title));else{const sm=el("summary",title+" ("+keys.length+")");fs.append(sm)}
    for(const k of keys){
     const [kind,name]=k.includes(":")?k.split(":"):[k,k];
     const now=kind==="control"?cur.controls[name]:kind==="sensor"?cur.sensors[name]:cur[k];
     const proposed=kind==="control"?sug.controls[name]:kind==="sensor"?sug.sensors[name]:sug[k];
     const id="bind-"+k.replace(":","-"),label=el("label",sug.labels[k]),sel=el("select");label.htmlFor=id;sel.id=id;sel.dataset.binding=k;
     const opts=sug.options[k]||[],own=opts.filter(o=>o.own),other=opts.filter(o=>!o.own);
     const opt=o=>{const x=new Option(o.name,o.id);x.title=o.id;return x};
     sel.append(new Option("Не использовать",""));
     if(own.length){const g=document.createElement("optgroup");g.label="Этот робот";g.append(...own.map(opt));sel.append(g)}
     if(other.length){const g=document.createElement("optgroup");g.label="Другие устройства";g.append(...other.map(opt));sel.append(g)}
     sel.value=now||proposed||"";
     const state=manual.has(k)?["Выбрано вами","mine"]:now&&auto.has(k)?["Найдено автоматически","auto"]:now?["Сохранено","auto"]:proposed?["Предложено — сохраните","new"]:["Не найдено","none"];
     const head=el("div",undefined,"binding-head");head.append(label,el("span",state[0],"binding-state "+state[1]));
     const row=el("div",undefined,"field binding-row");row.append(head);
     if(HINT[k])row.append(el("small",HINT[k],"muted"));
     row.append(sel);
     const idline=el("small","","binding-id"),showId=()=>{const o=sel.selectedOptions[0];idline.textContent=sel.value&&o&&o.text!==sel.value?sel.value:""};showId();sel.addEventListener("change",showId);row.append(idline);
     fs.append(row);
    }
    box.append(fs);
   }
  }catch(e){box.replaceChildren(el("p",e.message,"setup-error"))}
 }
 $("bindings-save").addEventListener("click",async()=>{
  const b=$("bindings-save");b.disabled=true;$("bindings-status").textContent="Проверяем Home Assistant с новыми привязками…";
  const body={controls:{},sensors:{},station:"",battery:""};
  for(const s of bd.querySelectorAll("select[data-binding]")){const [kind,name]=s.dataset.binding.includes(":")?s.dataset.binding.split(":"):[s.dataset.binding,s.dataset.binding];
   if(kind==="control")body.controls[name]=s.value;else if(kind==="sensor")body.sensors[name]=s.value;else body[kind]=s.value}
  try{const r=await api("/api/setup/ha-bindings","POST",body);$("bindings-status").textContent="Сохранено: команд "+r.controls+", датчиков "+r.sensors+". Применено без перезапуска.";await refresh();window.stationCenter?.load?.()}
  catch(e){$("bindings-status").textContent=e.message}finally{b.disabled=false}
 });
 $("bindings-close").addEventListener("click",()=>bd.close());
 window.vacuumSetup={open,openBindings};
})();
