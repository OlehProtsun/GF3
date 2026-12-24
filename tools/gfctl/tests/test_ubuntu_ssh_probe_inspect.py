"""Regression using a real Docker CLI on an isolated read-only HTTP fixture, never the active Docker context."""
import contextlib, http.server, json, os, re, shutil, subprocess, tempfile, threading, unittest
from pathlib import Path
C='c'*64; IMAGE='sha256:'+'a'*64; LABEL='probe-deadbeef'
FIELDS=['.Id','.Image','.Config.Entrypoint','.Config.Cmd','.Config.User','.Mounts','.HostConfig.NetworkMode','.HostConfig.ReadonlyRootfs','.HostConfig.Privileged','.HostConfig.CapDrop',
        '.HostConfig.SecurityOpt','.HostConfig.Binds','.HostConfig.Tmpfs','.HostConfig.PortBindings','.HostConfig.RestartPolicy.Name','(index .Config.Labels "gfctl.test-only")','.State.Status']
FORM='['+','.join('{{json '+v+'}}' for v in FIELDS)+']'

def config():
    return {'Id':C,'Name':'/gf3-gf3-app-1','Image':IMAGE,'Config':{'Entrypoint':['/bin/sleep'],'Cmd':['600'],'User':'1654:1654','Labels':{'gfctl.test-only':LABEL,'com.docker.compose.project':'gf3','com.docker.compose.service':'gf3-app'},
        'Env':['PATH=/bin:/usr/bin'],'Healthcheck':{'Test':['NONE']}},'Mounts':[],
        'HostConfig':{'NetworkMode':'none','ReadonlyRootfs':True,'Privileged':False,'CapDrop':['ALL'],'SecurityOpt':['no-new-privileges:true'],'Binds':None,
            'PortBindings':{},'PublishAllPorts':False,'RestartPolicy':{'Name':'no'},'Memory':1<<30,'MemorySwap':1<<30,'PidsLimit':192},'State':{'Status':'created','Running':False,'Pid':0}}
@contextlib.contextmanager
def endpoint(data):
    seen=[]
    class ReadOnly(http.server.BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def do_GET(self):self.reply()
        def do_HEAD(self):self.reply()
        def reply(self):
            path=re.sub(r'^/v[0-9.]+/','/',self.path).split('?',1)[0];seen.append((self.command,path))
            if path=='/_ping':code,body=200,b'OK'
            elif path=='/containers/'+C+'/json':code,body=200,json.dumps(data).encode()
            else:code,body=404,b'{"message":"not found"}'
            self.send_response(code);self.send_header('API-Version','1.48');self.send_header('OSType','linux')
            self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers()
            if self.command!='HEAD':self.wfile.write(body)
    with http.server.ThreadingHTTPServer(('127.0.0.1',0),ReadOnly) as srv,tempfile.TemporaryDirectory() as d:
        th=threading.Thread(target=srv.serve_forever,daemon=True);th.start()
        def invoke(*args):
            cli=os.environ.get('GFCTL_TEST_DOCKER_CLI') or shutil.which('docker')
            if not cli:raise ValueError('Docker CLI required for the controlled serializer test; no daemon is used')
            env={**{k:v for k,v in os.environ.items() if k.lower() in ('systemroot','windir','temp','tmp','path','pathext')},
                  'LC_ALL':'C','DOCKER_API_VERSION':'1.48','NO_PROXY':'127.0.0.1','no_proxy':'127.0.0.1','HOME':d}
            return subprocess.run([cli,'--config',d,'--host=tcp://127.0.0.1:'+str(srv.server_port),*args],env=env,
                stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=8)
        try:yield invoke,seen
        finally:srv.shutdown();th.join(2)
class InspectBoundary(unittest.TestCase):
    def test_exact_native_template_omitted_optional_and_positive_control(self):
        data=config()
        with endpoint(data) as (call,seen):
            bad=call('inspect','--format',FORM,'--',C)
            self.assertNotEqual(bad.returncode,0);self.assertIn(b'Tmpfs',bad.stderr);self.assertIn(b'no entry for key',bad.stderr)
            # Default Docker JSON is still complete for this precise item; absent Tmpfs is the native empty encoding.
            raw=call('container','inspect','--',C);self.assertEqual(raw.returncode,0);self.assertEqual(json.loads(raw.stdout),[data])
            data['HostConfig']['Tmpfs']={}
            prior=call('inspect','--format',FORM,'--',C);self.assertEqual(prior.returncode,0)
            self.assertEqual(len(json.loads(prior.stdout)),17)
            self.assertTrue(all(method in ('GET','HEAD') and path in ('/_ping','/containers/'+C+'/json') for method,path in seen))
if __name__=='__main__':unittest.main()
