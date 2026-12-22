/* Cleaning program composer and run list (split out of app.js, #39). Classic script sharing app.js globals. */
// Bounded sequence builder; programs run on the simulator and (v0.48) on the real robot, tracked by its state.
let workflowSteps=[{rooms:[],mode:1,passes:1}], workflowRunFingerprint="";
function renderWorkflowSteps(){
 const root=$("workflow-steps");root.replaceChildren();
 workflowSteps.forEach((step,i)=>{
  const box=el("fieldset",undefined,"workflow-step"), legend=el("legend","Этап "+(i+1));box.append(legend);
  const rooms=el("div",undefined,"stack chip-grid");
  for(const r of mapData.rooms||[]){
   const label=el("label",undefined,"room-check"), c=el("input");c.type="checkbox";c.checked=step.rooms.includes(r.id);c.disabled=!!mapData.stale;
   c.addEventListener("change",()=>{step.rooms=c.checked?[...step.rooms,r.id]:step.rooms.filter(x=>x!==r.id)});
   label.append(c,el("span",r.name));rooms.append(label);
  }
  for(const id of step.rooms.filter(id=>!mapData.rooms?.some(r=>r.id===id))){const remove=el("button","Удалить недоступную комнату: "+id);remove.type="button";remove.addEventListener("click",()=>{step.rooms=step.rooms.filter(x=>x!==id);renderWorkflowSteps()});rooms.append(remove)}
  if(!rooms.childElementCount)rooms.append(el("p","Список комнат отсутствует","muted"));
  box.append(rooms);
  const opts=[["1","Пылесос"],["0","Пылесос и мытьё"],["2","Мытьё"],["3","Сначала пылесос"]];
  const label=el("label","Режим"), mode=el("select");mode.id="workflow-mode-"+i;label.htmlFor=mode.id;
  for(const [value,name] of opts){const o=el("option",name);o.value=value;mode.append(o)}mode.value=String(step.mode);mode.addEventListener("change",()=>step.mode=Number(mode.value));
  const passesLabel=el("label","Проходы"),passes=el("select");passes.id="workflow-passes-"+i;passesLabel.htmlFor=passes.id;
  for(let j=1;j<=10;j++){const o=el("option",String(j));o.value=String(j);passes.append(o)}passes.value=String(step.passes);passes.addEventListener("change",()=>step.passes=Number(passes.value));
  const controls=el("div",undefined,"actions");
  for(const [title,offset] of [["↑ Выше",-1],["↓ Ниже",1]]){
   const b=el("button",title);b.type="button";b.disabled=i+offset<0||i+offset>=workflowSteps.length;
   b.addEventListener("click",()=>{[workflowSteps[i],workflowSteps[i+offset]]=[workflowSteps[i+offset],workflowSteps[i]];renderWorkflowSteps()});controls.append(b);
  }
  const remove=el("button","Удалить этап","danger");remove.type="button";remove.disabled=workflowSteps.length===1;
  remove.addEventListener("click",()=>{workflowSteps.splice(i,1);renderWorkflowSteps()});controls.append(remove);
  const options=el("div",undefined,"step-options");label.append(mode);passesLabel.append(passes);options.append(label,passesLabel);
  controls.hidden=workflowSteps.length===1;   // one stage: nothing to reorder or remove
  box.append(options,controls);root.append(box)
 });
 $("workflow-add").disabled=workflowSteps.length>=8;
}
$("workflow-add").addEventListener("click",()=>{if(workflowSteps.length<8){workflowSteps.push({rooms:[],mode:1,passes:1});renderWorkflowSteps()}});
function workflowKey(){return globalThis.crypto?.randomUUID?.()||Date.now()+"-"+Math.random().toString(36).slice(2)}
async function loadWorkflows(){
 const rows=await api("/api/workflows");
 rowsOrEmpty("workflows",rows.map(w=>{
  const b=el("button","Запустить"), controls=el("div",undefined,"actions");
  b.dataset.workflowStart="1";b.disabled=current.provider==="none"||!can("start");
  b.addEventListener("click",async()=>{b.disabled=true;try{await api("/api/workflows/"+w.id+"/start","POST",{key:workflowKey()});notify("Программа запущена: этапы пойдут один за другим, ход — ниже");await refresh();await loadWorkflowRuns()}catch(e){notify(e.message,true)}finally{b.disabled=current.provider==="none"||!can("start")}});
  controls.append(b,delButton("/api/workflows/"+w.id,loadWorkflows,w.name));
  const row=item(w.name,w.steps.reduce((a,s)=>a+s.passes,0)+" проходов · заряд ≥ "+w.min_battery+"%",controls);
  const ol=el("ol",undefined,"workflow-preview"), modes=["Пылесос + мытьё","Пылесос","Мытьё","Сначала пылесос"];
  for(const step of w.steps){const names=step.rooms.map(id=>mapData.rooms?.find(r=>r.id===id)?.name||id);ol.append(el("li",(names.length?names.join(", "):"Весь дом")+" · "+modes[step.mode]+" · ×"+step.passes))}
  row.firstChild.append(ol);return row
 }),"Программ пока нет — соберите первую слева.")
}
async function loadWorkflowRuns(){
 const rows=await api("/api/workflow-runs"), fingerprint=JSON.stringify(rows), status={queued:"В очереди",waiting:"Выполняется",completed:"Завершена",failed:"Остановлена с ошибкой",cancelled:"Отменена",interrupted:"Прервана перезапуском"};
 if(fingerprint!==workflowRunFingerprint){workflowRunFingerprint=fingerprint;
 const focusedRun=document.activeElement?.dataset?.cancelRun;
 rowsOrEmpty("workflow-runs",rows.map(r=>{
  const active=["queued","waiting"].includes(r.status);let cancel;
  if(active){cancel=el("button","Отменить будущие этапы");cancel.dataset.cancelRun=r.id;cancel.addEventListener("click",async()=>{try{await api("/api/workflow-runs/"+r.id+"/cancel","POST",{});await refresh()}catch(e){notify(e.message,true)}})}
  const row=item(r.name,(status[r.status]||r.status)+(active?" · этап "+Math.min(r.step+1,r.total_steps)+" из ":" · пройдено этапов: "+r.step+" из ")+r.total_steps+(r.detail?" · "+I18N.message(r.detail):""),cancel);
  const progress=el("progress");progress.max=r.total_steps;progress.value=r.step;progress.setAttribute("aria-label","Позиция в программе");row.firstChild.append(progress);return row
 }),"Запусков пока нет.");
 if(focusedRun)[...document.querySelectorAll("[data-cancel-run]")].find(b=>b.dataset.cancelRun===focusedRun)?.focus({preventScroll:true});}
 document.querySelectorAll("[data-workflow-start]").forEach(b=>b.disabled=current.provider==="none"||!can("start"));
}
bindForm("workflow-form",async()=>{
 if(workflowSteps.some(s=>s.rooms.length&&(mapData.stale||s.rooms.some(id=>!mapData.rooms?.some(r=>r.id===id)))))throw Error("Комнаты недоступны или изменились. Обновите карту.");
 await api("/api/workflows","POST",{name:$("workflow-name").value,min_battery:Number($("workflow-battery").value),steps:workflowSteps});
 $("workflow-name").value="";workflowSteps=[{rooms:[],mode:1,passes:1}];renderWorkflowSteps();await loadWorkflows();
});
