"""Single foreground connection to one pinned disposable guest. No agent forwarding, reconnect or privilege."""
import os, stat, subprocess, tempfile, time
from pathlib import Path

TARGET = 'gfctl-lab@127.0.0.1'

def pinned(d,port):
    if type(port) is not int or port!=54911: raise ValueError('ssh-endpoint')
    for f in (d/'id_ssh',d/'known_hosts'):
        s=f.lstat()
        if f.is_symlink() or not stat.S_ISREG(s.st_mode) or s.st_uid!=os.geteuid() or s.st_mode&0o077:
            raise ValueError('ssh-identity')
    return ['/usr/bin/ssh','-F','/dev/null','-p',str(port),'-i',str(d/'id_ssh'),
        '-oBatchMode=yes','-oStrictHostKeyChecking=yes','-oIdentitiesOnly=yes','-oIdentityAgent=none',
        '-oHostKeyAlgorithms=ssh-ed25519','-oGlobalKnownHostsFile=/dev/null','-oUserKnownHostsFile='+str(d/'known_hosts'),
        '-oConnectTimeout=3','-oClearAllForwardings=yes','-oForwardAgent=no','-oForwardX11=no','-oPermitLocalCommand=no']

def direct(base,cmd,*,tty=False):
    return [*base,'-tt' if tty else '-T','-oControlMaster=no','-oControlPath=none',TARGET,cmd]

def client(base,path,cmd):
    # A missing Unix socket normally falls back to fresh TCP even with ControlMaster=no.
    # After mux fails, /usr/bin/false cannot establish a second connection.
    return [*base,'-T','-oControlMaster=no','-oProxyCommand=/usr/bin/false','-S',str(path),TARGET,cmd]

class Master:
    def __init__(self,base):
        self.base=list(base); self.root=None; self.path=None; self.proc=None; self.root_id=None; self.sock_id=None
    def __enter__(self):
        self.root=Path(tempfile.mkdtemp(prefix='gf3-ssh-',dir='/tmp'));self.path=self.root/'s'
        info=self.root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700:raise ValueError('ssh-private-directory')
        self.root_id=(info.st_dev,info.st_ino)
        try:
            self.proc=subprocess.Popen([*self.base,'-M','-N','-T','-oControlPersist=no','-S',str(self.path),TARGET],
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            until=time.monotonic()+8
            while not self.path.exists():
                if self.proc.poll() is not None or time.monotonic()>=until:raise ValueError('ssh-master-unavailable')
                time.sleep(.025)
            s=self.path.lstat();self.sock_id=(s.st_dev,s.st_ino);self.alive()
            return self
        except BaseException:
            self.__exit__(None,None,None);raise
    def alive(self):
        try: d=self.root.lstat();s=self.path.lstat()
        except OSError:raise ValueError('ssh-master-unavailable') from None
        if not (self.proc.poll() is None and stat.S_ISDIR(d.st_mode) and stat.S_IMODE(d.st_mode)==0o700 and d.st_uid==os.geteuid()
                and (d.st_dev,d.st_ino)==self.root_id and (s.st_dev,s.st_ino)==self.sock_id and stat.S_ISSOCK(s.st_mode) and s.st_uid==os.geteuid() and not s.st_mode&0o077):raise ValueError('ssh-master-unavailable')
        r=subprocess.run([*self.base,'-O','check','-oControlMaster=no','-oProxyCommand=/usr/bin/false','-S',str(self.path),TARGET],
            env={**os.environ,'LC_ALL':'C'},stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=4)
        wanted=('Master running (pid='+str(self.proc.pid)+')').encode('ascii')
        if r.returncode or r.stdout!=b'' or r.stderr not in (wanted+b'\n',wanted+b'\r\n'):raise ValueError('ssh-master-check')
    def command(self,command,limit=15,check=True,stdin=None):
        self.alive()
        # Arguments and exception text may contain ephemeral attestations. Never print them.
        r=subprocess.run(client(self.base,self.path,command),input=stdin,stdin=subprocess.DEVNULL if stdin is None else None,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=limit,check=False)
        self.alive()
        if check and r.returncode:raise ValueError('ssh-command-refused')
        return r
    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate();self.proc.wait(timeout=8)
    def __exit__(self,kind,value,tb):
        self.stop()
        if self.root is not None:
            info=self.root.lstat()
            if not stat.S_ISDIR(info.st_mode) or (info.st_dev,info.st_ino)!=self.root_id or self.path.is_symlink():raise ValueError('ssh-socket-path')
            # Only the single known socket inside our private directory; never recursive removal.
            if self.path.exists():
                s=self.path.lstat()
                if not stat.S_ISSOCK(s.st_mode) or (s.st_dev,s.st_ino)!=self.sock_id:raise ValueError('ssh-socket-path')
                self.path.unlink()
            self.root.rmdir()
