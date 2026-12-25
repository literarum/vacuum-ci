"use strict";
/* v0.57 «Полная проверка» (trials.py): choose what to check, watch the robot do it, read the verdicts,
   take the archive. While a run goes, /api/state tells how far it is; the run itself is read again only
   when another test has ended. */
(()=>{
 const root=$("trials");if(!root)return;
 const ORDER=["failed","partial","unproven","passed","absent","skipped"],SENT=["acknowledged","verified"];
 const STATUS={acknowledged:"принята",verified:"подтверждена",rejected:"отклонена роботом",refused:"не отправлена",uncertain:"неизвестно",sent:"отправлена",no_effect:"без действия"};
 let info=null,run=null,shown=null,filter="",live=null,liveDone=-1,wasActive=false,loading=false,profile="full",told=null;
 const minutes=s=>s<50?"меньше минуты":"около "+Math.round(s/60)+" мин";
 const many=(n,one,few,lots)=>n+" "+(n%10===1&&n%100!==11?one:n%10>=2&&n%10<=4&&(n%100<10||n%100>=20)?few:lots);
 const tests=n=>many(n,"проверка","проверки","проверок"),comma=v=>String(v??"").replace(".",",");
 const picked=()=>[...root.querySelectorAll("[data-trial-group]:checked")].map(x=>x.value);
 const group=id=>info?.groups.find(g=>g.id===id);

 // ---- what to check ----
 function form(){
  $("trials-groups").replaceChildren(...info.groups.map(g=>{
   const row=el("label",undefined,"set-row"),t=el("span",undefined,"set-text"),c=el("span",undefined,"set-control"),i=el("input");
   i.type="checkbox";i.className="switch";i.value=g.id;i.dataset.trialGroup=g.id;i.setAttribute("aria-label",g.title);i.addEventListener("change",()=>{profile="own";count()});
   t.append(el("span",g.title,"set-name"),el("span",g.what,"set-desc"));c.append(el("span",tests(g.count),"trials-count"),i);row.append(t,c);return row}));
  choose(profile==="own"?"full":profile);
 }
 function choose(name){
  profile=name;const on=info.profiles[name].groups;
  root.querySelectorAll("[data-trial-group]").forEach(i=>i.checked=on.includes(i.value));count();
 }
 function count(){
  const on=picked().map(group).filter(Boolean),moves=on.some(g=>g.moves),n=on.reduce((a,g)=>a+g.count,0),sec=on.reduce((a,g)=>a+g.seconds,0);
  root.querySelectorAll("[data-trial-profile]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.trialProfile===profile)));
  $("trials-consent-row").hidden=!moves;
  const why=!n?"Выберите хотя бы один раздел.":info.blocked[moves?"moves":"still"]?"Сейчас нельзя: "+info.blocked[moves?"moves":"still"]+".":moves&&!$("trials-consent").checked?"Подтвердите, что пол свободен.":"";
  $("trials-sum").textContent=n?tests(n)+", "+minutes(sec)+". "+(moves?"Робот будет ездить и шуметь.":"Робот не поедет."):"";
  $("trials-why").textContent=why;$("trials-start").disabled=!!why;
 }
 async function start(groups,only){
  const b=$("trials-start");b.disabled=true;
  try{await api("/api/trials/start","POST",{groups,profile:only?"again":profile,consent:$("trials-consent").checked,beside:$("trials-beside").checked,...(only?{only}:{})});
   shown=null;run=null;live=null;liveDone=-1;await refresh();await load(true);$("trials-live-title").focus({preventScroll:false})}
  catch(e){notify(e.message,true);await load(true)}
 }

 // ---- while it goes ----
 async function progress(){
  const a=current.trials;
  $("trials-setup").hidden=!!a;$("trials-live").hidden=!a;
  if(!a){if(wasActive){wasActive=false;live=null;liveDone=-1;await load(true);if(info?.runs[0])await open(info.runs[0].id,true)}return}
  wasActive=true;$("trials-result").hidden=true;
  setText("trials-live-title",a.stopping?"Останавливаю и возвращаю настройки":a.title||"Проверяю робота");
  setText("trials-live-step",a.step||(a.moves?"Робот может ехать":"Робот не едет"));
  const p=$("trials-progress");p.max=a.total;p.value=a.done;
  setText("trials-live-count",a.done+" из "+a.total+" · "+(a.left>0?"осталось "+minutes(a.left):"заканчивается"));
  $("trials-stop").disabled=a.stopping;
  const q=a.question,box=$("trials-question");box.hidden=!q;
  if(q&&q.id!==told){told=q.id;$("trials-question-text").textContent=q.text;box.querySelectorAll("button").forEach(b=>b.disabled=false);$("trials-yes").focus({preventScroll:true})}
  if(a.done!==liveDone&&!loading){liveDone=a.done;
   try{live=await api("/api/trials/runs/"+a.id+"?brief=true");
    $("trials-live-list").replaceChildren(...live.tests.slice(-8).reverse().map(t=>{const n=el("li",undefined,"trials-line");n.append(el("span",t.title),el("b",info?.verdicts[t.verdict]||t.verdict,"v-"+t.verdict));return n}))}catch{}}
 }
 async function answer(result){
  $("trials-question").querySelectorAll("button").forEach(b=>b.disabled=true);
  try{await api("/api/trials/answer","POST",{id:told,result})}catch(e){notify(e.message,true)}
 }

 // ---- the report ----
 async function open(id,scroll){
  try{run=await api("/api/trials/runs/"+id);shown=id;filter=run.counts.failed?"failed":"";render();
   if(scroll)$("trials-result").scrollIntoView({block:"start",behavior:"smooth"})}
  catch(e){notify(e.message,true)}
 }
 function render(){
  const r=run;$("trials-result").hidden=!r||!!current.trials;if(!r)return;
  const v=info.verdicts;
  setText("trials-result-title",r.status==="done"?"Итог проверки":"Проверка не доведена до конца");
  setText("trials-result-sub",date(r.started)+" · "+tests(r.tests.length)+(r.ended_by?" · "+r.ended_by:""));
  $("trials-archive").href="/api/trials/runs/"+r.id+"/archive";$("trials-report").href="/api/trials/runs/"+r.id+"/report";
  $("trials-again").hidden=!(r.counts.failed+r.counts.partial);
  $("trials-counts").replaceChildren(...ORDER.map(k=>{
   const b=el("button",undefined,"trials-verdict");b.type="button";b.disabled=!r.counts[k];b.setAttribute("aria-pressed",String(filter===k));
   b.append(el("b",String(r.counts[k]),"v-"+k),el("span",v[k]));b.addEventListener("click",()=>{filter=filter===k?"":k;render()});return b}));
  $("trials-findings").replaceChildren(...(r.findings||[]).map(f=>{const n=el("li",undefined,"f-"+f.level);n.append(el("strong",f.title),el("p",f.text));if(f.advice)n.append(el("p",f.advice,"muted"));return n}));
  const out=[];
  for(const g of info.groups.concat(r.tests.some(t=>!group(t.group))?[{id:"",title:"Другое"}]:[])){
   const rows=r.tests.filter(t=>(g.id?t.group===g.id:!group(t.group))&&(!filter||t.verdict===filter));if(!rows.length)continue;
   const box=el("section",undefined,"trials-group");box.append(el("h3",g.title));
   for(const t of rows.sort((a,b)=>ORDER.indexOf(a.verdict)-ORDER.indexOf(b.verdict)))box.append(test(t));
   out.push(box)}
  $("trials-tests").replaceChildren(...out);
 }
 function table(head,rows){
  const w=el("div",undefined,"table-wrap"),t=el("table"),h=el("tr"),b=el("tbody"),hd=el("thead");head.forEach(x=>{const c=el("th",x);c.scope="col";h.append(c)});hd.append(h);
  for(const r of rows){const n=el("tr");r.forEach(x=>n.append(x instanceof Node?x:el("td",x===null||x===undefined?"":String(x))));b.append(n)}
  t.append(hd,b);w.append(t);return w
 }
 function test(t){
  const d=el("details",undefined,"trials-test"),s=el("summary"),head=el("span",undefined,"trials-line");
  head.append(el("strong",t.title),el("b",info.verdicts[t.verdict],"v-"+t.verdict));s.append(head);if(t.note)s.append(el("span",t.note,"trials-note"));d.append(s);
  d.addEventListener("toggle",()=>{if(!d.open||d.dataset.ready)return;d.dataset.ready="1";
   const box=el("div",undefined,"trials-more");box.append(el("p",t.what+(/[.!?]$/.test(t.what)?"":".")+" Заняло "+comma(t.seconds)+" с.","muted"));
   if(t.checks.length)box.append(table(["Что проверялось","Итог","Подробности"],t.checks.map(c=>[c.name,(()=>{const x=el("td",c.ok===true?"да":c.ok===false?"нет":"не доказано",c.ok===true?"v-passed":c.ok===false?"v-failed":"v-unproven");return x})(),c.detail])));
   const cmds=t.commands.filter(c=>c.status!=="asked");
   if(cmds.length)box.append(table(["Секунда","Команда","Итог","Ответ робота","Время"],cmds.slice(0,40).map(c=>[comma(c.t),name(c),(STATUS[c.status]||c.status)+(SENT.includes(c.status)||!c.detail?"":": "+c.detail),c.answer?.code===undefined||c.answer?.code===null?"не виден":c.answer.code===0?"принял (0)":"код "+c.answer.code,c.ms==null?"":c.ms+" мс"])));
   const asked=t.commands.filter(c=>c.status==="asked");
   if(asked.length)box.append(table(["Вопрос прошивке","Код","Ответ","Время"],asked.slice(0,20).map(c=>[c.action,c.answer?.code??"нет",JSON.stringify(c.answer?.data??c.answer?.msg??null).slice(0,300),c.ms+" мс"])));
   d.append(box)});
  return d
 }
 const name=c=>({zone:"уборка зоны",rooms:"уборка комнаты",start:"уборка дома",spot:"уборка пятна",stop:"стоп",pause:"пауза",resume:"продолжить",dock:"на станцию",cancel_dock:"отменить возврат",locate:"подать голос",empty:"опустошить",wash:"промыть мопы",dry:"сушить мопы",power:"мощность",water:"вода",mode:"режим",extra:"настройка"}[c.action]||c.action)+(c.args?.value!==undefined?" → "+(c.args.value===true?"вкл":c.args.value===false?"выкл":c.args.value):"");

 // ---- earlier runs ----
 function history(){
  $("trials-history").hidden=!info.runs.length;
  $("trials-runs").replaceChildren(...info.runs.map(r=>{
   const n=el("div",undefined,"item"),t=el("div"),a=el("div",undefined,"actions"),o=el("button","Открыть"),z=el("a","Архив","button"),x=el("button","Удалить","danger");
   t.append(el("strong",date(r.started)),el("small",r.status==="running"?"Идёт сейчас":"Работает "+r.counts.passed+", не работает "+r.counts.failed+(r.counts.partial?", частично "+r.counts.partial:"")+(r.ended_by?" · "+r.ended_by:"")));
   o.type=x.type="button";o.addEventListener("click",()=>open(r.id,true));z.href="/api/trials/runs/"+r.id+"/archive";z.setAttribute("download","");
   o.setAttribute("aria-label","Открыть итог от "+date(r.started));z.setAttribute("aria-label","Скачать архив от "+date(r.started));x.setAttribute("aria-label","Удалить проверку от "+date(r.started));
   x.addEventListener("click",async()=>{if(!await ask("Удалить проверку от "+date(r.started)+"? Её отчёт и архив пропадут."))return;try{await api("/api/trials/runs/"+r.id,"DELETE");if(shown===r.id){shown=null;run=null;render()}await load(true)}catch(e){notify(e.message,true)}});
   if(r.status!=="running")a.append(o,z,x);n.append(t,a);return n}));
 }
 async function load(force){
  if(loading||!authenticated||(info&&!force))return;loading=true;
  try{const first=!info;info=await api("/api/trials");$("trials-none").hidden=!!info.groups.length;$("trials-form").hidden=!info.groups.length;
   if(first||!root.querySelector("[data-trial-group]"))form();else count();history();if(first&&info.runs[0]&&info.runs[0].status!=="running"&&!current.trials)await open(info.runs[0].id)}
  catch(e){notify(e.message,true)}finally{loading=false}
 }
 root.querySelectorAll("[data-trial-profile]").forEach(b=>b.addEventListener("click",()=>info&&choose(b.dataset.trialProfile)));
 $("trials-consent").addEventListener("change",count);
 $("trials-start").addEventListener("click",()=>start(picked()));
 $("trials-stop").addEventListener("click",async()=>{$("trials-stop").disabled=true;try{await api("/api/trials/cancel","POST")}catch(e){notify(e.message,true)}});
 $("trials-again").addEventListener("click",()=>{
  const bad=run.tests.filter(t=>t.verdict==="failed"||t.verdict==="partial"),groups=[...new Set(bad.map(t=>t.group))],moves=groups.some(g=>group(g)?.moves);
  if(moves&&!$("trials-consent").checked){choose("full");$("trials-setup").scrollIntoView({block:"start"});$("trials-consent").focus();notify("Подтвердите, что пол свободен, и нажмите «Повторить неудачные» ещё раз.",true);return}
  start(groups,bad.map(t=>t.id))});
 for(const[id,v]of[["trials-yes","yes"],["trials-no","no"],["trials-unsure","unsure"]])$(id).addEventListener("click",()=>answer(v));
 document.addEventListener("vacuum:state",()=>{if(page==="trials"){progress();if(info&&!current.trials&&Date.now()-(load.at||0)>20000){load.at=Date.now();load(true)}}});
 window.addEventListener("hashchange",()=>{if(location.hash==="#trials"){load.at=Date.now();load(true).then(progress)}});
 window.trialsPage={open:async()=>{load.at=Date.now();await load(true);await progress()}};
})();
