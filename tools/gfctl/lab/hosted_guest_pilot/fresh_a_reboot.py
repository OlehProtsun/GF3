"""Actual fresh-A restart witness. Observe, never reauthorize, remount, enable or start."""
import http.client,json,re,socket,ssl,subprocess,time
from pathlib import Path
from reboot_witness import ssh_args,remote

def proxy(args,context):
    left,right=socket.socketpair();left.settimeout(4);p=None
    try:
        p=subprocess.Popen([*args,'-W','127.0.0.1:18443','gfctl-lab@127.0.0.1'],stdin=right,stdout=right,stderr=subprocess.DEVNULL,close_fds=True)
        right.close()
        with context.wrap_socket(left,server_hostname='localhost') as s:
            s.sendall(b'GET /api/health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n')
            h=http.client.HTTPResponse(s);h.begin();ret={'http':h.status,'verified_tls':True}
            if h.status==200:
                j=json.loads(h.read(2049));ret['can_connect']=j.get('canConnect') is True;ret['service_ok']=j.get('status')=='ok'
            return ret
    except (OSError,ValueError,http.client.HTTPException):
        return {'http':None,'verified_tls':False}
    finally:
        left.close();right.close()
        if p:
            try:p.wait(2)
            except subprocess.TimeoutExpired:p.terminate();p.wait(3)
def witness(d,pr,run,cid,vm_reboot,rebind):
    args=ssh_args(pr,d/'id_ssh',d/'known_hosts')
    assert re.fullmatch('[a-f0-9]{32}',run) and re.fullmatch('[a-f0-9]{64}',cid)
    crt=remote(args,'sudo -n cat /etc/gfctl-v2/lab-tls.crt').stdout.decode('ascii')
    assert len(crt)<8192 and crt.count('BEGIN CERTIFICATE')==1 and 'PRIVATE' not in crt
    # Anchor only the exact ephemeral per-guest certificate from its already independently pinned enrollment.
    context=ssl.create_default_context(cadata=crt)
    program=Path(__file__).with_name('guest_fence_state.py').read_bytes()
    def probe(stage):
        z=remote(args,'sudo -n /usr/bin/python3 -IB - '+pr['vm_uuid']+' '+run+' '+cid+' '+stage,stdin=program,check=False,timeout=35)
        if z.returncode:
            lines=[l[:130] for l in z.stderr.decode(errors='replace').splitlines() if 'File "<stdin>", line ' in l]
            raise RuntimeError(f'enrolled fence readback returned {z.returncode}; source locations={lines}')
        return json.loads(z.stdout)
    before=probe('before');live=proxy(args,context)
    assert before['boot_id']==pr['boot_id'] and live=={'http':200,'verified_tls':True,'can_connect':True,'service_ok':True}
    t0=time.monotonic();vm_reboot();new=rebind(before['boot_id'])
    assert new['vm_uuid']==pr['vm_uuid'] and new['machine_id']==pr['machine_id'] and new['boot_id']!=pr['boot_id']
    end=time.monotonic()+80
    while True:
        after=probe('after');http=proxy(args,context)
        if after['fresh_monitor_boot'] and not after['expected_control_unit_attention'] and http['verified_tls']:break
        if time.monotonic()>=end:break
        time.sleep(4)
    assert after['container_id']==before['container_id'] and after['source_image']==before['source_image'] and after['linked_gif_sha256']==before['linked_gif_sha256']
    assert after['boot_id']==new['boot_id'] and after['durable_writer_boot']==before['boot_id'] and not after['writer_permit_present']
    assert not (http.get('service_ok') or http.get('can_connect'))
    return dict(format='gfctl-enrolled-A-real-postboot/1',scope='fresh enrolled single-writer LAB profile only; GF3 intentionally remains stopped after OS restart',
       vm_uuid=pr['vm_uuid'],source=pr.get('source'),before=before,after=after,preboot_external_TLS=live,
       postboot_external_TLS=http,no_implicit_writer=True,no_service_start_or_media_remount_after_reboot=True,
       observation_elapsed_seconds=round(time.monotonic()-t0,3))
