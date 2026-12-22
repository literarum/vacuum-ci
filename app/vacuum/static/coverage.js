/* Coverage v0.38: where the robot actually went, what it missed, and «clean exactly here».
   The server records the robot's own positions (getPos) while it cleans (coverage.py). Here the
   track is drawn as a band as wide as the robot cleans (30 cm), so an unpainted spot is a place it
   never passed over. Orange frames are the gaps Vacuum found. Two actions:
   - «Дочистить пропуски»: a mission that cleans every gap in turn, with the autopilot;
   - «Обвести и убрать»: drag a frame on the track — the robot cleans that rectangle (ECOVACS zone).
   Coordinates are the robot's own (millimetres), the same in which the robot takes the zone command. */
(() => {
"use strict";
const NS="http://www.w3.org/2000/svg";
let runs=[],current=null,drawMode=false,busy=false,channel=false;
const $c=id=>document.getElementById(id);
function svg(tag,attrs){const n=document.createElementNS(NS,tag);for(const k in attrs)n.setAttribute(k,attrs[k]);return n}
function pct(v){return v==null?"—":String(v).replace(".",",")+"%"}
function m2(v){return v==null?"—":String(v).replace(".",",")+" м²"}

function draw(data){
 const box=$c("cov-map");box.replaceChildren();
 const a=data.analysis,pts=data.track||[];
 if(!pts.some(p=>p)){box.append(el("p","Трек пуст.","muted"));return}
 const xs=pts.filter(Boolean).map(p=>p[0]),ys=pts.filter(Boolean).map(p=>p[1]);
 const pad=400,x0=Math.min(...xs)-pad,y0=Math.min(...ys)-pad,w=Math.max(...xs)-x0+pad,h=Math.max(...ys)-y0+pad;
 // Robot frame: y grows «up» on the robot's map, so the picture flips y to look like the app's map.
 const s=svg("svg",{viewBox:`${x0} ${-(y0+h)} ${w} ${h}`,class:"cov-svg",role:"img","aria-label":"Трек робота и найденные пропуски"});
 const g=svg("g",{transform:"scale(1,-1)"});s.append(g);
 const width=(data.width_m||.3)*1000;
 let line=[];const lines=[];
 for(const p of pts){if(p)line.push(p.join(","));else if(line.length){lines.push(line);line=[]}}
 if(line.length)lines.push(line);
 for(const l of lines)g.append(svg("polyline",{points:l.join(" "),class:"cov-band","stroke-width":width}));
 for(const l of lines)g.append(svg("polyline",{points:l.join(" "),class:"cov-line","stroke-width":Math.max(20,w/400)}));
 for(const gap of a?.gaps||[]){const [x1,y1,x2,y2]=gap.rect;g.append(svg("rect",{x:x1,y:y1,width:x2-x1,height:y2-y1,class:"cov-gap"}))}
 const sel=svg("rect",{class:"cov-sel",visibility:"hidden"});g.append(sel);
 box.append(s);
 // «Обвести и убрать»: drag a frame, then confirm.
 let start=null;
 const at=e=>{const m=g.getScreenCTM().inverse(),p=new DOMPoint(e.clientX,e.clientY).matrixTransform(m);return [Math.round(p.x),Math.round(p.y)]};
 s.addEventListener("pointerdown",e=>{if(!drawMode)return;start=at(e);s.setPointerCapture(e.pointerId);sel.setAttribute("visibility","visible")});
 s.addEventListener("pointermove",e=>{if(!start)return;const p=at(e);
  sel.setAttribute("x",Math.min(start[0],p[0]));sel.setAttribute("y",Math.min(start[1],p[1]));
  sel.setAttribute("width",Math.abs(p[0]-start[0]));sel.setAttribute("height",Math.abs(p[1]-start[1]))});
 s.addEventListener("pointerup",e=>{if(!start)return;const p=at(e),r=[Math.min(start[0],p[0]),Math.min(start[1],p[1]),Math.max(start[0],p[0]),Math.max(start[1],p[1])];start=null;
  if(r[2]-r[0]<300||r[3]-r[1]<300){sel.setAttribute("visibility","hidden");$c("cov-note").textContent="Рамка меньше 30 × 30 см — обведите крупнее.";return}
  zone(r).finally(()=>sel.setAttribute("visibility","hidden"))});
}

async function zone(r){
 const size=`${((r[2]-r[0])/1000).toFixed(1).replace(".",",")} × ${((r[3]-r[1])/1000).toFixed(1).replace(".",",")} м`;
 try{const row=await api("/api/coverage/zone","POST",{rect:r,count:1});$c("cov-note").textContent="Команда "+(row.status==="verified"?"выполняется: робот убирает зону.":"отправлена: Vacuum проверит, что робот поехал.");toggleDraw(false)}
 catch(e){$c("cov-note").textContent=e.message;notify(e.message,true)}
}

function stats(data){
 const a=data.analysis,root=$c("cov-stats");root.replaceChildren();
 if(!a){root.append(el("p","Анализ появится, когда в треке будет хотя бы несколько точек.","muted"));return}
 const tile=(v,l)=>{const d=el("div",undefined,"cov-tile");d.append(el("strong",v),el("span",l));return d};
 root.append(tile(pct(a.coverage_pct),"покрытие достижимой площади"),tile(m2(a.covered_m2),"пройдено"),tile(String(a.gaps.length),"пропусков"),tile((a.path_m??"—")+" м","путь"));
}

function buttons(){
 const a=current?.analysis,gaps=a?.gaps?.length||0,go=$c("cov-fill"),zoneBtn=$c("cov-draw");
 go.disabled=busy||!gaps||!current?.ended_at;
 go.dataset.why=!current?"Сначала выберите уборку.":!current.ended_at?"Уборка ещё идёт — дождитесь её окончания.":!gaps?"В этой уборке пропусков не найдено.":"";
 zoneBtn.disabled=busy||!current?.track?.length;
 zoneBtn.dataset.why="Нужен записанный трек, чтобы было на чём обводить.";
}
function toggleDraw(on){drawMode=on;$c("cov-draw").setAttribute("aria-pressed",String(on));$c("cov-map").classList.toggle("is-drawing",on);
 if(on)$c("cov-note").textContent="Обведите мышью или пальцем место, которое нужно убрать."}

async function show(id){
 if(!id){current=null;$c("cov-body").hidden=true;buttons();return}
 current=await api("/api/coverage/runs/"+encodeURIComponent(id));
 $c("cov-body").hidden=false;draw(current);stats(current);
 const purpose={scan:"объезд при пересканировании",gapfill:"дочистка пропуска",remote:"проехано с пульта"}[current.purpose]||"уборка";
 $c("cov-caption").textContent=`${date(current.started_at)} · ${purpose} · точек: ${current.points}`+(current.ended_at?"":" · идёт запись");
 buttons();
}
async function load(){
 const r=await api("/api/coverage/runs");runs=r.runs;channel=r.channel;
 const sel=$c("cov-run");sel.replaceChildren();
 $c("cov-empty").hidden=!!runs.length;
 $c("cov-empty").textContent=channel?"Трек появится после уборки.":"Подключение не сообщает положение робота — трек не записывается.";
 for(const x of runs){const o=el("option",`${date(x.started_at)} · ${x.summary?pct(x.summary.coverage_pct):x.active?"идёт":"—"}`);o.value=x.id;sel.append(o)}
 sel.disabled=!runs.length;$c("cov-head-actions").hidden=!runs.length;
 const keep=runs.find(x=>x.id===current?.id);
 // Same run, nothing new: keep the picture (and a frame being drawn) as it is.
 if(keep&&keep.points===current.points&&!!keep.ended_at===!!current.ended_at)return;
 await show(keep?.id||runs[0]?.id);
}
$c("cov-run").addEventListener("change",e=>show(e.target.value).catch(x=>notify(x.message,true)));
$c("cov-reload").addEventListener("click",()=>load().catch(x=>notify(x.message,true)));
$c("cov-draw").addEventListener("click",()=>toggleDraw(!drawMode));
$c("cov-fill").addEventListener("click",async()=>{
 const n=current?.analysis?.gaps?.length;if(!n)return;
 busy=true;buttons();
 try{
  const m=await api("/api/missions","POST",{name:"Дочистить пропуски",gaps_from:current.id,strategy:"none",dock:false,scope:"all"});
  await api("/api/missions/"+m.id+"/autopilot","POST",{on:true});
  location.hash="#missions";$c("cov-note").textContent="Миссия дочистки запущена: ход выполнения — в блоке «Выполнение».";
  window.missionStudio?.open();
 }catch(e){notify(e.message,true)}finally{busy=false;buttons()}
});
window.coverageView={open:()=>load().catch(e=>{$c("cov-empty").hidden=false;$c("cov-empty").textContent=e.message})};
})();
