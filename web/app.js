"use strict";
const $=s=>document.querySelector(s);
const esc=t=>String(t??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const enum_=l=>new Intl.ListFormat("es").format(l);
const eur=n=>n.toLocaleString("es-ES",{minimumFractionDigits:2,maximumFractionDigits:2})+" €";
const cant=(n,u)=>n==null?"":n<1&&(u==="kg"||u==="L")?Math.round(n*1000)+(u==="kg"?" g":" ml"):(+n.toFixed(u==="ud"||u==="lavado"?0:2)).toLocaleString("es-ES")+" "+(u==="lavado"?"lavados":u);
const P={lista:'<path d="M9 6h12M9 12h12M9 18h12M4 6h.01M4 12h.01M4 18h.01"/>',sug:'<path d="M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2"/>',cestas:'<path d="m5 10 4-7M19 10l-4-7M2 10h20l-2 10H4zM9 14v3M15 14v3"/>',busca:'<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
ajus:'<path d="M4 6h10M18 6h2M4 12h2M10 12h10M4 18h8M16 18h4"/><circle cx="16" cy="6" r="2"/><circle cx="8" cy="12" r="2"/><circle cx="14" cy="18" r="2"/>',mas:'<path d="M12 5v14M5 12h14"/>',menos:'<path d="M5 12h14"/>',ok:'<path d="m5 13 4 4L19 7"/>',x:'<path d="M6 6l12 12M18 6 6 18"/>',sig:'<path d="m9 6 6 6-6 6"/>',atras:'<path d="m15 6-6 6 6 6"/>',pin:'<path d="M12 21s7-6 7-11a7 7 0 0 0-14 0c0 5 7 11 7 11z"/><circle cx="12" cy="10" r="2.5"/>'};
const ic=n=>`<svg viewBox="0 0 24 24" aria-hidden="true">${P[n]}</svg>`;
const NOM={mercadona:"Mercadona",dia:"Dia",ahorramas:"Ahorramas",lidl:"Lidl",carrefour:"Carrefour",alcampo:"Alcampo",hipercor:"Hipercor"};
const COL={mercadona:"#059669",dia:"#dc2626",ahorramas:"#d97706"};
const CON_HISTORICO=["mercadona","dia","ahorramas"],CON_CATALOGO=[...CON_HISTORICO,"lidl"];
const mem={get(k){try{return JSON.parse(localStorage.getItem(k))}catch{return null}},set(k,v){try{localStorage.setItem(k,JSON.stringify(v))}catch{}}};

const S={vista:"lista",d:null,sug:null,bas:null,plan:"barata",una:0,de:"lista",q:"",res:null,comprando:mem.get("comprando"),cat:"Todo",evo:null,hist:null,rev:0};
const tema=mem.get("tema");if(tema)document.documentElement.dataset.tema=tema;

async function ver(que,p){
  const r=await fetch(`api/${que}${p?"?"+new URLSearchParams(p):""}`);
  const j=await r.json().catch(()=>({}));if(!r.ok)throw Error(j.error||"El servidor no responde");return j}
async function hacer(que,d){
  const r=await fetch(`api/${que}`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(d)});
  const j=await r.json().catch(()=>({}));if(!r.ok)throw Object.assign(Error(j.error||"No se ha podido guardar"),{servidor:true});return j}
let tAviso;
function avisa(t,accion,fn){
  const a=$("#aviso");a.innerHTML=`<span>${esc(t)}</span>${accion?`<button>${esc(accion)}</button>`:""}`;a.classList.add("ver");
  if(accion)a.querySelector("button").onclick=()=>{a.classList.remove("ver");fn()};
  clearTimeout(tAviso);tAviso=setTimeout(()=>a.classList.remove("ver"),accion?7000:3500)}
// En el súper falla la cobertura: lo marcado se guarda en cola y se reintenta.
let cola=mem.get("cola")||[],vaciando=false;
async function vaciar(){
  if(vaciando)return;vaciando=true;
  while(cola.length){
    try{await hacer("editar",cola[0])}catch(e){if(!e.servidor)break}
    cola.shift();mem.set("cola",cola)}
  vaciando=false}
function encola(d){cola.push(d);mem.set("cola",cola);return vaciar()}
async function cargar(){
  await vaciar();
  if(cola.length)return pinta();
  S.d=await ver("lista");S.rev=S.d.rev;S.evo=null;
  if(S.vista==="sugerida"||S.de==="sugerida")S.sug=await ver("sugerida");
  if(S.vista==="productos"&&S.q.length>1&&S.res)S.res=(await ver("buscar",{q:S.q})).productos;
  if(S.vista==="productos"&&!S.bas)S.bas=(await ver("basicos")).productos;
  pinta()}
const intenta=fn=>async(...a)=>{try{await fn(...a)}catch(e){avisa(e.servidor||navigator.onLine?e.message:"Sin conexión")}};

const foto=(p,c="")=>`<span class="foto ${c}" data-l="${esc((p.nombre||"?")[0])}">${p.foto?`<img loading="lazy" alt="" src="${esc(p.foto)}">`:esc((p.nombre||"?")[0])}</span>`;
document.addEventListener("error",e=>{if(e.target.tagName==="IMG"){const f=e.target.closest(".foto");if(f)f.textContent=f.dataset.l}},true);
const orden=o=>Object.entries(o).sort((a,b)=>a[1].coste-b[1].coste);
function precios(p){
  const v=x=>p.granel?x.precio_unitario??x.precio:x.coste,o=Object.entries(p.ofertas).sort((a,b)=>v(a[1])-v(b[1]));if(!o.length)return`<div class="precios">Sin precio todavía</div>`;
  const m=v(o[0][1]),u=p.granel?"/kg":"";
  return`<div class="precios">${o.slice(0,4).map(([c,x])=>`<span class="${v(x)===m&&o.length>1&&v(o.at(-1)[1])>m?"mejor":""}">${NOM[c]} <span class="num">${eur(v(x))}${u}</span></span>`).join("")}</div>`}
const deCada=p=>p.granel?"a peso":p.cantidad?cant(p.cantidad*p.n,p.unidad):p.n>1?`${p.n} unidades`:"";
const paso=(k,n,kg)=>`<div class="paso"><button data-a="menos" data-k="${esc(k)}" aria-label="Quitar uno">${ic("menos")}</button><span class="num">${(+n).toLocaleString("es-ES")}${kg?" kg":""}</span><button data-a="mas" data-k="${esc(k)}" aria-label="Añadir uno">${ic("mas")}</button></div>`;
function porCategoria(l,fila){
  const g=new Map;l.forEach(p=>g.set(p.categoria,[...(g.get(p.categoria)||[]),p]));
  return[...g].map(([c,v])=>`<h2>${esc(c)}</h2>${v.map(fila).join("")}`).join("")}
const marca=p=>`<button class="marca" role="checkbox" aria-checked="${p.hecho}" aria-label="${esc(p.nombre)} en el carro" data-a="hecho" data-k="${esc(p.clave)}"><i>${ic("ok")}</i></button>`;

const TIT={lista:"Lista",sugerida:"Sugerida",cestas:"Cestas",productos:"Añadir",ajustes:"Ajustes",compra:"Comprando",historial:"Compras"};
function pinta(){
  if(!S.d)return;
  const v=S.comprando&&S.vista==="compra"?"compra":S.vista,sub=["ajustes","compra","historial"].includes(v);
  const pend=S.d.lista.filter(p=>!p.hecho).length;
  $("#cab").innerHTML=`${sub?`<button class="ico" data-v="${v==="historial"?"sugerida":v==="compra"?"cestas":"lista"}" aria-label="Volver">${ic("atras")}</button>`:""}<h1>${TIT[v]}</h1>${sub?"":`<button class="ico" data-v="ajustes" aria-label="Ajustes">${ic("ajus")}</button>`}`;
  $("#nav").innerHTML=[["lista","lista","Lista"],["sugerida","sug","Sugerida"],["cestas","cestas","Cestas"],["productos","mas","Añadir"]].map(([k,i,t])=>`<button data-v="${k}" ${k===v?'aria-current="page"':""}>${ic(i)}${t}${k==="lista"&&pend?`<b aria-label="${pend} pendientes">${pend}</b>`:""}</button>`).join("");
  const y=scrollY;$("#vista").innerHTML=VISTAS[v]();scrollTo(0,y)}
function ir(v){S.vista=v;S.hist=v==="historial"?S.hist:null;scrollTo(0,0);pinta();$("#vista").focus({preventScroll:true});intenta(cargar)();
  if(v==="historial")intenta(async()=>{S.hist=(await ver("historial")).compras;pinta()})()}

const fecha=f=>new Date(f.slice(0,10)+"T12:00").toLocaleDateString("es-ES",{day:"numeric",month:"short"});
const avisoDatos=()=>S.d.aviso_datos?`<p class="nota ojo">${esc(S.d.aviso_datos)}</p>`:"";
const VISTAS={
lista(){
  const l=S.d.lista,c=S.d.cestas;
  if(!l.length)return`<div class="vacio">${ic("lista")}<h2 style="margin:0">La lista está vacía</h2><p class="gris">Lo que añada cualquiera de los dos aparece en ambos móviles.</p><button class="btn ppal" data-v="productos">Añadir productos</button><button class="btn" data-v="sugerida">Ver la cesta sugerida</button></div>`;
  const b=c.barata,hechos=l.filter(p=>p.hecho),pend=l.filter(p=>!p.hecho);
  const fila=p=>`<div class="fila ${p.hecho?"hecho":""}">${marca(p)}${foto(p)}<button class="cuerpo" data-a="ficha" data-k="${esc(p.clave)}"><h3>${esc(p.nombre)}</h3><span class="gris peq">${esc([deCada(p),p.quien].filter(Boolean).join(" · "))}</span></button>${p.hecho?"":paso(p.clave,p.n,p.granel)+precios(p)}</div>`;
  return avisoDatos()+(b?`<button class="resumen" data-v="cestas"><div>Lo más barato, en ${enum_(b.tiendas.map(t=>NOM[t]))}<br><span class="num">${eur(b.total)}</span></div>${ic("sig")}</button>`:"")
    +porCategoria(pend,fila)+(hechos.length?`<h2>En el carro</h2>${hechos.map(fila).join("")}<p><button class="btn ancho" style="margin-top:12px" data-a="cerrar-lista">Guardar como compra hecha</button></p>`:"")},
sugerida(){
  const s=S.sug;if(!s)return`<p class="gris">Calculando…</p>`;
  const b=s.cestas.barata;
  const pie=`<p class="enlaces"><button class="enlace" data-a="habituales">Elegir habituales</button><button class="enlace" data-v="historial">Compras anteriores</button></p>`;
  if(!s.lista.length)return`<div class="vacio">${ic("sug")}<h2 style="margin:0">${s.compras?"No os toca nada por ahora":"Decidle qué compráis siempre"}</h2><p class="gris">${s.compras?"Aparecerá aquí cuando se acerque la fecha de reponer.":"Marcad vuestros habituales. Cada compra que guardéis afina cada cuánto toca reponer."}</p><button class="btn ppal" data-a="habituales">Elegir habituales</button>${s.compras?`<button class="enlace" data-v="historial">Compras anteriores</button>`:""}</div>`;
  return`${b?`<button class="resumen" data-a="cestas-sug"><div>${s.lista.length} productos, en ${enum_(b.tiendas.map(t=>NOM[t]))}<br><span class="num">${eur(b.total)}</span></div>${ic("sig")}</button>`:""}${pie}
  ${s.lista.map(p=>`<div class="fila">${foto(p)}<button class="cuerpo" data-a="ficha" data-k="${esc(p.clave)}"><h3>${esc(p.nombre)}</h3><span class="gris peq">${esc([deCada(p),p.motivo].filter(Boolean).join(" · "))}</span></button><button class="ico" data-a="luego" data-k="${esc(p.clave)}" aria-label="Todavía no">${ic("x")}</button><button class="ico" style="color:var(--verde)" data-a="una-sug" data-k="${esc(p.clave)}" aria-label="Añadir a la lista">${ic("mas")}</button>${precios(p)}</div>`).join("")}
  <div class="barra"><button class="btn ppal ancho" data-a="todas-sug">Añadir todo a la lista</button></div>`},
cestas(){
  const src=S.de==="sugerida"?S.sug:S.d;
  const seg=`<div class="seg" role="tablist">${[["lista","Mi lista"],["sugerida","Sugerida"]].map(([k,t])=>`<button role="tab" data-de="${k}" aria-selected="${S.de===k}">${t}</button>`).join("")}</div>`;
  if(!src)return seg+`<p class="gris">Calculando…</p>`;
  const c=src.cestas;
  if(!c.barata)return seg+`<div class="vacio">${ic("cestas")}<h2 style="margin:0">Sin productos que comparar</h2><p class="gris">Añade algo a la lista y aquí verás las tres cestas.</p><button class="btn ppal" data-v="productos">Añadir productos</button></div>`;
  const una=c.una[S.una]||c.una[0],pl={una,barata:c.barata,comoda:c.comoda},a=pl[S.plan]||c.barata;
  const prods=Object.fromEntries(src.lista.map(p=>[p.clave,p]));
  const visitas=p=>p.tiendas.length===1?NOM[p.tiendas[0]]:`${p.tiendas.length} tiendas`;
  const dif=una&&!una.faltan.length&&!c.barata.faltan.length?una.total-c.barata.total:0;
  let nota="";
  if(S.plan==="barata"&&dif>.005)nota=`Repartir ahorra ${eur(dif)} frente a comprar todo en ${NOM[una.tiendas[0]]}.`;
  if(S.plan==="barata"&&una&&Math.abs(dif)<=.005&&c.barata.tiendas.length===1)nota="Repartir no ahorra nada: con una tienda basta.";
  if(S.plan==="comoda")nota=`Cuenta ${eur(S.d.ajustes.parada)} por parada y ${eur(S.d.ajustes.km)} por km. Se cambia en Ajustes.`;
  return seg+avisoDatos()+`<div class="tres" role="tablist">${[["una","Una sola tienda"],["barata","Más barata"],["comoda","Más cómoda"]].map(([k,t])=>pl[k]?`<button role="tab" data-plan="${k}" aria-selected="${S.plan===k}"><strong>${t}</strong><span class="gris peq">${visitas(pl[k])}${pl[k].faltan.length?`, ${pl[k].faltan.length===1?"falta 1":"faltan "+pl[k].faltan.length}`:""}</span><span class="num">${eur(pl[k].total)}</span></button>`:"").join("")}</div>
  ${S.plan==="una"&&c.una.length>1?`<div class="seg">${c.una.map((p,i)=>`<button data-una="${i}" aria-selected="${i===S.una}">${NOM[p.tiendas[0]]} <span class="num">${eur(p.total)}</span></button>`).join("")}</div>`:""}
  ${nota?`<p class="nota">${nota}</p>`:""}
  ${a.tiendas.map(t=>{const g=c.lugares[t];return`<div class="tienda"><h2>${NOM[t]}</h2><span class="num">${eur(a.subtotales[t])}</span></div>${g?`<a class="enlace peq" target="_blank" rel="noreferrer" href="https://maps.apple.com/?q=${encodeURIComponent(g.nombre)}&ll=${g.lat},${g.lon}">${ic("pin")}${esc(g.calle||g.nombre)}, a ${g.km.toLocaleString("es-ES",{maximumFractionDigits:1})} km</a>`:`<span class="gris peq">Sin tienda cercana en el mapa</span>`}
    ${a.reparto[t].map(k=>{const p=prods[k],o=p.ofertas[t];return`<div class="fila">${foto({nombre:o.nombre,foto:o.foto||p.foto},"mini")}<button class="cuerpo" data-a="ficha" data-k="${esc(k)}"><h3>${esc(o.nombre)}</h3><span class="gris peq">${esc(llevas(o,p))}</span></button><span class="num">${eur(o.coste)}</span></div>`}).join("")}`}).join("")}
  ${a.faltan.length?`<h2>No están en esta cesta</h2><p class="nota ojo">${a.faltan.map(k=>esc(prods[k].nombre)).join(", ")}</p>`:""}
  ${c.sin_precio.length?`<h2>Sin precio</h2><p class="nota">${c.sin_precio.map(k=>esc(prods[k].nombre)).join(", ")}</p>`:""}
  ${S.de==="lista"?`<div class="barra"><button class="btn ppal ancho" data-a="empezar">Ir a comprar</button></div>`:`<div class="barra"><button class="btn ppal ancho" data-a="todas-sug">Pasar a la lista</button></div>`}
  <h2>Esta cesta, día a día</h2><div id="evo">${grafica()}</div>
  <p class="gris peq" style="margin-top:20px">Precios online del ${fecha(Object.values(S.d.fecha_precios).sort()[0]||"2000-01-01")}. En tienda pueden variar.</p>`},
compra(){
  const k=S.comprando,l=Object.fromEntries(S.d.lista.map(p=>[p.clave,p])),t=k.tiendas[k.i]||k.tiendas[0];
  const de=c=>k.reparto[c].filter(x=>l[x]),mios=de(t);
  return`${k.tiendas.length>1?`<div class="seg" role="tablist">${k.tiendas.map((c,i)=>`<button role="tab" data-tienda="${i}" aria-selected="${c===t}">${NOM[c]} ${de(c).filter(x=>l[x].hecho).length}/${de(c).length}</button>`).join("")}</div>`:`<h2 style="margin-top:4px">${NOM[t]}</h2>`}
  ${mios.map(x=>{const p=l[x],o=p.ofertas[t];return`<div class="fila ${p.hecho?"hecho":""}">${marca(p)}${foto({nombre:p.nombre,foto:o?.foto||p.foto})}<button class="cuerpo" data-a="ficha" data-k="${esc(x)}"><h3>${esc(o?.nombre||p.nombre)}</h3><span class="gris peq">${o?esc(llevas(o,p)):"Sin precio"}</span></button><span class="num">${o?eur(o.coste):""}</span></div>`}).join("")||`<p class="gris">Aquí ya no queda nada.</p>`}
  <div class="barra"><button class="btn ppal ancho" data-a="terminar">Terminar y guardar la compra</button></div>`},
productos(){
  const lista=new Map(S.d.lista.map(p=>[p.clave,p]));
  const f=p=>{const e=lista.get(p.clave);return`<div class="fila">${foto(p)}<button class="cuerpo" data-a="ficha" data-k="${esc(p.clave)}"><h3>${esc(p.nombre)}</h3><span class="gris peq">${esc([deCada(p),p.habitual?`habitual, cada ${p.habitual} días`:""].filter(Boolean).join(" · "))}</span></button>${e&&!e.hecho?paso(p.clave,e.n,p.granel):`<button class="ico" style="color:var(--verde)" data-a="poner" data-k="${esc(p.clave)}" aria-label="Añadir ${esc(p.nombre)}">${ic("mas")}</button>`}${precios(p)}</div>`};
  let cuerpo;
  if(S.q.length>1)cuerpo=S.res===null?`<p class="gris">Buscando…</p>`:(S.mirando?`<p class="gris peq" role="status">Consultando Carrefour, Alcampo e Hipercor…</p>`:"")+(S.res.map(f).join("")||`<p class="gris" style="padding:8px 0">No aparece en ningún catálogo.</p>`)+`<p><button class="btn ancho" style="margin-top:12px" data-a="libre">Añadir «${esc(S.q)}» sin precio</button></p>`;
  else if(!S.bas)cuerpo=`<p class="gris">Cargando…</p>`;
  else{const cs=["Todo",...new Set(S.bas.map(p=>p.categoria))];
    cuerpo=`<div class="seg">${cs.map(c=>`<button data-cat="${esc(c)}" aria-selected="${c===S.cat}">${esc(c)}</button>`).join("")}</div>`+porCategoria(S.bas.filter(p=>S.cat==="Todo"||p.categoria===S.cat),f)}
  return`<div class="busca">${ic("busca")}<input id="q" type="search" placeholder="Buscar en los catálogos" aria-label="Buscar productos" value="${esc(S.q)}" autocomplete="off" enterkeyhint="search"></div><div id="res">${cuerpo}</div>`},
historial(){
  if(!S.hist)return`<p class="gris">Cargando…</p>`;
  return S.hist.map(c=>`<div class="tienda"><h2>${fecha(c.fecha)} · ${esc(c.cadenas.map(x=>NOM[x]).join(" y ")||"Sin tienda")}</h2><span class="num">${eur(c.total)}</span></div><p class="gris" style="padding:6px 0">${esc(c.quien)}: ${c.lineas.map(x=>esc(x.nombre)+(x.granel?` ${cant(x.cantidad,"kg")}`:x.cantidad>1?` ×${x.cantidad}`:"")).join(", ")}</p><button class="enlace" data-a="deshacer" data-id="${c.id}">Deshacer</button>`).join("")||`<p class="gris">Todavía no hay compras guardadas.</p>`},
ajustes(){
  const a=S.d.ajustes;
  return`<p class="gris">Hola, ${esc(S.d.yo)}.</p><h2>Supermercados que comparar</h2>${Object.keys(NOM).map(c=>`<label class="opc"><input type="checkbox" data-cad="${c}" ${a.cadenas.includes(c)?"checked":""}><span>${NOM[c]}${CON_CATALOGO.includes(c)?c==="lidl"?`<br><span class="gris peq">Solo lo que publica en su web, unos 260 productos</span>`:"":`<br><span class="gris peq">En los básicos y en todo lo que busquéis; puede tardar un minuto o dos en llegar</span>`}</span></label>`).join("")}
  <h2>Cuánto os cuesta cada parada</h2><label>Merece otra tienda si ahorra más de <span class="num" id="vp">${eur(a.parada)}</span><input type="range" min="0" max="15" step="0.5" value="${a.parada}" data-aj="parada"></label><label>Coste por km <span class="num" id="vk">${eur(a.km)}</span><input type="range" min="0" max="1" step="0.05" value="${a.km}" data-aj="km"></label>
  <h2>Dónde estáis</h2><p class="gris">${esc(a.casa.nombre)}, tiendas a ${a.radio} km</p><p class="enlaces"><button class="enlace" data-a="aqui">${ic("pin")}Usar mi ubicación como casa</button><button class="enlace" data-a="tiendas">Elegir tiendas</button></p>
  <h2>Aspecto</h2><div class="seg">${[["","Automático"],["claro","Claro"],["oscuro","Oscuro"]].map(([k,t])=>`<button data-tema="${k}" aria-selected="${(mem.get("tema")||"")===k}">${t}</button>`).join("")}</div>
  <p class="gris peq" style="margin-top:24px">Precios: OpenCesta (ODbL), EasyCompra y Superfudis. Tiendas: © colaboradores de OpenStreetMap.</p>`}
};
function llevas(o,p){
  const n=o.envases,e=p.granel?"":n>1?`${(+n).toLocaleString("es-ES")} envases`:"";
  return[e,o.lleva!=null?cant(o.lleva,p.unidad):"",o.precio_unitario?`${eur(o.precio_unitario).replace(" €","")} ${o.unidad}`:p.granel?`${eur(o.precio).replace(" €","")} €/kg`:""].filter(Boolean).join(" · ")}
function grafica(){
  if(!S.evo)return`<p class="gris">Cargando…</p>`;
  const cs=CON_HISTORICO.filter(c=>S.evo.some(x=>x[c]!=null));
  if(S.evo.length<2||!cs.length)return`<p class="gris">Hace falta más histórico, o algún producto que esté en todas las cadenas.</p>`;
  const W=360,H=190,L=44,B=24,vs=S.evo.flatMap(x=>cs.map(c=>x[c]).filter(v=>v!=null));
  let a=Math.min(...vs),b=Math.max(...vs);const m=Math.max((b-a)*.12,.5);a-=m;b+=m;
  const X=i=>L+i*(W-L-8)/(S.evo.length-1),Y=v=>8+(b-v)*(H-B-8)/(b-a),g=[a+m,(a+b)/2,b-m];
  return`<svg class="grafica" viewBox="0 0 ${W} ${H}" role="img" aria-label="Precio de la cesta por día y supermercado">${g.map(v=>`<line x1="${L}" x2="${W-8}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--linea)"/><text x="${L-6}" y="${Y(v)+4}" text-anchor="end" font-size="12" fill="var(--gris)">${v.toFixed(v<100?1:0).replace(".",",")}</text>`).join("")}
  ${cs.map(c=>`<polyline fill="none" stroke="${COL[c]}" stroke-width="2.5" stroke-linejoin="round" points="${S.evo.map((x,i)=>x[c]!=null?`${X(i).toFixed(1)},${Y(x[c]).toFixed(1)}`:"").join(" ")}"/>`).join("")}
  <text x="${L}" y="${H-4}" font-size="12" fill="var(--gris)">${fecha(S.evo[0].fecha)}</text><text x="${W-8}" y="${H-4}" text-anchor="end" font-size="12" fill="var(--gris)">${fecha(S.evo.at(-1).fecha)}</text></svg>
  <div class="leyenda">${cs.map(c=>`<span><i style="background:${COL[c]}"></i>${NOM[c]} <span class="num">${eur(S.evo.at(-1)[c])}</span></span>`).join("")}</div><p class="gris peq">${S.evo[0].productos===1?"1 producto que está":S.evo[0].productos+" productos que están"} en todas.</p>`}
async function cargaEvo(){const de=S.de,r=await ver("evolucion",{de});if(de===S.de){S.evo=r.puntos;const e=$("#evo");if(e)e.innerHTML=grafica()}}

/* ---- hojas ---- */
const hoja=$("#hoja");
function abre(t,h){hoja.innerHTML=`<div class="hoja"><div class="cabh"><h2>${t}</h2><button class="ico" data-a="cierra" aria-label="Cerrar">${ic("x")}</button></div>${h}</div>`;if(!hoja.open)hoja.showModal();hoja.scrollTop=0}
hoja.addEventListener("click",e=>{if(e.target===hoja)hoja.close()});
const halla=k=>[S.d?.lista,S.sug?.lista,S.res,S.bas].flatMap(x=>x||[]).find(p=>p.clave===k);
const ORI={original:"El que elegiste",revisada:"Equivalencia revisada",automática:"Equivalencia automática, compruébala",elegida:"Elegida por vosotros",apuntada:"Precio apuntado",externa:"Precio de Superfudis"};
function ficha(k){
  const p=halla(k);if(!p)return;
  const hab=S.bas?.find(x=>x.clave===k)?.habitual;
  abre(esc(p.nombre),`<p class="gris">${esc(p.granel?cant(p.n,"kg")+", a peso":deCada(p))}</p>${S.d.ajustes.cadenas.map(c=>{const o=p.ofertas[c];return`<div class="fila">${o?foto(o):foto({nombre:NOM[c]})}<div class="cuerpo"><h3>${NOM[c]}${o?` <span class="num">${p.granel?eur(o.precio_unitario??o.precio)+"/kg":eur(o.coste)}</span>`:""}</h3>${o?`<div>${esc(o.nombre)}</div><div class="gris peq">${esc(llevas(o,p))}</div>${o.aviso&&!p.granel?`<div class="ambar peq">${esc(o.aviso)}</div>`:""}<div class="gris peq">${k.startsWith("g:")&&o.origen==="automática"?"La opción más barata por cantidad":ORI[o.origen]}${o.fecha?", "+fecha(o.fecha):""}</div>`:`<div class="gris">Sin equivalente</div>`}<div class="enlaces">${CON_CATALOGO.includes(c)?`<button class="enlace" data-a="cambiar" data-c="${c}" data-k="${esc(k)}">${o?"Cambiar":"Buscar uno"}</button>`:""}<button class="enlace" data-a="apuntar" data-c="${c}" data-k="${esc(k)}">Apuntar precio</button></div></div></div>`}).join("")}
  <h2>Reponer</h2><label>Comprar cada <select id="cada" data-k="${esc(k)}"><option value="">No es habitual</option>${[...new Set([3,7,10,14,21,30,45,60,90,180,p.dias,hab].filter(Boolean))].sort((a,b)=>a-b).map(d=>`<option value="${d}" ${d===hab?"selected":""}>${d} días${d===p.dias?" (lo normal)":""}</option>`).join("")}</select></label>
  ${S.d.lista.some(x=>x.clave===k)?`<p><button class="enlace rojo" data-a="quitar" data-k="${esc(k)}">Quitar de la lista</button></p>`:`<p><button class="btn ppal ancho" style="margin-top:16px" data-a="poner" data-cerrar data-k="${esc(k)}">Añadir a la lista</button></p>`}`)
  if(!S.bas)ver("basicos").then(r=>{S.bas=r.productos;const h=S.bas.find(x=>x.clave===k)?.habitual,s=$("#cada");if(h&&s&&s.dataset.k===k)s.value=h}).catch(()=>{})}
async function cambiar(k,c,q){
  const p=halla(k),r=await ver("candidatos",{clave:k,cadena:c,q:q||""});
  if(q==null)abre(`${NOM[c]}`,`<p class="gris">Elige el equivalente de ${esc(p.nombre)}.</p><div class="busca">${ic("busca")}<input id="qc" type="search" aria-label="Buscar en ${NOM[c]}" placeholder="Buscar en ${NOM[c]}" data-k="${esc(k)}" data-c="${c}"></div><div class="enlaces"><button class="enlace" data-a="fija" data-auto data-k="${esc(k)}" data-c="${c}">Volver a la propuesta</button><button class="enlace" data-a="fija" data-sku="" data-k="${esc(k)}" data-c="${c}">Aquí no hay equivalente</button></div><div id="rc"></div>`);
  $("#rc").innerHTML=r.productos.map(f=>`<button class="fila ancho" data-a="fija" data-k="${esc(k)}" data-c="${c}" data-sku="${esc(f.sku)}">${foto(f,"mini")}<span class="cuerpo"><h3>${esc(f.nombre)}</h3><span class="gris peq">${f.precio_unitario?`${eur(f.precio_unitario).replace(" €","")} ${f.unidad}`:esc(f.aviso||"")}</span></span><span class="num">${eur(f.precio)}</span></button>`).join("")||`<p class="gris">Nada parecido.</p>`}
async function tiendas(){
  const r=await ver("tiendas"),a=S.d.ajustes;
  abre("Tiendas",`<p class="gris">Se usa la más cercana salvo que elijáis otra.</p>${Object.keys(NOM).map(c=>`<h2>${NOM[c]}</h2>${r.tiendas[c].length?`<select data-tc="${c}" aria-label="Tienda de ${NOM[c]}"><option value="">La más cercana</option>${r.tiendas[c].slice(0,25).map(t=>`<option value="${esc(t.id)}" ${a.tiendas[c]===t.id?"selected":""}>${t.km.toLocaleString("es-ES",{maximumFractionDigits:1})} km · ${esc(t.calle||t.nombre)}</option>`).join("")}</select>`:`<label>No sale en el mapa. Km hasta la vuestra <input type="number" inputmode="decimal" min="0" step="0.1" data-kmc="${c}" value="${a.km_manual[c]||""}"></label>`}`).join("")}`)}

/* ---- acciones ---- */
const pasoDe=k=>{const p=S.d.lista.find(x=>x.clave===k);return p?.granel?p.defecto<.5?.25:.5:1};
const ajusta=async d=>{await hacer("ajustes",d);await cargar()};
async function cantidad(k,d){
  const p=S.d.lista.find(x=>x.clave===k);if(!p)return;
  const antes=p.n,n=Math.max(0,+(p.n+d).toFixed(2));if(!n){S.d.lista=S.d.lista.filter(x=>x!==p)}else p.n=n;pinta();
  await encola({clave:k,n});await cargar();
  if(!n)avisa(`${p.nombre}, fuera de la lista`,"Deshacer",intenta(async()=>{await hacer("anadir",{productos:[{clave:k,n:antes}]});await cargar()}))}
async function guarda(m){
  const r=await hacer("comprado",{productos:m});S.sug=null;await cargar();
  avisa("Compra guardada","Deshacer",intenta(async()=>{await hacer("deshacer",{id:r.id});await cargar()}))}
const A={
  cierra:()=>hoja.close(),mas:b=>cantidad(b.dataset.k,pasoDe(b.dataset.k)),menos:b=>cantidad(b.dataset.k,-pasoDe(b.dataset.k)),ficha:b=>ficha(b.dataset.k),
  async hecho(b){const p=S.d.lista.find(x=>x.clave===b.dataset.k);p.hecho=!p.hecho;pinta();await encola({clave:p.clave,hecho:p.hecho})},
  async poner(b){await hacer("anadir",{productos:[{clave:b.dataset.k}]});if("cerrar"in b.dataset)hoja.close();await cargar();avisa("Añadido a la lista")},
  async libre(){await hacer("anadir",{productos:[{clave:"t:"+S.q.trim(),n:1}]});S.q="";await cargar();avisa("Añadido sin precio")},
  async quitar(b){hoja.close();await cantidad(b.dataset.k,-999)},
  async luego(b){await hacer("posponer",{clave:b.dataset.k,dias:7});S.sug=await ver("sugerida");pinta();avisa("Te lo recordamos en una semana")},
  async"una-sug"(b){const p=S.sug.lista.find(x=>x.clave===b.dataset.k);await hacer("anadir",{productos:[p]});await cargar()},
  async"todas-sug"(){await hacer("anadir",{productos:S.sug.lista.map(({clave,n})=>({clave,n}))});S.de="lista";S.sug=null;ir("lista")},
  "cestas-sug"(){S.de="sugerida";S.evo=null;ir("cestas");intenta(cargaEvo)()},
  async habituales(){
    S.bas=(await ver("basicos")).productos;
    abre("Habituales",`<p class="gris">Marcad lo que nunca falta en casa.</p>${porCategoria(S.bas,p=>`<label class="opc">${foto(p,"mini")}<span style="flex:1">${esc(p.nombre)}<br><span class="gris peq">cada ${p.habitual||p.dias} días</span></span><input type="checkbox" data-hab="${esc(p.clave)}" data-dias="${p.habitual||p.dias}" ${p.habitual?"checked":""}></label>`)}`)},
  cambiar:b=>cambiar(b.dataset.k,b.dataset.c),
  async fija(b){const d=b.dataset;await hacer("fijar",{clave:d.k,cadena:d.c,...("auto"in d?{}:{sku:d.sku})});S.bas=null;if(S.q.length>1)S.res=(await ver("buscar",{q:S.q})).productos;if(S.sug)S.sug=await ver("sugerida");await cargar();halla(d.k)?ficha(d.k):hoja.close()},
  apuntar(b){const p=halla(b.dataset.k),c=b.dataset.c;
    abre(`Precio en ${NOM[c]}`,`<p class="gris">Para ${esc(p.nombre)}. Vale durante 14 días.</p><label>Precio del envase (€)<input id="ap" type="number" inputmode="decimal" min="0.01" step="0.01"></label>${p.cantidad?`<label style="display:block;margin-top:12px">Contenido del envase (${esc(p.unidad)})<input id="ac" type="number" inputmode="decimal" min="0" step="any" value="${p.cantidad}"></label>`:""}<label style="display:block;margin-top:12px">Producto o marca (opcional)<input id="an" type="text" maxlength="80"></label><button class="btn ppal ancho" style="margin-top:16px" data-a="apunta" data-k="${esc(p.clave)}" data-c="${c}">Guardar precio</button>`)},
  async apunta(b){await hacer("apuntar",{clave:b.dataset.k,cadena:b.dataset.c,precio:+$("#ap").value,cantidad:$("#ac")?+$("#ac").value:null,nombre:$("#an").value});S.bas=null;await cargar();hoja.close();avisa("Precio apuntado")},
  empezar(){const c=S.d.cestas,p=S.plan==="una"?c.una[S.una]||c.una[0]:c[S.plan];S.comprando={tiendas:p.tiendas,reparto:p.reparto,i:0};mem.set("comprando",S.comprando);ir("compra")},
  async terminar(){
    const k=S.comprando,h=new Set(S.d.lista.filter(p=>p.hecho).map(p=>p.clave)),m={};
    k.tiendas.forEach(t=>k.reparto[t].forEach(x=>{if(h.has(x))m[x]=t}));
    if(!Object.keys(m).length)return avisa("Marca lo que hayas cogido");
    await vaciar();if(cola.length)return avisa("Sin conexión: lo marcado está a salvo, guárdalo luego");
    await guarda(m);S.comprando=null;mem.set("comprando",null);ir("lista")},
  "cerrar-lista"(){const c=S.d.cestas.barata,de={};if(c)c.tiendas.forEach(t=>c.reparto[t].forEach(k=>de[k]=t));
    const l=S.d.lista.filter(p=>p.hecho),usa=[...new Set(l.flatMap(p=>Object.keys(p.ofertas)))];
    abre("¿Dónde lo habéis comprado?",`<div style="display:grid;gap:8px">${usa.map(t=>`<button class="btn" data-a="en" data-t="${t}">${NOM[t]}</button>`).join("")}${usa.length>1?`<button class="btn" data-a="en" data-t="*">Cada cosa donde era más barata</button>`:""}<button class="btn" data-a="en" data-t="">En otro sitio</button></div>`)},
  async en(b){const t=b.dataset.t,c=S.d.cestas.barata,de={};if(c)c.tiendas.forEach(x=>c.reparto[x].forEach(k=>de[k]=x));
    hoja.close();await vaciar();await guarda(Object.fromEntries(S.d.lista.filter(p=>p.hecho).map(p=>[p.clave,t==="*"?de[p.clave]||"":t])))},
  async deshacer(b){await hacer("deshacer",{id:+b.dataset.id});S.hist=(await ver("historial")).compras;await cargar();avisa("De vuelta en la lista")},
  aqui(){if(!navigator.geolocation)return avisa("Este navegador no da la ubicación");navigator.geolocation.getCurrentPosition(intenta(async p=>{await ajusta({casa:{lat:p.coords.latitude,lon:p.coords.longitude,nombre:"Casa"}});avisa("Guardado. Las tiendas se actualizan en un minuto")}),()=>avisa("No hay permiso de ubicación"))},
  tiendas};
document.addEventListener("click",e=>{
  const b=e.target.closest("button");if(!b)return;const d=b.dataset;
  if(d.a)intenta(async()=>A[d.a](b))();
  else if(d.v)ir(d.v);
  else if(d.de){S.de=d.de;S.evo=null;S.una=0;pinta();intenta(async()=>{if(S.de==="sugerida")S.sug=await ver("sugerida");pinta();await cargaEvo()})()}
  else if(d.plan){S.plan=d.plan;pinta()}
  else if(d.una){S.una=+d.una;pinta()}
  else if(d.tienda){S.comprando.i=+d.tienda;mem.set("comprando",S.comprando);pinta()}
  else if(d.cat){S.cat=d.cat;pinta()}
  else if("tema"in d){mem.set("tema",d.tema||null);d.tema?document.documentElement.dataset.tema=d.tema:delete document.documentElement.dataset.tema;pinta()}});
let tq,tp;
function pintaRes(){const n=document.createElement("div");n.innerHTML=VISTAS.productos();$("#res")?.replaceWith(n.querySelector("#res"))}
// Al dejar de escribir se piden las cadenas sin catálogo, y se repinta cuando lleguen.
async function refrescaRes(pedir){const q=S.q;if(S.vista!=="productos"||q.length<2)return;try{const r=await ver("buscar",{q,pedir:1});if(q!==S.q)return;S.res=r.productos;S.mirando=r.consultando;pintaRes();if(S.mirando){clearTimeout(tp);tp=setTimeout(()=>refrescaRes(),7000)}}catch{}}
document.addEventListener("input",e=>{
  const t=e.target;
  if(t.id==="q"){S.q=t.value;S.res=null;clearTimeout(tq);tq=setTimeout(intenta(async()=>{const q=S.q;if(q.length>1){const r=await ver("buscar",{q});if(q!==S.q)return;S.res=r.productos;clearTimeout(tp);tp=setTimeout(()=>refrescaRes(true),900)}pintaRes()}),250)}
  if(t.id==="qc"){clearTimeout(tq);tq=setTimeout(intenta(()=>cambiar(t.dataset.k,t.dataset.c,t.value)),250)}
  if(t.dataset.aj)$(t.dataset.aj==="km"?"#vk":"#vp").textContent=eur(+t.value)});
document.addEventListener("change",e=>{const t=e.target,d=t.dataset;intenta(async()=>{
  if(d.cad){const c=[...document.querySelectorAll("[data-cad]:checked")].map(x=>x.dataset.cad);if(!c.length){t.checked=true;return avisa("Deja al menos uno")}S.bas=null;await ajusta({cadenas:c})}
  else if(d.aj)await ajusta({[d.aj]:+t.value});
  else if(d.hab){await hacer("habitual",{clave:d.hab,dias:t.checked?+d.dias:0});S.bas=null}
  else if(t.id==="cada"){await hacer("habitual",{clave:d.k,dias:+t.value||0});S.bas=null;avisa(+t.value?"Guardado como habitual":"Ya no es habitual")}
  else if(d.tc)await ajusta({tiendas:{...S.d.ajustes.tiendas,[d.tc]:t.value}});
  else if(d.kmc)await ajusta({km_manual:{...S.d.ajustes.km_manual,[d.kmc]:+t.value}})})()});
hoja.addEventListener("close",intenta(async()=>{if(S.vista==="sugerida"||S.vista==="productos")await cargar()}));
const vistaPrevia=pinta;pinta=function(){if(S.d&&S.vista==="productos"&&document.activeElement?.id==="q")return pintaRes();vistaPrevia();if(S.d&&S.vista==="cestas"&&!S.evo&&!cargando){cargando=true;cargaEvo().catch(()=>{}).finally(()=>cargando=false)}};
let cargando=false;
setInterval(async()=>{if(document.hidden||hoja.open||!S.d)return;try{const r=await ver("rev");if(r.rev!==S.rev||cola.length){if(document.activeElement?.id==="q")return;await cargar()}}catch{}},5000);
document.addEventListener("visibilitychange",()=>{if(!document.hidden)intenta(cargar)()});
if("serviceWorker"in navigator&&isSecureContext)navigator.serviceWorker.register("sw.js").catch(()=>{});
if(S.comprando)S.vista="compra";
intenta(cargar)().then(()=>{if(!S.d)$("#vista").innerHTML=`<div class="vacio"><h2>No hay conexión con casa</h2><button class="btn ppal" id="otra">Reintentar</button></div>`,$("#otra").onclick=()=>location.reload()});
