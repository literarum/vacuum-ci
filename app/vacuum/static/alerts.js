"use strict";
/* v0.39 Robot trouble alerts: «something is wrong with the robot» on every page, from the server's
   own list (alerts.py: the robot's error code, Vacuum's watchdog, battery, connection). New alerts
   also become a system notification when the person allowed it.
   v0.40: «внимание» is not pushed as a system notification during quiet hours (it stays on the
   banner); «опасно» can also sound in the open tab — off until the person switches it on, because
   a browser plays sound only after a click. */
(()=>{
 const box=$("robot-alerts");if(!box)return;
 const seen=new Set(JSON.parse(sessionStorage.getItem("vacuum-alerts-seen")||"[]"));
 const hidden=new Set();
 let audio=null;
 const soundOn=()=>localStorage.getItem("vacuum-alert-sound")==="on";
 function ctx(){
  const A=window.AudioContext||window.webkitAudioContext;if(!A)return null;
  audio=audio||new A();if(audio.state==="suspended")audio.resume().catch(()=>{});return audio;
 }
 function beep(){
  const c=ctx();if(!c)return;
  // Three short two-tone chimes: distinct from a notification click, not alarming.
  for(let i=0;i<3;i++)for(const[f,dt]of[[880,0],[660,.18]]){
   const o=c.createOscillator(),g=c.createGain(),t=c.currentTime+i*.6+dt;
   o.frequency.value=f;o.type="sine";g.gain.setValueAtTime(0,t);g.gain.linearRampToValueAtTime(.18,t+.02);g.gain.linearRampToValueAtTime(0,t+.16);
   o.connect(g).connect(c.destination);o.start(t);o.stop(t+.17);
  }
 }
 function render(){
  const list=(current.alerts||[]).filter(a=>!hidden.has(a.key+a.since));
  box.hidden=!list.length;box.replaceChildren();
  for(const a of list){
   const row=el("div",undefined,"robot-alert is-"+a.level),text=el("div",undefined,"robot-alert-text");
   text.append(el("strong",a.title),el("span",a.hint));
   const actions=el("div",undefined,"robot-alert-actions");
   if("Notification" in window&&Notification.permission==="default"){const n=el("button","Сообщать в системе");n.type="button";n.title="Показывать такие оповещения уведомлением Windows/macOS, даже когда вкладка свёрнута";n.addEventListener("click",()=>Notification.requestPermission().then(render));actions.append(n)}
   if(a.level==="danger"){
    const s=el("button",soundOn()?"Звук: вкл":"Звук: выкл");s.type="button";s.setAttribute("aria-pressed",String(soundOn()));
    s.title="Звуковой сигнал при опасной неполадке, пока вкладка Vacuum открыта";
    s.addEventListener("click",()=>{const on=!soundOn();localStorage.setItem("vacuum-alert-sound",on?"on":"off");if(on)beep();render()});
    actions.append(s);
   }
   if(!familyDevice()&&(a.key==="map:changed"||a.key==="here:failed")){const ok=el("button","Понятно");ok.type="button";ok.title=a.key==="here:failed"?"Убрать оповещение: причина понятна":"Убрать оповещение: изменения карты проверены";
    ok.addEventListener("click",async()=>{try{const r=await api("/api/alerts/ack","POST",{key:a.key});current.alerts=r.alerts;render()}catch(e){notify(e.message,true)}});actions.append(ok)}
   if(a.key==="guard:ask"){
    // v0.42 «Переговоры»: the robot asks; the answer goes straight to it (guard.py).
    for(const [choice,label,primary] of [["continue","Продолжить",false],["soften","Мягче у стен",true],["dock","На станцию",false]]){
     const b=el("button",label,primary?"primary":undefined);b.type="button";
     b.addEventListener("click",async()=>{actions.querySelectorAll("button").forEach(x=>x.disabled=true);
      try{const r=await api("/api/guard/answer","POST",{choice});notify(r.result);await refresh()}catch(e){notify(e.message,true)}});
     actions.append(b);
    }
   }
   const x=el("button","Скрыть");x.type="button";x.setAttribute("aria-label","Скрыть оповещение «"+a.title+"» до следующего");x.addEventListener("click",()=>{hidden.add(a.key+a.since);render()});actions.append(x);
   row.append(icon("alert","robot-alert-icon"),text,actions);box.append(row);
   const id=a.key+":"+Math.round(a.since);
   if(!seen.has(id)){seen.add(id);sessionStorage.setItem("vacuum-alerts-seen",JSON.stringify([...seen].slice(-50)));
    const quietNow=current.quiet_hours_active&&a.level!=="danger";
    if(!quietNow&&"Notification" in window&&Notification.permission==="granted"&&document.hidden){try{new Notification("Vacuum: "+a.title,{body:a.hint,tag:a.key})}catch(e){}}
    if(a.level==="danger"&&soundOn())beep();}
  }
 }
 document.addEventListener("vacuum:state",render);
})();
