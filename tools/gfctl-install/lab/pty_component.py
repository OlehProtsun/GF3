"""An installed-content/PTY test in a disposable, offline mount namespace; not v1 or reboot admission."""
import argparse,hashlib,importlib.util,json,os,re,subprocess,sys,time
from pathlib import Path
DIR=Path(__file__).absolute().parent;sys.path.insert(0,str(DIR.parent))
import payload,slots
spec=importlib.util.spec_from_file_location('fixture_guest',DIR/'guest_cycle.py');guest=importlib.util.module_from_spec(spec);spec.loader.exec_module(guest)
def need(c,m):
    if not c:raise RuntimeError(m)
def fixed(*args):
    p=subprocess.run([str(x) for x in args],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=12);return p.stdout
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--public-media',required=True,type=Path);p.add_argument('--source',required=True)
    opt=p.parse_args();media=opt.public_media.resolve();home=Path('/opt/gfctl-v2-tool')
    need(os.geteuid()==0 and os.getpid()==1 and os.environ.get('GFCTL_PTY_ISOLATED')=='only-private-runner-mount' and
        fixed('/usr/bin/findmnt','-n','-o','FSTYPE','--mountpoint','/opt').strip()==b'tmpfs' and not list(Path('/opt').iterdir())
        and set(x.name for x in Path('/sys/class/net').iterdir()) in ({'lo'},) and not Path('/opt/gf').exists(),
        'use only unprivileged-host run with isolated mount, network and PID namespaces')
    need(re.fullmatch('[a-f0-9]{40}',opt.source),'pin component source')
    pub=media/'trust/publisher.pem';package=media/'candidate/gfctl-r4.pyz';sig=Path(str(package)+'.sig')
    def loader(path):
        fixed('/usr/bin/openssl','pkeyutl','-verify','-rawin','-pubin','-inkey',pub,'-in',path,'-sigfile',str(path)+'.sig')
        return path.read_bytes()
    b=loader(package);meta=payload.unpack(b)[0];need(meta['source']==opt.source,'shipped source differs')
    now=int(time.time())
    def adm(_):
        return {'vm':{'machine':'2'*64,'not_after':now+300},'witness':{'issued':now,'expires':now+240,'schema':'20261219160000_AddEmployeeHeroThemes'},
          'v1':{'active':{'sha':'a'*40},'app':{'health':'healthy'},'proxy':{'image':'sha256:'+'1'*64},'guard':{'gf3-guard.timer':{'active':True}}}}
    plan=slots.plan(home,b,adm(None),'place',now+110,now,loader); key=payload.sha(payload.compact(plan))
    result=slots.apply(home,b,sig.read_bytes(),'place',now+110,key,time.time,adm,loader)
    need(result.get('result')=='TOOL_PLACED','real slot placement not selected')
    got=guest.operator(opt.source,plain_user="nobody");need(got["ordinary_user_real_terminal"] and got["ordinary_user_writer_blocked"] and got['self_check'] and got['real_terminal'] and got['writer_blocked'] and got['live'] is False,
                                      'real installed passive interface failed')
    print(json.dumps({'scope':'Linux mount namespace with synthetic admission; not a v1/reboot acceptance','true_pty':True,'unprivileged_pty':True,'writer_blocked':True,'installed_source':opt.source,'production':False}))
if __name__=='__main__':main()
