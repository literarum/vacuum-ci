/* Cleaning program composer and run list (split out of app.js, #39). Classic script sharing app.js globals. */
// Bounded sequence builder; programs run on the simulator and (v0.48) on the real robot, tracked by its state.
let workflowSteps=[{rooms:[],mode:1,passes:1}], workflowRunFingerprint="";
function unavailableMode(value){
 const options=current.state?.mode_options;
 return Array.isArray(options)&&!options.includes(value);
}
function incompatibleStep(steps){
 const i=steps.findIndex(step=>unavailableMode(step.mode));
 return i<0?"":"Этап "+(i+1)+". Режим «"+I18N.modes[steps[i].mode]+"» недоступен на этом роботе.";
}
function checkWorkflowEditor(){
 const form=$("workflow-form"),issue=incompatibleStep(workflowSteps);
 for(const option of form.querySelectorAll('[id^="workflow-mode-"] option')){
  option.disabled=unavailableMode(Number(option.value));
 }
 const note=$("workflow-mode-note");
 note.hidden=!issue;
 const text=issue?issue+" Выберите другой режим.":"";
 if(note.textContent!==text)note.textContent=text;
 if(!form.dataset.saving)form.querySelector("button[type=submit]").disabled=!!issue;
}
function checkSavedWorkflows(){
 for(const button of document.querySelectorAll("[data-workflow-start]")){
  const issue=incompatibleStep(JSON.parse(button.dataset.workflowSteps));
  const note=$(button.getAttribute("aria-describedby"));
  const text=issue?issue+" Измените режим в копии программы.":"";
  if(note.textContent!==text)note.textContent=text;
  note.hidden=!issue;
  button.disabled=!!issue||!!button.dataset.sending||current.provider==="none"||!can("start");
 }
}
document.addEventListener("vacuum:state",()=>{
 if(page==="composer"){checkWorkflowEditor();checkSavedWorkflows()}
});
function copyWorkflow(w){
 const name=$("workflow-name"), battery=$("workflow-battery");
 const dirty=name.value||battery.value!=="30"||workflowSteps.length!==1||
  workflowSteps.some(step=>step.rooms.length||step.mode!==1||step.passes!==1);
 const prompt=$("workflow-replace");
 if(dirty){
  setText("workflow-replace-text","Заменить несохранённые настройки в форме копией программы «"+w.name+"»?");
  prompt.hidden=false;
  $("workflow-keep").onclick=()=>{prompt.hidden=true;name.focus()};
  $("workflow-use-copy").onclick=()=>fillWorkflowCopy(w);
  $("workflow-keep").focus();
  return;
 }
 fillWorkflowCopy(w);
}
function fillWorkflowCopy(w){
 $("workflow-replace").hidden=true;
 const name=$("workflow-name"), battery=$("workflow-battery");
 name.value=w.name.slice(0,70)+" (копия)";
 battery.value=w.min_battery;
 workflowSteps=w.steps.map(step=>({...step,rooms:[...step.rooms]}));
 renderWorkflowSteps();
 const i=workflowSteps.findIndex(step=>unavailableMode(step.mode));
 (i<0?name:$("workflow-mode-"+i)).focus();
}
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
  for(const [value,name] of opts){const o=el("option",name);o.value=value;mode.append(o)}mode.value=String(step.mode);mode.addEventListener("change",()=>{step.mode=Number(mode.value);checkWorkflowEditor()});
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
 checkWorkflowEditor();
}
$("workflow-add").addEventListener("click",()=>{if(workflowSteps.length<8){workflowSteps.push({rooms:[],mode:1,passes:1});renderWorkflowSteps()}});
function workflowKey(){return globalThis.crypto?.randomUUID?.()||Date.now()+"-"+Math.random().toString(36).slice(2)}
async function loadWorkflows(){
 const rows=await api("/api/workflows");
 rowsOrEmpty("workflows",rows.map(w=>{
  const b=el("button","Запустить"), controls=el("div",undefined,"actions");
  const issue=el("small",undefined,"muted"),copy=el("button","Создать копию");
  issue.id="workflow-issue-"+w.id;
  b.setAttribute("aria-describedby",issue.id);
  b.dataset.workflowStart="1";
  b.dataset.workflowSteps=JSON.stringify(w.steps.map(({mode})=>({mode})));
  copy.type="button";copy.dataset.workflowCopy=w.id;
  copy.addEventListener("click",()=>copyWorkflow(w));
  b.addEventListener("click",async()=>{b.disabled=true;b.dataset.sending="1";try{await api("/api/workflows/"+w.id+"/start","POST",{key:workflowKey()});notify("Программа запущена: этапы пойдут один за другим, ход — ниже");await refresh();await loadWorkflowRuns()}catch(e){notify(e.message,true)}finally{delete b.dataset.sending;checkSavedWorkflows()}});
  controls.append(b,copy,delButton("/api/workflows/"+w.id,loadWorkflows,w.name));
  const row=item(w.name,w.steps.reduce((a,s)=>a+s.passes,0)+" проходов · заряд ≥ "+w.min_battery+"%",controls);
  const ol=el("ol",undefined,"workflow-preview"), modes=["Пылесос + мытьё","Пылесос","Мытьё","Сначала пылесос"];
  for(const step of w.steps){const names=step.rooms.map(id=>mapData.rooms?.find(r=>r.id===id)?.name||id);ol.append(el("li",(names.length?names.join(", "):"Весь дом")+" · "+modes[step.mode]+" · ×"+step.passes))}
  row.firstChild.append(ol,issue);return row
 }),"Программ пока нет — соберите первую в конструкторе.");
 checkSavedWorkflows();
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
 checkSavedWorkflows();
}
bindForm("workflow-form",async()=>{
 const issue=incompatibleStep(workflowSteps);
 if(issue)throw Error(issue+" Выберите другой режим.");
 if(workflowSteps.some(s=>s.rooms.length&&(mapData.stale||s.rooms.some(id=>!mapData.rooms?.some(r=>r.id===id)))))throw Error("Комнаты недоступны или изменились. Обновите карту.");
 $("workflow-replace").hidden=true;
 const form=$("workflow-form");
 form.dataset.saving="1";
 try{
  await api("/api/workflows","POST",{name:$("workflow-name").value,min_battery:Number($("workflow-battery").value),steps:workflowSteps});
  $("workflow-name").value="";
  $("workflow-battery").value="30";
  const modes=current.state?.mode_options;
  const mode=unavailableMode(1)?modes[0]??1:1;
  workflowSteps=[{rooms:[],mode,passes:1}];
  renderWorkflowSteps();
  await loadWorkflows();
 }finally{delete form.dataset.saving}
});
