"""Render the independent broker's fixed SFTP/Restic settings; this module never connects, installs or enables anything.

A writable provider credential belongs only to a separately administered broker. A primary access token
speaks authenticated TLS Restic with append-only semantics, not raw SFTP. Broker/provider administrators
remain trusted. A separate inventory and approval are required before wiring a real target.
"""
from __future__ import annotations
from ipaddress import ip_address,ip_network
from pathlib import PurePosixPath
import re
def require(v,s):
    if not v:raise ValueError(s)
def fixed_path(p):
    p=str(p);q=PurePosixPath(p)
    require(q.is_absolute() and str(q)==p and ".." not in q.parts and re.fullmatch(r"/[A-Za-z0-9._/-]+",p),"canonical absolute credential file required")
    return p
def render(*,host,port,user,identity,known_hosts,root,listen,cert,key,htpasswd,config,binary,lab=False):
    """Output public arguments and settings only: never serialize secret material. Do not execute on GF3."""
    paths=list(map(fixed_path,(identity,known_hosts,cert,key,htpasswd,config,binary)))
    require(len(set(paths))==len(paths),"distinct identity, trust, TLS and configuration files required")
    identity,known_hosts,cert,key,htpasswd,config,binary=paths
    try:address,port_s=listen.rsplit(":",1);ip=ip_address(address)
    except Exception as e:raise ValueError("fixed private IPv4 listener required") from e
    allowed=any(ip in ip_network(x) for x in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16","192.0.2.0/24","127.0.0.0/8")) if ip.version==4 else False
    require(allowed and not ip.is_unspecified and port_s.isdecimal() and 1024<=int(port_s)<=65535,"never expose the broker on a public or wildcard address")
    if lab:
        require(host=="127.0.0.1" and ip.is_loopback and user=="gfbox-sftponly" and port==12023 and root=="v2","test-only loopback inputs required")
    else:
        expected=re.fullmatch(r"(u[0-9]{3,12})\.your-storagebox\.de",str(host))
        require(expected and type(port) is int and port==23 and re.fullmatch(re.escape(expected[1])+r"-sub[0-9]+",str(user)),
                "only a separately scoped Storage Box subaccount is supported; never accept the main account")
        require(root=="gfctl-v2" or re.fullmatch(r"gfctl-v2/[a-z][a-z0-9-]{0,40}",str(root)),"new isolated relative namespace required")
    lines=["[bx]","type = sftp","host = "+host,"port = "+str(port),"user = "+user,"key_file = "+identity,"known_hosts_file = "+known_hosts,"shell_type = none","disable_hashcheck = true",""]
    argv=[binary,"serve","restic","bx:"+root,"--config",config,"--addr",listen,"--cert",cert,"--key",key,"--min-tls-version","tls1.3","--htpasswd",htpasswd,"--append-only","--private-repos"]
    return "\n".join(lines),argv
