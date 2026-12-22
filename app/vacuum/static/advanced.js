"use strict";
(()=>{
 const path="/api/automation/programs", defaults={station:{kind:"station",action:"wash"},clean:{kind:"clean",rooms:[],mode:1,passes:1},wait:{kind:"wait",seconds:60},if_battery:{kind:"if_battery",at_least:70,otherwise_skip:1},skip:{kind:"skip",count:1},repeat:{kind:"repeat",previous:1,times:2}};
 let blocks=[JSON.parse(JSON.stringify(defaults.clean))],loading=false;
 const feedback=(s)=>{$("advanced-feedback").textContent=s};
 const titles={station:"Обслуживание станции",clean:"Уборка",wait:"Ожидание",if_battery:"Если заряд не ниже",skip:"Пропустить блоки",repeat:"Повторить предыдущие блоки"};
 const copy=b=>JSON.parse(JSON.stringify(b));
 const button=(title,fn)=>{const b=el("button",title);b.type="button";b.addEventListener("click",fn);return b};
 function render(){
  const root=$("advanced-blocks");root.replaceChildren();
  blocks.forEach((b,i)=>{
   const card=el("fieldset",undefined,"workflow-step");card.append(el("legend",`${i+1}. ${titles[b.kind]}`));
   const input=(key,title,min,max)=>{const l=el("label",title),n=el("input");n.type="number";n.min=min;n.max=max;n.step=1;n.required=true;n.value=b[key];n.addEventListener("input",()=>{b[key]=n.value===""?null:Number(n.value);$("advanced-plan").replaceChildren()});l.append(n);card.append(l)};
   if(b.kind==="clean"){
    const l=el("label","Режим"),s=el("select");for(const [v,n] of [[1,"Пылесос"],[0,"Пылесос + мытьё"],[2,"Мытьё"],[3,"Сначала пылесос"]]){const o=el("option",n);o.value=v;s.append(o)}s.value=b.mode;s.addEventListener("change",()=>{b.mode=Number(s.value);$("advanced-plan").replaceChildren()});l.append(s);card.append(l);input("passes","Проходы",1,3);
    const roomset=el("div",undefined,"stack");const chips=el("div",undefined,"chip-grid");roomset.append(el("p","Комнаты (ничего не выбрано — весь дом)","muted"));
    for(const r of mapData.rooms||[]){const l=el("label",undefined,"room-check"),n=el("input");l.append(el("span",r.name));n.type="checkbox";n.checked=b.rooms.includes(r.id);n.disabled=!!mapData.stale;n.addEventListener("change",()=>{b.rooms=n.checked?[...b.rooms,r.id]:b.rooms.filter(x=>x!==r.id);$("advanced-plan").replaceChildren()});l.prepend(n);chips.append(l)}roomset.append(chips);
    for(const id of b.rooms.filter(id=>!mapData.rooms?.some(r=>r.id===id)))roomset.append(button("Убрать неизвестную комнату: "+id,()=>{b.rooms=b.rooms.filter(x=>x!==id);render()}));
    card.append(roomset);
   }else if(b.kind==="station"){
    const l=el("label","Действие станции"),s=el("select");for(const [v,n] of [["empty","Опустошить"],["wash","Промыть мопы"],["dry","Сушка"],["clean_base","Самоочистка"]]){const o=el("option",n);o.value=v;s.append(o)}s.value=b.action;s.addEventListener("change",()=>{b.action=s.value;$("advanced-plan").replaceChildren()});l.append(s);card.append(l,el("p","Робот должен стоять на станции; следующий этап — когда станция закончит.","muted"));
   }else if(b.kind==="wait")input("seconds","Секунды",2,600);
   else if(b.kind==="if_battery"){input("at_least","Минимальный заряд, %",0,100);input("otherwise_skip","Иначе пропустить столько следующих блоков",1,12)}
   else if(b.kind==="repeat"){input("previous","Сколько предыдущих блоков уборки/ожидания повторить",1,8);input("times","Всего повторений (включая первое)",2,5)}else input("count","Количество следующих блоков",1,12);
   const actions=el("div",undefined,"actions");
   for(const [title,offset] of [["↑", -1],["↓",1]]){const move=button(title,()=>{[blocks[i],blocks[i+offset]]=[blocks[i+offset],blocks[i]];render()});move.disabled=i+offset<0||i+offset>=blocks.length;move.setAttribute("aria-label",offset<0?"Переместить выше":"Переместить ниже");actions.append(move)}
   const del=button("Удалить блок",()=>{blocks.splice(i,1);render()});del.classList.add("danger");del.disabled=blocks.length===1;actions.append(del);card.append(actions);root.append(card)
  });
  for(const id of ["advanced-clean","advanced-wait","advanced-branch","advanced-skip","advanced-repeat","advanced-station"])$(id).disabled=blocks.length>=16;
  $("advanced-plan").replaceChildren();
 }
 for(const [id,kind] of [["advanced-station","station"],["advanced-clean","clean"],["advanced-wait","wait"],["advanced-branch","if_battery"],["advanced-skip","skip"],["advanced-repeat","repeat"]])$(id).addEventListener("click",()=>{if(blocks.length<16){blocks.push(copy(defaults[kind]));render()}});
 $("advanced-postcare").addEventListener("click",async()=>{if(!await ask("Заменить черновик программы шаблоном?"))return;blocks=[{kind:"clean",rooms:[],mode:0,passes:1},{kind:"station",action:"empty"},{kind:"station",action:"wash"},{kind:"station",action:"dry"}];$("advanced-name").value="Уборка и уход за мопами";render()});
 $("advanced-service").addEventListener("click",async()=>{if(!await ask("Заменить черновик программы шаблоном?"))return;blocks=["empty","wash","dry"].map(action=>({kind:"station",action}));$("advanced-name").value="Полное обслуживание на станции";render()});
 function spec(){return {name:$("advanced-name").value,min_battery:Number($("advanced-battery").value),blocks:copy(blocks)}}
 function describe(s){if(s.kind==="station")return "Станция · "+({empty:"опустошение",wash:"промывка",dry:"сушка",clean_base:"самоочистка"}[s.action]);if(s.kind==="clean")return `Уборка · ${I18N.modes[s.mode]||s.mode} · ${s.rooms.map(roomName).join(", ")||"весь дом"}`;if(s.kind==="wait")return `Ожидать ${s.seconds} с`;if(s.kind==="if_battery")return `Если заряд ≥ ${s.at_least}%, продолжить; иначе перейти к инструкции ${s.target+1} (или завершить)`;return `Перейти к инструкции ${s.target+1} (или завершить)`}
 $("advanced-preview").addEventListener("click",async()=>{if(!$("advanced-form").reportValidity())return;const b=$("advanced-preview");b.disabled=true;try{const before=JSON.stringify(spec()),r=await api(path+"/preview","POST",spec());if(before!==JSON.stringify(spec()))return;$("advanced-plan").replaceChildren(...r.steps.map(s=>el("li",describe(s))));feedback("План проверен. Команды не отправлены.")}catch(e){feedback(e.message)}finally{b.disabled=false}});
 $("advanced-form").addEventListener("submit",async e=>{e.preventDefault();const b=e.currentTarget.querySelector("button[type=submit]");b.disabled=true;try{await api(path,"POST",spec());feedback("Программа сохранена. Запуск отдельно.");await load()}catch(e){feedback(e.message)}finally{b.disabled=false}});
 async function load(){
  if(loading||!authenticated||page!=="automation")return;loading=true;
  try{const rows=await api(path);$("advanced-list").replaceChildren(...rows.map(r=>{
    const card=el("div",undefined,"stack");card.append(el("strong",r.name),el("p",`${r.blocks.length} блоков · заряд ≥ ${r.min_battery}%`,"muted"));
    const actions=el("div",undefined,"actions"),use=button("Копировать в редактор",()=>{blocks=copy(r.blocks);$("advanced-name").value=r.name;$("advanced-battery").value=r.min_battery;render()});
    const launch=button("Запустить",async()=>{launch.disabled=true;try{await api(path+"/"+r.id+"/start","POST",{key:workflowKey()});feedback("Программа запущена; см. Программы уборки.");location.hash="composer";await refresh()}catch(e){feedback(e.message)}finally{launch.disabled=current.provider==="none"||!can("start")}});
    launch.disabled=current.provider==="none"||!can("start");
    const del=button("Удалить",async()=>{if(!await ask("Удалить программу «"+r.name+"»?"))return;del.disabled=true;try{await api(path+"/"+r.id,"DELETE");await load()}catch(e){feedback(e.message)}finally{del.disabled=false}});
    del.classList.add("danger");actions.append(use,launch,del);card.append(actions);return card
  }));if(!rows.length)$("advanced-list").append(el("p","Программ пока нет — начните с шаблона выше.","muted"))}catch(e){feedback(e.message)}finally{loading=false}
 }
 $("advanced-refresh").addEventListener("click",async()=>{render();await load()});
 // Room choices need the current map; load it before drawing clean blocks.
 async function open(){if(!authenticated)return;if(!mapData.rooms?.length||mapData.stale){try{await loadMap()}catch{}}render();await load()}
  window.advancedCenter={open};
 setInterval(()=>{if(page==="automation"&&authenticated&&!$("advanced-list").childElementCount)load()},5000);
 render();load();
})();
