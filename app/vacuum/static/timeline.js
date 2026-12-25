"use strict";
/* v0.56 «Дом по дням» (ТЗ SYS-04): the map as it was on a past day and how fresh every room was then.
   Days are the viewer's own calendar days. Nothing is guessed: no kept map or no recorded clean is said so. */
(()=>{
 const box=$("days-panel");if(!box)return;
 const slider=$("days-slider"),DAY=86400000;let data=null,first=0,frame=null;
 const midnight=t=>{const d=new Date(t);d.setHours(0,0,0,0);return d};
 const shift=(d,n)=>{const x=new Date(d);x.setDate(x.getDate()+n);return x};              // a day may have 23 or 25 hours
 const between=(a,b)=>Math.round((midnight(b)-midnight(a))/DAY);
 const word=(n,one,few,many)=>n%10===1&&n%100!==11?one:n%10>=2&&n%10<=4&&(n%100<12||n%100>14)?few:many;
 const age=n=>n==null?"нет данных":n===0?"в этот день":n===1?"днём раньше":n+" "+word(n,"день","дня","дней")+" назад";
 const level=n=>n==null?"none":n===0?"now":n<=3?"fresh":n<=7?"week":"old";
 function render(){
  const day=shift(first,Number(slider.value)),end=shift(day,1).getTime()/1000,maps=data.maps.filter(m=>m.frame===frame),past=maps.filter(m=>m.at<end),map=past.at(-1)||maps[0];
  const title=day.toLocaleDateString("ru-RU",{weekday:"short",day:"numeric",month:"long",year:"numeric"});
  $("days-date").textContent=title;slider.setAttribute("aria-valuetext",title);$("days-back").disabled=Number(slider.value)<=0;$("days-next").disabled=Number(slider.value)>=Number(slider.max);
  const known=data.visits.filter(v=>v.at<end),names=map.rooms.map(r=>r.name);
  const rooms=map.rooms.map(r=>{
   // By name; by number only for old records without a name, or when two rooms share the name.
   const own=known.filter(v=>v.name==null||names.indexOf(r.name)!==names.lastIndexOf(r.name)?v.room===r.id&&(v.name==null||v.name===r.name):v.name===r.name),last=own.at(-1);
   return {...r,days:last?between(new Date(last.at*1000),day):null}});
  const shapes=rooms.filter(r=>r.polygon),pic=$("days-map");
  if(shapes.length){
   const xs=shapes.flatMap(r=>r.polygon.map(p=>p[0])),ys=shapes.flatMap(r=>r.polygon.map(p=>p[1])),x=Math.min(...xs),y=Math.min(...ys),w=Math.max(1,Math.max(...xs)-x),h=Math.max(1,Math.max(...ys)-y),pad=Math.max(w,h)*.03,font=Math.max(w,h)/32;
   const v=svg("svg",{viewBox:[x-pad,y-pad,w+pad*2,h+pad*2].join(" "),"aria-hidden":"true"});
   for(const r of shapes){const cx=r.polygon.reduce((a,p)=>a+p[0],0)/r.polygon.length,cy=r.polygon.reduce((a,p)=>a+p[1],0)/r.polygon.length;
    v.append(svg("polygon",{points:r.polygon.map(p=>p.join(",")).join(" "),class:"day-room day-"+level(r.days)}),svg("text",{x:cx,y:cy,"text-anchor":"middle","font-size":font},r.name),svg("text",{x:cx,y:cy+font*1.3,"text-anchor":"middle","font-size":font*.85},r.days>1?r.days+" дн.":age(r.days)))}
   pic.replaceChildren(v)}
  pic.hidden=!shapes.length;
  $("days-rooms").replaceChildren(...rooms.map(r=>{const li=el("li");li.append(el("span",undefined,"day-key day-"+level(r.days)),el("span",r.name),el("span",age(r.days),"muted"));return li}));
  const changed=past.filter(m=>m.at*1000>=day.getTime()).flatMap(m=>m.changes);
  $("days-note").textContent=(!past.length?"Карта этого дня не сохранена: показана самая ранняя. ":"")+(changed.length?"Карта изменилась: "+changed.join("; ")+".":"");
 }
 function setup(){
  const maps=data.maps.filter(m=>m.frame===frame),today=midnight(Date.now());
  // Records of the last year; a clean older than that still counts as the last one.
  first=midnight(Math.max(Math.min(...maps.map(m=>m.at),...data.visits.map(v=>v.at))*1000,shift(today,-365).getTime()));
  const max=Math.max(0,between(first,today));slider.max=max;slider.value=max;$("days-controls").hidden=max===0;
  const days=[...new Set(data.visits.map(v=>between(first,new Date(v.at*1000))))].filter(d=>d>=0);
  $("days-summary").textContent=days.length?"Дней с уборкой: "+days.length+" из "+(max+1)+".":"Записей об уборке комнат пока нет. Они появятся после первой законченной уборки, запущенной из Vacuum.";
  render();
 }
 async function load(){
  try{data=await api("/api/timeline")}catch{box.hidden=true;return}
  const frames=[...new Set(data.maps.map(m=>m.frame))];box.hidden=!frames.length;if(!frames.length)return;
  if(!frames.includes(frame))frame=frames.includes(data.frame)?data.frame:frames.at(-1);
  $("days-frame-row").hidden=frames.length<2;$("days-frame").replaceChildren(...frames.map((f,i)=>new Option("Карта "+(i+1)+(f===data.frame?" (сейчас)":""),f)));$("days-frame").value=frame;setup();
 }
 slider.addEventListener("input",render);
 for(const [id,n] of [["days-back",-1],["days-next",1]])$(id).addEventListener("click",()=>{slider.value=Number(slider.value)+n;render()});
 $("days-frame").addEventListener("change",e=>{frame=e.target.value;setup()});
 window.addEventListener("hashchange",()=>{if(location.hash==="#history")load()});
 let loaded=false;document.addEventListener("vacuum:state",()=>{if(!loaded&&page==="history"){loaded=true;load()}});
})();
