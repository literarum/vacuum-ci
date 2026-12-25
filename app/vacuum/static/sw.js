/* Offline shell (UX-07). Network first: a running Vacuum always serves fresh files.
   Only the interface itself is cached, never /api/ data: without the server the page
   opens and honestly says the server is unavailable; it cannot control the robot. */
const CACHE="vacuum-shell-v61";
const SHELL=["/","/static/style.css","/static/i18n.js","/static/app.js","/static/intent.js","/static/metering.js","/static/history.js","/static/timeline.js","/static/composer.js","/static/depth.js","/static/mapstudio.js","/static/remote.js","/static/missions.js","/static/coverage.js","/static/system.js","/static/experience.js","/static/workspace.js","/static/advanced.js","/static/station.js","/static/setup.js","/static/onboarding.js","/static/journal.js","/static/devices.js","/static/quit.js","/static/alerts.js","/static/repeat.js","/static/devinfo.js","/static/here.js","/static/explore.js","/static/sensing.js","/static/chassis.js","/static/tune.js","/static/mopcare.js","/static/update.js","/static/webhook.js","/static/hooks.js","/static/why.js","/static/clean.js","/static/plans.js","/static/robot.js","/static/trials.js","/static/icons.js","/static/icon.svg","/static/icon-192.png","/static/manifest.json"];
self.addEventListener("install",e=>{e.waitUntil(caches.open(CACHE).then(c=>c.addAll(SHELL)).catch(()=>{}).then(()=>self.skipWaiting()))});
self.addEventListener("activate",e=>{e.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k!==CACHE).map(k=>caches.delete(k)))).then(()=>self.clients.claim()))});
self.addEventListener("fetch",e=>{
 const url=new URL(e.request.url);
 if(e.request.method!=="GET"||url.origin!==location.origin||url.pathname.startsWith("/api/"))return;
 const key=e.request.mode==="navigate"?"/":url.pathname;
 if(!SHELL.includes(key))return;
 e.respondWith(fetch(e.request).then(r=>{if(r.ok){const copy=r.clone();caches.open(CACHE).then(c=>c.put(key,copy))}return r})
  .catch(()=>caches.match(key).then(r=>r||Response.error())));
});
