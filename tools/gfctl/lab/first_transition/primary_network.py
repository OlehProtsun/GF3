"""Read-only primary Buildx kernel-network witness for the disposable hosted LAB."""
from __future__ import annotations
import hashlib, ipaddress, json, os, re, subprocess
from pathlib import Path

BUILDER="buildx_buildkit_gf3-first-lab-builder0"
REGISTRY="registry-1.docker.io"

def need(v,m):
    if not v:raise ValueError(m)

def singleton(rows,label):
    need(type(rows) is list and len(rows)==1 and type(rows[0]) is dict,"missing exact "+label)
    return rows[0]

def selected_builder(row):
    need(type(row) is dict and row.get("Name")=="/"+BUILDER and
         re.fullmatch(r"[a-f0-9]{64}",row.get("Id","")) and row.get("State",{}).get("Running") is True and
         type(row["State"].get("Pid")) is int and row["State"]["Pid"]>1 and
         row.get("HostConfig",{}).get("NetworkMode") in ("default","bridge"),
         "unknown primary Buildx container or network mode")
    nets=row.get("NetworkSettings",{}).get("Networks")
    need(type(nets) is dict and set(nets)=={"bridge"} and type(nets["bridge"]) is dict,
         "primary builder is not on the single default bridge")
    b=nets["bridge"];a=ipaddress.IPv4Address(b.get("IPAddress"));g=ipaddress.IPv4Address(b.get("Gateway"));prefix=b.get("IPPrefixLen")
    need(type(prefix) is int and 8<=prefix<=30 and a!=g and a.is_private and g.is_private and
         g in ipaddress.IPv4Network((a,prefix),strict=False) and
         re.fullmatch(r"[a-f0-9]{64}",b.get("EndpointID","")),"unknown primary bridge endpoint")
    return {"id":row["Id"],"pid":row["State"]["Pid"],"address":str(a),"gateway":str(g),"prefix":prefix,"endpoint":b["EndpointID"]}

def link_basis(row,kind):
    need(type(row) is dict and type(row.get("ifindex")) is int and row["ifindex"]>0 and
         type(row.get("ifname")) is str and type(row.get("flags")) is list and
         all(type(x) is str for x in row["flags"]) and set(("UP","LOWER_UP")).issubset(row["flags"]) and
         row.get("operstate")=="UP" and row.get("linkinfo",{}).get("info_kind")==kind and
         type(row.get("mtu")) is int and row["mtu"]>0 and
         re.fullmatch(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}",row.get("address","")),
         "primary bridge or veth kernel link not healthy")
    return {k:row[k] for k in ("ifindex","ifname","operstate","mtu","address")}|{"flags":sorted(row["flags"])}

def ipv4_basis(rows,name,expected,prefix):
    row=singleton(rows,"primary IPv4 interface "+name)
    need(row.get("ifname")==name and type(row.get("addr_info")) is list and 0<len(row["addr_info"])<=8,
         "unknown primary interface IPv4 addresses")
    pairs=sorted((x.get("local"),x.get("prefixlen"),x.get("scope")) for x in row["addr_info"] if x.get("family")=="inet")
    need((expected,prefix,"global") in pairs,"primary interface IPv4/gateway does not match Docker endpoint")
    return pairs

def kernel_basis(builder,bridge,host_members,eth,host_addresses,builder_addresses,host_routes,builder_defaults,host_ns,builder_ns):
    """Match actual Docker endpoint, host kernel bridge/veth and active builder netns."""
    hostb=link_basis(singleton(bridge,"docker0 bridge"),"bridge")
    guest=singleton(eth,"builder eth0");guestb=link_basis(guest,"veth")
    need(hostb["ifname"]=="docker0" and guestb["ifname"]=="eth0" and host_ns!=builder_ns and
         type(guest.get("link_index")) is int and type(host_members) is list and 0<len(host_members)<=16,
         "primary builder kernel network namespace or peer missing")
    peers=[p for p in host_members if type(p) is dict and p.get("ifindex")==guest["link_index"]]
    peer=singleton(peers,"host veth attached to docker0");peerb=link_basis(peer,"veth")
    need(peer.get("link_index")==guestb["ifindex"] and isinstance(peerb["ifname"],str) and
         re.fullmatch(r"veth[0-9a-zA-Z_.-]{1,15}",peerb["ifname"]),"primary host/guest veth relationship differs")
    bradd=ipv4_basis(host_addresses,"docker0",builder["gateway"],builder["prefix"])
    guadd=ipv4_basis(builder_addresses,"eth0",builder["address"],builder["prefix"])
    hr=singleton(host_routes,"host route to Buildx endpoint");gr=singleton(builder_defaults,"builder default IPv4 route")
    need(hr.get("dst")==builder["address"] and hr.get("dev")=="docker0" and hr.get("prefsrc")==builder["gateway"] and
         gr.get("dst")=="default" and gr.get("dev")=="eth0" and gr.get("gateway")==builder["gateway"],
         "primary host/guest IPv4 route differs from Docker endpoint")
    return {"builder":builder,"bridge":hostb,"host_peer":peerb,"guest_peer":guestb,
            "bridge_addresses":bradd,"guest_addresses":guadd,
            "host_route":{k:hr[k] for k in ("dst","dev","prefsrc")},
            "guest_route":{k:gr[k] for k in ("dst","dev","gateway")},
            "host_namespace":host_ns,"builder_namespace":builder_ns}

def registry_dns_ipv4(raw):
    need(type(raw) is bytes and 0<len(raw)<=16384,"unavailable bounded primary builder DNS answer")
    active=False;found=set()
    for line in raw.decode("ascii").splitlines():
        if m:=re.fullmatch(r"\s*Name:\s*(\S+)\s*",line,re.I):
            active=m[1].rstrip(".").lower()==REGISTRY
        elif active and (m:=re.fullmatch(r"\s*Address(?:\s+[0-9]+)?:\s*([0-9.]+)(?:\s+\S+)?\s*",line,re.I)):
            try:a=ipaddress.IPv4Address(m[1])
            except ValueError:continue
            if a.is_global and not a.is_multicast:found.add(a)
    need(0<len(found)<=32,"primary builder did not resolve a global registry IPv4 address")
    return str(min(found))

def registry_challenge(raw):
    need(type(raw) is bytes and 0<len(raw)<=16384,"unavailable bounded registry HTTPS response")
    text=raw.decode("ascii").replace("\r\n","\n")
    need(re.search(r"^HTTP/[0-9.]+ 401(?: [^\n]*)?$",text,re.M) and text.endswith("\nGF3_HTTP_CODE:401\n") and
         re.search(r'^WWW-Authenticate:\s*Bearer\s+realm="https://auth\.docker\.io/token"\s*,\s*service="registry\.docker\.io"(?:\s*,[^\n]*)?\s*$',text,re.M|re.I),
         "primary builder registry HTTPS did not return trusted authentication challenge")

def read_json(raw):
    need(type(raw) is bytes and 0<len(raw)<=65536,"unavailable bounded primary kernel network lookup")
    return json.loads(raw)

def namespace_stamp(st):return [st.st_dev,st.st_ino]

def primary_network_witness(pub,primary):
    """No network changes. Query only the existing single disposable local builder/registry."""
    ip=next((str(p) for p in (Path("/usr/sbin/ip"),Path("/usr/bin/ip")) if p.is_file()),None)
    need(ip and Path("/usr/bin/nsenter").is_file() and Path("/usr/bin/curl").is_file(),"required primary network observation tools missing")
    def builder():
        return selected_builder(primary.doc("container","inspect",BUILDER,"--format","{{json .}}",timeout=10))
    b=builder();ns=Path("/proc")/str(b["pid"])/"ns/net";fd=os.open(ns,os.O_RDONLY|os.O_CLOEXEC)
    try:
        host=namespace_stamp(os.stat("/proc/self/ns/net"));guest=namespace_stamp(os.fstat(fd))
        need(guest==namespace_stamp(ns.stat()) and guest!=host,"primary builder network namespace not independently pinned")
        def ns_cmd(*args,timeout=12,error):
            r=subprocess.run(["/usr/bin/nsenter","--net=/proc/self/fd/"+str(fd),"--",*args],capture_output=True,timeout=timeout,
                             pass_fds=(fd,),env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"},check=False)
            need(r.returncode==0,error)
            return r.stdout
        def h(*args):return read_json(pub.run((ip,"-j",*args),timeout=10).stdout)
        def g(*args):return read_json(ns_cmd(ip,"-j",*args,error="primary builder kernel network lookup failed"))
        basis=kernel_basis(b,h("-details","link","show","dev","docker0"),h("-details","link","show","master","docker0"),
            g("-details","link","show","dev","eth0"),h("-4","addr","show","dev","docker0"),g("-4","addr","show","dev","eth0"),
            h("-4","route","get",b["address"]),g("-4","route","show","default"),host,guest)
        # Query the real builder's resolver; do not use or print the host resolver or a hard-coded registry IP.
        dns=primary.command("exec",b["id"],"/bin/busybox","nslookup","-type=A",REGISTRY,timeout=12,check=False)
        need(dns.returncode==0,"primary builder registry DNS query failed")
        resolved=registry_dns_ipv4(dns.stdout)
        # Use the exact freshly resolved public address with normal TLS peer validation in the same pinned netns.
        raw=ns_cmd("/usr/bin/curl","-q","--noproxy","*","--proto","=https","--connect-timeout","8","--max-time","12",
                   "--silent","--show-error","--output","/dev/null","--dump-header","-","--write-out","\nGF3_HTTP_CODE:%{http_code}\n",
                   "--resolve",REGISTRY+":443:"+resolved,"https://"+REGISTRY+"/v2/",timeout=15,error="primary builder registry HTTPS transport failed")
        registry_challenge(raw)
        need(builder()==b and namespace_stamp(ns.stat())==guest==namespace_stamp(os.fstat(fd)) and
             namespace_stamp(os.stat("/proc/self/ns/net"))==host,"primary builder changed during read-only network proof")
        digest=hashlib.sha256(json.dumps(basis,ensure_ascii=True,sort_keys=True,separators=(",",":")).encode("ascii")).hexdigest()
        return {"kernel_sha256":digest,"builder_dns_global_ipv4":True,"registry_https_401_bearer_challenge":True}
    finally:os.close(fd)
