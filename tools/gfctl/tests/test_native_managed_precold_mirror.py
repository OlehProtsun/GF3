"""Real full stock inventory, real signatures and explicit separation of the two boot phases."""
import ast,base64,importlib.util,io,json,os,sys,tempfile,unittest,zipfile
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
            original=c._scheduler_inventory_rows(**args);unfiltered=c.scheduler_raw_observation_rows(**args);h=c.scheduler_inventory(**args)
            self.assertEqual(c.COLD_KIND,'gf3-same-host-cold-commission/3')
            self.assertEqual(h,c.scheduler_profile_digest(original));self.assertNotEqual(h,c.digest(unfiltered))
            unit.write_bytes(mir.UNIT);unit.chmod(0o644);link.symlink_to(unit)
            new=c._scheduler_inventory_rows(**args);full_new=c.scheduler_raw_observation_rows(**args)
            self.assertEqual(c.scheduler_inventory(**args),c.scheduler_profile_digest(new))
            self.assertNotEqual(c.scheduler_inventory(**args),c.digest(full_new))
            self.assertTrue(prep.exact_addition(unfiltered,full_new,unit,link,mir.UNIT,tx.mirror_scheduler_after))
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


@unittest.skipUnless(os.environ.get('GFCTL_TEST_BACKUP_PRODUCT') and os.environ.get('GFCTL_NATIVE_MEDIA_KIT'),'needs exact product checkout and independently built kit')
class ExactStockMedia(unittest.TestCase):
    def test_prepared_identity_hashes_actual_stock_file_and_every_fresh_boot_field_is_required(self):
        from types import SimpleNamespace
        import hosted_owner_driver as driver
        repo=Path(os.environ['GFCTL_TEST_BACKUP_PRODUCT']).resolve()
        m=module('_exact_boot_stock_format',repo/'tools/gfctl-existing-v1/mirror.py')
        old='663359be-e238-4156-83a5-dc8fbf02364a';new='b5c05be9-d327-41a5-9d81-5ab1bc72a245'
        # Actual numeric values from the earlier signed pre-cold receipt; all remaining payload is synthetic.
        doc={'kind':'gfctl-fixed-readonly-mirror/1','source_dev':64769,'source_ino':502290};raw=m.canon(doc)
        self.assertEqual(raw,q.canon(doc)+b'\n')
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);path=base/'approved.json';path.write_bytes(raw)
            # POSIX room ownership is covered separately by the native private kernel test. Use the real stock decoder here.
            model=SimpleNamespace(CONFIG=base,ROOT=base/'not-mounted',record=m.record,_exact=lambda d,h:self.assertEqual(d,doc),
                raw_file=lambda p,limit,mode:p.read_bytes(),enrollment=lambda v,h:doc,mounts_at=lambda unused:[])
            with patch.object(prep.rel,'mirror_inputs',return_value=(model,b'fixture')),patch.object(prep.rel,'volume',return_value=('gf3-data',base)):
                before=prep.installed_files({});self.assertEqual(before['enrollment_sha256'],m.sha(raw))
                self.assertNotEqual(before['enrollment_sha256'],q.sha(q.canon(doc)))
                path.write_bytes(raw[:-1])
                with self.assertRaises(ValueError):prep.installed_files({})
        proof={**before,'unit_enabled_and_active':True,'kernel_readonly':True,'boot':new}
        recorded={'files':before,'prepared_boot':old};self.assertTrue(all(driver.cold_view_checks(recorded,proof,new).values()))
        for key,bad in (('unit_enabled_and_active',False),('kernel_readonly',False),('boot',old),('enrollment_sha256',q.sha(raw[:-1])),
                        ('source_dev',None),('source_ino',502291)):
            with self.subTest(field=key):self.assertFalse(all(driver.cold_view_checks(recorded,{**proof,key:bad},new).values()))
        self.assertFalse(all(driver.cold_view_checks(recorded,proof,old).values()))
    def test_queue_must_return_to_whole_post_placement_inventory_never_pre_placement(self):
        import hosted_owner_driver as driver
        raw_old='62b7c16c02a7b3bc1cba41711a597f226e49ce63ab251ad39f23bc2497e50143'
        raw_after='2ca4711ce0762688002f4777a2451d7f5d909f5d5d0258632e7ce21644e06adc'
        old,fresh=(q.sha(q.canon({'unit_test_only':s,'domain':'gf3-same-host-scheduler/3'})) for s in ('pre','post'))
        mirror={'scheduler_before':old,'scheduler_after':fresh,'exact_two_scheduler_entries_added':True,'scheduler_domain':'gf3-same-host-scheduler/3','raw_scheduler_before':raw_old,'raw_scheduler_after':raw_after}
        signed={'scheduler_sha256':fresh,'scheduler_domain':'gf3-same-host-scheduler/3'}
        self.assertTrue(driver.restored_scheduler(fresh,signed,mirror))
        for bad in (old,raw_after,raw_old,None,'7'*64):self.assertFalse(driver.restored_scheduler(bad,signed,mirror))
        for bad in ({'scheduler_before':fresh},{'scheduler_after':old},{'exact_two_scheduler_entries_added':False},{'scheduler_domain':'v1'},{'raw_scheduler_after':fresh}):
            with self.assertRaises(ValueError):driver.restored_scheduler(fresh,signed,{**mirror,**bad})
        with self.assertRaises(ValueError):driver.restored_scheduler(old,{**signed,'scheduler_sha256':old},mirror)
    def test_dashboard_and_managed_readers_accept_only_identical_exact_built_bytes(self):
        import hosted_dashboard as dashboard,hosted_dashboard_guest as viewer,hosted_managed_release_media as releases
        import managed_target_entry as native,hosted_owner_contract as contract
        repo=Path(os.environ['GFCTL_TEST_BACKUP_PRODUCT']).resolve();kit=Path(os.environ['GFCTL_NATIVE_MEDIA_KIT']).resolve()
        source=lambda p:hosted.checked('/usr/bin/git','-C',repo,'show',q.SOURCE+':'+p)
        self.assertEqual(hosted.checked('/usr/bin/git','-C',repo,'rev-parse','HEAD').decode().strip(),q.SOURCE)
        idx=(kit/'kit.json').read_bytes();self.assertEqual(q.sha(idx),'952f791ded054995b1a8feb4250df130ed26a8fbda6f7deedb6206bc7501c816')
        record=json.loads(idx);self.assertEqual(record['source'],q.SOURCE)
        self.assertEqual(record['tree'],hosted.checked('/usr/bin/git','-C',repo,'rev-parse',q.SOURCE+'^{tree}').decode().strip())
        files={i['name']:i for i in record['members'].values()}
        self.assertEqual(set(files)|{'kit.json'},{e.name for e in kit.iterdir()});self.assertEqual(len(files),15)
        for n,i in files.items():
            f=kit/n;self.assertTrue(f.is_file() and not f.is_symlink() and f.name==n)
            b=f.read_bytes();self.assertEqual((len(b),q.sha(b)),(i['bytes'],i['sha256']))
        control=source('deploy/security/gf3_same_host_control.py')
        self.assertEqual(control,(kit/'gf3_same_host_control.py').read_bytes())
        self.assertEqual({q.sha(control),contract.CONTROL_SHA,viewer.MANAGED_CONTROL_SHA,dashboard.MANAGED_CONTROL_SHA},{q.CONTROL_SHA})
        ap=(kit/'gfctl-live-r4.pyz').read_bytes();self.assertEqual((q.sha(ap),len(ap)),(q.BUNDLE,q.BUNDLE_BYTES))
        with zipfile.ZipFile(io.BytesIO(ap)) as app:
            client=source('tools/gfctl-live-placement/client.py')
            self.assertEqual(app.read('assets/client.py'),client);self.assertEqual(q.sha(client),viewer.CLIENT_SHA)
            reader=source('tools/gfctl/gfctl/core/migrations.py')
            with zipfile.ZipFile(io.BytesIO(app.read('wheels/gfctl-2.0.0-py3-none-any.whl'))) as wheel:
                self.assertEqual(wheel.read('gfctl/core/migrations.py'),reader)
            self.assertEqual(q.sha(reader),native.PINNED_SCHEMA_READER)
        # Native host preparers; this is actual media assembly, not fabricated KVM or a guest grant.
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);tree=root/'tree';inputs=tree/'qualification/inputs';pub=tree/'qualification/keys';keys=root/'keys'
            inputs.mkdir(parents=True);pub.mkdir();keys.mkdir(mode=0o700)
            with self.assertRaisesRegex(ValueError,'exact-stock-managed-control-required'):
                dashboard.media(tree,keys,hosted.checked,hosted.save,control+b'# changed\n')
            self.assertEqual(list(keys.iterdir()),[]);self.assertEqual(list(inputs.iterdir()),[])
            dashboard.media(tree,keys,hosted.checked,hosted.save,control)
            self.assertEqual((inputs/'gf3_same_host_control.py').read_bytes(),control)
            self.assertEqual((tree/'qualification/hosted_dashboard_guest.py').read_bytes(),(D/'hosted_dashboard_guest.py').read_bytes())
            # Dashboard-only media now includes both immutable import dependencies; full owner assembly checks existing bytes.
            from hosted_owner_driver import require_dashboard_media
            for n in ('hosted_dashboard_boundary.py','hosted_pty_boundary.py'):
                self.assertEqual((tree/'qualification'/n).read_bytes(),(D/n).read_bytes())
            require_dashboard_media(tree/'qualification')
            boundary=tree/'qualification/hosted_pty_boundary.py';raw=boundary.read_bytes()
            boundary.write_bytes(raw+b'# altered fixture only')
            with self.assertRaisesRegex(ValueError,'exact-dashboard-boundary-media-required'):
                require_dashboard_media(tree/'qualification')
            boundary.write_bytes(raw)
            require_dashboard_media(tree/'qualification')
            self.assertNotEqual((pub/'dashboard.pem').read_bytes(),(pub/'dashboard-reader.pub').read_bytes())
            stage=root/'stage';stage.mkdir();releases.fixed_product_media(repo,stage,hosted.checked,hosted.save)
            for out,n in (('locked-effect-engine.py','gf3_release.py'),('workload-mirror.py','mirror.py'),('startup-enroll.py','startup_enroll.py'),('setup-transactions.py','transactions.py')):
                self.assertEqual((stage/out).read_bytes(),(kit/n).read_bytes())
            self.assertEqual((stage/'effect-engine-sha256').read_bytes(),files['gf3_release.py']['sha256'].encode('ascii'))
