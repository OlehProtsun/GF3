"""Real two-role OpenSSH and SQLite/full media fenced-backup gates. No live service or issuer traffic."""
from contextlib import closing
from pathlib import Path
import copy
import os
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gfctl.adapters import ssh_managed_site as s,ssh_managed_reverse as rev
from gfctl.core.lab import Blocked


@unittest.skipUnless(sys.platform=="linux" and Path("/usr/bin/ssh-keygen").is_file(),"Linux OpenSSH verifier required")
class Consent(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.folder=Path(self.temp.name)
        self.doc={k:s.sha(k.encode()) for k in s.PINS};self.doc.update(kind=s.KIND,scope=list(s.SCOPE),issued=50,expires=50+s.DAY)
        self.expected={k:self.doc[k] for k in s.PINS if k!="issuer_kernel_sha256"}
        self.keys={};self.sigs={};self.raw=rev.rb.stock.canonical(self.doc)+b'\n'
        for role in ("site","publisher"):
            p=self.folder/role
            subprocess.run(["/usr/bin/ssh-keygen","-q","-t","ed25519","-N","","-f",str(p)],check=True)
            blob=Path(str(p)+".pub").read_bytes().split()[1]
            self.keys[role]=f'gf3-hook-{role} namespaces="gf3-same-host-managed-hooks-{role}-v1" ssh-ed25519 '.encode()+blob+b'\n'
            args=["/usr/bin/ssh-keygen","-Y","sign","-f",str(p),"-n","gfctl-ssh-management-"+role+"-v1"]
            self.sigs[role]=subprocess.run(args,input=self.raw,check=True,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL).stdout

    def test_purpose_separated_open_ssh_signatures(self):
        self.assertEqual(self.doc,s.check_grant(self.raw,self.sigs,self.keys,self.expected,51))

    def test_expiry_too_long_or_altered_bytes_refused(self):
        for doc,when in ((self.doc,self.doc["expires"]),({**self.doc,"expires":50+367*s.DAY},60),({**self.doc,"extra":True},60),
                         ({**self.doc,"scope":["lifecycle-existing"]},60),({**self.doc,"issued":49},60)):
            with self.subTest(doc=doc,when=when),self.assertRaises((ValueError,RuntimeError,Blocked)):
                s.check_grant(rev.rb.stock.canonical(doc)+b'\n',self.sigs,self.keys,self.expected,when)

    def test_signers_wrong_role_key_or_changed_independent_pin(self):
        for raw,sigs,keys,pins in ((self.raw,dict(site=self.sigs['publisher'],publisher=self.sigs['site']),self.keys,self.expected),
            (self.raw,self.sigs,self.keys,{**self.expected,'tool_slot_sha256':'e'*64}),(self.raw,self.sigs,self.keys,{**self.expected,'sigstore_root_sha256':'e'*64}),
            (self.raw,self.sigs,{**self.keys,'publisher':self.keys['site']},self.expected)):
            with self.assertRaises((ValueError,RuntimeError,Blocked)):
                s.check_grant(raw,sigs,keys,pins,60)


@unittest.skipUnless(sys.platform=="linux","native filesystem and SQLite")
class Point(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'deploy/security'))
        import gf3_maintenance as tool
        self.t=tool;self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.db=self.root/'SQLite.db';media=self.root/tool.MEDIA_DIRECTORY;media.mkdir(mode=0o700)
        mid="20260101000000_Initial"
        with closing(sqlite3.connect(self.db)) as db,db:
            db.executescript('CREATE TABLE employee(id INTEGER PRIMARY KEY,name TEXT); INSERT INTO employee VALUES(1,"saved"); CREATE TABLE __EFMigrationsHistory(MigrationId TEXT PRIMARY KEY,ProductVersion TEXT NOT NULL);')
            db.execute("INSERT INTO __EFMigrationsHistory VALUES (?, '10.0.0')",(mid,))
        self.file=media/('1'*32+'.gif');self.file.write_bytes(b'GIF89a-test')
        self.folder=self.root/'maintenance';self.folder.mkdir(mode=0o700)
        self.meta=tool.final_backup(self.db,self.folder,(mid,),lambda:None,lambda _:None)
        self.v=rev.rb.data.proof(self.db);self.now=150;self.req='c'*32
        self.site=SimpleNamespace(receipts={});self.ctrl=SimpleNamespace(now=lambda:self.now,load=lambda:{'requests':{'b'*32:{'issued':100}}})
        self.prep=SimpleNamespace(__file__='/dev/null');self.r=SimpleNamespace(maintenance_tool=lambda *_:self.t)
        self.rt=rev.Managed.__new__(rev.Managed);self.rt.ctrl=self.ctrl;self.rt.r=self.r;self.rt.prep=self.prep;self.rt.db=lambda:self.db

    def run_point(self,witness=None):
        B={'bundle':self.folder,'receipt':{'request':'b'*32},'transaction':{'backup':self.meta}};pairs=(B,{},dict(release='B'),dict(release='A'),None)
        with patch.object(s,'policy',return_value={}),patch.object(rev,'current_pair',return_value=pairs),patch.object(s,'read',return_value={'binding':{'request':self.req},'drill':{'data':self.v}}):
            return self.rt.recent_point(self.v if witness is None else witness,'B','A',self.req)

    def test_genuine_fenced_full_db_and_orphan_gif_point(self):
        self.assertEqual(self.run_point(),{'request':'b'*32,'manifest_sha256':self.meta['media_manifest_sha256']})
        self.assertEqual((self.folder/self.t.MEDIA_DIRECTORY/self.file.name).read_bytes(),self.file.read_bytes())

    def test_orphan_corrupt_or_history_wrong_version_or_new_write_refused(self):
        for mode in ('modified-gif','wrong-version','new-write'):
            with self.subTest(mode=mode):
                saved=self.file.read_bytes();copyf=self.folder/self.t.MEDIA_DIRECTORY/self.file.name
                if mode=='modified-gif':copyf.write_bytes(b'GIF89a-edit')
                w=copy.deepcopy(self.v)
                if mode=='wrong-version':w['history_sha256']='f'*64
                if mode=='new-write':
                    with closing(sqlite3.connect(self.db)) as db,db:db.execute("INSERT INTO employee VALUES(2,'new')")
                    w=rev.rb.data.proof(self.db)
                with self.assertRaises((ValueError,RuntimeError,Blocked)):self.run_point(w)
                copyf.write_bytes(saved)

    def test_no_recent_fenced_point_falls_back_to_stock_not_permission(self):
        self.now=7500
        with patch.object(rev.rb.Installed,'recent_point',side_effect=Blocked('stock independent point missing')) as stock:
            with self.assertRaises(Blocked):self.run_point()
            stock.assert_called_once()

if __name__=='__main__':unittest.main()
