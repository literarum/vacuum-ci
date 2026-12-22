"use strict";
// A transcript and a typed phrase share one preview. Neither can dispatch a command.
const studioIntent=(()=>{
 const field=$("intent"),form=$("intent-form"),voice=$("intent-voice");
 const install=$("voice-install");
 const result=text=>setText("intent-result",text);
 const info=text=>setText("voice-info",text);
 const actions=new Map(Object.entries({
  "на станцию":"dock","вернись на станцию":"dock","домой":"dock",
  "начать уборку":"start","убери весь дом":"start","старт":"start",
  "пауза":"pause","поставь на паузу":"pause","остановить":"stop","стоп":"stop",
  "продолжить":"resume","продолжи":"resume","найди робота":"locate"
 }));
 const normalize=s=>s.trim().toLowerCase().replace(/ё/g,"е").replace(/\s+/g," ");
 let generation=0,recognizer=null,timer=null,checking=false;
 function clear(){
  generation++;
  clearTimeout(timer);
  const mic=recognizer;
  recognizer=null;
  checking=false;
  install.hidden=true;
  voice.textContent="Сказать команду";
  pendingIntent=null;
  info("");result("");updateControls();
  if(mic)mic.abort();
 }
 function roomMatches(name,target){
  const n=normalize(name);
  return n===target||n.replace(/я$/,"ю").replace(/а$/,"у")===target||
    n.replace(/ая$/,"ую")===target;
 }
 async function parse(){
  clear();
  const version=generation, value=field.value;
  const text=normalize(value).replace(/[.!?]+$/,"").trim();
  let action=actions.get(text),args={},title;
  if(!action){
   const match=/^убери (.+?)(?: (влажно|пылесосом))?$/.exec(text);
   if(!match)return result("Не распознано. Например, «на станцию» или «убери кухню влажно».");
   const mode=match[2]==="влажно"?2:match[2]?1:null;
   if(mode!==null&&!can("mode"))return result("Выбранный режим недоступен. Проверьте подключение и настройки робота.");
   result("Проверяем комнаты…");
   let map;
   try{map=await api("/api/map")}
   catch(e){if(version===generation)result(e.message);return}
   if(version!==generation)return;
   if(map.stale||!map.revision)return result("Карта устарела. Обновите её и повторите команду.");
   const rooms=(map.rooms||[]).filter(r=>roomMatches(r.name,match[1]));
   if(rooms.length>1)return result("Найдено несколько комнат. Выберите нужную на карте.");
   const room=rooms[0];
   if(!room)return result("Комната не найдена. Укажите точное название с карты.");
   if(room.cleanable===false||!room.id)return result("Уборка этой комнаты недоступна.");
   action="rooms";
   args={rooms:[room.id],revision:map.revision};
   if(mode!==null)args.mode=mode;
   title=room.name+" · "+(mode===null?"текущий режим":I18N.modes[mode]);
  }
  pendingIntent={action,args,value};
  result("Распознано: "+(title||I18N.action(action))+". "+(blockedReason(action)||"Проверьте команду и нажмите «Выполнить»."));
  updateControls();
 }
 form.addEventListener("submit",e=>{e.preventDefault();parse()});
 field.addEventListener("input",clear);
 $("intent-confirm").addEventListener("click",()=>{
  const request=pendingIntent;
  clear();
  if(!request||request.value!==field.value||page!=="studio")return;
  if(request.args.mode!=null&&!can("mode"))return result("Выбранный режим больше недоступен. Повторите ввод.");
  send(request.action,request.args);
 });
 function fail(message){clear();info(message)}
 const unavailable="Локальное распознавание недоступно. Нужны поддержка браузера и пакет русского языка. Введите команду вручную.";
 voice.addEventListener("click",async()=>{
  if(recognizer||checking){fail("Ввод отменён.");return}
  clear();
  const version=generation;
  const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
  if(!window.isSecureContext||!Recognition?.available)return fail(unavailable);
  checking=true;
  voice.textContent="Отменить";
  info("Проверяем локальное распознавание…");
  timer=setTimeout(()=>fail("Время ожидания истекло. Повторите ввод."),15000);
  try{
   const availability=await Recognition.available({langs:["ru-RU"],processLocally:true});
   if(version!==generation)return;
   if(availability==="downloadable"&&typeof Recognition.install==="function"){
    clear();
    info("Русский пакет не установлен. Браузер может скачать его для работы без облака. Для загрузки нужен интернет.");
    install.hidden=false;
    return;
   }
   if(availability==="downloading")return fail("Браузер скачивает пакет. Повторите ввод после загрузки.");
   if(availability!=="available")return fail(unavailable);
   const mic=new Recognition();
   if(!("processLocally" in mic))return fail(unavailable);
   mic.processLocally=true;
   if(mic.processLocally!==true)return fail(unavailable);
   mic.lang="ru-RU";mic.continuous=false;mic.interimResults=false;
   mic.onresult=e=>{
    if(version!==generation)return;
    const row=e.results[0],text=row?.[0]?.transcript?.trim();
    if(!row?.isFinal||!text||text.length>field.maxLength)return fail("Не удалось разобрать фразу. Попробуйте ещё раз.");
    field.value=text;
    parse();
   };
   mic.onerror=e=>{
    if(version===generation)fail(e.error==="not-allowed"?"Нет доступа к микрофону. Введите команду вручную.":"Не удалось распознать речь. Введите команду вручную.");
   };
   mic.onend=()=>{if(version===generation)fail("Речь не распознана. Повторите ввод.")};
   mic.start();
   recognizer=mic;
   info("Слушаю одну команду. Для отмены нажмите Esc.");
  }catch{if(version===generation)fail(unavailable)}
 });
 install.addEventListener("click",async()=>{
  if(install.hidden||install.disabled)return;
  const version=generation;
  const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
  install.disabled=true;
  info("Браузер устанавливает пакет русского языка…");
  try{
   const ok=await Recognition.install({langs:["ru-RU"],processLocally:true});
   if(version!==generation)return;
   install.hidden=!!ok;
   info(ok?"Пакет установлен. Нажмите «Сказать команду».":"Установка отменена. Доступен ввод с клавиатуры.");
  }catch{
   if(version===generation)info("Браузер не установил пакет. Проверьте подключение и разрешения.");
  }finally{install.disabled=false}
 });
 window.addEventListener("keydown",e=>{if(e.key==="Escape"&&page==="studio")clear()});
 document.addEventListener("visibilitychange",()=>{if(document.hidden&&page==="studio")clear()});
 window.addEventListener("pagehide",clear);
 return {clear};
})();
