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
    def test_reopens_separate_trial_against_its_historical_point(self):
        import json,shutil,sqlite3
        from contextlib import closing
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);source=base/'points';root=base/'trial';source.mkdir(0o700);root.mkdir(0o700)
            rid='a'*32;key='c'*32;point=source/('local-'+rid);point.mkdir(0o700)
            gif=point/storage.iv.MEDIA/(key+'.gif');gif.parent.mkdir(0o700);gif.write_bytes(b'GIF89a')
            db=point/storage.iv.DB
            with closing(sqlite3.connect(db)) as con:
                con.executescript("CREATE TABLE __EFMigrationsHistory(MigrationId TEXT,ProductVersion TEXT);"
                    "INSERT INTO __EFMigrationsHistory VALUES('20260101000000_Initial','10.0');"
                    "CREATE TABLE communication_message (gif_attachment_json TEXT);")
                con.execute('INSERT INTO communication_message VALUES(?)',(json.dumps({'key':key,'size':6}),));con.commit()
            for f in (db,gif):f.chmod(0o600)
            files=[{'name':f.relative_to(point).as_posix(),'mode':'0600',**storage.iv.fileinfo(f,storage.iv.MAX_DB,private=True)[0]}
                   for f in (db,gif)]
            manifest=point/storage.iv.MANIFEST
            manifest.write_bytes(q.canon({'point':point.name,'files':files,'ef_history':[['20260101000000_Initial','10.0']]}))
            manifest.chmod(0o600)
            members={f.relative_to(point).as_posix():[storage._node(f),storage.iv.fileinfo(f,storage.iv.MAX_DB,private=True)[0]]
                     for f in (manifest,db,gif)}
            clone=root/point.name;shutil.copytree(point,clone);intent=root/('intent-'+rid+'.json')
            note={'kind':'gfctl-local-restore-copy-intent/1','request':rid,'manifest_sha256':members[manifest.name][1]['sha256'],
                  'source_site':'historical-test-site','destination_parent':storage._node(root)}
            intent.write_bytes(q.canon(note)+b'\n');intent.chmod(0o600)
            see=lambda:storage._restore_shelf(root,source,{rid:members},'historical-test-site')
            before=see();self.assertEqual(set(before),{rid});self.assertTrue(q.match(q.H64,before[rid]))
            # Business content changed later elsewhere; never compare this historical trial with that DB.
            later=base/'later.db';shutil.copy2(db,later)
            with closing(sqlite3.connect(later)) as c:
                c.execute("INSERT INTO __EFMigrationsHistory VALUES('20260102000000_Next','10.0')");c.commit()
            self.assertEqual(see(),before)
            (clone/gif.relative_to(point)).write_bytes(b'GIF87b')
            with self.assertRaisesRegex(ValueError,'diverged'):see()
            shutil.copyfile(gif,clone/gif.relative_to(point));self.assertEqual(see(),before)
            (clone/manifest.name).write_bytes(b'{"synthetic":false}\n')
            with self.assertRaisesRegex(ValueError,'byte-exact'):see()
            shutil.copyfile(manifest,clone/manifest.name)
            intent.write_bytes(q.canon({**note,'request':'f'*32}))
            with self.assertRaisesRegex(ValueError,'intent'):see()
            intent.unlink()
            with self.assertRaisesRegex(ValueError,'incomplete'):see()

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
            opened={'a'*32:'f'*64};attested={'protected_restore_count':1,'protected_restores_sha256':q.sha(q.canon(opened))}
            s={**attested,'kind':storage.SCOPE,'vm':vm,'request':'a'*32,'stale':'gfart-'+'1'*32,'allocated':12<<20,'generation':1,
               **storage.perm.DENIAL}
            stage.write_bytes(q.canon(s))
            rd=lambda p,n:p.read_bytes();lt={'owner':'v2','requests':{}};ct=SimpleNamespace(state=root/'control.json',load=lambda:lt)
            with patch.multiple(storage,SITE=root,ROOT=root,STAGE=stage,COMPLETE=complete,CACHE=cache),patch.object(q,'read',side_effect=rd):
                self.assertEqual(storage.terminal(ct,{'vm_uuid':vm})['phase'],'staged')
                with self.assertRaises(ValueError):storage.terminal(ct,{'vm_uuid':'wrong'})
                rid='b'*32
                c={**attested,'kind':storage.SCOPE,'phase':'complete','vm':vm,'stage':q.sha(stage.read_bytes()),'control_request':rid,
                   'object':s['stale'],'allocated_bytes':s['allocated'],**storage.perm.DENIAL}
                complete.write_bytes(q.canon(c))
                with self.assertRaises((ValueError,KeyError)):storage.terminal(ct,{'vm_uuid':vm})
                lt['requests'][rid]={'action':'storage-clean-one','status':'cache-refused'}
                with self.assertRaisesRegex(ValueError,'inconsistent'):storage.terminal(ct,{'vm_uuid':vm})
                lt['requests'][rid]['status']='cache-completed'
                with patch.object(storage,'_shelves',return_value=({},opened)):
                    self.assertEqual(storage.terminal(ct,{'vm_uuid':vm}),c)
                with patch.object(storage,'_shelves',return_value=({},{'b'*32:'f'*64})):
                    with self.assertRaisesRegex(ValueError,'different-restore'):storage.terminal(ct,{'vm_uuid':vm})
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
