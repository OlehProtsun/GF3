"""Independent, fixed metadata-only LAB peer witness; never exports policy text, keys, or file contents."""
import grp, os, pwd, re, stat, sys
from pathlib import Path
import importlib.util
import json

def peers():
    vm,boot,run=sys.argv[1:4]
    assert os.geteuid()==0 and len(sys.argv)==4 and re.fullmatch('[a-f0-9]{32}',run)
    assert Path('/etc/gf3-qemu-attached').read_text().strip()==Path('/sys/class/dmi/id/product_uuid').read_text().strip().lower()==vm
    assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()==boot and not Path('/opt/gf').exists()
    helper=Path('/usr/libexec/gfctl-lab/installed_host.py')
    for p in (helper,*helper.parents):
        s=p.lstat()
        assert s.st_uid==0 and not s.st_mode&0o022 and (stat.S_ISDIR(s.st_mode) if p!=helper else stat.S_ISREG(s.st_mode) and s.st_nlink==1)
    spec=importlib.util.spec_from_file_location('guest_helper',helper)
    h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
    assert all(not h.execute(['/usr/sbin/ip',af,'route','show','default']).stdout.strip() for af in ('-4','-6'))
    conf=h.doc(h.CONSOLE)
    assert conf['host']=='lab-a' and conf['run']==run and conf['uuid']==vm
    accounts=('gfctl-operator','gfctl-viewer','gfctl-backup-operator','gfctl-restore-operator','gfctl-runner','gfctl-proxy')
    assert set(h.operator_keys(conf))==set(accounts[:4])
    result={}
    orig=h.execute
    def trial(func):
        obs={}
        def typed(argv,*a,**kw):
            r=orig(argv,*a,**kw)
            # Fixed classifications only; exclude all policy lines, paths, command arguments, keys and values.
            e=r.stderr.lower()
            obs.update(rc=r.returncode,stderr_nonempty=bool(e.strip()),stdout_nonempty=bool(r.stdout.strip()),
                       audit_notice=b'audit' in e,readonly_notice=b'read-only' in e,pam_notice=b'pam' in e,
                       no_new_privs_notice=b'no new privileges' in e,permission_notice=b'permission denied' in e)
            return r
        h.execute=typed
        try:value=func()
        except (OSError,ValueError,RuntimeError,TimeoutError):value=None
        finally:h.execute=orig
        return dict(ok=value,**obs)
    for n in accounts:
        a=pwd.getpwnam(n);gid=grp.getgrnam('gfctl-operators' if n in accounts[:4] else n).gr_gid
        result[n]={'group_ok':a.pw_uid>0 and a.pw_gid==gid and set(os.getgrouplist(n,a.pw_gid))=={gid},
                   'socket_write':trial(lambda:h.peer_access(n,'/run/docker.sock')),
                   'sudo_denied':trial(lambda:h.sudo_denied(n))}
    source=h.datadir({'run_id':run})
    for name,p in [('dir',source),('database',source/'SQLite.db')]:
        result[name+'_write']=trial(lambda:h.peer_access('gfctl-runner',p))
    lock=Path('/run/lock/gf3-prod-deploy.lock').lstat()
    result['lock_ok']=stat.S_ISREG(lock.st_mode) and lock.st_nlink==1 and lock.st_uid==0 and lock.st_gid==grp.getgrnam('gfctl-runner').gr_gid and stat.S_IMODE(lock.st_mode)==0o640
    return result

if __name__=='__main__':print(json.dumps(peers(),sort_keys=True))
