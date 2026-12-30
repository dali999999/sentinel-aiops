"""Service frontend : page web + API d'entrée de la boutique."""
import os

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse

from sentinel_common import create_app
from sentinel_common.http import call, new_client

CATALOG_URL = os.getenv("CATALOG_URL", "http://catalog:8000")
ORDERS_URL = os.getenv("ORDERS_URL", "http://orders:8000")


async def shutdown() -> None:
    await http.aclose()


app = create_app(on_shutdown=shutdown)
# Créé après create_app() : l'instrumentation OpenTelemetry est alors active
http = new_client()


def relay(r) -> JSONResponse:
    """Renvoie la réponse du service appelé avec son code HTTP."""
    return JSONResponse(r.json(), status_code=r.status_code)


@app.get("/api/products")
async def products():
    return relay(await call(http, "GET", f"{CATALOG_URL}/products"))


@app.post("/api/orders")
async def place_order(request: Request):
    return relay(await call(http, "POST", f"{ORDERS_URL}/orders", json=await request.json()))


@app.get("/api/orders")
async def orders():
    return relay(await call(http, "GET", f"{ORDERS_URL}/orders"))


@app.get("/api/version")
async def version():
    """Version déployée (vient de l'étiquette du pod) : permet de suivre un déploiement ou un rollback."""
    s = app.state.settings
    return {"service": s.service_name, "version": s.service_version}


PAGE = """<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><title>Sentinel Shop</title>
<style>
 body{font-family:system-ui,sans-serif;max-width:760px;margin:2rem auto;padding:0 1rem;color:#222}
 table{width:100%;border-collapse:collapse}td,th{padding:.45rem;border-bottom:1px solid #ddd;text-align:left}
 button{padding:.3rem .8rem;cursor:pointer}#msg{margin:1rem 0;padding:.6rem;border-radius:6px;display:none}
 .ok{background:#e6f4ea}.ko{background:#fdecea}
</style></head><body>
<h1>Sentinel Shop</h1><p>Application de démonstration du projet Sentinel.</p>
<div id="msg"></div>
<p id="version" style="color:#888;font-size:.85rem"></p>
<table><thead><tr><th>Produit</th><th>Prix</th><th>Stock</th><th></th></tr></thead><tbody id="list"></tbody></table>
<script>
async function load(){
  const r = await fetch('/api/products'); const list = document.getElementById('list');
  if(!r.ok){ list.innerHTML = '<tr><td colspan=4>Catalogue indisponible ('+r.status+')</td></tr>'; return; }
  list.innerHTML = (await r.json()).map(p =>
    `<tr><td>${p.name}</td><td>${p.price.toFixed(2)} €</td><td>${p.stock}</td>
     <td><button onclick="buy(${p.id})">Commander</button></td></tr>`).join('');
}
async function buy(id){
  const t0 = performance.now();
  const r = await fetch('/api/orders',{method:'POST',headers:{'Content-Type':'application/json'},
                        body: JSON.stringify({product_id:id, qty:1})});
  const ms = Math.round(performance.now()-t0), body = await r.json().catch(()=>({}));
  const m = document.getElementById('msg'); m.style.display='block';
  m.className = r.ok ? 'ok' : 'ko';
  m.textContent = r.ok ? `Commande ${body.ref} payée (${ms} ms)` : `Échec ${r.status} : ${body.detail||body.status||''} (${ms} ms)`;
  load();
}
load();
fetch('/api/version').then(r => r.json()).then(v => {
  document.getElementById('version').textContent = 'Version déployée : ' + v.version;
}).catch(() => {});
</script></body></html>"""


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def index():
    return PAGE
