/* Local plan editing only. No robot command endpoint is called here. */
"use strict";
window.mapStudio=(()=>{
const $=id=>document.getElementById(id), S="http://www.w3.org/2000/svg";
const node=(t,a={},v)=>{const n=document.createElementNS(S,t);for(const [k,x] of Object.entries(a))n.setAttribute(k,x);if(v!==undefined)n.textContent=v;return n};
const text=(t,v)=>{const n=document.createElement(t);n.textContent=v;return n};
const copy=x=>JSON.parse(JSON.stringify(x)), uid=()=>globalThis.crypto?.randomUUID?.()||"f-"+Date.now()+"-"+Math.random().toString(36).slice(2);
const blank=()=>({name:"Мой дом",floor:"1",meters_per_unit:null,features:[],source_revision:null,source_frame:null,reference_id:null});
const types={room:"Комната",furniture:"Мебель",obstacle:"Препятствие",no_go:"Не посылать сюда из Vacuum",wall:"Стена",door:"Дверь",annotation:"Разметка",threshold:"Порог"};
const referenceCache=new Map();
let plan=blank(), id=null, rev=null, base="", undo=[], redo=[], selected=new Set(), tool="select", points=[], measure=[], view=[0,0,400,300], refInfo=null, busy=false, opened=false, plans=[], drag=null, versions=[], metricTicket=0, overlay=null;
const root=$("ms-svg");
let routePoints=[],routeResult=null,coveragePlan=null,explorePlan=null,planningSnapshot=null;
let spatialResult=null, alignment=null, catalogItems=[], cloudResult=null, frontierResult=null;
const dirty=()=>JSON.stringify(plan)!==base;
const fmt=(x,d=2)=>x==null?"—":Number(x).toLocaleString("ru-RU",{maximumFractionDigits:d});
const status=(s,err=false)=>{$("ms-status").textContent=s;$("ms-status").classList.toggle("error",err)};
// JSON typed by the user produces browser SyntaxErrors in English; explain in Russian.
// Errors are also mirrored to the sticky page notice, because #ms-status may be off-screen.
const fail=e=>{const m=e instanceof SyntaxError?"Неверный формат JSON: проверьте скобки, запятые и кавычки.":I18N.message(e.message||String(e));status(m,true);notify(m,true)};
const reasons={create:"создан",edit:"изменение","source-capture":"снимок карты робота","mission-registration-candidate":"предложение миссии",import:"импорт"};
const reasonLabel=r=>r?.startsWith("restore:")?"восстановлена версия "+r.slice(8):reasons[r]||r;
function run(fn){return async e=>{e?.preventDefault();if(busy)return;busy=true;try{await fn(e)}catch(err){fail(err)}finally{busy=false;controls()}}}
function bind(id,fn){$(id).addEventListener("click",run(fn))}
function change(next){if(JSON.stringify(next)===JSON.stringify(plan))return;routeResult=null;$("route-result").textContent="План изменился; повторите проверку.";undo.push(copy(plan));if(undo.length>60)undo.shift();redo=[];plan=next;spatialResult=null;alignment=null;overlay=null;clearSpatial();selected=new Set([...selected].filter(i=>plan.features.some(f=>f.id===i)));render()}
function edit(fn){const next=copy(plan);fn(next);change(next)}
function opts(el,values,value){el.replaceChildren(...values.map(([k,v])=>{const n=text("option",v);n.value=k;return n}));el.value=value||""}
let previewGeneration=0;
async function previewVersion(){
 const generation=++previewGeneration,v=$("ms-versions").value,svg=$("ms-preview"),info=$("ms-time-info");
 svg.replaceChildren();svg.setAttribute('hidden','');
 if(!id||!v){info.textContent="Выберите версию для просмотра. Черновик не изменится.";return}
 const index=versions.findIndex(row=>String(row.revision)===v);
 $("ms-time").value=versions.length-1-index;info.textContent="Загружаем версию…";
 try{
  const doc=await api("/api/map-studio/plans/"+id+"/versions/"+v);
  if(generation!==previewGeneration)return;
  info.textContent="Версия "+v+" · "+new Date(versions[index].at).toLocaleString("ru-RU")+" · объектов: "+doc.plan.features.length;
  const bounds=[Infinity,Infinity,-Infinity,-Infinity];
  for(const f of doc.plan.features){
   for(const [x,y] of f.points){bounds[0]=Math.min(bounds[0],x);bounds[1]=Math.min(bounds[1],y);bounds[2]=Math.max(bounds[2],x);bounds[3]=Math.max(bounds[3],y)}
   const line=f.points.length<3;
   const shape=node(line?"polyline":"polygon",{points:f.points.map(p=>p.join(",")).join(" "),fill:line?"none":f.kind==="room"?"#739cd5":"#de9b55","fill-opacity":.45,stroke:"currentColor","vector-effect":"non-scaling-stroke"});
   shape.append(node("title",{},f.name));svg.append(shape);
  }
  if(!svg.childElementCount)return;
  const [x,y,x2,y2]=bounds,pad=Math.max(1,x2-x,y2-y)*.04;
  svg.setAttribute("viewBox",[x-pad,y-pad,x2-x+2*pad,y2-y+2*pad].join(" "));
  svg.removeAttribute('hidden');
 }catch(e){if(generation===previewGeneration)info.textContent=e.message}
}
$("ms-time").addEventListener("input",()=>{
 const row=versions[versions.length-1-Number($("ms-time").value)];
 if(row){$("ms-versions").value=row.revision;previewVersion()}
});
$("ms-versions").addEventListener("change",previewVersion);
async function lists(){
 plans=await api("/api/map-studio/plans");
 opts($("ms-plans"),[["","Несохранённый план"],...plans.map(x=>[x.id,`${x.floor} · ${x.name} (v${x.revision})`])],id);
 opts($("ms-compare-plan"),[["","Выберите план"],...plans.filter(x=>x.id!==id).map(x=>[x.id,`${x.floor} · ${x.name}`])],"");
 versions=id?await api(`/api/map-studio/plans/${id}/versions`):[];
 opts($("ms-versions"),[["","Выберите версию"],...versions.map(x=>[String(x.revision),`v${x.revision} · ${new Date(x.at).toLocaleString("ru-RU")} · ${reasonLabel(x.reason)}`])],"");
 $("ms-history").hidden=!versions.length;
 $("ms-time").max=Math.max(0,versions.length-1);
 $("ms-time").value=$("ms-time").max;
 $("ms-time").disabled=versions.length<2;
 previewVersion();
}
async function setDoc(doc){routePoints=[];routeResult=null;$("route-result").textContent="";id=doc?.id||null;rev=doc?.revision||null;plan=copy(doc?.plan||blank());base=JSON.stringify(plan);undo=[];redo=[];selected.clear();points=[];measure=[];refInfo=null;overlay=null;spatialResult=null;alignment=null;clearSpatial();$("sp-trace").value="";$("sp-start").value="";for(const k of ["sp-cloud-base","sp-cloud-scan","sp-frontier-grid","sp-grid-start","sp-anchors"])$(k).value="";
 if(plan.reference_id){refInfo=await api(`/api/map-studio/references/${plan.reference_id}/info`);referenceCache.set(plan.reference_id,refInfo)}
 $("ms-diff").replaceChildren();fit();render();await lists();status(id?`Сохранённая версия ${rev}`:"Новый план. Сохраните, чтобы создать версию.");}
function leave(){return !dirty()||confirm("Есть несохранённые изменения. Продолжить без сохранения?")}
// "Как начать": three steps, each marked done from the plan itself (rooms, scale, saved).
function steps(){
 const done=[plan.features.some(f=>f.kind==="room"),plan.meters_per_unit!==null,!!id&&!dirty()];
 document.querySelectorAll(".ms-steps li").forEach((li,i)=>{li.classList.toggle("done",done[i]);li.querySelector("strong").dataset.state=done[i]?"готово":""});
 const save=document.querySelector("[data-ms-step=save]");if(save)save.disabled=busy||(!dirty()&&!!id);
 const cap=document.querySelector("[data-ms-step=capture]");if(cap)cap.disabled=busy;
}
document.querySelectorAll("[data-ms-step]").forEach(b=>b.addEventListener("click",()=>{
 const step=b.dataset.msStep;
 if(step==="capture")$("ms-capture").click();
 else if(step==="save")$("ms-save").click();
 else{$("ms-scale").scrollIntoView({block:"center"});$("ms-known").focus()}
}));
function controls(){steps();
 $("ms-save").disabled=busy||(!dirty()&&!!id);$("ms-undo").disabled=busy||!undo.length;$("ms-redo").disabled=busy||!redo.length;
 $("ms-delete").disabled=busy||!selected.size;$("ms-merge").disabled=busy||selected.size<2;
 $("ms-finish").disabled=busy||tool!=="polygon"||points.length<3;$("ms-cancel").disabled=busy||!points.length;
 $("ms-apply").disabled=busy||selected.size!==1;$("ms-transform").disabled=busy||!selected.size;
 $("ms-calibrate").disabled=busy||measure.length!==2;
 $("ms-restore").disabled=busy||!id;$("ms-compare").disabled=busy||!id;$("ms-delete-plan").disabled=busy||!id;
 for(const b of document.querySelectorAll("[data-ms-tool]"))b.setAttribute("aria-pressed",String(b.dataset.msTool===tool));
}
/* v0.40 Rotation of the view only (per plan, in this browser): the plan's coordinates never change. */
function rotation(){const v=Number(localStorage.getItem("vacuum-plan-rotation:"+(id||"draft"))||0);return [0,90,180,270].includes(v)?v:0}
function rotated(p){const r=rotation()*Math.PI/180,c=Math.round(Math.cos(r)),s=Math.round(Math.sin(r));return [p[0]*c-p[1]*s,p[0]*s+p[1]*c]}
function fit(){let pts=plan.features.flatMap(f=>f.points);if(refInfo)pts.push([0,0],[refInfo.width,refInfo.height],[0,refInfo.height],[refInfo.width,0]);if(!pts.length){view=[0,0,400,300];return}pts=pts.map(rotated);
 const xs=pts.map(p=>p[0]),ys=pts.map(p=>p[1]),x=Math.min(...xs),y=Math.min(...ys),w=Math.max(20,Math.max(...xs)-x),h=Math.max(20,Math.max(...ys)-y),pad=Math.max(w,h)*.12;
 view=[x-pad,y-pad,w+2*pad,h+2*pad]}
function draw(){
 if((coveragePlan||explorePlan)&&planningSnapshot!==planningInputs())clearPlanning();
 root.setAttribute("viewBox",view.join(" "));root.replaceChildren();
 const [x,y,w,h]=view;const step=10**Math.floor(Math.log10(Math.max(w,h)/10));const defs=node("defs"),pat=node("pattern",{id:"ms-grid-pattern",width:step,height:step,patternUnits:"userSpaceOnUse"});pat.append(node("path",{d:`M${step} 0H0V${step}`,class:"ms-gridline","stroke-width":Math.max(w,h)/1000}));defs.append(pat);root.append(defs,node("rect",{x,y,width:w,height:h,fill:"url(#ms-grid-pattern)"}));
 if(plan.reference_id&&refInfo&&$("ms-show-ref").checked)root.append(node("image",{href:`/api/map-studio/references/${plan.reference_id}`,x:0,y:0,width:refInfo.width,height:refInfo.height,opacity:.62,"pointer-events":"none"}));
 const fs=plan.features.slice().sort((a,b)=>Number(b.kind==="room")-Number(a.kind==="room"));
 for(const f of fs){
  if(f.kind==="room"?!$("ms-show-room").checked:!$("ms-show-objects").checked)continue;
  const line=["wall","door","threshold"].includes(f.kind), cls=`ms-shape ms-${f.kind}${selected.has(f.id)?" ms-selected":""}`;
  const n=node(line?"polyline":"polygon",{points:f.points.map(p=>p.join(",")).join(" "),class:cls,"data-feature":f.id,"vector-effect":"non-scaling-stroke"});
  root.append(n);
  const a=f.points.reduce((s,p)=>[s[0]+p[0]/f.points.length,s[1]+p[1]/f.points.length],[0,0]);
  root.append(node("text",{x:a[0],y:a[1],"text-anchor":"middle","font-size":Math.max(w,h)/42,class:"ms-label"},f.name));
  if(selected.has(f.id)&&tool==="select"){
   for(const [i,p] of f.points.entries())root.append(node("circle",{cx:p[0],cy:p[1],r:Math.max(w,h)/125,class:"ms-handle","data-feature":f.id,"data-vertex":i,"vector-effect":"non-scaling-stroke"}));
   if($("ms-show-dims").checked&&plan.meters_per_unit!==null){
    const pairs=f.points.slice(0,line?1:f.points.length);
    pairs.forEach((a,i)=>{const b=f.points[(i+1)%f.points.length],d=Math.hypot(a[0]-b[0],a[1]-b[1])*plan.meters_per_unit;root.append(node("text",{x:(a[0]+b[0])/2,y:(a[1]+b[1])/2-Math.max(w,h)/95,"text-anchor":"middle","font-size":Math.max(w,h)/50,class:"ms-dim"},fmt(d)+" м"))})
   }
  }
 }
 if(overlay)for(const f of overlay.features.filter(f=>f.kind==="room"))root.append(node("polygon",{points:f.points.map(p=>p.join(",")).join(" "),class:"ms-compare-overlay","vector-effect":"non-scaling-stroke","pointer-events":"none"}));
 if(routePoints.length){for(let i=1;i<routePoints.length;i++){const a=routePoints[i-1],b=routePoints[i],r=routeResult?.segments[i-1];root.append(node("line",{x1:a[0],y1:a[1],x2:b[0],y2:b[1],stroke:r?(r.clear?"#16a34a":"#dc2626"):"#f59e0b","stroke-width":3,"vector-effect":"non-scaling-stroke","pointer-events":"none"}))}for(const p of routePoints)root.append(node("circle",{cx:p[0],cy:p[1],r:Math.max(w,h)/150,fill:"#f59e0b","pointer-events":"none"}))}
 if(coveragePlan)for(const group of coveragePlan.groups)for(const seg of group.segments)root.append(node("polyline",{points:seg.points.map(p=>p.join(",")).join(" "),fill:"none",stroke:seg.kind==="transit"?"#94a3b8":seg.kind==="perimeter"?"#0ea5e9":"#16a34a","stroke-width":2,"stroke-dasharray":seg.kind==="transit"?"3 3":"none","vector-effect":"non-scaling-stroke","pointer-events":"none"}));
 if(explorePlan)for(const candidate of explorePlan.candidates.slice(0,8)){root.append(node("polyline",{points:candidate.points.map(p=>p.join(",")).join(" "),fill:"none",stroke:"#f59e0b","stroke-width":2,"vector-effect":"non-scaling-stroke","pointer-events":"none"}));root.append(node("circle",{cx:candidate.goal[0],cy:candidate.goal[1],r:Math.max(w,h)/110,fill:"#f59e0b","pointer-events":"none"}))}
 if(spatialResult){const layer=$("sp-layer").value;if(layer==="heat"){const max=Math.max(1,...spatialResult.heat.map(x=>x.path_m));for(const t of spatialResult.heat)root.append(node("rect",{x:t.x,y:t.y,width:t.size,height:t.size,fill:"#f97316","fill-opacity":.15+.7*t.path_m/max,"pointer-events":"none"}))}else for(const g of spatialResult[layer]||[]){const path=[g.outer,...g.holes].map(r=>"M"+r.map(p=>p.join(",")).join(" L")+" Z").join(" ");root.append(node("path",{d:path,class:"sp-layer sp-"+layer,"fill-rule":"evenodd","pointer-events":"none","vector-effect":"non-scaling-stroke"}))}}
 if(cloudResult)for(const [ps,color] of [[cloudResult.old_unmatched,"#ef4444"],[cloudResult.new_unmatched,"#22c55e"]])for(const p of ps)root.append(node("circle",{cx:p[0],cy:p[1],r:Math.max(w,h)/180,fill:color,"pointer-events":"none"}));
 if(frontierResult)for(const group of frontierResult.groups)for(const p of group.points){const a=frontierResult.cell_units;root.append(node("rect",{x:p[0]-a/2,y:p[1]-a/2,width:a,height:a,fill:"#f59e0b","fill-opacity":.55,"pointer-events":"none"}))}
 for(const [ps,cls] of [[points,"ms-draft"],[measure,"ms-measure"]]){
  if(ps.length>1)root.append(node("polyline",{points:ps.map(p=>p.join(",")).join(" "),class:cls,"vector-effect":"non-scaling-stroke"}));
  for(const p of ps)root.append(node("circle",{cx:p[0],cy:p[1],r:Math.max(w,h)/140,class:cls}));
 }
 const rot=rotation();
 if(rot){const g=node("g",{id:"ms-rot",transform:"rotate("+rot+")"});g.append(...[...root.children].slice(2));root.append(g);
  // Labels stay upright: each text turns back around its own anchor.
  for(const t of g.querySelectorAll("text"))t.setAttribute("transform",`rotate(${-rot} ${t.getAttribute("x")} ${t.getAttribute("y")})`)}
 if(measure.length===2){const d=Math.hypot(measure[0][0]-measure[1][0],measure[0][1]-measure[1][1]);$("ms-measure-result").textContent=plan.meters_per_unit!==null?`Расстояние: ${fmt(d*plan.meters_per_unit,3)} м`:`Расстояние: ${fmt(d,3)} ед. · масштаб неизвестен`}
 else $("ms-measure-result").textContent="";
}
function render(){
 refInfo=referenceCache.get(plan.reference_id)||null;
 $("ms-name").value=plan.name;$("ms-floor").value=plan.floor;$("ms-scale").value=plan.meters_per_unit??"";
 const focus=document.activeElement?.dataset?.msFeature;const list=$("ms-features");list.replaceChildren();
 for(const f of plan.features){const l=text("label","");l.className="room-check";const c=document.createElement("input");c.type="checkbox";c.dataset.msFeature=f.id;c.checked=selected.has(f.id);c.addEventListener("change",()=>{if(c.checked)selected.add(f.id);else selected.delete(f.id);render()});l.append(c,text("span",`${f.name} · ${types[f.kind]}`));list.append(l)}
 if(focus)[...list.querySelectorAll("input")].find(c=>c.dataset.msFeature===focus)?.focus({preventScroll:true});
 if(!plan.features.length)list.append(text("p","Нет объектов. Нарисуйте комнату или добавьте прямоугольник."));
 const f=selected.size===1?plan.features.find(f=>selected.has(f.id)):null;
 // Exact parameters edit one selected object: without one, a short hint instead of empty fields.
 $("ms-feature-form").hidden=!f;$("ms-feature-hint").hidden=!!f;
 for(const [k,v] of Object.entries({"ms-feature-name":f?.name||"","ms-category":f?.category||"","ms-note":f?.note||"","ms-points":f?.points.map(p=>p.join(", ")).join("\n")||""}))$(k).value=v;
 draw();controls();draw3D();updateMetrics();if(dirty())status(`Черновик · ${id?"на основе v"+rev:"не сохранён"}`);else if(id)status(`Сохранённая версия ${rev}`);
}
async function updateMetrics(){
 const ticket=++metricTicket;await new Promise(r=>setTimeout(r,120));if(ticket!==metricTicket)return;try{
 const m=await api("/api/map-studio/measure","POST",plan);if(ticket!==metricTicket)return;
 $("ms-area").textContent=m.calibrated?fmt(m.total_room_area_m2)+" м²":m.room_count+" комн. · без масштаба";
 const list=$("ms-metrics");list.replaceChildren();
 for(const f of plan.features.filter(x=>x.kind==="room")){const v=m.features.find(r=>r.id===f.id);list.append(text("p",`${f.name}: ${v.area_m2==null?"задайте масштаб":fmt(v.area_m2)+" м² · периметр "+fmt(v.length_m)+" м · габариты "+fmt(v.width_m)+" × "+fmt(v.height_m)+" м"}`))}
 const a=selected.size===1?m.features.find(f=>selected.has(f.id)):null;
 $("ms-feature-metrics").textContent=a?.length_m!=null?`${a.area_m2==null?"Длина: ":"Площадь: "+fmt(a.area_m2)+" м² · периметр: "}${fmt(a.length_m)} м · стороны: ${a.edges_m.map(v=>fmt(v)).join(" / ")} м`:"Нет метрических данных или объект не выбран";
 }catch(e){if(ticket!==metricTicket)return;$("ms-area").textContent="Проверьте геометрию";$("ms-metrics").replaceChildren(text("p","Проверка не пройдена: "+e.message+". Некорректные данные сервер не сохранит."));$("ms-feature-metrics").textContent="—"}
}
function coord(e,snap=true){const matrix=(root.querySelector("#ms-rot")||root).getScreenCTM();if(!matrix)throw Error("Карта скрыта");const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse()),g=Number($("ms-grid").value);return [p.x,p.y].map(v=>Math.round((snap&&g>0?Math.round(v/g)*g:v)*1000)/1000)}
function add(ps,forceKind){const kind=forceKind||$("ms-kind").value;if(["wall","door","threshold"].includes(kind)!==(ps.length===2))throw Error("Для стены/двери выберите линию; для других объектов — контур");
 const f={id:uid(),name:types[kind]+" "+(plan.features.filter(f=>f.kind===kind).length+1),kind,points:ps,category:"",note:""};selected=new Set([f.id]);edit(p=>p.features.push(f));points=[];draw()}
function rect(a,b){if(a[0]===b[0]||a[1]===b[1])throw Error("Прямоугольник должен иметь площадь");return [a,[b[0],a[1]],b,[a[0],b[1]]]}
async function geometry(operation,line){const v=await api("/api/map-studio/geometry","POST",{operation,plan,ids:[...selected],...(line?{line}:{})});change(v.plan);selected.clear();render()}
root.addEventListener("pointerdown",e=>{if(busy||e.button!==0)return;try{
 if(tool==="pan"){drag={pan:true,client:[e.clientX,e.clientY],view:[...view]};root.setPointerCapture(e.pointerId);return}
 if(tool==="select"&&e.target.dataset.vertex!==undefined){drag={feature:e.target.dataset.feature,index:Number(e.target.dataset.vertex),before:copy(plan)};root.setPointerCapture(e.pointerId);return}
 if(tool==="select"&&!e.shiftKey){const f=plan.features.find(x=>x.id===e.target.dataset.feature&&["furniture","obstacle","annotation"].includes(x.kind));if(f){drag={feature:f.id,whole:true,start:coord(e),before:copy(plan),moved:false};root.setPointerCapture(e.pointerId);return}}
 }catch(err){fail(err)}});
root.addEventListener("pointermove",e=>{if(!drag)return;try{
 if(drag.pan){const m=root.getScreenCTM();if(!m)return;view=[drag.view[0]-(e.clientX-drag.client[0])/m.a,drag.view[1]-(e.clientY-drag.client[1])/m.d,drag.view[2],drag.view[3]];draw()}
 else {const f=plan.features.find(f=>f.id===drag.feature);if(f){if(drag.whole){const pt=coord(e),dx=pt[0]-drag.start[0],dy=pt[1]-drag.start[1];drag.moved=drag.moved||dx!==0||dy!==0;f.points=drag.before.features.find(x=>x.id===f.id).points.map(([x,y])=>[x+dx,y+dy])}else f.points[drag.index]=coord(e);draw()}}
 }catch(err){fail(err)}});
let suppressClick=false;
root.addEventListener("pointerup",()=>{if(!drag)return;if(drag.whole&&!drag.moved){const k=drag.feature;drag=null;suppressClick=true;setTimeout(()=>suppressClick=false,0);selected=new Set([k]);render();return}suppressClick=true;setTimeout(()=>suppressClick=false,0);if(!drag.pan){const next=copy(plan);plan=drag.before;change(next)}drag=null});
root.addEventListener("pointercancel",()=>{if(drag&&!drag.pan){plan=drag.before;render()}drag=null});
root.addEventListener("click",run(async e=>{if(suppressClick||tool==="pan")return;
 if(tool==="select"){$("map-object-actions").hidden=true;const k=e.target.dataset.feature;if(!e.shiftKey)selected.clear();if(k){if(e.shiftKey&&selected.has(k))selected.delete(k);else selected.add(k)}render();return}
 const p=coord(e,tool!=="measure");
 if(tool==="route"){if(routePoints.length>=200)throw Error("Не более 200 точек");routePoints.push(p);routeResult=null;$("route-result").textContent="Точек: "+routePoints.length;draw();return}
 if(tool==="measure"){measure=measure.length===2?[p]:[...measure,p];draw();controls();return}
 points.push(p);
 if(tool==="rect"&&points.length===2){const ps=points;points=[];add(rect(...ps))}
 else if(tool==="line"&&points.length===2){const ps=points;points=[];add(ps)}
 else if(tool==="split"&&points.length===2){const ps=points;points=[];await geometry("split",ps)}
 draw();controls();
}));
function contextFeature(e){if(busy)return;const k=e.target.dataset.feature;const f=plan.features.find(x=>x.id===k);if(!f)return;e.preventDefault();selected=new Set([k]);render();$("map-object-actions").hidden=false;$("map-object-name").textContent=f.name;$("map-object-copy").disabled=!["furniture","obstacle","annotation"].includes(f.kind);$("map-object-edit").focus({preventScroll:true})}
root.addEventListener("contextmenu",contextFeature);
bind("map-object-edit",()=>{$("ms-feature-name").focus();$("ms-feature-form").scrollIntoView({block:"nearest"})});
bind("map-object-copy",()=>{const f=selectedOne();if(!["furniture","obstacle","annotation"].includes(f.kind))return;const shift=plan.meters_per_unit? .2/plan.meters_per_unit:10;const duplicate={...copy(f),id:uid(),name:(f.name+" — копия").slice(0,80),points:f.points.map(([x,y])=>[x+shift,y+shift])};edit(p=>p.features.push(duplicate));selected=new Set([duplicate.id]);render()});
bind("map-object-delete",async()=>{if(selected.size&&await ask("Удалить выбранный объект локального плана?")){edit(p=>p.features=p.features.filter(f=>!selected.has(f.id)));selected.clear();$("map-object-actions").hidden=true;render()}});
$("map-object-close").addEventListener("click",()=>$("map-object-actions").hidden=true);
const hints={route:"Укажите точки планируемого маршрута. Затем проверьте геометрию.",select:"Выберите объект; Shift — несколько. Перетаскивайте вершины выбранного контура.",polygon:"Нажимайте на карту, чтобы добавить вершины; затем «Завершить контур».",rect:"Укажите два противоположных угла.",line:"Выберите тип «Стена» или «Дверь» и две точки.",measure:"Укажите две точки для измерения или калибровки.",split:"Выберите одну комнату и две точки линии, пересекающей комнату насквозь.",pan:"Перетаскивайте карту или используйте стрелки."};
for(const b of document.querySelectorAll("[data-ms-tool]"))b.addEventListener("click",()=>{if(busy)return;tool=b.dataset.msTool;points=[];$("ms-hint").textContent=hints[tool];draw();controls()});
for(const k of ["room","objects","ref","dims"])$("ms-show-"+k).addEventListener("change",draw);
for(const k of ["name","floor"])$("ms-"+k).addEventListener("change",()=>{if($("ms-"+k).value.trim())edit(p=>p[k]=$("ms-"+k).value.trim());else render()});
bind("ms-new",async()=>{if(leave())await setDoc(null)});
bind("ms-delete-plan",async()=>{if(!id)return;if(!await ask("Удалить сохранённый план «"+plan.name+"» вместе со всеми версиями? Карта робота не изменится. Отменить удаление нельзя."))return;await api("/api/map-studio/plans/"+id,"DELETE");await setDoc(null);status("План удалён")});
$("ms-plans").addEventListener("change",run(async()=>{const v=$("ms-plans").value;if(!leave()){$("ms-plans").value=id||"";return}await setDoc(v?await api("/api/map-studio/plans/"+v):null)}));
bind("ms-save",async()=>{const v=await api("/api/map-studio/plans"+(id?"/"+id:""),id?"PUT":"POST",id?{revision:rev,plan}:plan);id=v.id;rev=v.revision;plan=v.plan;base=JSON.stringify(plan);await lists();status(`Сохранена версия ${rev}`)});
bind("ms-undo",()=>{if(undo.length){routeResult=null;$("route-result").textContent="Повторите проверку маршрута.";redo.push(copy(plan));plan=undo.pop();spatialResult=null;alignment=null;overlay=null;clearSpatial();selected.clear();render()}});
bind("ms-redo",()=>{if(redo.length){routeResult=null;$("route-result").textContent="Повторите проверку маршрута.";undo.push(copy(plan));plan=redo.pop();spatialResult=null;alignment=null;overlay=null;clearSpatial();selected.clear();render()}});
bind("ms-finish",()=>{if(points.length>=3)add(copy(points))});
bind("ms-cancel",()=>{points=[];draw()});
bind("ms-delete",async()=>{if(selected.size&&await ask("Удалить выбранные объекты из локального плана?")){edit(p=>p.features=p.features.filter(f=>!selected.has(f.id)));selected.clear();render()}});
bind("ms-merge",()=>geometry("merge"));
$("ms-feature-form").addEventListener("submit",run(()=>{if(selected.size!==1)return;const name=$("ms-feature-name").value.trim();const ps=$("ms-points").value.trim().split(/\n+/).map(s=>s.split(",").map(x=>x.trim()===""?NaN:Number(x.trim())));if(!name||ps.some(p=>p.length!==2||p.some(x=>!Number.isFinite(x))))throw Error("Введите имя и координаты x, y");
 edit(p=>Object.assign(p.features.find(f=>selected.has(f.id)),{name,category:$("ms-category").value,note:$("ms-note").value,points:ps}))}));
bind("ms-exact",()=>{let a=["x","y","w","h"].map(k=>$("ms-"+k).value.trim()===""?NaN:Number($("ms-"+k).value));if(a.some(v=>!Number.isFinite(v))||a[2]<=0||a[3]<=0)throw Error("Нужны положительные размеры");if($("ms-exact-unit").value==="meters"){if(plan.meters_per_unit===null)throw Error("Сначала откалибруйте план");a=a.map(v=>v/plan.meters_per_unit)}add(rect(a.slice(0,2),[a[0]+a[2],a[1]+a[3]]))});
bind("ms-transform",()=>{const [dx,dy,ang]=["dx","dy","angle"].map(k=>Number($("ms-"+k).value));if([dx,dy,ang].some(v=>!Number.isFinite(v)))throw Error("Некорректный сдвиг");const t=ang*Math.PI/180;
 edit(p=>{for(const f of p.features.filter(f=>selected.has(f.id))){const [cx,cy]=f.points.reduce((s,q)=>[s[0]+q[0]/f.points.length,s[1]+q[1]/f.points.length],[0,0]);f.points=f.points.map(([x,y])=>[cx+dx+(x-cx)*Math.cos(t)-(y-cy)*Math.sin(t),cy+dy+(x-cx)*Math.sin(t)+(y-cy)*Math.cos(t)].map(v=>Math.round(v*1e6)/1e6))}})});
$("ms-image-import").addEventListener("change",run(async e=>{
 const file=e.target.files[0];try{if(!file)return;if(file.size>5_000_000)throw Error("Максимум 5 МБ");
 if(plan.features.length&&!await ask("Подложка будет расположена в начале координат (0,0). Совпадение с существующими объектами не гарантируется. Продолжить?"))return;
 const response=await fetch("/api/map-studio/references",{method:"POST",headers:{"X-Vacuum-Client":"1","Content-Type":file.type},body:file});
 if(!response.ok){let detail="";try{detail=(await response.json()).detail}catch{}throw Error("Не удалось загрузить подложку"+(typeof detail==="string"&&detail?": "+I18N.message(detail):""))}const info=await response.json();referenceCache.set(info.id,info);
 edit(p=>{p.reference_id=info.id});fit();draw()
 }finally{e.target.value=""}
}));
bind("ms-fit",()=>{fit();draw()});
bind("ms-rotate",()=>{localStorage.setItem("vacuum-plan-rotation:"+(id||"draft"),String((rotation()+90)%360));fit();draw();status(rotation()?"Вид повёрнут на "+rotation()+"°":"Исходный поворот вида")});
// Ctrl/⌘ + wheel (and trackpad pinch) zooms around the cursor; a plain wheel keeps scrolling the page.
root.addEventListener("wheel",e=>{if(!(e.ctrlKey||e.metaKey))return;e.preventDefault();const m=root.getScreenCTM();if(!m)return;const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(m.inverse());const f=e.deltaY>0?1.15:1/1.15;const [x,y,w,h]=view;if(w*f<.01||w*f>400000)return;view=[p.x-(p.x-x)*f,p.y-(p.y-y)*f,w*f,h*f];draw()},{passive:false});
// Editor shortcuts, only on this page and never while typing in a field.
document.addEventListener("keydown",e=>{if(location.hash!=="#mapstudio"||e.target.matches("input,textarea,select,[contenteditable=true]")||document.querySelector("dialog[open]"))return;const k=e.code,mod=e.ctrlKey||e.metaKey;
 if(mod&&k==="KeyZ"&&!e.shiftKey){e.preventDefault();$("ms-undo").click()}else if(mod&&(k==="KeyY"||(k==="KeyZ"&&e.shiftKey))){e.preventDefault();$("ms-redo").click()}
 else if((e.key==="Delete"||e.key==="Backspace")&&selected.size&&!mod){e.preventDefault();$("ms-delete").click()}
 else if(e.key==="Escape"&&(points.length||measure.length)){points=[];measure=[];draw();controls()}});
// Unsaved local plan changes survive in-app navigation, but warn before closing the tab.
window.addEventListener("beforeunload",e=>{if(dirty()&&plan.features.length){e.preventDefault();e.returnValue=""}});
for(const [k,f] of [["zoom-in",.75],["zoom-out",1.333]])bind("ms-"+k,()=>{const [x,y,w,h]=view;if(w*f<.01||w*f>400000)return;view=[x+w*(1-f)/2,y+h*(1-f)/2,w*f,h*f];draw()});
for(const [k,dx,dy] of [["left",-1,0],["right",1,0],["up",0,-1],["down",0,1]])bind("ms-pan-"+k,()=>{view=[view[0]+view[2]*.2*dx,view[1]+view[3]*.2*dy,view[2],view[3]];draw()});
bind("ms-calibrate",async()=>{if(measure.length!==2)return;const known=Number($("ms-known").value);if(!Number.isFinite(known)||known<=0)throw Error("Введите известную длину в метрах больше нуля");const r=await api("/api/map-studio/calibrate","POST",{a:measure[0],b:measure[1],meters:Number($("ms-known").value)});edit(p=>p.meters_per_unit=r.meters_per_unit)});
bind("ms-apply-scale",()=>{const v=Number($("ms-scale").value);if(!Number.isFinite(v)||v<1e-8||v>100)throw Error("Введите положительный масштаб");edit(p=>p.meters_per_unit=v)});
bind("ms-clear-scale",()=>edit(p=>p.meters_per_unit=null));
bind("ms-centimeters",async()=>{if(await ask("Установить 1 см на единицу плана? Для карты робота это должно быть подтверждено измерением."))edit(p=>p.meters_per_unit=.01)});
async function capture(mode){if(!leave())return;const r=await api("/api/map-studio/capture","POST",{name:(plan.name+" · снимок").slice(0,80),floor:plan.floor,mode});await setDoc(r);status("Снимок сохранён отдельно. Масштаб не установлен.")}
bind("ms-capture",()=>capture("auto"));
// v0.39 quick marking: one click picks what to draw and the rectangle tool.
document.querySelectorAll("[data-ms-quick]").forEach(b=>b.addEventListener("click",()=>{$("ms-kind").value=b.dataset.msQuick;$("ms-kind").dispatchEvent(new Event("change",{bubbles:true}));document.querySelector('[data-ms-tool="'+(["door","wall","threshold"].includes(b.dataset.msQuick)?"line":"rect")+'"]')?.click();status("Нарисуйте «"+b.textContent.trim()+"» прямо на плане.")}));bind("ms-capture-image",()=>capture("image"));
bind("ms-refresh",async()=>{const r=await api("/api/map-studio/refresh-source","POST",{}),d=r.source;$("ms-source").replaceChildren(text("p",`Источник: ${d.kind} · версия ${d.revision||"неизвестна"} · комнат ${d.rooms?.length??0}`),text("p","Данные перечитаны. Физическое сканирование не запускалось; план не изменён."))});
bind("ms-export",()=>{const blob=new Blob([JSON.stringify({schema:1,plan:{...plan,reference_id:null}},null,2)],{type:"application/json"});const url=URL.createObjectURL(blob),a=document.createElement("a");a.href=url;a.download="vacuum-floor-plan.json";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);status("Экспорт геометрии; изображение-подложка не входит в JSON")});
$("ms-import").addEventListener("change",run(async e=>{const file=e.target.files[0];try{if(!file||!leave())return;if(file.size>3_000_000)throw Error("Файл слишком большой");const d=JSON.parse(await file.text());if(d.schema!==1||!d.plan)throw Error("Нужен JSON-экспорт Редактора карты (schema 1)");const q={...d.plan,reference_id:null};await api("/api/map-studio/measure","POST",q);await setDoc({plan:q});base="";render()}finally{e.target.value=""}}));
function diff(other,samePlan=false){
 overlay=(samePlan||(plan.source_frame&&plan.source_frame===other.source_frame))?other:null;draw();
 const a=new Map(other.features.map(f=>[f.id,f])),b=new Map(plan.features.map(f=>[f.id,f]));const added=[...b.values()].filter(f=>!a.has(f.id)),removed=[...a.values()].filter(f=>!b.has(f.id)),changed=[...b.values()].filter(f=>a.has(f.id)&&JSON.stringify(a.get(f.id))!==JSON.stringify(f));
 $("ms-diff").replaceChildren(text("p",`Добавлено ${added.length} · удалено ${removed.length} · изменено ${changed.length}`),...[[added,"Добавлено"],[removed,"Удалено"],[changed,"Изменено"]].flatMap(([ls,n])=>ls.map(f=>text("p",`${n}: ${f.name}`))),text("p",other.meters_per_unit===plan.meters_per_unit?"Масштаб совпадает":"Масштаб изменён"),text("p","Сравнение по ID объектов, не автоматическое совмещение карт; для снимков с одним исходным ID карты идентификаторы комнат сохраняются."),text("p",overlay?"Оранжевый пунктир — сравниваемые контуры. Совмещение по исходным координатам, не автоматическая регистрация.":"Контур не наложен: совпадение систем координат не подтверждено."));
}
bind("ms-compare",async()=>{const v=$("ms-versions").value;if(!v)throw Error("Выберите версию");diff((await api(`/api/map-studio/plans/${id}/versions/${v}`)).plan,true)});
bind("ms-clear-overlay",()=>{overlay=null;draw()});
bind("ms-compare-other",async()=>{const v=$("ms-compare-plan").value;if(!v)throw Error("Выберите другой план");diff((await api(`/api/map-studio/plans/${v}`)).plan)});
bind("ms-add-new-rooms",async()=>{const v=$("ms-compare-plan").value;if(!v)throw Error("Выберите снимок");
 const other=(await api(`/api/map-studio/plans/${v}`)).plan;
 if(!plan.source_frame||plan.source_frame!==other.source_frame)throw Error("Нет подтверждения общего исходного координатного пространства");
 if(!await ask("Сравните снимки и убедитесь, что положение и ориентация не изменились. Добавить только новые ID комнат, без изменения существующих объектов?"))return;
 const existing=new Set(plan.features.map(f=>f.id)),additions=other.features.filter(f=>f.kind==="room"&&!existing.has(f.id));
 if(!additions.length)throw Error("Нет новых ID комнат");
 const next={...copy(plan),features:[...copy(plan.features),...copy(additions)]};
 await api("/api/map-studio/measure","POST",next);change(next);status(`Добавлено комнат: ${additions.length}. Проверьте черновик и сохраните.`)
});
bind("ms-restore",async()=>{const v=$("ms-versions").value;if(!v||!leave()||!await ask("Восстановить как новую версию?"))return;await setDoc(await api(`/api/map-studio/plans/${id}/restore`,"POST",{revision:rev,version:Number(v)}))});

function clearSpatial(){clearPlanning();$("sp-adaptive").replaceChildren();$("map-object-actions").hidden=true;cloudResult=null;frontierResult=null;$("sp-cloud-result").textContent="";$("sp-frontier-result").textContent="";$("sp-add").disabled=true;$("sp-align-result").replaceChildren();$("sp-analysis").replaceChildren()}
function number(k,min,max){const v=$(k).value.trim()===""?NaN:Number($(k).value);if(!Number.isFinite(v)||v<min||v>max)throw Error("Проверьте числовые параметры: "+k);return v}
function scale(){if(!plan.meters_per_unit)throw Error("Сначала откалибруйте план");return plan.meters_per_unit}
function selectedOne(){if(selected.size!==1)throw Error("Выберите один объект");return plan.features.find(f=>selected.has(f.id))}
const spApi=(path,body)=>api("/api/map-studio/spatial/"+path,"POST",body);
async function cad(op){const f=selectedOne();const r=await spApi("cad",{plan,id:f.id,operation:op,tolerance_m:number("sp-tolerance",.001,1),width_m:number("sp-door-width",.01,5),fraction:number("sp-door-pos",0,100)/100,thickness_m:number("sp-thickness",.01,2),height_m:number(op==="room_height"?"sp-room-height":"sp-wall-height",.1,20)});change(r.plan)}
for(const [k,op] of [["snap","snap"],["ortho","orthogonal"],["wall","wall"],["door","door"],["room-height-set","room_height"]])bind("sp-"+k,()=>cad(op));
function loadCatalog(){const f=catalogItems.find(f=>f.name===$("sp-catalog").value);if(!f)return;for(const [k,v] of [["fw",f.width_m],["fd",f.depth_m],["fh",f.height_m],["fc",f.clearance_m]])$("sp-"+k).value=v}
$("sp-catalog").addEventListener("change",loadCatalog);
function furnitureValues(){return {width:number("sp-fw",.01,100),depth:number("sp-fd",.01,100),height_m:number("sp-fh",.01,20),clearance_m:number("sp-fc",0,10)}}
bind("sp-furniture",async()=>{const s=scale(),v=furnitureValues();if(v.clearance_m>v.height_m)throw Error("Просвет не может превышать высоту");const x=number("ms-x",-100000,100000),y=number("ms-y",-100000,100000),name=$("sp-catalog").value||"Мебель",f={id:uid(),name,kind:"furniture",points:rect([x,y],[x+v.width/s,y+v.depth/s]),category:name,note:"",height_m:v.height_m,clearance_m:v.clearance_m};const next=copy(plan);next.features.push(f);await api("/api/map-studio/measure","POST",next);selected=new Set([f.id]);change(next)});
bind("sp-furniture-edit",async()=>{const s=scale(),f=selectedOne(),v=furnitureValues();if(f.kind!=="furniture")throw Error("Выберите мебель");if(v.clearance_m>v.height_m)throw Error("Просвет не может превышать высоту");if(f.points.length!==4)throw Error("Изменение габаритов поддерживает только прямоугольную мебель");const [a,b,c,d]=f.points, u=[b[0]-a[0],b[1]-a[1]],w=[d[0]-a[0],d[1]-a[1]],lu=Math.hypot(...u),lw=Math.hypot(...w);if(!lu||!lw||Math.abs(u[0]*w[0]+u[1]*w[1])>lu*lw*.001||Math.hypot(c[0]-a[0]-u[0]-w[0],c[1]-a[1]-u[1]-w[1])>.001)throw Error("Контур не является прямоугольником");const x=u.map(t=>t/lu*v.width/s),y=w.map(t=>t/lw*v.depth/s),pts=[a,[a[0]+x[0],a[1]+x[1]],[a[0]+x[0]+y[0],a[1]+x[1]+y[1]],[a[0]+y[0],a[1]+y[1]]];const next=copy(plan);Object.assign(next.features.find(t=>t.id===f.id),{points:pts,height_m:v.height_m,clearance_m:v.clearance_m});await api("/api/map-studio/measure","POST",next);change(next)});
function draw3D(){
 const svg=$("sp-svg"),canvas=$("sp-gl");svg.replaceChildren();
 canvas.hidden=true;svg.style.display="";
 const s=plan.meters_per_unit;if(!s||!plan.features.length){svg.append(node("text",{x:250,y:180,"text-anchor":"middle",fill:"currentColor"},"Нужен откалиброванный план"));svg.setAttribute("viewBox","0 0 500 360");$("sp-volume").textContent="";return}
 if(plan.features.reduce((n,f)=>n+f.points.length,0)>5000){svg.setAttribute("viewBox","0 0 500 360");svg.append(node("text",{x:250,y:180,"text-anchor":"middle",fill:"currentColor"},"Слишком сложный план для 3D"));$("sp-volume").textContent="Лимит 5000 вершин; 2D доступен";return}
 const az=Number($("sp-azimuth").value)*Math.PI/180,el=Number($("sp-elevation").value)*Math.PI/180,h=Number($("sp-room-height").value);
 if(!Number.isFinite(h)||h<=0||h>20)return;
 const proj=([x,y,z])=>[(x*Math.cos(az)-y*Math.sin(az)),(x*Math.sin(az)+y*Math.cos(az))*Math.sin(el)-z*Math.cos(el)];
 const faces=[],labels=[],pts=[];
 const addFace=(points,cls)=>{const projected=points.map(proj);pts.push(...projected);faces.push({points:projected,vertices:points,cls,depth:points.reduce((a,p)=>a+(p[0]*Math.sin(az)+p[1]*Math.cos(az))*Math.cos(el)+p[2]*Math.sin(el),0)/points.length})};
 let vol=0;
 const doors=plan.features.filter(f=>f.kind==="door");
 function wall(a,b,height,thickness){const dx=b[0]-a[0],dy=b[1]-a[1],l=Math.hypot(dx,dy);if(!l)return;
 // Only doors lying on this segment cut the wall. Separate explicit wall segments.
 const cuts=doors.map(d=>d.points.map(q=>{const x=q[0]*s-a[0],y=q[1]*s-a[1];return {t:(x*dx+y*dy)/(l*l),dist:Math.abs(x*dy-y*dx)/l}})).filter(v=>v.every(q=>q.dist<.001&&q.t>=-1e-6&&q.t<=1+1e-6)).map(v=>v.map(q=>Math.max(0,Math.min(1,q.t))).sort((a,b)=>a-b)).sort((a,b)=>a[0]-b[0]);
 const intervals=[];let prev=0;for(const [start,end] of cuts){if(start>prev)intervals.push([prev,start]);prev=Math.max(prev,end)}if(prev<1)intervals.push([prev,1]);
 const nx=-dy/l*thickness/2,ny=dx/l*thickness/2;
 for(const [t,u] of intervals){const p=[a[0]+dx*t,a[1]+dy*t],q=[a[0]+dx*u,a[1]+dy*u];extrude([[p[0]+nx,p[1]+ny],[q[0]+nx,q[1]+ny],[q[0]-nx,q[1]-ny],[p[0]-nx,p[1]-ny]],0,height,"sp3-wall")}
 }
 function extrude(ps,z0,z1,cls){for(let i=0;i<ps.length;i++){const a=ps[i],b=ps[(i+1)%ps.length];addFace([[...a,z0],[...b,z0],[...b,z1],[...a,z1]],cls)}addFace(ps.map(p=>[...p,z1]),cls+" sp3-top")}
 const explicit=plan.features.some(f=>f.kind==="wall");
 for(const f of plan.features){const ps=f.points.map(p=>p.map(x=>x*s));
 if(f.kind==="room"){addFace(ps.map(p=>[...p,0]),"sp3-floor");let area=0;for(let i=0;i<ps.length;i++){const a=ps[i],b=ps[(i+1)%ps.length];area+=a[0]*b[1]-a[1]*b[0];if(!explicit&&$("sp-3walls").checked)wall(a,b,f.height_m||h,.10)}vol+=Math.abs(area/2)*(f.height_m||h);const c=ps.reduce((a,p)=>[a[0]+p[0]/ps.length,a[1]+p[1]/ps.length],[0,0]);labels.push([proj([...c,.02]),f.name])}
 if(f.kind==="wall"&&$("sp-3walls").checked)wall(ps[0],ps[1],f.height_m||h,f.thickness_m||.15);
 if(["furniture","obstacle"].includes(f.kind)&&$("sp-3furniture").checked){const z=f.kind==="furniture"?Math.min(f.clearance_m??0,f.height_m??.6):0;extrude(ps,z,f.height_m??.6,"sp3-object")}
 }
 if(!pts.length){$("sp-volume").textContent="Нет объектов для проекции";return}
 const bounds=pts.reduce((a,p)=>[Math.min(a[0],p[0]),Math.min(a[1],p[1]),Math.max(a[2],p[0]),Math.max(a[3],p[1])],[Infinity,Infinity,-Infinity,-Infinity]);const [minx,miny]=bounds,w=Math.max(.1,bounds[2]-minx),hh=Math.max(.1,bounds[3]-miny),pad=Math.max(w,hh)*.08;
 svg.setAttribute("viewBox",[minx-pad,miny-pad,w+pad*2,hh+pad*2].join(" "));
 faces.sort((a,b)=>(Number(b.cls==="sp3-floor")-Number(a.cls==="sp3-floor"))||a.depth-b.depth);for(const f of faces)svg.append(node("polygon",{points:f.points.map(p=>p.join(",")).join(" "),class:f.cls,"vector-effect":"non-scaling-stroke"}));
 if(!$("sp-3walls").checked)for(const [pt,name] of labels)svg.append(node("text",{x:pt[0],y:pt[1],"text-anchor":"middle","font-size":Math.max(w,hh)/35,fill:"currentColor"},name));
 $("sp-volume").textContent="Расчётный объём комнат: "+fmt(vol)+" м³ · "+plan.floor+" этаж";
 if($("sp-depth").getAttribute("aria-pressed")==="true"){
   if(window.drawDepth(canvas,faces,az,el)){
     canvas.hidden=false;svg.style.display="none";
   }else{
     $("sp-depth").setAttribute("aria-pressed","false");
     $("sp-volume").textContent+=" · WebGL недоступен для этого плана. Показана проекция.";
   }
 }
}
$("sp-depth").addEventListener("click",e=>{
 const b=e.currentTarget;b.setAttribute("aria-pressed",String(b.getAttribute("aria-pressed")!=="true"));draw3D()
});
for(const k of ["sp-azimuth","sp-elevation","sp-room-height","sp-3walls","sp-3furniture"])$(k).addEventListener("input",draw3D);
bind("sp-3d",draw3D);
async function alignRequest(){const v=$("ms-compare-plan").value;if(!v)throw Error("Выберите другой план");const scan=(await api("/api/map-studio/plans/"+v)).plan;const anchors=$("sp-anchors").value.trim()?JSON.parse($("sp-anchors").value):[];return {base:plan,scan,anchors,max_error_m:number("sp-residual",.01,2)}}
bind("sp-align",async()=>{const v=$("ms-compare-plan").value;if(!v)throw Error("Выберите другой план");alignment=null;$("sp-add").disabled=true;overlay=null;draw();const r=await spApi("align",await alignRequest());alignment={result:r,base:JSON.stringify(plan)};overlay=r.aligned;draw();$("sp-align-result").replaceChildren(text("p",`Ориентиров: ${r.anchor_count} · RMS ${fmt(r.rms_m,4)} м · максимум ${fmt(r.max_error_m,4)} м · поворот ${fmt(r.rotation_deg)}° · масштаб ${fmt(r.scale_ratio,4)}×`),text("p",`Новые комнаты: ${r.additions.map(f=>f.name).join(", ")||"нет"}`),...r.changes.map(f=>text("p",`${f.scan} → ${f.base||"неоднозначное пересечение"} · IoU ${fmt(f.iou*100)}%${f.difference_m2==null?"":" · изменено "+fmt(f.difference_m2)+" м²"}`)),text("p","Не сопоставлены: "+(r.unmatched_base.join(", ")||"нет")),...r.wall_changes.map(f=>text("p",`Стена ${f.scan}: ${f.nearest_base||"нет соответствия"} · ${f.hausdorff_m==null?"—":fmt(f.hausdorff_m,3)+" м"}`)),text("p","Оранжевые контуры — предварительное совмещение. Проверьте соответствие перед применением."));$("sp-add").disabled=!r.additions.length});
bind("sp-add",async()=>{if(!alignment||alignment.base!==JSON.stringify(plan))throw Error("План изменился; повторите совмещение");if(!await ask("Добавить только новые непересекающиеся комнаты в локальный план?"))return;const next=copy(plan);next.features.push(...alignment.result.additions);await api("/api/map-studio/measure","POST",next);change(next)});
bind("sp-source-trace",async()=>{const d=(await api("/api/map-studio/refresh-source","POST",{})).source;if(d.stale)throw Error("Источник устарел");const frame=d.source_frame||(d.simulated?"simulator":null);if(!plan.source_frame||frame!==plan.source_frame)throw Error("Система координат маршрута не совпадает с планом");let t=d.trace;if(!Array.isArray(t)||!t.length)throw Error("Маршрут недоступен");if(!await ask("Проверьте, что координаты маршрута совпадают с отредактированным планом и содержат только движение во время уборки. Продолжить импорт?"))return;if(typeof t[0]?.[0]==="number")t=[t];if(!t.every(seg=>Array.isArray(seg)&&seg.every(pt=>Array.isArray(pt)&&pt.length===2&&pt.every(Number.isFinite))))throw Error("Неизвестный формат маршрута");$("sp-trace").value=JSON.stringify(t);$("sp-provenance").value=d.simulated?"simulated":"recorded";status("Маршрут импортирован. Проверьте его происхождение и масштаб."+(d.trace_frame==="raw_unverified"?" HA: сырые координаты, "+(d.trace_complete?"сенсор сообщает полный набор":"сенсор сообщает неполный набор")+".":""))});
bind("sp-analyze",async()=>{const raw=$("sp-trace").value.trim(),start=$("sp-start").value.trim();const trace=raw?JSON.parse(raw):[];if(raw&&$("sp-provenance").value==="recorded"&&!await ask("Подтвердите совпадение координат, масштаба и времени уборки с текущим планом."))return;spatialResult=null;draw();$("sp-analysis").replaceChildren();$("sp-adaptive").replaceChildren();const r=await spApi("analyze",{plan,robot_diameter_m:number("sp-diameter",.05,2),robot_height_m:number("sp-robot-height",.01,2),cleaning_width_m:number("sp-clean-width",.01,2),max_gap_m:number("sp-gap",.01,10),trace,trace_source:raw?$("sp-provenance").value:"none",start:start?start.split(",").map(Number):null});spatialResult=r;$("sp-layer").value=r.covered_m2===null?"centers":"coverage";draw();$("sp-analysis").replaceChildren(text("p",`Свободно ${fmt(r.free_m2)} м² · занято ${fmt(r.blocked_m2)} м² · допустимые центры ${fmt(r.center_m2)} м² · компонент ${r.components}`),text("p",r.covered_m2===null?"Нет пригодного маршрута":`Расчётная полоса ${fmt(r.covered_m2)} м² · источник ${r.trace_source} · разрывов ${r.gaps} · длина траектории ${fmt(r.path_length_m)} м · ячейка плотности ${fmt(r.heat_cell_m)} м`),...(r.reachable_m2===null?[]:[text("p",`Из начальной точки: ${fmt(r.reachable_m2)} м² пространства центров`)]),...r.rooms.map(f=>text("p",`${f.name}: ${fmt(f.free_m2)} м² свободно · ${f.coverage_pct===null?"нет данных покрытия":fmt(f.coverage_pct)+"% расчётного покрытия"}`)),text("p",`Дополнительная площадь при идеальном просвете без ножек: не более ${fmt(r.optimistic_clearance_extra_m2)} м²`),...r.warnings.map(v=>text("p",v)));const candidates=r.rooms.filter(f=>f.coverage_pct!==null&&f.coverage_pct<90).sort((a,b)=>a.coverage_pct-b.coverage_pct);$("sp-adaptive").replaceChildren(text("h4","Кандидаты на повторную обработку (порог 90%)"),...(candidates.length?candidates.map(f=>text("p",`${f.name}: около ${fmt(f.free_m2-f.covered_m2)} м² вне расчётной полосы. Проверьте карту и выберите комнату в миссии.`)):[text("p",r.covered_m2===null?"Недостаточно данных траектории.":"Нет комнат ниже заданного порога.")]))});
$("sp-layer").addEventListener("change",draw);
bind("sp-hide-analysis",()=>{$("sp-adaptive").replaceChildren();spatialResult=null;draw();$("sp-analysis").replaceChildren()});


function jsonInput(k,max=300000){const raw=$(k).value.trim();if(!raw||raw.length>max)throw Error("Введите JSON в пределах допустимого размера");return JSON.parse(raw)}
function pairInput(k){const v=$(k).value.trim().split(",");if(v.length!==2||v.some(x=>!x.trim()||!Number.isFinite(Number(x))))throw Error("Нужна пара чисел через запятую");return v.map(Number)}
bind("sp-cloud",async()=>{cloudResult=null;$("sp-cloud-result").textContent="";draw();const r=await spApi("cloud-compare",{alignment:await alignRequest(),base_points:jsonInput("sp-cloud-base"),scan_points:jsonInput("sp-cloud-scan"),tolerance_m:number("sp-cloud-tol",.01,2)});cloudResult=r;draw();$("sp-cloud-result").textContent=`Красные точки: ${r.old_unmatched.length}/${r.base_count} не совпали в старом облаке; зелёные: ${r.new_unmatched.length}/${r.scan_count} в новом. Не доказательство изменения стен.`});
bind("sp-frontier",async()=>{frontierResult=null;$("sp-frontier-result").textContent="";draw();const r=await spApi("frontiers",{plan,origin:pairInput("sp-grid-origin"),cell_m:number("sp-grid-cell",.01,5),cells:jsonInput("sp-frontier-grid"),start:$("sp-grid-start").value.trim()?pairInput("sp-grid-start"):null});frontierResult=r;draw();$("sp-frontier-result").textContent=`Групп границ: ${r.groups.length} · неизвестных ячеек: ${r.unknown_cells} · свободных в анализе: ${r.free_cells}. Оранжевые ячейки — кандидаты для исследования, не проверенный маршрут.`});
bind("sp-clear-extra",()=>{cloudResult=null;frontierResult=null;explorePlan=null;$("sp-cloud-result").textContent="";$("sp-frontier-result").textContent="";draw()});

bind("route-check",async()=>{routeResult=null;draw();if(routePoints.length<2)throw Error("Укажите минимум две точки");const snapshot=JSON.stringify([plan,routePoints,$("sp-diameter").value]);const r=await spApi("route-preview",{plan,points:routePoints,diameter_m:number("sp-diameter",.05,2),margin_m:.03});if(snapshot!==JSON.stringify([plan,routePoints,$("sp-diameter").value]))throw Error("План или параметры изменились; повторите проверку");routeResult=r;draw();$("route-result").textContent=`Длина ${fmt(r.length_m)} м · ${r.all_clear?"По модели все отрезки свободны":"Есть пересечения или недоступные участки"}. Не подтверждение реальной проходимости.`});
bind("route-auto",async()=>{if(routePoints.length!==2)throw Error("Для обхода укажите ровно две точки");const snapshot=JSON.stringify([plan,routePoints,$("sp-diameter").value]);const r=await spApi("route-plan",{plan,start:routePoints[0],goal:routePoints[1],diameter_m:number("sp-diameter",.05,2),margin_m:.03});if(snapshot!==JSON.stringify([plan,routePoints,$("sp-diameter").value]))throw Error("План или точки изменились; повторите расчёт");if(!r.found){routeResult=null;draw();$("route-result").textContent="Обход не найден: "+I18N.message(r.reason);return}routePoints=r.points;routeResult={segments:routePoints.slice(1).map(()=>({clear:true}))};draw();$("route-result").textContent=`Расчётный обход: ${fmt(r.length_m)} м · ${r.points.length} точек. Не команда движения.`});
$("sp-diameter").addEventListener("input",()=>{routeResult=null;$("route-result").textContent="Габариты изменились; повторите проверку.";draw()});
bind("route-undo",()=>{routePoints.pop();routeResult=null;$("route-result").textContent="Точек: "+routePoints.length;draw()});
bind("route-clear",()=>{routePoints=[];routeResult=null;$("route-result").textContent="";draw()});
bind("route-export",async()=>{if(!routePoints.length)throw Error("Нет точек");await navigator.clipboard.writeText(JSON.stringify({plan_id:id,revision:rev,unsaved:dirty(),points:routePoints,dispatch:false}));status("Точки скопированы")});
function clearPlanning(){coveragePlan=null;explorePlan=null;$("cp-export").disabled=true;$("cp-result").textContent=""}
function planningInputs(){return JSON.stringify([plan,[...selected],...["cp-spacing","cp-angle","cp-passes","sp-diameter","sp-clean-width","sp-gap","sp-trace","sp-provenance","sp-grid-origin","sp-grid-cell","sp-grid-start","sp-frontier-grid"].map(k=>$(k).value),...["cp-perimeter","cp-connect","cp-selected","cp-missed"].map(k=>$(k).checked)])}
bind("cp-build",async()=>{clearPlanning();draw();const room_ids=$("cp-selected").checked?[...selected].filter(i=>plan.features.some(f=>f.id===i&&f.kind==="room")):[];if($("cp-selected").checked&&!room_ids.length)throw Error("Выберите хотя бы одну комнату");
 const missed=$("cp-missed").checked;let previous_trace=[];
 if(missed){if(!$("sp-trace").value.trim())throw Error("Сначала импортируйте маршрут");if(!await ask("Подтвердите, что маршрут относится к текущему плану, масштабу и уборке."))return;previous_trace=JSON.parse($("sp-trace").value);if(typeof previous_trace[0]?.[0]==="number")previous_trace=[previous_trace]}
 const snapshot=planningInputs();const result=await api("/api/map-studio/planning/coverage","POST",{plan,room_ids,diameter_m:number("sp-diameter",.05,2),cleaning_width_m:number("sp-clean-width",.02,2),spacing_m:number("cp-spacing",.03,2),angle_deg:number("cp-angle",0,179),passes:number("cp-passes",1,3),perimeter:$("cp-perimeter").checked,connect_transits:$("cp-connect").checked,target:missed?"missed":"all",previous_trace,trace_confirmed:missed,trace_gap_m:number("sp-gap",.01,5)});
 if(snapshot!==planningInputs())throw Error("Параметры изменились; повторите расчёт");coveragePlan=result;planningSnapshot=snapshot;draw();$("cp-export").disabled=false;$("cp-result").textContent=`Расчётное покрытие ${fmt(result.estimated_pct)}% от ${fmt(result.target_m2)} м² · уборка ${fmt(result.cleaning_length_m)} м · транзит ${fmt(result.transit_length_m)} м · групп ${result.groups.length}, разрывов ${result.reposition_count} · найдено обходов ${result.connected_detours}. Зелёный — полосы, синий — границы, пунктир — проверенные переходы. Не физический маршрут.`});
bind("cp-clear",()=>{clearPlanning();draw()});
bind("cp-export",async()=>{if(!coveragePlan)throw Error("Сначала рассчитайте план");await navigator.clipboard.writeText(JSON.stringify({plan_id:id,revision:rev,unsaved:dirty(),...coveragePlan}));status("План покрытия скопирован")});
bind("sp-detect-obstacles",async()=>{
 const output=$("sp-obstacle-result");output.replaceChildren();
 const snapshot=planningInputs();
 const result=await api("/api/map-studio/planning/obstacles","POST",{plan,origin:pairInput("sp-grid-origin"),cell_m:number("sp-grid-cell",.01,5),cells:jsonInput("sp-frontier-grid")});
 if(snapshot!==planningInputs())throw Error("План или сетка изменились");
 output.append(text("p",`Кандидатов: ${result.candidates.length} · исключено групп: ${result.excluded_groups}${result.truncated?" · достигнут лимит":""}. Это прямоугольники занятых клеток, не распознанная мебель.`));
 const choices=[];
 for(const item of result.candidates){const l=document.createElement("label"),c=document.createElement("input");c.type="checkbox";l.append(c,document.createTextNode(` ${item.room} · ${item.feature.name} · ${fmt(item.occupied_m2)} м² занято, габарит ${fmt(item.bounds_m2)} м²`));output.append(l);choices.push([c,item.feature])}
 if(!choices.length)return;
 const add=text("button","Добавить выбранные в черновик");add.type="button";output.append(add);
 add.addEventListener("click",async()=>{try{
   if(snapshot!==planningInputs())throw Error("План или сетка изменились; повторите поиск");
   const features=choices.filter(([c])=>c.checked).map(([,f])=>f);
   if(!features.length)throw Error("Выберите препятствия");
   if(plan.features.length+features.length>300||features.some(f=>plan.features.some(p=>p.id===f.id)))throw Error("Лимит объектов или повторный идентификатор");
   if(!await ask("Подтвердите, что сетка совпадает с текущей картой. Добавить выбранные прямоугольники в локальный черновик?"))return;
   edit(p=>p.features.push(...features));output.replaceChildren(text("p","Добавлено в черновик. Проверьте контуры на карте и сохраните версию."));
 }catch(e){fail(e)}});
});
bind("sp-explore",async()=>{explorePlan=null;draw();const snapshot=planningInputs();const result=await api("/api/map-studio/planning/explore","POST",{plan,origin:pairInput("sp-grid-origin"),cell_m:number("sp-grid-cell",.01,5),cells:jsonInput("sp-frontier-grid"),start:pairInput("sp-grid-start"),diameter_m:number("sp-diameter",.05,2)});if(snapshot!==planningInputs())throw Error("Параметры изменились; повторите расчёт");explorePlan=result;planningSnapshot=snapshot;draw();$("sp-frontier-result").textContent=`Кандидатов ${result.candidates.length} · доступных клеток ${result.reachable_cells}. Показано до 8 маршрутов в известной свободной области. Не команда роботу.`});
for(const k of ["cp-spacing","cp-angle","cp-passes","cp-perimeter","cp-connect","cp-selected","cp-missed","sp-diameter","sp-clean-width","sp-gap","sp-trace","sp-provenance","sp-grid-origin","sp-grid-cell","sp-grid-start","sp-frontier-grid"])$(k).addEventListener("input",()=>{if(coveragePlan||explorePlan){clearPlanning();draw()}});
window.addEventListener("beforeunload",e=>{if(opened&&dirty()){e.preventDefault();e.returnValue=""}});
return {async open(){if(opened)return;catalogItems=await api("/api/map-studio/spatial/catalog");opts($("sp-catalog"),catalogItems.map(f=>[f.name,f.name]),catalogItems[0]?.name);loadCatalog();await lists();
 // v0.39: the first visit starts from the robot's own map, not an empty sheet.
 if(!plans.length&&["declared","simulated","verified"].includes(current.capabilities?.map)){try{const r=await api("/api/map-studio/capture","POST",{name:"Карта робота",floor:"1",mode:"auto"});await lists();await setDoc(r);status("Карта робота загружена автоматически: сохранена версия 1. Задайте масштаб (одна измеренная стена) — и площади станут в м².");opened=true;return}catch(e){}}
 await setDoc(plans.length?await api("/api/map-studio/plans/"+plans[0].id):null);opened=true}};
})();
// v0.37 «Пересканировать квартиру»: one button starts the whole-home rescan mission with the autopilot.
// While one is running, the button explains that and links to its progress.
(()=>{
 const btn=$("ms-rescan"),state=$("ms-rescan-state");
 async function show(){
  if(location.hash!=="#mapstudio")return;
  try{
   const run=(await api("/api/missions")).find(m=>m.spec.rescan&&m.status==="ready");
   btn.disabled=!!run;btn.dataset.why=run?"Пересканирование уже идёт. Его ход — в разделе «Миссии».":"";
   state.hidden=!run;
   if(run){const a=el("a","Открыть ход выполнения");a.href="#missions";state.replaceChildren(document.createTextNode(`Идёт: шаг ${Math.min(run.step+1,run.stages.length)} из ${run.stages.length} — «${run.stages[run.step]?.title||""}». `),a)}
  }catch{state.hidden=true}
 }
 btn.addEventListener("click",async()=>{btn.disabled=true;try{if(!await window.missionStudio.rescan())btn.disabled=false}catch(e){btn.disabled=false;notify(e.message,true)}});
 window.addEventListener("hashchange",show);document.addEventListener("visibilitychange",()=>{if(!document.hidden)show()});
 show();
})();
