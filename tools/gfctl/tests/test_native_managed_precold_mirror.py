"""Real full stock inventory, real signatures and explicit separation of the two boot phases."""
import ast,base64,importlib.util,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3];D=ROOT/'tools/gfctl/lab/single_host';sys.path.insert(0,str(D))
import qualification as q,hosted,hosted_owner_guest as owner,hosted_precold_mirror as prep

def module(name,p):
    spec=importlib.util.spec_from_file_location(name,p);x=importlib.util.module_from_spec(spec);spec.loader.exec_module(x);return x
class Permission(unittest.TestCase):
    def test_third_separate_pre_cold_signature_binds_boot_programs_request_and_whole_inventory(self):
        names=('pre-cold-mirror','managed-release','managed-lifecycle','storage','owner','console','passive')
        with tempfile.TemporaryDirectory() as tmp:
            k=Path(tmp);pub={}
            for n in names:
                hosted.checked('/usr/bin/openssl','genpkey','-algorithm','ED25519','-out',k/n)
                pub[n]=hosted.checked('/usr/bin/openssl','pkey','-in',k/n,'-pubout')
            g={'verb':'prepare-readonly-view','action':None,'vm_uuid':'d'*36,'boot_sha256':'5'*64,'machine_sha256':'6'*64,
               'request':'9'*32,'basis_sha256':'2'*64,'programs_sha256':'7'*64,'expires':100}
            sig=hosted.lab_sign(k,'pre-cold-mirror',q.canon(prep.binding(g)))
            outer={n:'verified-separately' for n in ('grant','owner_signature','console_signature')}
            shape={**outer,'mirror_signature':base64.b64encode(sig).decode()}
            with patch.object(prep.q,'read',side_effect=lambda path,cap:pub[path.name.split('.')[0]]):
                owner.role_signatures(shape,g,q.canon(g),pub['owner'],[pub['console'],pub['passive']])
                g2={**g,'verb':'enroll-existing-data'};sig2=hosted.lab_sign(k,'pre-cold-mirror',q.canon(prep.binding(g2)))
                owner.role_signatures({**outer,'startup_signature':base64.b64encode(sig2).decode()},g2,q.canon(g2),pub['owner'],[pub['console'],pub['passive']])
                for v in (shape,{**outer,'startup_signature':shape['mirror_signature']}):
                    with self.assertRaises((ValueError,RuntimeError)):owner.role_signatures(v,g2,q.canon(g2),pub['owner'],[pub['console'],pub['passive']])
                for grant,key,env in ((g,pub['pre-cold-mirror'],shape),({**g,'verb':'publish'},pub['owner'],shape),
                   ({**g,'action':'activate-v2'},pub['owner'],shape),({**g,'boot_sha256':'6'*64},pub['owner'],shape),
                   ({**g,'basis_sha256':'9'*64},pub['owner'],shape),({**g,'programs_sha256':'4'*64},pub['owner'],shape),
                   (g,pub['owner'],outer),(g,pub['owner'],{**shape,'storage_signature':'extra'})):
                    with self.assertRaises((ValueError,RuntimeError)):
                        owner.role_signatures(env,grant,q.canon(grant),key,[pub['console'],pub['passive']])
    def test_same_bytes_three_physical_inodes_cannot_be_substituted(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);files=[p/n for n in ('enrolled-volume','.gfctl-volume-id','enrolled-generation')]
            for x in files:x.write_bytes(b'actual immutable marker\n')
            nodes=lambda:[[x.stat().st_dev,x.stat().st_ino] for x in files];original=nodes()
            physical={'volume_inode':[p.stat().st_dev,p.stat().st_ino]};entry={'source_inodes':[original[0],original[2]],'marker_inode':original[1],'volume_identity':physical}
            prep.same_nodes(entry,nodes(),physical)
            for x in files:
                replacement=p/'new';replacement.write_bytes(x.read_bytes());replacement.replace(x)
                with self.assertRaises(ValueError):prep.same_nodes(entry,nodes(),physical)
    def test_no_running_service_or_new_publication_in_precold_and_no_enrollment_in_v2(self):
        def calls(file,name):
            x=ast.parse((D/file).read_text());f=next(n for n in x.body if isinstance(n,ast.FunctionDef) and n.name==name)
            return {c.func.attr if isinstance(c.func,ast.Attribute) else c.func.id for c in ast.walk(f) if isinstance(c,ast.Call)
                    and isinstance(c.func,(ast.Name,ast.Attribute))}
        before=calls('hosted_precold_mirror.py','prepare')
        self.assertTrue({'_place_locked','_place_files','exact_addition'}<=before)
        self.assertFalse({'publish','write_state','systemctl','_attach','boot','systemd_ready'}&before)
        after=calls('hosted_managed_release.py','stage_inputs')
        self.assertFalse({'_place_locked','_place_files','systemctl','app_marker','_attach','boot'}&after)
        self.assertTrue({'volume_stamp','mirror_view','trusted_publication'}<=after)
        live=ast.parse((D/'hosted_precold_mirror.py').read_text())
        self.assertFalse(any(isinstance(n,ast.Constant) and n.value in ('\\\\n',b'v2\\\\n') for n in ast.walk(live)))

@unittest.skipUnless(os.environ.get('GFCTL_TEST_BACKUP_PRODUCT'),'needs exact product checkout')
class Scheduler(unittest.TestCase):
    def test_original_inventory_changes_only_for_two_expected_entries_and_not_for_extra(self):
        root=Path(os.environ['GFCTL_TEST_BACKUP_PRODUCT'])
        c=module('_precold_real_stock',root/'deploy/security/gf3_same_host_control.py')
        tx=module('_precold_real_stock_tx',root/'tools/gfctl-existing-v1/transactions.py')
        mir=module('_precold_real_stock_worker',root/'tools/gfctl-existing-v1/mirror.py')
        # Stock sealed_read checks every physical ancestor; on Ubuntu /tmp is 01777.
        # Keep the positive fixture below its verified real owner HOME, never exempt /tmp.
        uid=os.geteuid();home=Path.home()
        c.trusted_directory(home,uid)
        with tempfile.TemporaryDirectory(dir=home,prefix='.gf3-scheduler-test-') as td:
            units=Path(td)/'units';units.mkdir();w=units/'multi-user.target.wants';w.mkdir()
            existing=units/'original.service';existing.write_bytes(b'original local scheduler input\n');existing.chmod(0o644)
            unit=units/mir.SERVICE;link=w/mir.SERVICE
            args={'uid':uid,'roots':(units,),'at_spools':(),'jobs':('/usr/bin/true',)}
            original=c._scheduler_inventory_rows(**args);h=c.scheduler_inventory(**args)
            unit.write_bytes(mir.UNIT);unit.chmod(0o644);link.symlink_to(unit)
            new=c._scheduler_inventory_rows(**args);self.assertEqual(c.scheduler_inventory(**args),c.digest(new))
            self.assertNotEqual(c.scheduler_inventory(**args),h)
            self.assertTrue(prep.exact_addition(original,new,unit,link,mir.UNIT,tx.mirror_scheduler_after))
            extra=w/'unexpected.service';extra.write_bytes(b'not approved\n')
            with self.assertRaises(ValueError):prep.exact_addition(original,c._scheduler_inventory_rows(**args),unit,link,mir.UNIT,tx.mirror_scheduler_after)
            extra.unlink();existing.write_bytes(b'other changes\n')
            with self.assertRaises(ValueError):prep.exact_addition(original,c._scheduler_inventory_rows(**args),unit,link,mir.UNIT,tx.mirror_scheduler_after)
            with self.assertRaises(ValueError):prep.exact_addition(original,new[::-1],unit,link,mir.UNIT,tx.mirror_scheduler_after)
            # Even a sticky, private-grandchild analogue of the runner's /tmp must refuse.
            unsafe=Path(td)/'public-tmp';unsafe.mkdir();unsafe.chmod(0o1777)
            subtree=unsafe/'private-0700';subtree.mkdir(mode=0o700)
            target=subtree/'gf.service';target.write_bytes(mir.UNIT);target.chmod(0o644)
            (subtree/'alias.service').symlink_to(target)
            with self.assertRaisesRegex(c.Refused,'untrusted same-host control directory'):
                c._scheduler_inventory_rows(**{**args,'roots':(subtree,)})
