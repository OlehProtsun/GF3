"""Offline native SFTP wire tests with ordinary objects in fresh private temp directories.
These qualify the status interpretation only; they are not the authenticated rclone broker proof.
"""
import os
import shutil
import stat
from types import SimpleNamespace
import access_canary
import hashlib
from pathlib import Path
import secrets
import struct
import subprocess
import tempfile
import unittest
from access_canary import frame, string

SERVER = next((p for p in (Path("/usr/lib/openssh/sftp-server"),Path("/usr/libexec/openssh/sftp-server"),
              Path(r"C:\Program Files\Git\usr\lib\ssh\sftp-server.exe")) if p.is_file()),None)

class Peer:
    """One local OpenSSH subsystem process. No SSH login, sockets, host discovery, or external paths."""
    def __init__(self,test,cwd,mode):
        test.assertIn(mode,("reader","no-remove"))
        self.t=test
        args=["-R"] if mode=="reader" else ["-P","remove"]
        env=os.environ.copy()
        if os.name=="nt":env["PATH"]=str(SERVER.parents[2]/"bin")+os.pathsep+env.get("PATH","")
        self.p=subprocess.Popen([str(SERVER),*args],cwd=cwd,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        self.n=0
        test.addCleanup(self.close)
        self.send(b"\x01"+struct.pack(">I",3))
        version=self.recv()
        test.assertEqual(version[:5],b"\x02"+struct.pack(">I",3))
    def close(self):
        if self.p.stdin:self.p.stdin.close()
        try:self.p.wait(4)
        except subprocess.TimeoutExpired:self.p.kill();self.p.wait(4)
        self.p.stdout.close()
    def send(self,b):
        self.p.stdin.write(frame(b));self.p.stdin.flush()
    def recv(self):
        size=self.p.stdout.read(4);self.t.assertEqual(len(size),4)
        n=struct.unpack(">I",size)[0];self.t.assertTrue(5<=n<=65536)
        value=self.p.stdout.read(n);self.t.assertEqual(len(value),n);return value
    def msg(self,command,extra):
        self.n+=1; tag=struct.pack(">I",self.n)
        self.send(bytes((command,))+tag+extra)
        got=self.recv();self.t.assertEqual(got[1:5],tag);return got[0],got[5:]
    def status(self,op,b):
        typ,res=self.msg(op,b);self.t.assertEqual(typ,101)
        return struct.unpack(">I",res[:4])[0]
    def get(self,name):
        typ,h=self.msg(3,string(name)+struct.pack(">II",1,0));self.t.assertEqual(typ,102)
        typ,data=self.msg(5,h+struct.pack(">QI",0,512));self.t.assertEqual(typ,103)
        size=struct.unpack(">I",data[:4])[0];self.t.assertEqual(size,len(data)-4)
        self.t.assertEqual(self.status(4,h),0)
        return data[4:]

@unittest.skipUnless(SERVER,"native local OpenSSH sftp-server not installed")
class NativeStatus(unittest.TestCase):
    def setUp(self):
        self.temp=Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gfctl-disposable-sftp-status-")))
        self.data=b"disposable-wire-validation-"+secrets.token_bytes(32)
        self.name=hashlib.sha256(self.data).hexdigest()
        with (self.temp/self.name).open("xb") as f:f.write(self.data)
    def test_existing_object_permission_denial_and_independent_unchanged_bytes(self):
        reader=Peer(self,self.temp,"reader");writer=Peer(self,self.temp,"no-remove")
        self.assertEqual(reader.get(self.name),self.data)
        self.assertEqual(writer.get(self.name),self.data)
        self.assertEqual(writer.status(13,string(self.name)),3)  # REMOVE only this existing ordinary object
        self.assertEqual(reader.get(self.name),self.data)
        self.assertEqual((self.temp/self.name).read_bytes(),self.data)
    def test_missing_and_readonly_new_file_denial_are_distinct(self):
        name=hashlib.sha256(self.data+b"fresh").hexdigest();r=Peer(self,self.temp,"reader")
        self.assertEqual(r.status(7,string(name)),2)
        self.assertEqual(r.status(3,string(name)+struct.pack(">II",0x02|0x08|0x20,0)),3)
        self.assertEqual(r.status(7,string(name)),2)
        self.assertFalse((self.temp/name).exists())

@unittest.skipUnless(os.name=="posix" and shutil.which("ssh-keygen") and os.geteuid()!=0,
                         "requires nonroot POSIX OpenSSH")
class ReaderKeyCustody(unittest.TestCase):
    def test_reader_fingerprints_without_widening_custody(self):
        base=Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gfctl-disposable-reader-id-")))
        rec=base/"reader";rec.mkdir(mode=0o700)
        key=rec/"sftp.key";public=rec/"sftp.key.pub"
        subprocess.run(["ssh-keygen","-q","-t","ed25519","-N","","-f",str(key)],umask=0o077,
                       stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=8,check=True)
        self.assertEqual(stat.S_IMODE(public.stat().st_mode),0o600)
        # Match the harness: only the private key is handed to the reader; the
        # root-created 0600 public key remains outside the reader's access.
        authorized=base/"authorized-read"
        authorized.write_bytes(b"restrict "+public.read_bytes())
        public.chmod(0)
        self.assertFalse(os.access(public,os.R_OK))
        def run(*argv, home, inp, timeout):
            self.assertEqual((argv[0],argv[1],argv[-1]),("/usr/bin/ssh-keygen","-y",key))
            return subprocess.run(list(map(str,argv)),input=inp,cwd=home,timeout=timeout,check=True,
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        h=SimpleNamespace(BASE=base,REC=rec,run=run,need=self.assertTrue)
        actual=access_canary.reader_id(h)
        self.assertEqual(actual,access_canary.enrolled_reader_id(h))
        self.assertEqual(stat.S_IMODE(public.stat().st_mode),0)
        self.assertEqual(stat.S_IMODE(key.stat().st_mode),0o600)
        # A foreign enrolled principal cannot be matched with the reader's key.
        foreign=base/"foreign"
        subprocess.run(["ssh-keygen","-q","-t","ed25519","-N","","-f",str(foreign)],umask=0o077,
                       stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=8,check=True)
        authorized.write_bytes(b"restrict "+foreign.with_suffix(".pub").read_bytes())
        self.assertNotEqual(actual,access_canary.enrolled_reader_id(h))

if __name__=="__main__":unittest.main()
