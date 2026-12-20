"""Disposable, real HTTP / SQLite media-dismissal contract. No production URL input.

Build first: dotnet publish GF3.WebApi/WebApi.csproj -c Release -p:SkipFrontendBuild=true -o GF3.Tests/TestResults/e2e-web
Run: python -B scripts/agent/check_media_http_contract.py
"""
from contextlib import closing
import datetime
import hashlib
import http.client as http_client
import json
import os
from pathlib import Path
import queue
import re
import secrets
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
import uuid
import zlib

ROOT = Path(__file__).resolve().parents[2]
DLL = ROOT / "GF3.Tests/TestResults/e2e-web/WebApi.dll"
GIF = bytes.fromhex("47494638396101000100800000000000FFFFFF2C00000000010001000002024401002C00000000010001000002024401003B")

NORMALIZED_GIF = GIF[:19] + bytes.fromhex("21FF0B4E45545343415045322E300301000000") + GIF[19:]

def require(value, message):
    if not value:
        raise RuntimeError(message)

def pixel():
    def chunk(name, b):
        return struct.pack(">I",len(b))+name+b+struct.pack(">I",zlib.crc32(name+b) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR",struct.pack(">IIBBBBB",1,1,8,2,0,0,0)) +
            chunk(b"IDAT",zlib.compress(b"\x00\x24\x83\x90")) + chunk(b"IEND",b""))

def multipart(fields, files):
    boundary = "GF3"+secrets.token_hex(18)
    lines = []
    for key, value in fields.items():
        lines.extend([f"--{boundary}".encode(), f'Content-Disposition: form-data; name="{key}"'.encode(),
                      b"", str(value).encode()])
    for key, (filename, mime, body) in files.items():
        lines.extend([f"--{boundary}".encode(),f'Content-Disposition: form-data; name="{key}"; filename="{filename}"'.encode(),
                      f"Content-Type: {mime}".encode(),b"",body])
    lines.extend([f"--{boundary}--".encode(),b""])
    return b"\r\n".join(lines), "multipart/form-data; boundary=" + boundary

def run():
    require(DLL.is_file(),"Build the exact checkout first; no fallback to another binary")
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="gf3-browser-media-http-") as d:
        folder = Path(d).resolve(strict=True)
        require(folder.parent == Path(tempfile.gettempdir()).resolve(strict=True), "Unexpected fixture root")
        db = folder/"fixture.sqlite"
        instance = secrets.token_hex(16)
        keeper = {"PATH","SYSTEMROOT","WINDIR","TEMP","TMP","TMPDIR","HOME","USERPROFILE","LOCALAPPDATA","APPDATA",
                  "DOTNET_ROOT","DOTNET_ROOT_X64","LANG","LC_ALL"}
        env = {k:v for k,v in os.environ.items() if k.upper() in keeper}
        password = "".join(secrets.choice("0123456789") for _ in range(6))
        env.update({"ASPNETCORE_ENVIRONMENT":"Testing","DOTNET_ENVIRONMENT":"Testing","GF3_E2E_DIRECTORY":str(folder),
            "GF3_E2E_INSTANCE":instance,"ConnectionStrings__Default":"Data Source="+str(db),
            "GF3_BOOTSTRAP_MANAGER_PASSWORD":password,"Jwt__SigningKey":secrets.token_hex(48),"Push__Enabled":"false",
            "Logging__LogLevel__Default":"Warning","Logging__LogLevel__Microsoft.Hosting.Lifetime":"Information"})
        child = subprocess.Popen(["dotnet",str(DLL),"--gf3-e2e"],cwd=DLL.parent,env=env,stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,errors="replace",
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        port_line = queue.Queue()
        def listen():
            for line in child.stdout:
                m = re.search(r"Now listening on: http://127\.0\.0\.1:(\d+)",line)
                if m:
                    port_line.put(int(m[1]))
            port_line.put(None)
        thread = threading.Thread(target=listen,daemon=True);thread.start()
        try:
            port = port_line.get(timeout=70)
            require(type(port) is int and 0 < port < 65536,"The isolated API did not listen on its loopback socket")
            calls = []
            def http(method,path,token=None,body=None,ct=None,ok=(200,),headers=None):
                require(path.startswith("/api/") and "://" not in path, "Only relative GF3 API paths are valid")
                h = {"Accept":"application/json","Cache-Control":"no-store",**(headers or {})}
                if token: h["Authorization"]="Bearer "+token
                if isinstance(body,dict): body=json.dumps(body).encode();ct="application/json"
                if ct:h["Content-Type"]=ct
                client = http_client.HTTPConnection("127.0.0.1",port,timeout=10)
                try:
                    client.request(method,path,body=body,headers=h)
                    response=client.getresponse();data=response.read(2_000_001)
                    require(response.status in ok and len(data)<=2_000_000,f"{method} {path}: HTTP {response.status}")
                    calls.append((method,path,response.status))
                    return data,response.getheader("Content-Type","")
                finally: client.close()
            def obj(*args,**kw):
                data,_ = http(*args,**kw)
                return json.loads(data)
            attested=obj("GET","/api/e2e-isolation",headers={"X-GF3-E2E-Instance":instance})
            require(Path(attested["databasePath"]).resolve(strict=True)==db.resolve(strict=True) and db.parent==folder,
                    "Do not touch unverified databases")
            m=obj("POST","/api/auth/login",body={"username":"manager","password":password})["accessToken"]
            m=obj("POST","/api/auth/manager-mode",m,{"mode":"pc"})["accessToken"]
            def account(label):
                uname="media."+label+"."+secrets.token_hex(4)
                pin="".join(secrets.choice("0123456789") for _ in range(6))
                emp=obj("POST","/api/employees",m,{"firstName":"Fixture","lastName":label,"email":uname+"@example.invalid",
                    "phone":"555-0100","username":uname,"password":pin},ok=(200,201))
                auth=obj("POST","/api/auth/login",body={"username":uname,"password":pin})["accessToken"]
                return emp["id"],auth
            emp, token=account("one"); other, token2=account("two")
            now=lambda:datetime.datetime.now(datetime.timezone.utc)
            active_until=now()+datetime.timedelta(hours=2)
            blocks=[{"id":str(uuid.uuid4()),"type":t} for t in ("photo","text","gif")]
            blocks[1]["text"]="Synthetic ordered content"
            body,ct=multipart({"Title":"Synthetic ordered media","Blocks":json.dumps(blocks),
                               "VisibleFromUtc":(now()-datetime.timedelta(minutes=1)).isoformat(),"DeadlineAtUtc":active_until.isoformat()},
                              {"Block-"+blocks[0]["id"]:("pixel.png","image/png",pixel()),
                               "Block-"+blocks[2]["id"]:("pixel.gif","image/gif",GIF)})
            created=obj("POST","/api/communications/with-gif",m,body,ct,ok=(200,201))
            cid=created["id"]
            def pending(t):
                return {x["id"]:x for x in obj("GET","/api/communications/pending",t)}
            view=pending(token)[cid]; require([b["type"] for b in view["blocks"]]==["photo","text","gif"],"Lost media order")
            require(view["blocks"][1]["text"]==blocks[1]["text"],"Lost text")
            for n,kind in ((0,"photo"),(2,"gif")):
                key=view["blocks"][n]["media"]["key"]
                payload,mime=http("GET",f"/api/communications/{cid}/{kind}/{key}",token)
                if kind=="photo": require(mime.startswith("image/webp") and payload[8:12]==b"WEBP","Photo was not normalized")
                else: require(mime.startswith("image/gif") and payload==NORMALIZED_GIF,"GIF bytes changed")
            def rows():
                with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=3)) as c:
                    c.execute("PRAGMA query_only=ON")
                    return c.execute("SELECT employee_id FROM employee_communication_dismissal WHERE communication_message_id=? ORDER BY employee_id",(cid,)).fetchall()
            require(rows()==[] and cid in pending(token2), "Invalid baseline")
            dismiss=f"/api/communications/{cid}/dismiss"
            http("POST",dismiss,token,ok=(204,))
            require(cid not in pending(token) and cid in pending(token2), "Dismissal did not persist for exactly one employee")
            require(rows()==[(emp,)] and other!=emp and sum(method=="POST" and path==dismiss for method,path,_ in calls)==1,
                    "Expected exactly one accepted POST and one persisted row")
            until=now()+datetime.timedelta(seconds=6)
            exp=obj("POST","/api/communications",m,{"title":"Expiry only","body":"Synthetic text","visibleFromUtc":
                   (now()-datetime.timedelta(minutes=1)).isoformat(),"deadlineAtUtc":until.isoformat()},ok=(200,201))["id"]
            require(exp in pending(token2),"Expiry control never visible")
            time.sleep(max(0,(until-now()).total_seconds())+0.25)
            require(exp not in pending(token2) and rows()==[(emp,)],"Expiry required an unrelated write")
            with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as c:
                c.execute("PRAGMA query_only=ON")
                require(c.execute("PRAGMA quick_check").fetchall()==[("ok",)],"Disposable fixture integrity check failed")
                migration=c.execute('SELECT MigrationId FROM "__EFMigrationsHistory" ORDER BY MigrationId DESC LIMIT 1').fetchone()[0]
            print(json.dumps({"synthetic":True,"entry":"Kestrel HTTP","database":"fresh SQLite","application_sha256":hashlib.sha256(DLL.read_bytes()).hexdigest(),
                "last_ef":migration,"authenticated_roles":["manager-pc","employee-1","employee-2"],"content_order":["photo","text","gif"],
                "gif_sha256":hashlib.sha256(NORMALIZED_GIF).hexdigest(),"dismiss_post_count":1,"dismiss_http_status":204,"persisted_rows":1,
                "fresh_reads_verified":True,"other_employee_remains_pending":True,"expiry_without_dismiss":True,"sqlite_quick_check":"ok",
                "duration_seconds":round(time.monotonic()-started,3)},sort_keys=True))
        finally:
            if child.poll() is None: child.terminate()
            try:child.wait(timeout=12)
            except subprocess.TimeoutExpired:child.kill();child.wait(timeout=5)
            thread.join(3)

if __name__=="__main__":
    run()
