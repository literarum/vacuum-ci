// v0.37 «Почему недоступно»: every greyed-out control explains itself. Hover (after a short pause)
// or press a disabled button, list or switch and a small bubble next to it says why and what to do.
// The reason comes from the control itself (title or data-why set where it is disabled); when a
// control has none, the robot's state gives the most likely one. Chromium and Firefox deliver
// pointer events to disabled controls even though they never fire click.
(()=>{
 const tip=document.createElement("div");tip.id="why-tip";tip.setAttribute("role","status");tip.hidden=true;document.body.append(tip);
 const SEL="button:disabled,select:disabled,input:disabled,textarea:disabled,fieldset:disabled button";
 let timer=null,shownFor=null;
 function generic(){
  const c=(typeof current!=="undefined"&&current)||{},s=c.state||{};
  if(typeof authenticated!=="undefined"&&!authenticated)return "Сначала войдите в Vacuum.";
  if(c.transportError)return "Сервер Vacuum не отвечает. Проверьте, что программа запущена.";
  if(c.provider==="none"||c.provider==null)return "Робот не подключён: «Настройки» → «Подключение» → «Подключить робота».";
  if(!c.online)return "Нет связи с роботом. Проверьте, что он включён.";
  if(typeof busy!=="undefined"&&busy)return "Дождитесь ответа на предыдущую команду.";
  if(s.status==="cleaning")return "Робот убирает. Поставьте уборку на паузу или остановите её.";
  if(s.status==="returning")return "Робот возвращается на станцию. Дождитесь возврата.";
  if(s.station&&!["idle"].includes(s.station))return "Станция занята ("+s.station+"). Дождитесь окончания.";
  return "";
 }
 function reason(n){
  const own=n.dataset.why||n.getAttribute("title")||n.closest("[data-why]")?.dataset.why||"";
  return own||generic()||"Сначала выполните предыдущий шаг на этой странице: заполните нужные поля или выберите объект.";
 }
 function show(n){
  const text=reason(n);if(!text)return;
  tip.textContent=text;tip.hidden=false;shownFor=n;
  const r=n.getBoundingClientRect(),w=Math.min(320,innerWidth-16);tip.style.maxWidth=w+"px";
  const left=Math.max(8,Math.min(innerWidth-w-8,r.left));let top=r.bottom+8;
  tip.style.left=left+"px";tip.style.top=top+"px";
  const h=tip.getBoundingClientRect().height;if(top+h>innerHeight-8)tip.style.top=Math.max(8,r.top-h-8)+"px";
 }
 function hide(){clearTimeout(timer);tip.hidden=true;shownFor=null}
 document.addEventListener("pointerover",e=>{
  const n=e.target.closest?.(SEL);clearTimeout(timer);
  if(!n){if(shownFor&&!tip.contains(e.target))hide();return}
  if(e.pointerType==="mouse")timer=setTimeout(()=>show(n),450);
 },true);
 document.addEventListener("pointerdown",e=>{const n=e.target.closest?.(SEL);if(n){show(n);return}if(!tip.contains(e.target))hide()},true);
 // v0.47: scrolling hides a bubble already shown (it would point at the wrong place) but keeps a
 // pending one: hovering can scroll the page a few pixels, and the bubble is placed when it shows.
 for(const t of ["scroll","resize"])window.addEventListener(t,()=>{tip.hidden=true;shownFor=null},true);
 for(const t of ["hashchange","keydown"])window.addEventListener(t,hide,true);
 // Disabled controls without a reason of their own get the generic one as an accessible description.
 window.explainDisabled=root=>{(root||document).querySelectorAll(SEL).forEach(n=>{if(!n.getAttribute("aria-description"))n.setAttribute("aria-description",reason(n))})};
})();
