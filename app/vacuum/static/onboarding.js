/* Onboarding: welcome wizard, first-steps checklist, coach-mark tours and help menu.
   Nothing here sends commands to the robot; tours only point at controls and explain them. */
"use strict";
window.onboarding=(()=>{
const KEY="vacuum-onboarding";
const load=()=>{try{const v=JSON.parse(stored(KEY)||"{}");return v&&typeof v==="object"?v:{}}catch{return {}}};
let st=load();
const save=()=>storePref(KEY,JSON.stringify(st));
// Users who dismissed the old welcome card are not interrupted again.
if(stored("vacuum-welcome")==="done"&&st.dismissed===undefined){st.dismissed=true;st.wizard=true;save()}

/* ---------- Wizard ---------- */
const dialog=$("guide-dialog"), steps=[...dialog.querySelectorAll("[data-ob-step]")];
const titles={welcome:"Добро пожаловать в Vacuum",safety:"Три правила",start:"С чего начнём?"};
let stepIndex=0, returnFocus=null;
function fillContext(){
 const sim=current.provider==="simulator",none=current.provider==="none";
 $("ob-mode").textContent=!current.provider?"Сервер Vacuum ещё не ответил. Дважды щёлкните «Запустить Vacuum» в папке приложения.":none?"Робот не подключён. Нажмите «Подключить робота» вверху.":sim?"Симулятор: настоящий робот не двигается.":"Подключено: "+I18N.provider(current.provider)+".";
}
function show(i){
 stepIndex=Math.max(0,Math.min(steps.length-1,i));
 steps.forEach((s,k)=>s.hidden=k!==stepIndex);
 const name=steps[stepIndex].dataset.obStep, last=stepIndex===steps.length-1;
 $("guide-title").textContent=titles[name];
 $("guide-step-label").textContent="Шаг "+(stepIndex+1)+" из "+steps.length;
 $("guide-dots").replaceChildren(...steps.map((_,k)=>el("span",undefined,k===stepIndex?"on":"")));
 $("guide-back").disabled=stepIndex===0;
 $("guide-next").hidden=last;$("guide-done").hidden=!last;
 $("guide-title").focus({preventScroll:true});
}
function openWizard(step="welcome"){
 if(dialog.open)return show(steps.findIndex(s=>s.dataset.obStep===step));
 if(document.querySelector("dialog[open]")||window.remoteControl?.isActive())return;
 endTour(false);returnFocus=document.activeElement;fillContext();dialog.showModal();
 show(Math.max(0,steps.findIndex(s=>s.dataset.obStep===step)));
}
function closeWizard(){if(dialog.open)dialog.close()}
dialog.addEventListener("close",()=>{st.wizard=true;save();render();if(returnFocus?.isConnected)returnFocus.focus({preventScroll:true})});
$("guide-next").addEventListener("click",()=>show(stepIndex+1));
$("guide-back").addEventListener("click",()=>show(stepIndex-1));
$("guide-close").addEventListener("click",closeWizard);
$("guide-done").addEventListener("click",closeWizard);
dialog.addEventListener("keydown",e=>{if(e.target.matches("input,textarea,select"))return;if(e.key==="ArrowRight"&&stepIndex<steps.length-1){e.preventDefault();show(stepIndex+1)}if(e.key==="ArrowLeft"&&stepIndex>0){e.preventDefault();show(stepIndex-1)}});
for(const b of dialog.querySelectorAll("[data-ob-tour]"))b.addEventListener("click",()=>{closeWizard();startTour(b.dataset.obTour)});

/* ---------- Coach-mark tours ---------- */
const NAV="#nav, .bottom-nav";
const tours={
 interface:[
  {page:"overview",target:NAV,title:"Разделы",body:"Разделы по группам. На телефоне — нижняя панель и «Ещё»."},
  {page:"overview",target:"#banner",title:"Связь с роботом",body:"Зелёная — связь есть. Красная — нет, и команды заблокированы."},
  {page:"overview",target:"#home-panel .map-view, #overview-map",title:"Живая карта",body:"Нажмите на комнату — она выделится. Можно несколько."},
  {page:"overview",target:"#ov-clean",title:"Запуск уборки",body:"Без выбора — весь дом, с выбором — только отмеченные комнаты."},
  {page:"overview",target:"#quickbar",title:"Быстрые действия",body:"Пауза, «Стоп» и «На станцию» — на каждой странице. Без связи — кнопка на корпусе."},
  {page:"overview",target:".next-panel",title:"Подсказка по ситуации",body:"Следующий шаг. Если он сейчас невозможен — здесь сказано почему."},
  {page:"overview",target:"#notification-open",title:"События",body:"Смена состояния, команды, срабатывания расписаний и напоминания об уходе. Можно включить системные уведомления."},
  {page:"overview",target:"#palette-open",title:"Быстрый переход",body:"Поиск разделов и функций: Ctrl+K (⌘K на Mac)."},
  {page:"overview",target:"#help-open",title:"Помощь всегда рядом",body:"Здесь подсказки по текущему разделу, этот тур, знакомство с Vacuum и список горячих клавиш."}],
 map:[
  {page:"map",target:"#map-view",title:"Карта робота",body:"Комнаты из карты робота. Нажмите на комнату, чтобы выбрать её; клавиатура: Tab и пробел."},
  {page:"map",target:"#rooms",title:"Список комнат",body:"То же самое списком. «Выбрать все» и «Снять выбор» — над списком."},
  {page:"map",target:"#room-mode",title:"Режим",body:"Пылесос, мытьё или оба. Если подключение не поддерживает выбор режима, робот использует текущие настройки."},
  {page:"map",target:"#clean-rooms",title:"Уборка выбранных комнат",body:"Если карта изменилась, Vacuum попросит выбрать комнаты заново."}],
 control:[
  {page:"control",tab:"drive",target:".remote-pad",title:"Ручное движение",body:"Удерживайте — робот едет, отпустите — стоит."},
  {page:"control",tab:"drive",target:"#drive-keyboard",title:"Клавиатура и геймпад",body:"Клавиши W A S D, Q E и стрелки; геймпад — с удержанием LB."},
  {page:"control",tab:"drive",target:"#drive-preview",title:"Положение и курс",body:"Где робот на карте и куда смотрит; тонкая линия — путь за время вождения."},
  {page:"control",tab:"drive",target:"#remote-stop",title:"STOP",body:"Останавливает уборку и отменяет сценарий. Это программная команда, не аппаратная аварийная остановка."},
  {page:"control",tab:"wash",target:"#extra-controls",title:"Все функции устройства",body:"Вкладка «Робот»: мощность, вода и режим применяются сразу."}],
 dock:[
  {page:"dock",target:".station-hero",title:"Состояние станции",body:"Отдельно показаны состояние станции и робота: «свободна» у станции не означает, что робот стоит на ней."},
  {page:"dock",target:".station-action-grid",title:"Обслуживание",body:"Опустошение, промывка, сушка. Кнопки активны только при роботе на свободной станции; каждая операция попадает в журнал."},
  {page:"dock",target:"#station-maintenance",title:"Уход по расписанию",body:"Напоминания о чистке баков, поддона, мопов. Отметьте «Выполнено» — Vacuum рассчитает следующую дату."}],
 recipes:[
  {page:"recipes",target:"#recipe-new",title:"Своя уборка",body:"Комнаты по порядку, у каждой свои проходы, мощность и вода."},
  {page:"recipes",target:"#recipes-list",title:"Запуск и план",body:"Любую уборку можно запустить сейчас или поставить в план."}],
 plans:[
  {page:"plans",target:"#presence-text",title:"Дома кто-то есть?",body:"По этой отметке или по людям из Home Assistant робот убирает без вас."},
  {page:"plans",target:"#plans-week",title:"Неделя вперёд",body:"Что и когда запустится. Если запуску что-то мешает — причина здесь же."},
  {page:"plans",target:"#plan-new",title:"Новый план",body:"По времени, после ухода из дома или когда давно не убирали."}],
 robot:[
  {page:"robot",target:"#pass-step",title:"Проверка рядом с роботом",body:"Короткие проверки покажут, что именно ваш робот выполняет, а что нет."},
  {page:"robot",target:"#pass-list",title:"Итог проверок",body:"Проверено, не проверено или не поддерживается — для каждой функции."}],
 missions:[
  {page:"missions",target:"#mission-cards",title:"Готовые задачи",body:"Выберите задачу — план появится ниже."},
  {page:"missions",target:".mission-words>summary",title:"Задача своими словами",body:"Например: «пересканируй всю квартиру». Проверьте план перед запуском."},
  {page:"missions",target:"#mission-run",title:"Запуск с автопилотом",body:"«Запустить» передаёт план автопилоту — дальше он всё сделает сам."}],
 composer:[
  {page:"composer",target:"#workflow-steps",title:"Этапы программы",body:"Для этапа выберите комнаты, режим и число проходов."},
  {page:"composer",target:"#workflows",title:"Сохранённые программы",body:"Ход выполнения — здесь. Этапы идут по очереди."}],
 studio:[
  {page:"studio",target:"#preset-form",title:"Пресеты",body:"Сохраните выбор комнат и режим под понятным именем и запускайте одним нажатием."},
  {page:"studio",target:"#intent-form",title:"Команды словами",body:"«на станцию», «пауза», «продолжить», «стоп» — команда выполняется только после подтверждения."}],
 automation:[
  {page:"automation",target:".rule-flow",title:"Когда → Если → Тогда",body:"Время и дни, условия (состояние, заряд) и действие: уведомление или запуск уборки."},
  {page:"automation",target:"#rule-preview",title:"Проверка до сохранения",body:"Проверка покажет, когда правило сработает. Новые правила выключены."},
  {page:"automation",target:"#advanced-blocks",title:"Многоэтапные программы",body:"Уборки, ожидания, станция, условия и повторы в одной программе. Перед сохранением нажмите «Проверить план»."}],
 schedule:[
  {page:"schedule",target:"#schedule-form",title:"Расписание",body:"Время и дни. В тихие часы запуски пропускаются."},
  {page:"schedule",target:"#schedules",title:"Ближайшие запуски",body:"У каждого расписания видно, когда оно сработает в следующий раз."}],
 mapstudio:[
  {page:"mapstudio",target:"[data-ms-step=capture]",title:"Начните со снимка",body:"Снимок карты робота создаёт ваш план с теми же комнатами. Можно начать и с чистого листа."},
  {page:"mapstudio",target:".ms-tools",title:"Инструменты",body:"Инструменты рисования. Delete — удалить, Ctrl+Z — отменить."},
  {page:"mapstudio",target:"#ms-calibrate, #ms-scale",title:"Калибровка масштаба",body:"Две точки «Рулеткой» и реальная длина — и площади в м²."},
  {page:"mapstudio",target:"#ms-save",title:"Версии",body:"Каждое сохранение — новая версия. Робот план не получает."},
  {page:"mapstudio",target:".ms-advanced",title:"Профессиональные инструменты",body:"Стены и проёмы, мебель по шаблонам, 3D-вид, совмещение снимков, покрытие и маршруты с учётом габаритов робота."}],
 analytics:[{page:"analytics",target:"#analytics-metrics",title:"Показатели",body:"Сводка по наблюдениям телеметрии. Пропуски данных не дорисовываются."},{page:"analytics",target:"#chart",title:"График заряда",body:"Разрывы на графике — периоды без данных. Данные можно выгрузить в CSV."}],
 history:[{page:"history",target:"#command-history",title:"Журнал команд",body:"Каждая команда с результатом: принята, отклонена или не определена. Неопределённые не повторяются автоматически."}],
 maintenance:[{page:"maintenance",target:"#note-form",title:"Журнал обслуживания",body:"Записывайте замену фильтра, щёток, мопов — так видно, когда это было в последний раз."}],
 diagnostics:[{page:"diagnostics",target:"#check-run",title:"Проверка связи",body:"Если что-то не работает — начните с проверки связи."},{page:"diagnostics",target:"#caps",title:"Возможности подключения",body:"Что заявлено подключением, что работает только в симуляторе и что недоступно."},{page:"diagnostics",target:"#diag-summary",title:"Текущее состояние",body:"Связь, возраст данных и ошибки. Технические данные JSON — в раскрывающемся блоке ниже."}],
 trials:[{page:"trials",target:"#trials-groups",title:"Полная проверка",body:"Vacuum выполнит на роботе каждую свою функцию и проверит, что произошло на деле."},{page:"trials",target:"#trials-start",title:"Отчёт и архив",body:"Здесь появится итог по каждой команде и архив со всеми данными."}],
 settings:[{page:"settings",target:"#view-group",title:"Интерфейс",body:"Режим «Основной» скрывает лишнее, есть крупный текст и отключение анимаций."},{page:"settings",target:"#quiet-group",title:"Тихие часы",body:"Время, когда робот не запускается сам. Ручные команды работают."},{page:"settings",target:"#setup-guide",title:"Подключение",body:"Сменить робота или способ подключения."},{page:"settings",target:"#system-backup",title:"Резервная копия",body:"Скачайте копию базы: планы, программы, история. Можно включить ежедневное автосохранение."}]
};
const layer=$("tour"), spot=layer.querySelector(".tour-spot"), card=layer.querySelector(".tour-card");
let tour=null, tourIndex=0, tourFocus=null, ticking=false;
const visible=n=>{if(!n)return false;const r=n.getBoundingClientRect();return r.width>0&&r.height>0&&getComputedStyle(n).visibility!=="hidden"};
const find=sel=>[...document.querySelectorAll(sel)].find(visible)||null;
const wait=(fn,ms=3000)=>new Promise(res=>{const t0=Date.now();(function poll(){const v=fn();if(v||Date.now()-t0>ms)return res(v);setTimeout(poll,60)})()});
function place(target){
 if(!target){spot.classList.add("none");Object.assign(card.style,{left:Math.max(12,(innerWidth-card.offsetWidth)/2)+"px",top:Math.max(12,(innerHeight-card.offsetHeight)/2)+"px"});return}
 spot.classList.remove("none");const r=target.getBoundingClientRect(),pad=6;
 Object.assign(spot.style,{left:(r.left-pad)+"px",top:(r.top-pad)+"px",width:(r.width+pad*2)+"px",height:(r.height+pad*2)+"px"});
 const cw=card.offsetWidth,ch=card.offsetHeight,gap=12;
 let top=r.bottom+gap;if(top+ch>innerHeight-12)top=r.top-ch-gap;if(top<12)top=Math.min(innerHeight-ch-12,Math.max(12,r.top+12));
 let left=Math.min(Math.max(12,r.left),innerWidth-cw-12);
 if(r.width>innerWidth*.6&&r.height>innerHeight*.5){top=innerHeight-ch-16;left=innerWidth-cw-16}
 Object.assign(card.style,{left:left+"px",top:top+"px"});
}
async function go(i){
 if(!tour)return;tourIndex=i;const s=tour[i];
 if(s.page&&page!==s.page){location.hash="#"+s.page;await wait(()=>page===s.page&&!document.getElementById(s.page).hidden)}
 if(s.tab&&window.controlTab)window.controlTab(s.tab);
 const target=await wait(()=>find(s.target),1500);
 if(!tour||tourIndex!==i)return;
 // Text, spotlight and position change together, so the card never describes the previous target.
 $("tour-step").textContent="Подсказка "+(i+1)+" из "+tour.length;$("tour-title").textContent=s.title;$("tour-body").textContent=s.body;
 $("tour-back").disabled=i===0;$("tour-next").textContent=i===tour.length-1?"Готово":"Далее";
 if(target){const r=target.getBoundingClientRect();if(r.top<70||r.bottom>innerHeight-40)target.scrollIntoView({block:r.height>innerHeight*.6?"start":"center"})}
 layer.hidden=false;requestAnimationFrame(()=>{place(target);card.focus({preventScroll:true})});
}
function startTour(name){
 const steps=tours[name]||tours.interface;
 if(document.querySelector("dialog[open]"))return;
 $("sidebar").classList.remove("open");
 tour=steps;st.lastTour=name;tourFocus=document.activeElement;go(0);
}
function endTour(done=true){
 if(!tour)return;const name=st.lastTour;tour=null;layer.hidden=true;
 if(done&&name){st["tour_"+name]=true;save();render()}
 if(tourFocus?.isConnected)tourFocus.focus({preventScroll:true});
}
$("tour-next").addEventListener("click",()=>{if(!tour)return;if(tourIndex<tour.length-1)go(tourIndex+1);else endTour(true)});
$("tour-back").addEventListener("click",()=>{if(tour&&tourIndex>0)go(tourIndex-1)});
$("tour-close").addEventListener("click",()=>endTour(true));
document.addEventListener("keydown",e=>{if(!tour)return;
 if(e.key==="Escape"){e.preventDefault();endTour(true)}
 else if(card.contains(document.activeElement)&&e.key==="ArrowRight"){e.preventDefault();$("tour-next").click()}
 else if(card.contains(document.activeElement)&&e.key==="ArrowLeft"){e.preventDefault();$("tour-back").click()}});
const reflow=()=>{if(!tour||ticking)return;ticking=true;requestAnimationFrame(()=>{ticking=false;if(tour)place(find(tour[tourIndex].target))})};
addEventListener("resize",reflow);addEventListener("scroll",reflow,{passive:true});

/* ---------- First-steps checklist ---------- */
const tasks=[
 {id:"wizard",title:"Познакомиться с Vacuum",text:"Возможности, правила безопасности и подключение",run:()=>openWizard()},
 {id:"tour",title:"Пройти тур по интерфейсу",text:"Где что находится — за 2 минуты",run:()=>startTour("interface")},
 {id:"rooms",title:"Выбрать комнаты на карте",text:"Нажмите на комнату на карте главного экрана",run:()=>startTour("map")},
 {id:"clean",title:"Запустить уборку",text:"Кнопка «Убрать весь дом» или «Убрать выбранные»",run:()=>{location.hash="#overview";setTimeout(()=>$("ov-clean").focus(),300)}},
 {id:"plan",title:"Создать точный план дома",text:"Снимок карты, калибровка, мебель",run:()=>startTour("mapstudio")},
 {id:"auto",title:"Настроить расписание или автоматизацию",text:"Уборка без вашего участия",run:()=>startTour("plans")}
];
let probeAt=0, probing=false, sig="";
async function probe(){
 if(probing||Date.now()-probeAt<20000||!authenticated||familyDevice())return;probing=true;probeAt=Date.now();
 try{const [plans,schedules,rules]=await Promise.all([api("/api/map-studio/plans"),api("/api/schedules"),api("/api/automation/rules")]);
  if(plans.length)st.plan=true;if(schedules.length||rules.rules.length)st.auto=true;save();render()}catch{}finally{probing=false}
}
function done(id){
 if(id==="wizard")return !!st.wizard;
 if(id==="tour")return !!st.tour_interface;
 return !!st[id];
}
function render(){
 const cardEl=$("welcome-card");
 if(selected.size)st.rooms=true;
 if(historyData.commands?.some(c=>["start","rooms","spot"].includes(c.action)&&["acknowledged","verified"].includes(c.status)))st.clean=true;
 const count=tasks.filter(t=>done(t.id)).length;
 const show=page==="overview"&&authenticated&&!!current.provider&&!st.dismissed&&count<tasks.length;
 cardEl.hidden=!show;if(!show)return;
 probe();
 const s=JSON.stringify(tasks.map(t=>done(t.id)));if(s===sig)return;sig=s;
 $("checklist-count").textContent=count+" из "+tasks.length;$("checklist-progress").value=count;$("checklist-progress").max=tasks.length;
 $("welcome-copy").textContent=current.provider==="none"?"Робот не подключён: шаги с уборкой откроются после подключения.":"Шесть коротких шагов — и вы уверенно пользуетесь всеми разделами.";
 $("checklist").replaceChildren(...tasks.map(t=>{const li=el("li",undefined,done(t.id)?"done":"");const body=el("div");const b=el("button",done(t.id)?"Повторить":"Показать","link-button");b.type="button";b.addEventListener("click",t.run);body.append(el("strong",t.title),el("span",t.text),b);li.append(body);return li}));
 const next=tasks.find(t=>!done(t.id));$("welcome-open").textContent=next?.id==="wizard"?"Начать знакомство":"Продолжить: "+next.title.toLowerCase();
}
$("welcome-open").addEventListener("click",()=>{const next=tasks.find(t=>!done(t.id));(next||tasks[0]).run()});
$("welcome-dismiss").addEventListener("click",()=>{st.dismissed=true;save();render()});

/* ---------- Help menu & settings ---------- */
const help=$("help-dialog");
$("help-open").addEventListener("click",()=>{if(document.querySelector("dialog[open]")||window.remoteControl?.isActive())return;endTour(false);$("help-keys").hidden=true;$("help-page-name").textContent="Раздел «"+($("page-title").textContent||"")+"»: что здесь и как этим пользоваться";help.showModal()});
$("help-close").addEventListener("click",()=>help.close());
for(const b of help.querySelectorAll("[data-help]"))b.addEventListener("click",()=>{const k=b.dataset.help;
 if(k==="keys"){$("help-keys").hidden=!$("help-keys").hidden;return}
 help.close();if(k==="wizard")openWizard();else if(k==="interface")startTour("interface");else startTour(tours[page]?page:"interface")});
$("setup-guide").addEventListener("click",()=>window.vacuumSetup.open());
$("connection-connect").addEventListener("click",()=>window.vacuumSetup.open());
$("restart-onboarding").addEventListener("click",()=>{st={};save();sig="";location.hash="#overview";setTimeout(()=>openWizard(),250)});
$("reset-welcome").addEventListener("click",()=>{st.dismissed=false;save();sig="";location.hash="#overview";render()});

/* First launch: open the wizard once, on the overview, after the server answered. */
let autoTried=false;
function update(){
 render();
 // First launch without a robot: connecting comes first, the tour follows once connected.
 if(!autoTried&&authenticated&&current.provider==="none"&&page==="overview"&&!st.setup){autoTried=true;st.setup=true;save();setTimeout(()=>window.vacuumSetup?.open(),400);return}
 if(current.provider==="none")return;
 if(!autoTried&&authenticated&&current.provider&&page==="overview"&&!st.wizard&&!st.dismissed){autoTried=true;setTimeout(()=>{if(!st.wizard)openWizard()},400)}
}
return {update,openWizard,startTour,endTour,state:()=>({...st})};
})();
