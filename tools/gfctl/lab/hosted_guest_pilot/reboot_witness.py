"""Independent runner-side OS-reboot witness for the already installed isolated GF3/v1 analogue.
Never starts or fixes any guest service. SSH through one enrolled loopback port only; no secrets are logged.
"""
import base64,contextlib,http.client,json,os,re,socket,ssl,subprocess,time
from pathlib import Path
DEFAULT_UI="gf3-v1-lab.invalid"
def ssh_args(h,key,known):
    assert h["kind"]=="gf3-ephemeral-qemu/1" and h["egress_denied"] and h["shared_mounts"]==0 and h["serial_console"] and h["guest_address"]=="192.0.2.15"
    assert 1024<h["port"]<65536 and known.read_text().strip()==f"[127.0.0.1]:{h['port']} {h['host_key']}" and key.is_file()
    return ["ssh","-F","/dev/null","-p",str(h["port"]),"-i",str(key),"-oBatchMode=yes","-oStrictHostKeyChecking=yes","-oIdentitiesOnly=yes","-oIdentityAgent=none","-oHostKeyAlgorithms=ssh-ed25519","-oGlobalKnownHostsFile=/dev/null","-oUserKnownHostsFile="+str(known),"-oConnectTimeout=2","-oServerAliveInterval=3","-oServerAliveCountMax=1"]
def health(args,ctx,explain=False):
    # The stock proxy stays on a nonpublished Docker internal bridge, inside its already independently fenced guest.
    parent,child=socket.socketpair();child.set_inheritable(False);parent.settimeout(4.0)
    p=None
    try:
        p=subprocess.Popen([*args,"-W","172.29.76.3:443","gfctl-lab@127.0.0.1"],stdin=child,stdout=child,stderr=subprocess.DEVNULL,close_fds=True)
        child.close()
        with ctx.wrap_socket(parent,server_hostname=DEFAULT_UI) as tls:
            tls.sendall(f"GET /api/health HTTP/1.1\r\nHost: {DEFAULT_UI}\r\nConnection: close\r\n\r\n".encode())
            h=http.client.HTTPResponse(tls);h.begin();data=h.read(2049);assert len(data)<=2048
            match=h.status==200 and json.loads(data)=={"status":"ok","canConnect":True}
            if explain and not match:print("External TLS authenticated but GF3 response did not confirm DB",{"http_status":h.status,"length":len(data)},flush=True)
            return match
    except (OSError,ValueError,AssertionError,http.client.HTTPException) as e:
        if explain:print("External TLS refusal",{"kind":type(e).__name__,"errno":getattr(e,"errno",None),"certificate_code":getattr(e,"verify_code",None),"certificate_reason":getattr(e,"verify_message",None)},flush=True)
        return False
    finally:
        parent.close();child.close()
        if p is not None:
            try:p.wait(2)
            except subprocess.TimeoutExpired:p.terminate();p.wait(3)
def remote(args,command,stdin=None,timeout=15,check=True):
    return subprocess.run([*args,"-oClearAllForwardings=yes","gfctl-lab@127.0.0.1",command],input=stdin,stdin=subprocess.DEVNULL if stdin is None else None,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=check,timeout=timeout)
def guest_probe(args,guest_script,expect,with_guard):
    p=remote(args,f"sudo -n /usr/bin/python3 -IB - {expect} "+("guard" if with_guard else "snapshot"),stdin=guest_script.read_bytes(),timeout=30,check=False)
    if p.returncode:
        # Restrict diagnostics to controlled assertion locations. Credentials and SQLite contents cannot be included.
        lines=[l[:130] for l in p.stderr.decode(errors="replace").splitlines() if 'File "<stdin>", line ' in l]
        raise RuntimeError(f"real guest probe returned {p.returncode}; locations={lines}")
    return json.loads(p.stdout)
def cycle(h,key,known,nonce,probe,reboot):
    args=ssh_args(h,key,known);assert re.fullmatch('[a-f0-9]{8}',nonce)
    # Copy only the fresh public test CA (never its private key). Restrict server-side filename to this enrolled fixture.
    cert=remote(args,"sudo -n cat /root/gf3-v1-qual-"+nonce+"/tls/lab-ca.pem").stdout.decode("ascii")
    assert len(cert)<8192 and cert.count("BEGIN CERTIFICATE")==1 and "PRIVATE" not in cert
    ctx=ssl.create_default_context(cadata=cert);ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    before=guest_probe(args,probe,h["vm_uuid"],False);assert before["boot"]==h["boot_id"]
    if not health(args,ctx,True):
        # Report only numeric exit codes/HTTP status and allowlisted symptoms, not logs, addresses or credentials.
        diag=b"""import json,pathlib,subprocess,sys
def c(*a):return subprocess.run(a,capture_output=True,timeout=12,check=False)
n=sys.argv[1]
ca='/root/gf3-v1-qual-'+n+'/tls/lab-ca.pem'
curl=c('curl','--noproxy','*','--silent','--max-time','5','-o','/dev/null','-w','%{http_code}','--cacert',ca,'--resolve','gf3-v1-lab.invalid:443:172.29.76.3','https://gf3-v1-lab.invalid/api/health')
log=c('docker','logs','--tail','50','gf3-nginx-1');l=(log.stdout+log.stderr).lower()
app=c('docker','exec','gf3-gf3-app-1','curl','--noproxy','*','--silent','--max-time','5','-o','/dev/null','-w','%{http_code}','http://127.0.0.1:8080/api/health')
ng=c('docker','exec','gf3-nginx-1','nginx','-t')
ports=c('docker','port','gf3-nginx-1','443/tcp')
print(json.dumps(dict(guest_curl_rc=curl.returncode,guest_curl_http=curl.stdout[:3].decode(errors='replace'),direct_GF3_http=app.stdout[:3].decode(errors='replace'),
    proxy_config_test=ng.returncode,no_port_published=not ports.stdout.strip(),proxy_container_log_flags={k.decode():k in l for k in (b'emerg',b'permission denied',b'no such file',b'upstream',b'cannot load certificate')},
    no_host_https_listener=b'127.0.0.1:18443' not in c('ss','-ltn').stdout)))
"""
        d=remote(args,"sudo -n /usr/bin/python3 -IB - "+nonce,stdin=diag,timeout=28,check=False)
        if d.returncode==0:print("Passive preboot lab diagnostics",json.loads(d.stdout),flush=True)
        raise RuntimeError("no independent successful HTTPS response before reboot; no change made")
    t0=time.monotonic();reboot()
    misses=[];samples=[];first_ok=None
    for _ in range(220):
        s=time.monotonic()-t0;v=health(args,ctx);end=time.monotonic()-t0
        samples.append((round(s,3),round(end,3),v))
        if v:
            if misses:first_ok=end;break
        else:misses.append(s)
        time.sleep(1)
    if first_ok is None:raise RuntimeError("no independent healthy-unreachable-healthy TLS observation")
    # TLS may be ready before Docker collects its first scheduled health sample. Observe without intervening.
    deadline=time.monotonic()+120
    while True:
        try:
            after=guest_probe(args,probe,h["vm_uuid"],False);break
        except RuntimeError:
            if time.monotonic()>=deadline:raise
            time.sleep(3)
    assert before["boot"]!=after["boot"] and before["machine_id"]==after["machine_id"]
    assert before["container_ids"]==after["container_ids"] and before["image_ids"]==after["image_ids"] and before["image_refs"]==after["image_refs"]
    assert before["schema_rows"]==after["schema_rows"]==90 and before["media"]==after["media"] and before["media"]["referenced"]>0
    assert all(before["starts"][c]!=after["starts"][c] for c in before["starts"])
    assert before["checkout"]==after["checkout"]=="3da3c9d10177e75ceeb9508dcecfe7fd06049492"
    assert after["release"]==after["checkout"] and after["restart"]=={"gf3-gf3-app-1":"unless-stopped","gf3-nginx-1":"unless-stopped"}
    # Wait for the ORIGINAL Timer (5min); no systemctl start/kick, reload or repaired probes.
    limit=time.monotonic()+410
    while True:
        latest=guest_probe(args,probe,h["vm_uuid"],True);guard=latest.get("fresh_guard")
        if guard and guard["run_id"]!=before.get("guard_id") and latest["boot"]==after["boot"]:break
        if time.monotonic()>=limit:raise RuntimeError("no genuine non-skipped Guard completion from the new boot within 410s")
        time.sleep(7)
    return dict(format="gf3-lab-actual-reboot/1",scope="stock R3 GF3 and synthetic v1 analogue only; no production contact",
                old_boot=before["boot"],new_boot=after["boot"],vm_uuid=h["vm_uuid"],machine_id=after["machine_id"],
                source=after["checkout"],container_ids=after["container_ids"],images=after["image_ids"],restart_policies=after["restart"],starts_before=before["starts"],starts_after=after["starts"],
                services=after["services"],app_health=after["app_health"],tls_observed_by_external_controller=True,pinned_test_CA=True,HTTPS_via_pinned_SSH_only=True,
                guard=guard,db_integrity=after["integrity"],FK_errors=after["fk"],EF_count=after["schema_rows"],EF_head=after["schema_head"],media=after["media"],
                private_https_path='pinned SSH direct TCP to the fixed, enrolled private Docker bridge address; not a public endpoint',no_host_port_published=True,
                manual_start_after_reboot=False,stop_requested_to_first_verified_https_secs=round(first_ok,3),
                failed_probe_start_span_secs=round(misses[-1]-misses[0],3) if len(misses)>1 else 0,
                outage_upper_bound_secs=round(first_ok,3),polls=samples,
                elapsed_to_guard_observed_secs=round(time.monotonic()-t0,3))
