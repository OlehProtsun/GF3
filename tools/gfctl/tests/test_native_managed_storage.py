"""Private admission / immutable subprocess-independent contract tests. These do not replace the real guest."""
import io
import os
from pathlib import Path
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

LAB=Path(__file__).resolve().parents[1]/'lab/single_host'
sys.path.insert(0,str(LAB))
import qualification as q
import hosted_managed_storage as storage
import hosted_managed_storage_driver as driver


def arc(entries):
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf,mode='w:') as w:
        for path,raw,typ in entries:
            ti=tarfile.TarInfo(path);ti.type=typ;ti.size=len(raw) if ti.isreg() else 0
            if typ==tarfile.SYMTYPE:ti.linkname='/not-a-source'
            w.addfile(ti,io.BytesIO(raw) if ti.isreg() else None)
    buf.seek(0);return buf


class StorageQualification(unittest.TestCase):
    def setUp(self):
        self.md=b'platform-doc';self.cfg=b'config-doc'
        self.slot=SimpleNamespace(platform='sha256:'+q.sha(self.md),config='sha256:'+q.sha(self.cfg))
        self.members=[('blobs/sha256/'+q.sha(b),b,tarfile.REGTYPE) for b in (self.md,self.cfg)]
    def test_signed_descriptors_only_never_extract_tar_or_accept_aliases(self):
        self.assertEqual(storage._blobs(arc([('not-used',b'q',tarfile.REGTYPE),*self.members]),self.slot),(self.md,self.cfg))
        first,second=self.members
        for entries in [[first],[first,first,second],[(first[0],b'changed',tarfile.REGTYPE),second],[(first[0],b'',tarfile.SYMTYPE),second],
                        [('x/../'+first[0],first[1],tarfile.REGTYPE),second]]:
            with self.subTest(entries=entries),self.assertRaises(ValueError):storage._blobs(arc(entries),self.slot)
    def test_partial_or_earlier_stage_is_not_an_empty_new_namespace(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/'isolated-cache';s=root/'stage.json'
            with patch.object(storage,'ROOT',root),patch.object(storage,'STAGE',s),patch.object(q,'read',side_effect=lambda p,n:p.read_bytes()):
                self.assertIsNone(storage.staged_digest());root.mkdir(mode=0o700)
                with self.assertRaisesRegex(ValueError,'no-replay'):storage.staged_digest()
                s.write_bytes(q.canon({'previous':'a'}));one=storage.staged_digest()
                s.write_bytes(q.canon({'previous':'b'}));self.assertNotEqual(one,storage.staged_digest())
    def test_readback_not_another_vm_or_a_completed_cleanup_without_terminal_ledger(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);stage=root/'stage.json';complete=root/'complete.json';cache=root/'private-cache';vm='a1'
            s={'kind':storage.SCOPE,'vm':vm,'request':'a'*32,'stale':'gfart-'+'1'*32,'allocated':12<<20,'generation':1,
               **storage.perm.DENIAL}
            stage.write_bytes(q.canon(s))
            rd=lambda p,n:p.read_bytes();lt={'owner':'v2','requests':{}};ct=SimpleNamespace(state=root/'control.json',load=lambda:lt)
            with patch.multiple(storage,SITE=root,ROOT=root,STAGE=stage,COMPLETE=complete,CACHE=cache),patch.object(q,'read',side_effect=rd):
                self.assertEqual(storage.terminal(ct,{'vm_uuid':vm})['phase'],'staged')
                with self.assertRaises(ValueError):storage.terminal(ct,{'vm_uuid':'wrong'})
                rid='b'*32
                c={'kind':storage.SCOPE,'phase':'complete','vm':vm,'stage':q.sha(stage.read_bytes()),'control_request':rid,
                   'object':s['stale'],'allocated_bytes':s['allocated'],**storage.perm.DENIAL}
                complete.write_bytes(q.canon(c))
                with self.assertRaises((ValueError,KeyError)):storage.terminal(ct,{'vm_uuid':vm})
                lt['requests'][rid]={'action':'storage-clean-one','status':'cache-refused'}
                with self.assertRaisesRegex(ValueError,'inconsistent'):storage.terminal(ct,{'vm_uuid':vm})
                lt['requests'][rid]['status']='cache-completed'
                self.assertEqual(storage.terminal(ct,{'vm_uuid':vm}),c)
                p=cache/'storage-v1'/'objects';p.mkdir(parents=True);(p/s['stale']).touch()
                with self.assertRaises(ValueError):storage.terminal(ct,{'vm_uuid':vm})

    @unittest.skipUnless(Path('/usr/bin/openssl').is_file() and hasattr(os,'memfd_create'),'actual OpenSSL from supported Linux')
    def test_purpose_separation_and_real_storage_signature(self):
        import hosted
        with tempfile.TemporaryDirectory() as td:
            path=Path(td);names=('storage','owner','passive','hyper','release','other');pub={}
            for n in names:
                hosted.checked('/usr/bin/openssl','genpkey','-algorithm','ED25519','-out',path/n)
                pub[n]=hosted.checked('/usr/bin/openssl','pkey','-in',path/n,'-pubout')
            nonce='0f'*16
            g={'kind':storage.perm.KIND,'scope':storage.perm.SCOPE,'product':q.SOURCE,'test_issuer_only':True,
               **storage.perm.DENIAL,'issued':1,'expires':25,'verb':'arm-terminal','action':storage.ACTIONS[1],
               'request':nonce,'approval':None,'reviewed_issued':None,'stale_boot':None,'stale_generation':None,
               'vm_uuid':'00000001-1111-2222-3333-112233445566',
               **{k:'a'*64 for k in ('witness_sha256','machine_sha256','boot_sha256','console_sha256','programs_sha256','basis_sha256')}}
            raw=q.canon(g);signature=hosted.lab_sign(path,'storage',raw)
            # This must be an actual registered, separately signed terminal verb on the integrated branch.
            self.assertLessEqual(set(storage.ACTIONS),storage.perm.TTY)
            def role(p,maximum):
                if p==storage.PUB:return pub['storage']
                self.assertEqual(p,q.KEYS/'managed-release.pem');return pub['release']
            with patch.object(q,'read',side_effect=role):
                check=lambda payload,sig,owner:storage.verify_storage_grant(payload,sig,pub[owner],[pub['hyper'],pub['passive']])
                self.assertEqual(check(raw,signature,'owner'),g)
                for key in ('owner','passive','hyper','release','other'):
                    with self.subTest(key=key),self.assertRaises(ValueError):check(raw,hosted.lab_sign(path,key,raw),'owner')
                with self.assertRaises(ValueError):check(raw,signature,'storage')
                with self.assertRaises(ValueError):check(raw,signature,'release')
                with self.assertRaises(ValueError):check(q.canon({**g,'action':storage.ACTIONS[0]}),signature,'owner')
                wrong=q.canon({**g,'action':'v2-backup'})
                with self.assertRaises(ValueError):check(wrong,hosted.lab_sign(path,'storage',wrong),'owner')
                prod=q.canon({**g,'production_authorized':True})
                with self.assertRaises(ValueError):check(prod,hosted.lab_sign(path,'storage',prod),'owner')
