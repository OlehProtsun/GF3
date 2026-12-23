"""Real Ubuntu genisoimage regression for the synthetic owner login files. Never print their values or hashes."""
import os,re,secrets,shutil,stat,subprocess,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[3];D=ROOT/'tools/gfctl/lab/single_host';sys.path.insert(0,str(D))
import hosted as h
def dirs(p):
    for n in ('sandbox-input','old','new'):(p/n).mkdir(mode=0o700)
    original={'manager-name':('lab-'+secrets.token_hex(8)).encode(),'manager-password':('%06d'%secrets.randbelow(1000000)).encode()}
    for n,v in original.items():
        dest=p/'sandbox-input'/n
        with os.fdopen(os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as f:f.write(v)
    return original
class PhysicalMedia(unittest.TestCase):
    def test_exact_published_original_without_owner_option_remains_unchanged(self):
        history=Path(os.environ.get('GFCTL_NATIVE_HISTORY',ROOT));raw=h.read_blob(history,h.LEGACY_NATIVE,h.PILOT+'controller.py',512<<10)
        self.assertEqual(h.q.sha(raw),h.NATIVE_SECTION)
        for enabled in (False,True):
            for rescue in (False,True):
                inputs,boot=h.boot_adapter(raw,ROOT,rescue=rescue,owner_restore_auth=enabled)
                self.assertEqual(('stage_owner_login_record' in boot.__code__.co_names),enabled)
                self.assertIn('link',boot.__code__.co_names);self.assertEqual(inputs.__name__,'inputs')
        self.assertRaises(ValueError,h.boot_adapter,raw+b'\n',ROOT,owner_restore_auth=True)
    def test_real_rock_ridge_header_changed_only_in_link_count_and_both_preserve_identical_private_bytes(self):
        gen=shutil.which('genisoimage');info=shutil.which('isoinfo')
        self.assertTrue(gen and info,'real genisoimage/isoinfo required for this dedicated post-setup check')
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);val=dirs(p)
            for n in val:os.link(p/'sandbox-input'/n,p/'old'/n)
            for tag,count in [('old',2),('new',1)]:
                if tag=='new':
                    for n in val:(p/'old'/n).unlink();h.stage_owner_login_record(p/'sandbox-input',p/'new',n)
                iso=p/(tag+'.iso')
                subprocess.run([gen,'-quiet','-R','-J','-uid','0','-gid','0','-file-mode','0400','-dir-mode','0555',
                    '-V','GF3TEST','-o',iso,p/tag],check=True,capture_output=True,timeout=10)
                listing=subprocess.check_output([info,'-R','-l','-i',iso],timeout=10)
                rows={}
                for n,body in val.items():
                    line=next(v for v in listing.splitlines() if v.rstrip().endswith(b'  '+n.encode()))
                    flags,links,uid,gid,size=line.split()[:5]
                    rows[n]=(flags,int(links),int(uid),int(gid),int(size))
                    self.assertEqual(rows[n],(b'-r--------',count,0,0,len(body)))
                    extracted=subprocess.check_output([info,'-R','-i',iso,'-x','/'+n],timeout=10)
                    self.assertTrue(extracted==body,'synthetic image payload mismatch')
                    self.assertTrue(os.stat(p/tag/n).st_nlink==count)
            for n in val:
                st=(p/'sandbox-input'/n).stat();dt=(p/'new'/n).stat()
                self.assertEqual((st.st_nlink,dt.st_nlink),(1,1));self.assertNotEqual(st.st_ino,dt.st_ino)
    def test_fixed_filename_bytes_exclusive_destination_no_foreign_multilink_or_writable_source(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);dirs(p);a,b=p/'sandbox-input',p/'new';n='manager-name'
            os.link(a/n,p/'extra')
            with self.assertRaises(ValueError):h.stage_owner_login_record(a,b,n)
            self.assertFalse((b/n).exists());(p/'extra').unlink()
            os.chmod(a/n,0o644)
            with self.assertRaises(ValueError):h.stage_owner_login_record(a,b,n)
            os.chmod(a/n,0o600)
            with self.assertRaises(ValueError):h.stage_owner_login_record(a,b,'../manager-name')
            h.stage_owner_login_record(a,b,n);st=(b/n).stat()
            with self.assertRaises(FileExistsError):h.stage_owner_login_record(a,b,n)
            self.assertTrue(os.path.samestat((b/n).stat(),st))
            pw='manager-password';(a/pw).write_bytes(b'illegal')
            with self.assertRaises(ValueError):h.stage_owner_login_record(a,b,pw)
            self.assertFalse((b/pw).exists())
    def test_early_native_kernel_stat_never_transfers_credentials_or_accepts_old_link_count(self):
        ok=b'0:0:400:1:20\n0:0:400:1:6\n';calls=[]
        def ssh(out,code=0,stderr=b''):
            def invoke(cmd,**kwargs):calls.append(cmd);return SimpleNamespace(stdout=out,stderr=stderr,returncode=code)
            return invoke
        facts=h.login_media_stat(ssh(ok));self.assertIs(facts['values_exported'],False);self.assertIs(facts['kernel_link_count_one'],True)
        self.assertIn('/usr/bin/stat',calls[-1]);self.assertNotIn('cat ',calls[-1]);self.assertNotIn('%n',calls[-1])
        for bad in (ok.replace(b':1:',b':2:'),ok.replace(b':400:',b':444:'),ok.replace(b'0:0:',b'1:0:'),ok+b'extra\n'):
            with self.assertRaises(ValueError):h.login_media_stat(ssh(bad))
        for tool in ('hosted_managed_restore.py','hosted_managed_canary.py'):
            text=(D/tool).read_text()
            for name in ('manager-name','manager-password'):self.assertIn("q.read(MEDIA/'"+name+"'",text)
if __name__=='__main__':unittest.main()
