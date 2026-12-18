// Red primero; sin cobertura, lo último que se vio.
self.addEventListener("install",()=>self.skipWaiting());
self.addEventListener("activate",e=>e.waitUntil(self.clients.claim()));
self.addEventListener("fetch",e=>{
  const u=new URL(e.request.url);
  if(e.request.method!=="GET"||u.origin!==location.origin||u.pathname.endsWith("/api/rev"))return;
  e.respondWith((async()=>{
    const c=await caches.open("cesta-2");
    try{const r=await fetch(e.request);if(r.ok&&!r.redirected)c.put(e.request,r.clone());return r}
    catch(x){const g=await c.match(e.request);if(g)return g;throw x}
  })());
});
