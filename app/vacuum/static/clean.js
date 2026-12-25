"use strict";
/* v0.54 «Уборка»: rooms in order with their own settings, the running clean, saved recipes.
   One room table serves the home page and the recipe editor. */
(()=>{
 const key=()=>(globalThis.crypto?.randomUUID?.()||Date.now()+"-"+Math.random().toString(36).slice(2)).replace(/[^a-zA-Z0-9_-]/g,"").slice(0,40);
 const btn=(text,fn,cls,icon)=>{const b=el("button",undefined,cls);b.type="button";if(icon&&window.icon)b.append(window.icon(icon));if(text)b.append(el("span",text));b.addEventListener("click",fn);return b};
 const FIELDS=[["mode","Режим",()=>Object.entries(I18N.modes).map(([v,t])=>[Number(v),t])],["power","Мощность",()=>["quiet","standard","strong","max"].map(v=>[v,I18N.label(I18N.power,v)])],
  ["water","Вода",()=>[1,2,3,4].map(v=>[v,I18N.label(I18N.water,v)])],["passes","Проходы",()=>[1,2,3,4].map(v=>[v,"×"+v])]];
 const THEN=[["empty","Опустошить контейнер"],["wash","Промыть мопы"],["dry","Высушить мопы"]];
 let info={recipes:[],rooms:[],matrix:false,whole:{}},infoAt=0,infoBusy=false;
 const known=id=>info.rooms.find(r=>r.id===String(id));
 const minutes=s=>s==null?"":s<90?"≈ 1 мин":"≈ "+formatDuration(Math.round(s/60)*60).replace(/ 0 с$/,"");
 const ago=d=>d==null?"нет данных об уборке":d<1?"убрана сегодня":d<2?"убрана вчера":"не убиралась "+Math.floor(d)+" "+plural(Math.floor(d),"день","дня","дней");
 function plural(n,one,few,many){const a=n%10,b=n%100;return a===1&&b!==11?one:a>=2&&a<=4&&(b<12||b>14)?few:many}
 const describe=h=>FIELDS.filter(([k])=>h[k]!=null).map(([k,,o])=>o().find(([v])=>v===h[k])?.[1]).filter(Boolean).join(" · ");
 const clear=h=>Object.fromEntries(Object.entries(h||{}).filter(([k,v])=>v!=null&&["passes","power","water","mode"].includes(k)));

 /* ---- the room table ---- */
 function selects(how,all,change){
  const wrap=el("div",undefined,"rt-how");
  for(const [k,label,options] of FIELDS){
   const l=el("label"),s=el("select");s.dataset.how=k;
   s.add(new Option(all?(k==="passes"?"×1":"Как на роботе"):"Как у всех",""));
   for(const [v,t] of options()){const o=new Option(t,String(v));if(k==="mode"&&Array.isArray(current.state?.mode_options)&&!current.state.mode_options.includes(v))o.disabled=true;s.add(o)}
   s.value=how[k]==null?"":String(how[k]);
   s.addEventListener("change",()=>{if(s.value==="")delete how[k];else how[k]=k==="power"?s.value:Number(s.value);change()});
   l.append(el("span",label),s);wrap.append(l);
  }
  return wrap;
 }
 /* state: {order:[id], rooms:{id:how}, how:{}, then:[]} */
 function table(box,state,change){
  const redraw=focus=>{draw();change();if(focus)box.querySelector(focus)?.focus({preventScroll:true})};
  const move=(id,by)=>{const i=state.order.indexOf(id),j=i+by;if(j<0||j>=state.order.length)return;state.order.splice(j,0,state.order.splice(i,1)[0]);redraw(`[data-row="${CSS.escape(id)}"] .rt-${by<0?"up":"down"}`)};
  function draw(){
   const head=el("div",undefined,"rt-all");head.append(el("strong",state.order.length?"Для всех комнат":"Для всего дома"),selects(state.how,true,change));
   const list=el("ol",undefined,"rt-list");
   state.order.forEach((id,i)=>{
    const how=state.rooms[id]||={},k=known(id),li=el("li",undefined,"rt-row");li.dataset.row=id;
    const name=el("div",undefined,"rt-name");name.append(el("strong",roomName(id)),el("small",[ago(k?.days),minutes(k?.seconds)].filter(Boolean).join(" · ")));
    const grip=btn("",()=>{},"rt-grip","menu");grip.setAttribute("aria-hidden","true");grip.tabIndex=-1;
    const own=describe(how),more=btn(own||"Как у всех",()=>{li.classList.toggle("open");more.setAttribute("aria-expanded",String(li.classList.contains("open")))},"rt-more");more.setAttribute("aria-expanded","false");more.title="Настройки комнаты";
    const tools=el("div",undefined,"rt-tools"),up=btn("",()=>move(id,-1),"rt-up icon-button","up"),down=btn("",()=>move(id,1),"rt-down icon-button","down"),off=btn("",()=>{state.order=state.order.filter(x=>x!==id);redraw()},"rt-off icon-button","minus");
    up.setAttribute("aria-label",roomName(id)+": раньше");down.setAttribute("aria-label",roomName(id)+": позже");off.setAttribute("aria-label",roomName(id)+": убрать из списка");
    up.disabled=!i;down.disabled=i===state.order.length-1;tools.append(up,down,off);
    li.append(grip,el("span",String(i+1),"rt-num"),name,more,selects(how,false,()=>{more.lastChild.textContent=describe(how)||"Как у всех";change()}),tools);
    drag(grip,li,list,()=>{const next=[...list.children].map(x=>x.dataset.row);if(next.join()!==state.order.join()){state.order=next;redraw()}});
    list.append(li);
   });
   const then=el("div",undefined,"rt-then");then.append(el("span","После уборки","muted"));
   for(const [a,t] of THEN){if(!supported(a))continue;const l=el("label",undefined,"toggle-button"),c=el("input");c.type="checkbox";c.checked=state.then.includes(a);
    c.addEventListener("change",()=>{state.then=THEN.map(x=>x[0]).filter(x=>x===a?c.checked:state.then.includes(x));change()});l.append(c,t);then.append(l)}
   box.replaceChildren(head,...(state.order.length?[list]:[]),...(then.children.length>1?[then]:[]));
  }
  draw();return draw;
 }
 function drag(grip,li,list,done){
  grip.addEventListener("pointerdown",e=>{
   e.preventDefault();grip.setPointerCapture(e.pointerId);li.classList.add("dragging");
   const over=ev=>{const y=ev.clientY,after=[...list.children].filter(x=>x!==li).find(x=>{const r=x.getBoundingClientRect();return y<r.top+r.height/2});if(after)list.insertBefore(li,after);else list.append(li)};
   const end=()=>{grip.removeEventListener("pointermove",over);grip.removeEventListener("pointerup",end);grip.removeEventListener("pointercancel",end);li.classList.remove("dragging");done()};
   grip.addEventListener("pointermove",over);grip.addEventListener("pointerup",end);grip.addEventListener("pointercancel",end);
  });
 }
 function toRecipe(state,name){
  const how=clear(state.how),rooms=state.order.map(id=>({id,...clear(state.rooms[id])}));
  return {name:name||(rooms.length?rooms.map(r=>roomName(r.id)).join(", "):"Весь дом").slice(0,80),whole:!rooms.length&&!(state.zones||[]).length,rooms,zones:state.zones||[],how,then:[...state.then],...(rooms.length&&mapData.revision?{revision:String(mapData.revision).slice(0,160)}:{})};
 }

 /* ---- home page: the table follows the rooms chosen on the map ---- */
 const home={order:[],rooms:{},how:{},then:[]};let homeSig="";
 function renderHome(force=false){
  const box=$("home-table");if(!box)return;
  const picked=[...selected],busy=!["idle","docked"].includes(current.state?.status);
  $("home-setup").hidden=busy||!current.online||current.provider==="none"||(!picked.length&&!!window.here?.away());
  const sig=JSON.stringify([picked,info.rooms,current.state?.mode_options,current.capabilities?.wash,current.capabilities?.dry,current.capabilities?.empty,mapData.rooms?.map(r=>r.name)]);
  if(!force&&(sig===homeSig||box.contains(document.activeElement)&&picked.join()===home.order.join()))return;
  homeSig=sig;home.order=picked;
  table(box,home,()=>{
   if(home.order.join()!==[...selected].join()){selected=new Set(home.order);renderMap()}
   // «Режим уборки» on the map page and the mode here are one choice.
   const m=home.how.mode==null?"":String(home.how.mode);if($("room-mode").value!==m){$("room-mode").value=m;updateControls()}
   summary();
  });
  summary();
 }
 function summary(){
  const own=Object.entries(home.rooms).filter(([id,h])=>selected.has(id)&&Object.keys(clear(h)).length).length,all=describe(home.how);
  const parts=[all||"Настройки робота",own?own+" "+plural(own,"комната","комнаты","комнат")+" со своими":"",home.then.length?"потом: "+THEN.filter(([a])=>home.then.includes(a)).map(([,t])=>t.toLowerCase()).join(", "):""].filter(Boolean);
  $("home-summary").textContent=parts.join(" · ");
  const est=selected.size?[...selected].map(id=>known(id)?.seconds?known(id).seconds*(home.rooms[id]?.passes||home.how.passes||1):null):[info.whole?.estimate?.seconds??null];
  $("home-trips").textContent=own&&!info.matrix?"Комнаты с разными настройками робот уберёт по очереди, отдельными выездами. Одним выездом — после проверки «Свои настройки у каждой комнаты» в разделе «Мой робот».":"";
  $("home-time").textContent=est.length&&est.every(x=>x)?minutes(est.reduce((a,b)=>a+b,0)):"";
 }
 $("room-mode").addEventListener("change",()=>{const v=$("room-mode").value;if(v==="")delete home.how.mode;else home.how.mode=Number(v);renderHome(true)});
 const custom=()=>home.then.length>0||["power","water","passes"].some(k=>home.how[k]!=null)||home.order.some(id=>Object.keys(clear(home.rooms[id])).length)&&selected.size>0;
 let starting=false;
 async function launch(path,body,name){
  if(starting)return;const why=blockedReason(body?.recipe?.rooms?.length?"rooms":"start");if(why)return notify(why,true);
  starting=true;
  try{await api(path,"POST",{key:key(),...body});notify("Запускаем: "+name);location.hash="#overview";await refresh()}
  catch(e){notify(e.message,true)}finally{starting=false}
 }
 const start=()=>{if(selected.size&&mapData.stale)return notify("Карта устарела. Обновите её перед запуском.",true);const recipe=toRecipe(home);return launch("/api/recipes/now",{recipe},recipe.name)};

 /* ---- the running clean ---- */
 let runSig="",openRun=null;
 const PHASE={cleaning:"Идёт уборка",paused:"Уборка на паузе",returning:"Едет на станцию",servicing:"На станции по ходу уборки",moving:"Робот едет"};
 function renderRun(){
  const box=$("run-now"),s=current.state||{},job=s.cleaning_job;
  const plain=!current.run?.live&&["cleaning","paused","servicing"].includes(s.status)&&!current.here?.active&&!current.explore?.active&&!current.workflow_progress,r=plain?null:current.run;
  const show=current.online&&(r?.live||plain||r&&!["cleaning","servicing"].includes(s.status)&&stored("vacuum-run-seen")!==r.id);
  box.hidden=!show;if(!show){runSig="";return}
  const live=!!r?.live||plain;
  $("program-now").hidden=$("program-now").hidden||!!r?.live;if(r&&!r.live)$("program-failure").hidden=true;
  const sig=JSON.stringify([r,s.status,job,plain,current.cleaning_rooms]);if(sig===runSig)return;runSig=sig;
  const title=live?(s.status==="servicing"?(job?.text||PHASE.servicing):(r?.room||plain&&current.cleaning_rooms?.room)&&s.status==="cleaning"?"Убирает: "+(r?.live?r.room:current.cleaning_rooms.room):r?.status==="queued"&&r.detail?I18N.message(r.detail):r&&r.steps[r.step]?.kind==="station"?r.steps[r.step].title:PHASE[s.status]||"Готовится")
   :r.status==="completed"?"Уборка закончена, но убрано не всё":"Уборка остановилась";
  const sub=live?[r?.live?r.name:current.cleaning_rooms?.rooms.length>1?current.cleaning_rooms.rooms.join(" → "):"",r?.estimate?"ещё "+minutes(r.estimate.seconds):"",job?.open&&job.visits?"заездов на станцию: "+job.visits:""].filter(Boolean).join(" · ")
   :[r.name,r.status==="completed"?"":I18N.message(r.detail||"")].filter(Boolean).join(" · ");
  const nodes=[el("strong",title,"run-title"),el("p",sub,"run-sub")];
  if(r&&(r.steps.length>1||!live)){
   const list=el("ol",undefined,"run-steps"),next=r.steps.filter(x=>x.state==="next"&&x.kind==="clean").map(x=>x.i);
   const queue=async steps=>{try{await api("/api/recipes/runs/"+r.id+"/queue","PUT",{steps})}catch(e){notify(e.message,true)}await refresh()};
   for(const x of r.steps){
    const li=el("li",undefined,"run-step "+x.state),d=el("div");d.append(el("strong",x.title),el("small",[{done:"готово",now:"сейчас",failed:"не закончено",next:x.again?"вернётся позже: комната занята":""}[x.state],describe({...x.settings,mode:x.mode})].filter(Boolean).join(" · ")));li.append(d);
    if(live&&x.state==="next"&&x.kind==="clean"){const at=next.indexOf(x.i),t=el("div",undefined,"rt-tools");
     if(next.length>1){const up=btn("",()=>{const q=[...next];q.splice(at-1,0,q.splice(at,1)[0]);queue(q)},"icon-button","up");up.disabled=!at;up.setAttribute("aria-label",x.title+": раньше");t.append(up)}
     const off=btn("",()=>queue(next.filter(i=>i!==x.i)),"icon-button","minus");off.setAttribute("aria-label",x.title+": не убирать");t.append(off);li.append(t)}
    list.append(li);
   }
   nodes.push(list);
  }
  for(const n of r?.notes||[])nodes.push(el("p",n,"muted"));
  if(r&&!live&&r.missed.length)nodes.push(el("p","Не убрано: "+r.missed.join(", ")+"."));
  if(r&&!live){const a=el("div",undefined,"actions");if(r.fix)a.append(btn(r.fix.label,()=>launch("/api/recipes/runs/"+r.id+"/retry",{},"остаток"),"primary"));a.append(btn("Понятно",()=>{storePref("vacuum-run-seen",r.id);runSig="";box.hidden=true}));nodes.push(a)}
  box.classList.toggle("stopped",!live);box.replaceChildren(...nodes);
 }

 /* ---- recipes page ---- */
 const what=r=>r.whole?"Весь дом":[...r.rooms.map(x=>roomName(x.id)+(describe(clear(x))?" ("+describe(clear(x)).toLowerCase()+")":"")),...r.zones.map(z=>z.name)].join(" → ");
 function cards(){
  const root=$("recipes-list");if(!root)return;
  const rows=[{id:"whole",name:"Весь дом",whole:true,rooms:[],zones:[],how:{},then:[],estimate:info.whole?.estimate,problems:[],trips:1,builtin:true},...info.recipes];
  root.replaceChildren(...rows.map(r=>{
   const n=el("article",undefined,"recipe-card"),d=el("div",undefined,"recipe-text");
   d.append(el("h3",r.name));if(!r.builtin||r.name!==what(r))d.append(el("p",what(r),"recipe-what"));
   const bits=[describe(clear(r.how))||(r.builtin?"С настройками, которые стоят на роботе":""),r.then.length?"потом: "+THEN.filter(([a])=>r.then.includes(a)).map(([,t])=>t.toLowerCase()).join(", "):"",r.estimate?minutes(r.estimate.seconds):"",r.trips>1?"выездов: "+r.trips:""].filter(Boolean);
   d.append(el("small",bits.join(" · ")));
   if(r.last_run)d.append(el("small","Последний запуск "+date(r.last_run.created_at)+": "+({completed:"закончена",failed:"остановлена",cancelled:"отменена",interrupted:"прервана",queued:"идёт",waiting:"идёт"}[r.last_run.status]||r.last_run.status)));
   for(const p of r.problems||[])d.append(el("p",p,"station-issue"));
   const a=el("div",undefined,"actions"),go=btn("Запустить",()=>launch("/api/recipes/"+r.id+"/start",{},r.name),"tonal","play");go.dataset.recipeStart=r.id;go.disabled=!!r.problems?.length;
   a.append(go);if(!familyDevice())a.append(btn("Запланировать",()=>window.plans?.edit(null,{recipe:r.id,name:r.name}),"","schedule"));
   if(!r.builtin&&!familyDevice()){const more=el("details",undefined,"recipe-more");more.append(el("summary","Ещё"));const m=el("div",undefined,"actions");
    m.append(btn("Копия",()=>edit({...r,name:(r.name+" — копия").slice(0,80)},null)),btn("Удалить",async()=>{if(!await ask("Удалить уборку «"+r.name+"»? Вернуть не получится."))return;try{await api("/api/recipes/"+r.id,"DELETE");await load()}catch(e){notify(e.message,true)}},"danger"));more.append(m);a.append(btn("Изменить",()=>edit(r,r.id)),more)}
   n.append(d,a);return n;
  }));
 }
 async function load(){
  if(!authenticated||infoBusy||!current.provider||current.provider==="none")return;infoBusy=true;infoAt=Date.now();
  try{info=await api("/api/recipes");if(page==="recipes")cards();renderHome()}catch(e){if(page==="recipes")notify(e.message,true)}finally{infoBusy=false}
 }

 /* ---- editor ---- */
 let ed=null,edId=null;
 const dialog=$("recipe-dialog");
 function edit(r,id){
  edId=id||null;ed={order:r.rooms.map(x=>x.id),rooms:Object.fromEntries(r.rooms.map(x=>[x.id,clear(x)])),how:clear(r.how),then:[...r.then],zones:(r.zones||[]).map(z=>({name:z.name,rect:z.rect,...clear(z)}))};
  $("recipe-title").textContent=id?"Изменить уборку":"Новая уборка";$("recipe-name").value=r.name==="Весь дом"&&!id?"":r.name;$("recipe-battery").value=r.min_battery||30;$("recipe-skip").checked=r.skip_busy!==false;$("recipe-error").textContent="";
  drawEditor();dialog.showModal();$("recipe-name").focus();
 }
 function drawEditor(){
  const rooms=(mapData.rooms||[]).filter(r=>r.cleanable!==false);
  $("recipe-rooms").replaceChildren(...rooms.map(r=>{const b=el("button",r.name,"room-chip");b.type="button";b.setAttribute("aria-pressed",String(ed.order.includes(r.id)));b.addEventListener("click",()=>{ed.order=ed.order.includes(r.id)?ed.order.filter(x=>x!==r.id):[...ed.order,r.id];drawEditor();[...$("recipe-rooms").children].find(x=>x.textContent===r.name)?.focus()});return b}));
  if(!rooms.length)$("recipe-rooms").append(el("p","Комнаты появятся вместе с картой робота.","muted"));
  const lost=ed.order.filter(id=>!rooms.some(r=>r.id===id));
  $("recipe-lost").hidden=!lost.length||!rooms.length;$("recipe-lost").textContent="На карте больше нет комнат: "+lost.join(", ")+". Уберите их из списка.";
  table($("recipe-table"),ed,()=>{for(const b of $("recipe-rooms").querySelectorAll("button")){const id=rooms.find(r=>r.name===b.textContent)?.id;b.setAttribute("aria-pressed",String(ed.order.includes(id)))}});
  $("recipe-zones").replaceChildren(...ed.zones.map((z,i)=>{const n=el("div",undefined,"item"),d=el("div");d.append(el("strong",z.name),el("small",((z.rect[2]-z.rect[0])/1000).toFixed(1).replace(".",",")+" × "+((z.rect[3]-z.rect[1])/1000).toFixed(1).replace(".",",")+" м"));n.append(d,btn("Убрать",()=>{ed.zones.splice(i,1);drawEditor()}));return n}));
  $("recipe-zone-add").hidden=!supported("zone");
 }
 $("recipe-zone-add").addEventListener("click",async()=>{const z=await window.pickRect?.("Зона уборки");if(z){ed.zones.push({name:z.name||"Зона "+(ed.zones.length+1),rect:z.rect});drawEditor()}});
 $("recipe-new").addEventListener("click",()=>edit({name:"",rooms:[],zones:[],how:{},then:[],min_battery:30},null));
 $("recipe-close").addEventListener("click",()=>dialog.close());
 $("recipe-form").addEventListener("submit",async e=>{
  e.preventDefault();const name=$("recipe-name").value.trim();if(!name){$("recipe-name").focus();return}
  const body={...toRecipe(ed,name),min_battery:Number($("recipe-battery").value)||30,skip_busy:$("recipe-skip").checked};
  try{await api("/api/recipes"+(edId?"/"+edId:""),edId?"PUT":"POST",body);dialog.close();notify("Уборка «"+name+"» сохранена.");await load();if(page!=="recipes")location.hash="#recipes"}
  catch(x){$("recipe-error").textContent=x.message}
 });
 $("home-save").addEventListener("click",()=>edit({...toRecipe(home),name:selected.size?toRecipe(home).name:"Весь дом",min_battery:30},null));

 document.addEventListener("vacuum:state",()=>{if(Date.now()-infoAt>60000||!infoAt)load();renderHome();renderRun()});
 document.addEventListener("vacuum:map",()=>renderHome());
 window.addEventListener("hashchange",()=>{if(page==="recipes"||location.hash==="#recipes"){if(!mapData.rooms?.length)loadMap().then(load);else load()}});
 window.clean={custom,start,load,edit,describe,minutes,plural,btn,info:()=>info,launch};
})();
