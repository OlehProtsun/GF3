import json
from pathlib import Path

if Path("/run/gfctl-r4-postboot-proof/fail").exists():
    print("GF3 guard: fixture-private-string 192.0.2.41",flush=True)
    raise SystemExit(23)
print(json.dumps({"outcome":"completed","last_run_id":"f"*32,"reloaded":False,"last_error":None,
    "blocked":17,"allowed":1,"auto":2,"manual":1,"events":29,"malformed":0,"auto_bans":0,
    "sources":{name:{"age_seconds":150,"active":n,"stale":False,"last_error":None}
               for name,n in (("spamhaus-v4",7),("spamhaus-v6",2),("blocklist-strongips",5))}}),flush=True)
