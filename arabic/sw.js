// רשת קודם, ואם אין חיבור - מהמטמון
const C='arabic-v1',F=['./','index.html','manifest.json','icon-192.png'];
self.addEventListener('install',e=>{self.skipWaiting();e.waitUntil(caches.open(C).then(k=>k.addAll(F)))});
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
self.addEventListener('fetch',e=>{
  const u=new URL(e.request.url);
  if(e.request.method!=='GET'||!(u.origin===location.origin||/^fonts\.(googleapis|gstatic)\.com$/.test(u.host)))return;
  e.respondWith(fetch(e.request).then(r=>{if(r.ok||r.type==='opaque'){const c=r.clone();caches.open(C).then(k=>k.put(e.request,c))}return r}).catch(()=>caches.open(C).then(k=>k.match(e.request))));
});
