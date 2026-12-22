"use strict";
/* v0.40 (DEV-02) Diagnostics: which robot this is — model, ECOVACS device class and firmware, exactly
   as Home Assistant's device registry reports them; nothing guessed. */
(()=>{
 const box=$("device-info");if(!box)return;
 async function load(){
  if(location.hash!=="#diagnostics")return;
  try{
   const d=await api("/api/device-info");
   if(!d.available){box.hidden=false;box.textContent=d.reason;return}
   const parts=[[d.manufacturer,d.model].filter(Boolean).join(" ")||"Модель не сообщается",
    d.model_id?"класс устройства "+d.model_id:"",d.sw_version?"прошивка "+d.sw_version:"прошивка ещё не сообщена"].filter(Boolean);
   box.hidden=false;box.textContent="Робот: "+parts.join(" · ")+(d.t30_family?". Семейство T30: встроенному Home Assistant Vacuum сам ставит команды V2, которые понимает эта прошивка; для своего Home Assistant — ecovacs_t30c_patch.py.":".");
  }catch(e){box.hidden=false;box.textContent="Модель и прошивку узнать не удалось: "+e.message}
 }
 window.addEventListener("hashchange",load);document.addEventListener("DOMContentLoaded",load);load();
})();
