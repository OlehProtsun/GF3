"""No GF3, no production data, no live endpoint. Characterize two local Docker bridges with identical pinned Nginx."""
import ipaddress,json,os,re,socket,subprocess,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import bridge_scope as b
IMG="nginx@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce"
NAME="gfctl-first.invalid";LABEL="org.gf3.disposable.first-network"
root=Path("/var/lib/gfctl-first-network-"+os.environ.get("GITHUB_RUN_ID","invalid"))
OWNED=False
def save(report): (root/"result.json").write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
def curl(host,scheme):
    port=443 if scheme=="https" else 80
    p=b.run("curl","--noproxy","*","--silent","--show-error","--fail","--connect-timeout","2","--max-time","4",
      "--cacert",root/"cert.pem","--resolve",f"{NAME}:{port}:{host}","--output","/dev/null","--write-out","%{http_code}",scheme+"://"+NAME+"/gfctl-bridge-probe",check=False)
    return {"rc":p.returncode,"http":int(p.stdout.decode() or "0")}
ACME=b"gfctl-local-http-01-proof";TOKEN="gfctl-network-only"
def acme(host):
    p=b.run("curl","--noproxy","*","--silent","--show-error","--fail","--connect-timeout","2","--max-time","4",
      "--resolve",f"{NAME}:80:{host}","--write-out","\n%{http_code}","http://"+NAME+"/.well-known/acme-challenge/"+TOKEN,check=False)
    payload,sep,http=p.stdout.rpartition(b"\n")
    return {"rc":p.returncode,"http":int(http or 0),"exact_bytes":bool(sep) and payload==ACME}
def phase(network,internal,report):
    cid=None;b.need(b.run("docker","network","inspect",network,check=False).returncode!=0,"foreign network exists")
    if internal:b.run("docker","network","create","--driver","bridge","--internal","--label",LABEL+"=yes",network)
    else: seal=b.create(network,"--label",LABEL+"=yes")
    try:
        cid=b.out("docker","run","-d","--pull","never","--label",LABEL+"=yes","--network",network,
            "-p","127.0.0.1:80:80","-p","127.0.0.1:443:443",
            "-v",str(root/"default.conf")+":/etc/nginx/conf.d/default.conf:ro","-v",str(root/"cert.pem")+":/etc/nginx/probe-cert.pem:ro",
            "-v",str(root/"key.pem")+":/etc/nginx/probe-key.pem:ro","-v",str(root/"acme")+":/var/www/certbot:ro",IMG)
        inspect,=b.j("docker","inspect",cid); nets=inspect["NetworkSettings"]["Networks"];b.need(set(nets)=={network},"wrong network set")
        addr=nets[network]["IPAddress"];net,=b.j("docker","network","inspect",network)
        b.need(net["Internal"] is internal and ipaddress.ip_address(addr) in ipaddress.ip_network(net["IPAM"]["Config"][0]["Subnet"]),"not local disposable peer")
        for _ in range(25):
            direct=curl(addr,"https")
            if direct=={"rc":0,"http":200}:break
            time.sleep(.25)
        b.need(direct=={"rc":0,"http":200},"direct local TLS Nginx probe did not become ready")
        b.run("docker","exec",cid,"nginx","-t")
        requested=inspect["HostConfig"]["PortBindings"];effective=inspect["NetworkSettings"]["Ports"] or {}
        want={str(p)+"/tcp":[{"HostIp":"127.0.0.1","HostPort":str(p)}] for p in (80,443)}
        observations={scheme:curl("127.0.0.1",scheme) for scheme in ("http","https")}
        phase_report={"requested_loopback_matches":requested==want,"effective_loopback_matches":effective==want,
          "no_effective_bindings":not any(effective.values()),"direct_bridge_tls":direct,"loopback":observations}
        phase_report["direct_acme"]=acme(addr);phase_report["loopback_acme"]=acme("127.0.0.1")
        report["internal" if internal else "ordinary_fenced"]=phase_report;save(report)
        b.need(phase_report["direct_acme"]=={"rc":0,"http":200,"exact_bytes":True},"direct local HTTP-01 token invalid")
        b.need(requested==want,"Docker did not request isolated loopback ports")
        if internal:
            b.need(phase_report["no_effective_bindings"] and phase_report["loopback_acme"]=={"rc":7,"http":0,"exact_bytes":False}
                   and all(v=={"rc":7,"http":0} for v in observations.values()),
                   "internal-only behavior not reproduced on this Docker engine")
        else:
            b.need(phase_report["loopback_acme"]==phase_report["direct_acme"] and effective==want and all(v=={"rc":0,"http":200} for v in observations.values()),"published loopback ports are not physically reachable")
            phase_report["denied_local_dummy_flows"]=b.egress_test(network,cid)
            b.need(b.seal(network)==seal,"kernel rules changed")
            save(report)
    finally:
        if cid:
            one,=b.j("docker","inspect",cid);b.need(one["Config"]["Labels"].get(LABEL)=="yes" and cid==one["Id"],"refusing unowned test process cleanup")
            b.run("docker","rm","-f",cid)
        n,=b.j("docker","network","inspect",network);b.need(n["Labels"].get(LABEL)=="yes" and not n.get("Containers"),"refusing nonempty test network cleanup")
        b.run("docker","network","rm",network)
def main():
    global OWNED
    os.umask(0o077);b.host();b.need(os.environ.get("GITHUB_REF")==b.PROBE and not root.exists() and not os.path.lexists("/opt/gf"),"unapproved network experiment")
    for p in (80,443):
        with socket.socket() as sock:sock.bind(("127.0.0.1",p))
    root.mkdir(mode=0o700);OWNED=True;report={"kind":"gfctl-isolated-bridge-publish-ab/1","scope":"private disposable Nginx only; no GF3 [11], no production admission",
        "result":"not-qualified","run":int(os.environ["GITHUB_RUN_ID"]),"attempt":int(os.environ["GITHUB_RUN_ATTEMPT"]),"image":IMG,
        "engine_version":b.out("docker","version","--format","{{.Server.Version}}")};save(report)
    b.prepare();b.run("docker","pull",IMG,timeout=150)
    b.run("openssl","req","-x509","-nodes","-newkey","rsa:2048","-days","2","-subj","/CN="+NAME,"-addext","subjectAltName=DNS:"+NAME,
          "-keyout",root/"key.pem","-out",root/"cert.pem")
    for path in (root/"acme",root/"acme/.well-known",root/"acme/.well-known/acme-challenge"):
        path.mkdir();path.chmod(0o755)
    marker=root/"acme/.well-known/acme-challenge"/TOKEN;marker.write_bytes(ACME);marker.chmod(0o644)
    (root/"default.conf").write_text("server { listen 80; listen 443 ssl; server_name "+NAME+"; "
        "ssl_certificate /etc/nginx/probe-cert.pem; ssl_certificate_key /etc/nginx/probe-key.pem; "
        "location ^~ /.well-known/acme-challenge/ { root /var/www/certbot; } location = /gfctl-bridge-probe { return 200 'local synthetic transport probe'; } }\n")
    phase("gfctl-publish-internal-probe",True,report);phase("gfctl-publish-ordinary-probe",False,report)
    report["result"]="LAB_TRANSPORT_QUALIFIED";save(report);print(json.dumps(report,sort_keys=True))
if __name__=="__main__":
    try:main()
    except Exception as e:
        import traceback
        reason=str(e) if type(e) is ValueError and re.fullmatch(r"[a-zA-Z0-9 -]{1,120}",str(e)) else type(e).__name__
        detail={"error":reason,"location":[Path(f.filename).name+":"+str(f.lineno) for f in traceback.extract_tb(e.__traceback__)[-4:]]}
        if isinstance(e,subprocess.CalledProcessError) and isinstance(e.cmd,(list,tuple)):
            detail.update(program=Path(str(e.cmd[0])).name,code=int(e.returncode))
        # Never retain probe stderr, key bytes, environment, URLs with credentials or raw Docker state.
        if OWNED and (root/"result.json").is_file() and not (root/"result.json").is_symlink():
            record=json.loads((root/"result.json").read_bytes());record["failure"]=detail;save(record)
        print("LAB network probe refused:",json.dumps(detail,sort_keys=True),file=sys.stderr);raise SystemExit(1)
