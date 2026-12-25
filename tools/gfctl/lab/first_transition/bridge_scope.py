"""Isolated hosted test transport only: ordinary bridge for loopback publishing, closed to host/foreign egress."""
import ipaddress,json,os,re,stat,subprocess as sp
from pathlib import Path
NATIVE="refs/heads/codex/gf3-single-server-simplified-lab-1225"
PROBE="refs/heads/codex/gf3-net-publish-proof-1224"
TAB="gf3_lab_isolation"; DUMMY="gf3lab-sink"; DNS="198.18.253.254"; SINK="198.18.253.253"
OPT={"com.docker.network.bridge.host_binding_ipv4":"127.0.0.1","com.docker.network.bridge.enable_ip_masquerade":"false"}
def need(ok,msg):
    if not ok:raise ValueError(msg)
def run(*a,data=None,timeout=45,check=True):
    return sp.run([str(x) for x in a],input=data,capture_output=True,timeout=timeout,check=check)
def out(*a):return run(*a).stdout.decode().strip()
def j(*a):return json.loads(out(*a))
def host():
    need(os.geteuid()==0 and os.environ.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and os.environ.get("GITHUB_EVENT_NAME")=="push"
         and os.environ.get("GITHUB_REF") in (NATIVE,PROBE) and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted"
         and re.fullmatch(r"[1-9][0-9]{0,15}",os.environ.get("GITHUB_RUN_ID",""))
         and re.fullmatch(r"[1-9][0-9]{0,3}",os.environ.get("GITHUB_RUN_ATTEMPT","")) and os.uname().nodename not in ("gf-prod-01","gf-prod-01.local")
         and not any(os.path.lexists(p) for p in ("/var/lib/gf3-deploy","/etc/gfctl"))
         and os.environ.get("DOCKER_HOST","unix:///var/run/docker.sock")=="unix:///var/run/docker.sock"
         and j("docker","context","inspect")[0]["Endpoints"]["docker"]["Host"]=="unix:///var/run/docker.sock"
         and out("docker","info","--format","{{.DockerRootDir}}")=="/var/lib/docker","not an isolated local hosted Docker runner")
def dummy_ready():
    rows=j("ip","-j","address","show","dev",DUMMY);route=j("ip","-j","route","get",SINK)
    need(len(rows)==len(route)==1 and route[0]["dev"]==DUMMY and
         any(x["local"]==DNS and x["prefixlen"]==32 for x in rows[0]["addr_info"]),"test target must route only to local dummy")
def prepare():
    host();need(not os.path.lexists("/opt/gf") and not out("docker","ps","-aq") and not os.path.lexists("/sys/class/net/"+DUMMY)
               and run("nft","list","table","inet",TAB,check=False).returncode!=0,"network test requires an empty disposable host")
    for route in j("ip","-j","-4","route","show","table","all"):
        dst=route.get("dst","default")
        if dst!="default":
            net=ipaddress.ip_network(dst,strict=False)
            need(net.prefixlen==0 or all(ipaddress.ip_address(x) not in net for x in (DNS,SINK)),"test-only dummy address already routed")
    run("ip","link","add",DUMMY,"type","dummy");run("ip","link","set",DUMMY,"up")
    run("ip","address","add",DNS+"/32","dev",DUMMY);run("ip","route","add",SINK+"/32","dev",DUMMY);dummy_ready()
    # Docker's embedded DNS keeps same-network service discovery. Any nonlocal name uses only a
    # non-forwarding address on THIS disposable host, even if a resolver would use the host namespace.
    p=Path("/etc/docker/daemon.json");cfg={}
    if os.path.lexists(p):
        t=p.lstat();need(stat.S_ISREG(t.st_mode) and t.st_uid==0 and t.st_nlink==1 and not t.st_mode&0o022 and t.st_size<1<<20,"unsafe lab daemon options")
        cfg=json.loads(p.read_bytes())
    need(isinstance(cfg,dict) and isinstance(cfg.get("dns",[]),list) and len(cfg.get("dns",[]))<=8
         and all(isinstance(x,str) and ipaddress.ip_address(x) for x in cfg.get("dns",[])),"unknown daemon DNS configuration")
    if os.environ.get("GITHUB_REF")==PROBE:
        features=cfg.setdefault("features",{});need(isinstance(features,dict),"invalid Docker feature list")
        features["containerd-snapshotter"]=True
    cfg["dns"]=[DNS];p.parent.mkdir(parents=True,exist_ok=True)
    q=p.with_name("gfctl-lab-closed-dns-"+os.environ["GITHUB_RUN_ID"]+".json")
    with q.open("x") as f:json.dump(cfg,f);f.flush();os.fsync(f.fileno())
    q.chmod(0o644);run("dockerd","--validate","--config-file",q);os.replace(q,p)
    run("systemctl","restart","docker",timeout=75);host()
    need(json.loads(p.read_bytes())["dns"]==[DNS] and not out("docker","ps","-aq"),"unexpected restarted lab daemon")
    need("io.containerd.snapshotter.v1" in out("docker","info","--format","{{json .DriverStatus}}"),"different Docker OCI image store")
def bridge_rows(network):
    net,=j("docker","network","inspect",network)
    need(net["Name"]==network and net["Driver"]=="bridge" and not net["Internal"] and not net["EnableIPv6"]
         and re.fullmatch("[a-f0-9]{64}",net["Id"]) and net.get("Options")==OPT,"unexpected scoped test bridge")
    name="br-"+net["Id"][:12];need(Path("/sys/class/net",name,"bridge").is_dir(),"missing kernel bridge");return net,name
def rules(name):
    return (f"create table inet {TAB}\n"
            f"add counter inet {TAB} hostdrop\nadd counter inet {TAB} outdrop\nadd counter inet {TAB} indrop\n"
            f"add chain inet {TAB} host {{ type filter hook input priority -220; policy accept; }}\n"
            f"add chain inet {TAB} gf3_lab_fwd {{ type filter hook forward priority -220; policy accept; }}\n"
            f'add rule inet {TAB} host iifname "{name}" ct state {{ established, related }} accept\n'
            f'add rule inet {TAB} host iifname "{name}" counter name hostdrop drop\n'
            f'add rule inet {TAB} gf3_lab_fwd iifname "{name}" oifname != "{name}" counter name outdrop drop\n'
            f'add rule inet {TAB} gf3_lab_fwd iifname != "{name}" oifname "{name}" counter name indrop drop\n').encode()
def create(network,*labels):
    host();dummy_ready();need(not out("docker","ps","-q"),"foreign running containers before bridge enrollment")
    opts=[v for k,val in OPT.items() for v in ("--opt",k+"="+val)]
    run("docker","network","create","--driver","bridge",*opts,*labels,network)
    net,name=bridge_rows(network);need(not net.get("Containers"),"unfenced bridge must not have endpoints")
    # Both validation and installation are mandatory; expose only bounded categories and rule numbers.
    data=rules(name)
    for stage,opts in (("check",("-c",)),("apply",())):
        result=run("nft",*opts,"-f","-",data=data,check=False)
        if result.returncode:
            msg=result.stderr[:8192].lower()
            family=next((v for k,v in ((b"syntax error","syntax"),(b"operation not permitted","permission"),
                 (b"not supported","unsupported"),(b"file exists","exists"),(b"no such file","absent")) if k in msg),"other")
            line=re.search(rb"(?:/dev/stdin|<stdin>|stdin|/proc/self/fd/0):([1-9][0-9]{0,2}):[0-9]",msg)
            number=int(line[1]) if line and int(line[1])<=len(data.splitlines()) else 0
            raise ValueError(f"nft {stage} refused {family} rule {number} exit {result.returncode}")
    return seal(network)
def seal(network):
    net,name=bridge_rows(network);dummy_ready()
    need(json.loads(Path("/etc/docker/daemon.json").read_bytes()).get("dns")==[DNS],"external forwarding DNS is not permitted")
    # Compare canonical kernel rule/chain structures to the initial seal, without packet counters.
    packet=j("nft","-j","-nn","list","table","inet",TAB)["nftables"]
    clean=[]
    for row in packet:
        typ,val=next(iter(row.items()))
        if typ=="metainfo":continue
        val={k:v for k,v in val.items() if k not in ("handle","packets","bytes")}
        clean.append({typ:val})
    chains=[x["chain"] for x in clean if "chain" in x];rs=[x["rule"] for x in clean if "rule" in x]
    need(len(chains)==2 and len(rs)==4 and {v["hook"] for v in chains}=={"input","forward"} and all(v["prio"]==-220 for v in chains)
         and all(name in json.dumps(x) for x in rs) and len([x for x in clean if "counter" in x])==3,"missing network closure")
    import hashlib
    return hashlib.sha256(json.dumps(clean,sort_keys=True,separators=(",",":")).encode()).hexdigest()
def count(counter):
    d=j("nft","-j","-nn","list","counter","inet",TAB,counter)["nftables"]
    x,=[x["counter"] for x in d if "counter" in x];return x["packets"]
def egress_test(network,container):
    old=seal(network); res={}
    for addr,key in ((SINK,"outdrop"),(DNS,"hostdrop")):
        before=count(key)
        try: rc=run("docker","exec","-e","http_proxy=","-e","https_proxy=","-e","HTTP_PROXY=","-e","HTTPS_PROXY=","-e","ALL_PROXY=","-e","NO_PROXY=*",container,"wget","-q","-T","2","-O","/dev/null","http://"+addr+":18081/gfctl-local-dummy",timeout=9,check=False).returncode
        except sp.TimeoutExpired:rc=124
        after=count(key);need(rc!=0 and after>before,"closed dummy-network packet did not hit intended kernel DROP")
        res[key]={"client_refused":True,"dropped_packets":after-before}
    need(seal(network)==old,"network policy changed during closure probes");return res
