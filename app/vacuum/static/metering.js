"use strict";
(()=>{
 const $=id=>document.getElementById(id),form=$("meter-form"),url="/api/metering";
 const line=r=>[["water_ml","мл воды"],["detergent_ml","мл средства"],["energy_wh","Вт·ч"]]
   .filter(([k])=>r[k]!=null).map(([k,u])=>r[k]+" "+u).join(" · ");
 let generation=0,busy=false,pluginRequest=0;
 function render(data){
   $("meter-result").textContent=data.entries.length?"Всего за "+data.entries.length+" записей · "+line(data.totals):"Измерений пока нет.";
   $("meter-estimate").textContent=data.cycles_left==null?"Для прогноза укажите текущий остаток и расход воды минимум за три влажные уборки.":
     "Остатка воды хватит примерно на "+data.cycles_left+" полных уборок. Расчёт по медиане расхода за последние "+data.sample_count+" влажных уборок.";
   $("meter-output").textContent="";
   const rows=$("meter-rows");rows.replaceChildren();
   for(const r of data.entries){
     const row=document.createElement("div"),del=document.createElement("button");
     const label=new Date(r.at).toLocaleString("ru-RU")+" · "+line(r)+(r.remaining_ml==null?"":" · остаток "+r.remaining_ml+" мл");
     row.className="actions";row.textContent=label;
     del.textContent="Удалить";del.setAttribute("aria-label","Удалить запись "+label);
     del.onclick=async()=>{if(await ask("Удалить запись "+label+"?",{yes:"Удалить",danger:true}))await change("DELETE",url+"/"+r.id)};
     row.append(del);rows.append(row);
   }
 }
 async function change(method,path,body){
   if(busy)return;
   busy=true;generation++;form.querySelector("button").disabled=true;
   try{render(await api(path,method,body));if(method==="POST")form.reset()}
   catch(e){notify(e.message,true)}
   finally{busy=false;form.querySelector("button").disabled=false}
 }
 form.onsubmit=e=>{
   e.preventDefault();
   const body=Object.fromEntries([...new FormData(form)].filter(([,v])=>v!=="").map(([k,v])=>[k,Number(v)]));
   if(!line(body)){notify("Укажите расход хотя бы одного ресурса.",true);return}
   change("POST",url,body);
 };
 $("meter-example").onclick=()=>{
   const spec={schema_version:1,metric:"water_ml",operation:"mean",count:10};
   const link=document.createElement("a");
   link.href=URL.createObjectURL(new Blob([JSON.stringify(spec,null,2)],{type:"application/json"}));
   link.download="vacuum-average-water.json";link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);
 };
 $("meter-plugin").onchange=async e=>{
   const file=e.target.files[0];if(!file)return;
   e.target.value="";
   const output=$("meter-output"),ticket=generation,request=++pluginRequest;
   try{
     if(file.size>4096)throw Error("Файл должен быть не больше 4 КБ.");
     const spec=JSON.parse(await file.text());
     const result=await api(url+"/evaluate","POST",spec);
     if(ticket!==generation||request!==pluginRequest)return;
     const label={min:"Минимум",max:"Максимум",mean:"Среднее",median:"Медиана",sum:"Сумма"}[spec.operation];
     output.textContent=result.samples?label+" · "+result.value.toLocaleString("ru-RU")+" "+result.unit+" · измерений: "+result.samples:"Нет измерений для расчёта.";
   }catch(err){if(ticket!==generation||request!==pluginRequest)return;output.textContent=err instanceof SyntaxError?"Неверный формат JSON.":err.message}
 };
 $("meter-export").onclick=async()=>{
   try{
     const data=await api(url),link=document.createElement("a");
     link.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
     link.download="vacuum-metering.json";link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);
   }catch(e){notify(e.message,true)}
 };
 async function load(){
   if(location.hash!=="#analytics"||!authenticated||busy)return;
   const n=++generation;
   try{const data=await api(url);if(generation===n)render(data)}
   catch(e){if(generation===n)$("meter-result").textContent=e.message}
 }
 window.addEventListener("hashchange",load);
 document.addEventListener("vacuum:state",()=>{if(!generation)load()});
 $("refresh").addEventListener("click",load);
})();
