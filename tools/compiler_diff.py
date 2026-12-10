"""Diff our compiler against the test kit's intended compilations.

    PYTHONPATH=src python tools/compiler_diff.py [nights dir or files]
"""
import glob, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
from nightwatch.rule_compiler import CompilationError, compile_rule  # noqa: E402

KIT = os.path.join(HERE, "..", "test_kit", "nights")


def canon(c):
    if isinstance(c, dict):
        out = {k: canon(v) for k, v in c.items()}
        if isinstance(out.get("fact"), str) and out["fact"].startswith("x."):
            out["fact"] = "x.<undefined>"  # every undefined fact reads missing
        return out
    if isinstance(c, list):
        return [canon(x) for x in c]
    return c


def main(paths):
    files = []
    for p in paths or [KIT]:
        files += sorted(glob.glob(os.path.join(p, "*.json"))) if os.path.isdir(p) else [p]
    ok = total = 0
    seen = set()
    for f in files:
        night = json.load(open(f, encoding="utf-8"))
        for d in night["deliveries"]:
            ev = d.get("event") or {}
            rs = (ev.get("config") or {}).get("rules") if ev.get("type") == "SESSION_START" else ev.get("rules")
            if not isinstance(rs, dict):
                continue
            exp = {r["id"]: r for r in night.get("compiled", {}).get(rs["version"], [])}
            for rule in rs["rules"]:
                if (rule["id"], rule["text"]) in seen or rule["id"] not in exp:
                    continue
                seen.add((rule["id"], rule["text"]))
                total += 1
                e = exp[rule["id"]]
                try:
                    c = compile_rule(rule)
                    got = {"when": c.when, "then": {"freeze": False, **c.then}, "stop": c.stop}
                except CompilationError as err:
                    got = {"error": str(err)}
                want = {"when": e["when"], "then": {"freeze": False, **e["then"]}, "stop": e["stop"]}
                if canon(got) == canon(want):
                    ok += 1
                else:
                    print(f"MISMATCH {os.path.basename(f)} {rule['id']}\n  text: {rule['text']}\n"
                          f"  got:  {json.dumps(got, ensure_ascii=False)}\n  want: {json.dumps(want, ensure_ascii=False)}")
    print(f"compiler: {ok}/{total} rule texts compile exactly as intended")
    return ok == total


if __name__ == "__main__":
    sys.exit(0 if main(sys.argv[1:]) else 1)
