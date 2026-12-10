"""
Replay test nights against your Night Watch service and grade the answers.

    pip install httpx
    python replay.py http://localhost:8000                      # all nights, one after another
    python replay.py http://localhost:8000 --parallel           # all nights at the same time (load test)
    python replay.py https://you.onrender.com nights/N08*.json  # some nights
    python replay.py http://localhost:8000 --verbose            # print every failing field

Each run adds a fresh suffix to every session_id, so you can rerun without restarting the server.
"""
import argparse, asyncio, glob, json, os, random, string, sys, time
from collections import defaultdict

import httpx

FIELDS = ["decision", "reason_codes", "matched_rules", "actions", "balance_after"]


def tagged(ev, tag):
    if ev is None:
        return None
    e = dict(ev)
    if isinstance(e.get("session_id"), str):
        e["session_id"] = e["session_id"] + "-" + tag
    return e


async def post(client, base, d, tag):
    t0 = time.perf_counter()
    try:
        if d.get("raw") is not None:
            r = await client.post(base + "/decide", content=d["raw"].encode(), headers={"content-type": "application/json"})
        else:
            r = await client.post(base + "/decide", json=tagged(d["event"], tag))
        dt = time.perf_counter() - t0
        try:
            body = r.json()
        except Exception:
            body = {"_non_json": r.text[:200]}
        return r.status_code, body, dt
    except Exception as ex:
        return None, {"_exception": repr(ex)}, time.perf_counter() - t0


def grade(d, status, body, first_answers, res, name, verbose):
    exp, est = d["body"], d["status"]
    seq = (d.get("event") or {}).get("seq")
    label = f"{name} seq={seq} {(d.get('event') or {}).get('type', 'RAW')}"
    fails = []
    if status != est:
        fails.append(f"status {status} != {est}  body={json.dumps(body)[:160]}")
    elif est != 200:
        if body.get("error") != exp.get("error"):
            fails.append(f"error {body.get('error')} != {exp.get('error')}")
    else:
        for f in FIELDS:
            if d.get("ambiguous") and f in ("decision", "reason_codes", "matched_rules", "actions"):
                continue
            if f == "balance_after" and f not in exp:
                if body.get(f) is not None:
                    fails.append("balance_after should be omitted/null on non-money events")
                continue
            if body.get(f) != exp.get(f):
                fails.append(f"{f}: got {body.get(f)!r} expected {exp.get(f)!r}")
        ef = exp.get("facts")
        if ef:
            af = body.get("facts") or {}
            for k, v in ef.items():
                res["facts_total"] += 1
                if k not in af or af[k] != v or type(af[k]) != type(v):
                    fails.append(f"facts[{k}]: got {af.get(k, '<absent>')!r} expected {v!r}")
                else:
                    res["facts_ok"] += 1
        if d.get("dup_of") is not None and seq in first_answers:
            mine = {k: v for k, v in first_answers[seq].items() if k != "explanation"}
            now = {k: v for k, v in body.items() if k != "explanation"}
            if mine != now:
                fails.append("duplicate did not repeat YOUR first answer exactly")
        if seq is not None and seq not in first_answers and d.get("dup_of") is None:
            first_answers[seq] = body
    res["total"] += 1
    cat = d.get("wave", "seq") + ("/dup" if d.get("dup_of") else "") + ("/error" if est != 200 else "")
    res["by_cat"][cat][1] += 1
    if fails:
        res["failed"] += 1
        res["fail_lines"].append((label, d.get("note", ""), fails))
    else:
        res["by_cat"][cat][0] += 1


async def run_night(client, base, path, tag, verbose):
    night = json.load(open(path, encoding="utf-8"))
    name = night.get("night", os.path.basename(path))
    res = {"total": 0, "failed": 0, "facts_ok": 0, "facts_total": 0, "slow": 0, "max_latency": 0.0,
           "by_cat": defaultdict(lambda: [0, 0]), "fail_lines": []}
    first = {}
    dels = night["deliveries"]
    i = 0
    while i < len(dels):
        d = dels[i]
        wave = d.get("wave", "seq")
        if wave in ("ooo", "burst"):
            blk = d.get("block", 0)
            group = []
            while i < len(dels) and dels[i].get("wave") == wave and dels[i].get("block", 0) == blk:
                group.append(dels[i]); i += 1

            async def fire(k, dd):
                await asyncio.sleep(k * (0.05 if wave == "ooo" else random.uniform(0, 0.01)))
                return await post(client, base, dd, tag)
            outs = await asyncio.gather(*(fire(k, dd) for k, dd in enumerate(group)))
            for dd, (st, body, dt) in sorted(zip(group, outs), key=lambda x: (x[0].get("dup_of") is not None)):
                res["max_latency"] = max(res["max_latency"], dt)
                res["slow"] += dt > 8
                grade(dd, st, body, first, res, name, verbose)
            continue
        if wave == "late":
            await asyncio.sleep(d.get("delay_ms", 4500) / 1000)
        st, body, dt = await post(client, base, d, tag)
        res["max_latency"] = max(res["max_latency"], dt)
        res["slow"] += dt > 8
        grade(d, st, body, first, res, name, verbose)
        i += 1
    return name, res


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("files", nargs="*")
    ap.add_argument("--parallel", action="store_true", help="run all nights concurrently (load test)")
    ap.add_argument("--verbose", "-v", action="store_true")
    a = ap.parse_args()
    here = os.path.dirname(os.path.abspath(__file__))
    files = a.files or sorted(glob.glob(os.path.join(here, "nights", "*.json")))
    if not a.files and os.path.exists(os.path.join(here, "Night_0.json")):
        files = [os.path.join(here, "Night_0.json")] + files
    base = a.base.rstrip("/")
    tag = "".join(random.choice(string.ascii_lowercase) for _ in range(6))
    limits = httpx.Limits(max_connections=200, max_keepalive_connections=50)
    async with httpx.AsyncClient(timeout=10.0, limits=limits) as client:
        try:
            t0 = time.perf_counter()
            h = await client.get(base + "/health", timeout=95)
            print(f"/health -> {h.status_code} {h.text[:60]}  ({time.perf_counter() - t0:.1f}s)")
        except Exception as ex:
            print("/health failed:", ex)
        t0 = time.perf_counter()
        if a.parallel:
            results = await asyncio.gather(*(run_night(client, base, f, tag, a.verbose) for f in files))
        else:
            results = [await run_night(client, base, f, tag, a.verbose) for f in files]
        wall = time.perf_counter() - t0
    gt = gf = fo = ft = 0
    cats = defaultdict(lambda: [0, 0])
    print(f"\n{'night':36s} {'pass':>9s}  facts      max-latency")
    for name, r in results:
        gt += r["total"]; gf += r["failed"]; fo += r["facts_ok"]; ft += r["facts_total"]
        for k, (ok, n) in r["by_cat"].items():
            cats[k][0] += ok; cats[k][1] += n
        print(f"{name:36s} {r['total'] - r['failed']:4d}/{r['total']:<4d}  {r['facts_ok']:4d}/{r['facts_total']:<4d}  "
              f"{r['max_latency']:.2f}s{'  SLOW(>8s)=' + str(r['slow']) if r['slow'] else ''}")
    print("\nby delivery kind:", ", ".join(f"{k}: {ok}/{n}" for k, (ok, n) in sorted(cats.items())))
    print(f"TOTAL deliveries passed {gt - gf}/{gt}   facts {fo}/{ft}   wall time {wall:.1f}s")
    shown = 0
    for name, r in results:
        for label, note, fails in r["fail_lines"]:
            if not a.verbose and shown >= 40:
                break
            shown += 1
            print(f"\nFAIL {label}" + (f"  [{note}]" if note else ""))
            for f in (fails if a.verbose else fails[:4]):
                print("   ", f)
    if not a.verbose and gf > shown:
        print(f"\n... {gf - shown} more failing deliveries (use --verbose)")
    sys.exit(0 if gf == 0 else 1)


if __name__ == "__main__":
    asyncio.run(main())
