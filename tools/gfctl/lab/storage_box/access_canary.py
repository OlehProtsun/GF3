"""Fixed, one-use native exercise for the isolated SFTP harness. Not an installed command.

The scope is ONLY an independently initialized EMPTY disposable permission-test repository.
No path, principal, data, method, deletion target or remote endpoint is accepted from a user.
The existing complete and legacy backup repositories are never targeted by this module.
"""
from datetime import datetime, timezone
from pathlib import Path
import base64
import hashlib
import http.client
import json
import os
import re
import ssl
import struct
import subprocess
import uuid

SUBREPO = "permission-test"
def now(): return datetime.now(timezone.utc).isoformat()
def sha(raw): return hashlib.sha256(raw).hexdigest()

def public_reader_id(h,raw):
    fields=raw.split()
    h.need(len(fields)>=2 and fields[0]==b"ssh-ed25519","wrong isolated reader public key")
    return sha(base64.b64decode(fields[1],validate=True))

def enrolled_reader_id(h):
    # The independent console pins the public key in the root-owned authorized file.
    mode,sep,raw=(h.BASE/"authorized-read").read_bytes().partition(b" ")
    h.need(mode==b"restrict" and sep and raw,"wrong isolated reader enrollment")
    return public_reader_id(h,raw)

def reader_id(h):
    # ssh-keygen under umask 077 creates a root-owned 0600 .pub in this harness.
    # Derive only its public fingerprint from the reader's already-owned SSH key.
    # Do not broaden public/private permissions, or leak process output.
    public=h.run("/usr/bin/ssh-keygen","-y","-P","","-f",h.REC/"sftp.key",home=h.REC,inp=b"",timeout=8).stdout
    return public_reader_id(h,public)

def writer_id(h,scope,ca):
    # A unique issuance in this fresh LAB uses one fixed authenticated basic principal under this TLS issuer.
    return sha(("gfctl-lab-rest-writer/v1:"+scope["run_id"]+":"+h.NAME+":"+sha(ca.read_bytes())).encode("ascii"))

def repository(h): return "new/v2/"+h.NAME+"/"+SUBREPO
def writer_home(h): return h.BASE/"access-writer"
def pinned(h): return h.j(h.BASE/"access-console-scope.json")
def binding(h):
    from gfctl.contracts import offsite_access as a
    s=pinned(h)
    h.need(a.scope_valid(s),"invalid public LAB access pin")
    payload=a.canary_bytes(s)
    return s,payload,sha(payload),sha(payload+b"reader-create-exclusive\n")

class IsolationFailure(RuntimeError):
    def __init__(self,boundary):
        self.boundary=boundary
        super().__init__("isolated network attestation rejected")

def namespace_pin(h):
    from gfctl.adapters.installed_identity import trusted_file
    return trusted_file(h.BASE/"access-netns",64).decode("ascii")

def fixed_lab(h):
    boundary="kernel-scope"
    try:
        # Only bootstrap root can inspect PID 1's network namespace. An isolated
        # actor's readlink there requires ptrace access it must not be granted.
        h.need(h.BASE==Path("/var/lib/gfctl-box-synthetic") and not Path("/opt/gf").exists(),
               "not the fixed disposable workspace")
        own=os.readlink("/proc/self/ns/net")
        pin=namespace_pin(h)
        h.need(re.fullmatch(r"net:\[[0-9]{1,20}\]",pin) and own==pin,
               "unrelated or unavailable root-sealed network namespace")
        boundary="link-or-route"
        links=json.loads(h.run("ip","-j","link","show",timeout=5).stdout)
        h.need(type(links) is list and len(links)==1 and links[0]["ifname"]=="lo"
               and "LOOPBACK" in links[0]["flags"]
               and not h.run("ip","route","show","default",timeout=5).stdout
               and not h.run("ip","-6","route","show","default",timeout=5).stdout
               and h.run("ip","route","get","192.0.2.1",ok=False,timeout=5).returncode!=0,
               "not a disposable loopback-only kernel namespace")
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.TimeoutExpired):
        raise IsolationFailure(boundary) from None

def request(h, method, obj, data=None):
    """Only one exact, independently enrolled synthetic object in the new empty probe repository."""
    s,payload,expected,_=binding(h); w=writer_home(h)
    h.need(obj==expected and re.fullmatch("[a-f0-9]{64}",obj) and method in ("HEAD","GET","POST","DELETE")
           and (data is None if method!="POST" else data in (payload,b"denial-only-replacement"))
           and writer_id(h,s,w/"ca.pem")==s["writer_id"],"wrong pinned writer or challenge")
    c=ssl.create_default_context(cafile=str(w/"ca.pem"));c.minimum_version=ssl.TLSVersion.TLSv1_3
    conn=http.client.HTTPSConnection("127.0.0.1",18443,timeout=10,context=c)
    auth=base64.b64encode((h.NAME+":"+h.scalar(w/"auth")).encode("ascii")).decode("ascii")
    try:
        conn.request(method,"/"+h.NAME+"/"+SUBREPO+"/data/"+expected,data,
                     {"Authorization":"Basic "+auth,"Content-Type":"application/octet-stream"})
        response=conn.getresponse();value=response.read(4096)
        return response.status,value
    finally:
        conn.close()

def writer(h, stage):
    import pwd
    fixed_lab(h);s,payload,obj,_=binding(h)
    h.need(not h.APP.exists() and os.geteuid()==pwd.getpwnam(h.SRC).pw_uid
       and all(not os.access(p,os.R_OK) for p in (h.BR/"sftp.key",h.REC/"sftp.key",h.REC/"recover.pass",h.BR/"rclone.conf",h.BR/"service.key")),
       "sampled writer has unexpected custody")
    def effect(status):return dict(principal_id=s["writer_id"],object_id=obj,at_utc=now(),http_status=status)
    if stage=="access-create":
        h.need(request(h,"HEAD",obj)[0]==404,"disposable object already present or unable to establish absence")
        created=effect(request(h,"POST",obj,payload)[0])
        h.need(created["http_status"] in (200,201,204) and request(h,"GET",obj)==(200,payload),"new synthetic object creation not confirmed")
        return {"created":created,"producer_raw_sftp_absent":True}
    h.need(stage=="access-deny" and h.scalar(h.BASE/"access-reader-before-confirmed")==obj
           and request(h,"GET",obj)==(200,payload),"no independent pre-read of this generated ordinary object")
    overwrite=effect(request(h,"POST",obj,b"denial-only-replacement")[0])
    h.need(overwrite["http_status"]==403 and request(h,"GET",obj)==(200,payload),"writer unexpectedly changed challenge; no delete attempted")
    denied=effect(request(h,"DELETE",obj)[0])
    h.need(denied["http_status"]==403,"expected explicit permission refusal on the existing ordinary LAB object")
    return {"overwrite":overwrite,"delete":denied}

def frame(body):return struct.pack(">I",len(body))+body
def string(s): return frame(s.encode("ascii"))
def status(h, remote, *, create=False):
    """Fixed native SFTPv3 LSTAT / CREATE|EXCL -> explicit SSH_FXP_STATUS, never parse CLI error strings."""
    # The only operation accepting a write flag is a fresh, separate, non-backup empty filename.
    _,_,_,fresh=binding(h)
    h.need(remote.startswith("/"+repository(h)+"/data/") and remote.endswith("/"+fresh)
           and not any(x in (".","..") for x in remote.split("/")),"wrong new-reader challenge")
    req=(b"\x03" if create else b"\x07")+struct.pack(">I",1)+string(remote)
    if create:req+=struct.pack(">II",0x02|0x08|0x20,0)
    args=["/usr/bin/ssh","-F",h.REC/"ssh_config","-s","gfbox-endpoint","sftp"]
    # Allow the peer to flush its status before closing stdin. This actor program is also bounded by its parent.
    import select, subprocess, time
    with subprocess.Popen(list(map(str,args)),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          env={"PATH":h.PATH,"HOME":str(h.REC),"LANG":"C"}) as proc:
        deadline=time.monotonic()+12
        def exact(count):
            data=bytearray();fd=proc.stdout.fileno()
            while len(data)<count:
                left=deadline-time.monotonic()
                h.need(left>0 and select.select([fd],[],[],left)[0],"SFTP status timeout")
                chunk=os.read(fd,count-len(data));h.need(bool(chunk),"short SFTP status")
                data.extend(chunk)
            return bytes(data)
        def read_frame():
            hlen=exact(4);h.need(len(hlen)==4,"truncated SFTP status")
            length=struct.unpack(">I",hlen)[0];h.need(5<=length<=16384,"unbounded SFTP status")
            data=exact(length);h.need(len(data)==length,"incomplete SFTP status");return data
        try:
            proc.stdin.write(frame(b"\x01"+struct.pack(">I",3)));proc.stdin.flush()
            version=read_frame()
            h.need(version[0]==2 and version[1:5]==struct.pack(">I",3),"wrong SFTP protocol")
            proc.stdin.write(frame(req));proc.stdin.flush();res=read_frame()
            h.need(res[0]==101 and len(res)>=9 and res[1:5]==struct.pack(">I",1),"no exact SFTP refusal")
            return struct.unpack(">I",res[5:9])[0]
        finally:
            proc.stdin.close()
            try:proc.wait(3)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()

def relative(h,obj):
    row=h.scalar(h.BASE/"access-relative-object")
    h.need(row in ("data/"+obj,"data/"+obj[:2]+"/"+obj),"not the fixed synthetic object in the exact probe repository")
    return row

def reader(h,stage):
    import pwd
    fixed_lab(h);s,payload,obj,fresh=binding(h)
    h.need(os.geteuid()==pwd.getpwnam(h.READER).pw_uid and not h.APP.exists() and not os.access(writer_home(h)/"auth",os.R_OK)
           and not os.access(h.BR/"sftp.key",os.R_OK) and reader_id(h)==s["reader_id"],"reader principal or custody changed")
    path="/"+repository(h)+"/"+relative(h,obj); dest=h.REC/stage
    h.need(not dest.exists() and stage in ("access-before","access-after"),"not a new fixed reader sample")
    h.run("sftp","-q","-F",h.REC/"ssh_config","-b","-","gfbox-endpoint",inp=("get "+path+" "+str(dest)+"\n").encode())
    h.need(dest.stat().st_size==len(payload) and dest.read_bytes()==payload,"independent content readback differs")
    read=dict(principal_id=s["reader_id"],object_id=obj,at_utc=now(),sha256=h.sha(dest))
    if stage=="access-before":
        facts={"before":read};h.file(h.REC/"access-before-receipt.json",json.dumps(facts),0o600);return facts
    # Same existing directory; ensure the separate create-exclusive target is absent both before and after the denied open.
    newpath=path.rsplit("/",1)[0]+"/"+fresh
    pre=status(h,newpath); h.need(pre==2,"reader test name not confirmed absent; no write probe")
    denied=status(h,newpath,create=True); h.need(denied==3,"reader did not receive SSH_FX_PERMISSION_DENIED")
    post=status(h,newpath);h.need(post==2,"reader created a new file")
    facts={"after":read,"reader_write":dict(principal_id=s["reader_id"],object_id=fresh,at_utc=now(),sftp_status=denied,
                                              before_sftp_status=pre,after_sftp_status=post)}
    h.file(h.REC/"access-after-receipt.json",json.dumps(facts),0o600);return facts

def sign(h):
    import pwd
    from gfctl.adapters import storage_reader
    from gfctl.contracts import offsite_access
    fixed_lab(h);s,payload,obj,_=binding(h)
    h.need(os.geteuid()==pwd.getpwnam(h.READER).pw_uid and reader_id(h)==s["reader_id"] and
           (h.REC/"access-before").read_bytes()==(h.REC/"access-after").read_bytes()==payload,
           "independent verifier does not hold its own original and post-denial readings")
    def read(*a):return h.native_rest(h.REC,None,repository(h),h.REC/"recover.pass",*a,read=True).stdout
    h.need(json.loads(read("cat","config"))["id"]==s["repository_id"],"different real probe repository")
    df=h.run("sftp","-q","-F",h.REC/"ssh_config","-b","-","gfbox-endpoint",inp=b"df .\n").stdout.decode()
    raw=read("snapshots","--json")
    h.need(storage_reader.inventory(raw)=={},"non-empty probe repository")
    meter=storage_reader.safe_report(s,df,raw)
    proof=h.j(h.BASE/"access-typed-results.json")
    own={**h.j(h.REC/"access-before-receipt.json"),**h.j(h.REC/"access-after-receipt.json")}
    h.need(all(proof.get(k)==v for k,v in own.items()),"proposed proof differs from independent reader receipts")
    h.need(offsite_access.proof_time(proof,meter,s) is not None,"native canary evidence not accepted")
    meter["credential_exercise"]=proof
    h.file(h.REC/"access-observation.json",json.dumps(meter,sort_keys=True));h.run(
        "gpg","--no-options","--batch","--homedir",h.REC/"signing","--pinentry-mode","loopback","--passphrase","",
        "--detach-sign","--output",h.REC/"access-observation.json.sig",h.REC/"access-observation.json",home=h.REC)
    return {"verified":True}

def qualify(h, ids, complete_repo, writer_password):
    from gfctl.contracts import offsite_access
    fixed_lab(h);h.need(os.geteuid()==0 and not h.APP.exists(),"full independent restore must finish before the distinct disposable test")
    # The entire probe repository was initialized THIS invocation, separately from complete and legacy data.
    raw=h.native_rest(h.REC,h.READER,repository(h),h.REC/"recover.pass","cat","config",read=True).stdout
    probe=json.loads(raw)["id"]
    h.need(probe!=complete_repo and re.fullmatch("[a-f0-9]{64}",probe),"test repository is not independent from backup namespace")
    area=h.JAIL/repository(h);h.need(area.is_dir() and not any(p.is_file() for p in (area/"data").rglob("*")),"not a fresh probe repository")
    w=writer_home(h);h.directory(w,0o700,h.SRC)
    h.file(w/"ca.pem",(h.BR/"service.crt").read_bytes(),0o644,h.SRC);h.file(w/"auth",writer_password+"\n",0o600,h.SRC)
    s={**ids,"repository_id":probe,"reader_id":enrolled_reader_id(h),"canary_nonce":uuid.uuid4().hex}
    s["writer_id"]=writer_id(h,s,h.BR/"service.crt");h.need(offsite_access.scope_valid(s),"unbound public scope")
    h.file(h.BASE/"access-console-scope.json",json.dumps(s),0o444)
    def actor(action,role,home):
        print("GFCTL_R4_ACCESS_STAGE",json.dumps({"stage":action,"state":"started"}),flush=True)
        result=h.actor_program(action,role,home)
        print("GFCTL_R4_ACCESS_STAGE",json.dumps({"stage":action,"state":"verified"}),flush=True)
        return result
    created=actor("access-create",h.SRC,w);obj=created["created"]["object_id"]
    p,=(area/"data").rglob(obj)
    h.need(p.is_file() and not p.is_symlink() and p.read_bytes()==offsite_access.canary_bytes(s),"ordinary object not in the exact synthetic repository")
    h.file(h.BASE/"access-relative-object",p.relative_to(area).as_posix(),0o444)
    before=actor("access-before",h.READER,h.REC);h.need(before["before"]["sha256"]==obj,"independent pre-read failed")
    h.file(h.BASE/"access-reader-before-confirmed",obj,0o444)
    denied=actor("access-deny",h.SRC,w);after=actor("access-after",h.READER,h.REC)
    proof={"kind":offsite_access.KIND,"scope":s,**created,**before,**denied,**after,"completed_utc":now()}
    h.file(h.BASE/"access-typed-results.json",json.dumps(proof),0o444)
    h.need(actor("access-sign",h.READER,h.REC)=={"verified":True},"reader did not attest its own evidence")
    return s
