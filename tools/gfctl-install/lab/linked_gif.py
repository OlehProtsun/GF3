"""Exercise one *synthetic* stored GIF through the actual GF3 manager API; never emit credentials."""
import hashlib,json,re,sqlite3,subprocess,sys,uuid
from pathlib import Path
M=Path("/run/gf3-evening-media")
def check(name,source,fixture):
    if not re.fullmatch("gf3-(?:gf3-app-1|restored-[0-9a-f]{8})",name):raise ValueError("unapproved fixture container")
    with sqlite3.connect(source.as_uri()+"?mode=ro&immutable=1",uri=True) as db:
        rows=db.execute("select id,gif_attachment_json from communication_message where gif_attachment_json is not null").fetchall()
    if len(rows)!=1:raise ValueError("expected one referenced synthetic message")
    mid,attr=rows[0];attrs={k.lower():v for k,v in json.loads(attr).items()};gid=uuid.UUID(attrs["key"])
    if not (type(mid) is int and mid>0 and gid.hex=="aabbccddeeff00112233445566778899" and attrs["size"]==42):raise ValueError("unexpected synthetic reference")
    def use(method,path,body=None,token=None):
        config='url = "http://127.0.0.1:8080'+path+'"\nrequest = "'+method+'"\nheader = "Content-Type: application/json"\n'
        if token:
            if not re.fullmatch("[A-Za-z0-9._-]+",token):raise ValueError("invalid test session")
            config+='header = "Authorization: Bearer '+token+'"\n'
        if body:config+='data = '+json.dumps(json.dumps(body,separators=(",",":")))+'\n'
        p=subprocess.run(["docker","exec","-i",name,"curl","--noproxy","*","--silent","--fail","--max-time","8","--config","-"],
                         input=config.encode(),capture_output=True,timeout=12)
        if p.returncode!=0 or len(p.stdout)>1<<20:raise ValueError("synthetic application request failed")
        return p.stdout
    login=json.loads(use("POST","/api/auth/login",{"username":(M/"manager-name").read_text().strip(),"password":(M/"manager-password").read_text().strip()}))
    if login["session"]["isSystemManager"] is not False:raise ValueError("wrong synthetic account scope")
    mode=json.loads(use("POST","/api/auth/manager-mode",{"mode":"pc"},login["accessToken"]))
    if mode["session"]["workspaceMode"]!="pc":raise ValueError("wrong manager mode")
    token=mode["accessToken"];rows=json.loads(use("GET","/api/communications",token=token))
    if not any(row["id"]==mid and row.get("gif") and uuid.UUID(row["gif"]["key"])==gid for row in rows):raise ValueError("linked media absent from real API")
    b=use("GET",f"/api/communications/{mid}/gif/{gid}",token=token)
    if len(b)!=attrs["size"] or hashlib.sha256(b).hexdigest()!=fixture["original_gif_sha256"]:raise ValueError("actual linked GIF differs")
    return {"genuine_manager_authorized":True,"referenced_gif_via_api":True,"media_bytes":len(b)}
