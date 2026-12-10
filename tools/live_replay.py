"""Run the official test kit against a service and watch it live in a browser.

    python tools/live_replay.py http://localhost:8000            # nights one after another
    python tools/live_replay.py http://localhost:8000 --parallel # all nights at once (load test)

Opens http://localhost:8765: one card per night, filling in as each delivery
is graded, with a feed of the latest deliveries and every failure in full.
The grading is the kit's own (replay.py), unchanged.
"""
from __future__ import annotations

import argparse
import asyncio
import glob
import importlib.util
import json
import os
import random
import string
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.join(HERE, "..", "test_kit")

spec = importlib.util.spec_from_file_location("replay", os.path.join(KIT, "replay.py"))
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)

STATE = {"base": "", "mode": "", "started": None, "finished": None, "health": "",
         "nights": {}, "feed": [], "failures": []}
LOCK = threading.Lock()

_orig_grade = replay.grade


def live_grade(d, status, body, first_answers, res, name, verbose):
    before = res["failed"]
    _orig_grade(d, status, body, first_answers, res, name, verbose)
    ok = res["failed"] == before
    ev = d.get("event") or {}
    item = {"night": name, "seq": ev.get("seq"), "type": ev.get("type", "RAW"),
            "status": status, "expected": d["status"], "ok": ok,
            "decision": (body or {}).get("decision") or (body or {}).get("error"),
            "kind": d.get("wave", "seq") + ("/dup" if d.get("dup_of") else ""),
            "note": d.get("note", ""), "t": time.time()}
    with LOCK:
        n = STATE["nights"][name]
        n["done"] += 1
        n["ok"] += ok
        n["facts_ok"], n["facts_total"] = res["facts_ok"], res["facts_total"]
        STATE["feed"].append(item)
        STATE["feed"] = STATE["feed"][-60:]
        if not ok:
            label, note, fails = res["fail_lines"][-1]
            STATE["failures"].append({**item, "fails": fails})


replay.grade = live_grade


async def run(base, files, parallel):
    tag = "".join(random.choice(string.ascii_lowercase) for _ in range(6))
    limits = replay.httpx.Limits(max_connections=200, max_keepalive_connections=50)
    async with replay.httpx.AsyncClient(timeout=10.0, limits=limits) as client:
        try:
            h = await client.get(base + "/health", timeout=95)
            STATE["health"] = f"{h.status_code} {h.text[:60]}"
        except Exception as ex:  # noqa: BLE001
            STATE["health"] = f"failed: {ex}"

        async def one(f):
            name = json.load(open(f, encoding="utf-8")).get("night", os.path.basename(f))
            with LOCK:
                STATE["nights"][name]["state"] = "running"
                STATE["nights"][name]["t0"] = time.time()
            _, res = await replay.run_night(client, base, f, tag, False)
            with LOCK:
                n = STATE["nights"][name]
                n["state"] = "done"
                n["t1"] = time.time()
                n["max_latency"] = round(res["max_latency"], 2)

        if parallel:
            await asyncio.gather(*(one(f) for f in files))
        else:
            for f in files:
                await one(f)
    STATE["finished"] = time.time()


PAGE = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Night Watch — live test run</title>
<style>
:root{--bg:#0f1115;--card:#171a21;--line:#262a33;--text:#e6e8ec;--dim:#8b919c;--ok:#3fb950;--bad:#f85149;--run:#d29922}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,Segoe UI,sans-serif;background:var(--bg);color:var(--text)}
header{padding:18px 24px;border-bottom:1px solid var(--line);display:flex;gap:28px;align-items:baseline;flex-wrap:wrap}
h1{font-size:18px;margin:0}.big{font-size:28px;font-weight:700;font-variant-numeric:tabular-nums}.dim{color:var(--dim)}
main{display:grid;grid-template-columns:2fr 1fr;gap:18px;padding:18px 24px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.card.done.allok{border-color:#2a5a35}.card.done.someBad{border-color:#6e2a28}.card.running{border-color:#6b5414}
.name{font-weight:600;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar{height:6px;background:#22262e;border-radius:3px;margin:8px 0 6px;overflow:hidden;display:flex}
.bar i{display:block;height:100%}.row{display:flex;justify-content:space-between;font-size:12px;font-variant-numeric:tabular-nums}
.pill{font-size:11px;padding:1px 7px;border-radius:9px;background:#22262e}
.ok{color:var(--ok)}.bad{color:var(--bad)}.run{color:var(--run)}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.06em;color:var(--dim);margin:0 0 8px}
#feed{font:12px/1.5 ui-monospace,Consolas,monospace;max-height:42vh;overflow:auto}
#feed div{display:flex;gap:8px;white-space:nowrap}#fails{font:12px/1.5 ui-monospace,Consolas,monospace;max-height:40vh;overflow:auto}
.fail{border-left:3px solid var(--bad);padding:4px 8px;margin-bottom:8px;background:#1d1416}
section{margin-bottom:18px}
</style></head><body>
<header><h1>Night Watch · live test-kit run</h1>
<div><div class="dim">target</div><div id="base"></div></div>
<div><div class="dim">deliveries passed</div><div class="big" id="tot">–</div></div>
<div><div class="dim">facts correct</div><div class="big" id="facts">–</div></div>
<div><div class="dim">elapsed</div><div class="big" id="el">–</div></div>
<div><div class="dim">status</div><div class="big" id="st">starting</div></div></header>
<main><div><section><h2>Nights</h2><div class="grid" id="nights"></div></section>
<section><h2>Failures</h2><div id="fails" class="dim">none yet</div></section></div>
<div><section><h2>Latest deliveries</h2><div id="feed"></div></section></div></main>
<script>
const esc=s=>String(s??'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
async function tick(){
 const s=await (await fetch('/state')).json();
 document.getElementById('base').textContent=s.base+'  ('+s.mode+')';
 let ok=0,done=0,tot=0,fo=0,ft=0,html='';
 for(const [name,n] of Object.entries(s.nights)){
  ok+=n.ok;done+=n.done;tot+=n.total;fo+=n.facts_ok;ft+=n.facts_total;
  const bad=n.done-n.ok, cls=n.state+(n.state==='done'?(bad?' someBad':' allok'):'');
  const okw=100*n.ok/n.total, badw=100*bad/n.total;
  const lbl=n.state==='done'?(bad?`<span class="bad">${bad} failed</span>`:'<span class="ok">all passed</span>'):(n.state==='running'?'<span class="run">running…</span>':'<span class="dim">queued</span>');
  html+=`<div class="card ${cls}"><div class="row"><span class="name">${esc(name)}</span>${lbl}</div>
   <div class="bar"><i style="width:${okw}%;background:var(--ok)"></i><i style="width:${badw}%;background:var(--bad)"></i></div>
   <div class="row dim"><span>${n.ok}/${n.total} passed</span><span>facts ${n.facts_ok}/${n.facts_total}</span></div>
   ${n.max_latency!=null?`<div class="row dim"><span>max latency</span><span>${n.max_latency}s</span></div>`:''}</div>`;
 }
 document.getElementById('nights').innerHTML=html;
 document.getElementById('tot').innerHTML=`<span class="${done&&ok===done?'ok':(done-ok?'bad':'')}">${ok}</span> / ${tot}`;
 document.getElementById('facts').textContent=`${fo} / ${ft}`;
 const end=s.finished||Date.now()/1000; document.getElementById('el').textContent=s.started?((end-s.started).toFixed(1)+'s'):'–';
 const st=document.getElementById('st');
 if(s.finished){st.innerHTML=(ok===tot)?'<span class="ok">ALL PASSED ✔</span>':`<span class="bad">${tot-ok} FAILED</span>`}else st.innerHTML='<span class="run">running…</span>';
 document.getElementById('feed').innerHTML=s.feed.slice().reverse().map(f=>`<div><span class="${f.ok?'ok':'bad'}">${f.ok?'PASS':'FAIL'}</span><span class="dim">${esc(f.night.slice(0,18))}</span><span>seq ${f.seq??'-'}</span><span>${esc(f.type)}</span><span class="dim">${esc(f.kind)}</span><span>${f.status??'ERR'} ${esc(f.decision)}</span></div>`).join('');
 const fl=document.getElementById('fails');
 if(s.failures.length){fl.classList.remove('dim');fl.innerHTML=s.failures.slice(-50).reverse().map(f=>`<div class="fail"><b>${esc(f.night)} seq=${f.seq} ${esc(f.type)}</b> ${f.note?'<span class="dim">['+esc(f.note)+']</span>':''}<br>${f.fails.map(esc).join('<br>')}</div>`).join('')}
 else fl.innerHTML=s.finished?'<span class="ok">No failures.</span>':'none yet';
 if(!s.finished) setTimeout(tick,300); else setTimeout(tick,3000);
}
tick();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/state"):
            with LOCK:
                body = json.dumps(STATE, default=str).encode()
            ctype = "application/json"
        else:
            body, ctype = PAGE.encode("utf-8"), "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("content-type", ctype)
        self.send_header("cache-control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--parallel", action="store_true")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--linger", type=float, default=600, help="seconds to keep the page up after the run")
    a = ap.parse_args()

    files = [os.path.join(KIT, "Night_0.json")] + sorted(glob.glob(os.path.join(KIT, "nights", "*.json")))
    for f in files:
        night = json.load(open(f, encoding="utf-8"))
        STATE["nights"][night.get("night", os.path.basename(f))] = {
            "total": len(night["deliveries"]), "done": 0, "ok": 0, "facts_ok": 0, "facts_total": 0,
            "state": "queued", "max_latency": None}
    STATE["base"] = a.base.rstrip("/")
    STATE["mode"] = "parallel" if a.parallel else "sequential"

    server = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://localhost:{a.port}"
    print(f"live dashboard: {url}", flush=True)
    if not a.no_browser:
        webbrowser.open(url)
    time.sleep(1.5)

    STATE["started"] = time.time()
    asyncio.run(run(STATE["base"], files, a.parallel))

    tot = sum(n["total"] for n in STATE["nights"].values())
    ok = sum(n["ok"] for n in STATE["nights"].values())
    fo = sum(n["facts_ok"] for n in STATE["nights"].values())
    ft = sum(n["facts_total"] for n in STATE["nights"].values())
    print(f"TOTAL deliveries passed {ok}/{tot}   facts {fo}/{ft}   "
          f"wall {STATE['finished'] - STATE['started']:.1f}s", flush=True)
    for f in STATE["failures"][:20]:
        print("FAIL", f["night"], f["seq"], f["type"], "|", "; ".join(f["fails"][:3]), flush=True)
    time.sleep(a.linger)


if __name__ == "__main__":
    main()
