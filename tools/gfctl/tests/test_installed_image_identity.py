"""Offline ordinary-image contracts for legacy config IDs and descriptor-backed platform IDs.
Synthetic GF3-shaped metadata; does not claim a native GF3 installation or a real legacy daemon.
"""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from test_installed_bootstrap import host, image_fixture, objects


def descriptor(m, raw):
    return {"mediaType":host.OCI_MANIFEST,"digest":m["image_digest"],"size":len(raw),
            "platform":{"os":"linux","architecture":"amd64"}}


class ImageIdentity(unittest.TestCase):
    def setUp(self):
        self.m,self.raw,self.cfg,self.obj=image_fixture()
        self.source=host.signed_image_source(self.m,self.raw,self.cfg)
        self.desc=descriptor(self.m,self.raw)
        self.native={**deepcopy(self.obj),"Id":self.m["image_digest"],"Descriptor":self.desc}
    def q(self, obj):
        return host.local_image_identity(self.m,self.source,obj)
    def row(self,identity):
        _,row,net,rid=objects()
        row["Image"]=identity["runtime_image_id"]
        row["Config"]["Image"]=host.REPO+self.m["image_digest"]
        if identity["id_semantics"]=="descriptor-platform-id":row["ImageManifestDescriptor"]=deepcopy(self.desc)
        return row,net,rid

    def test_both_full_routes_from_signed_raw_inputs_to_an_independently_observed_container(self):
        for obj,mode in ((self.obj,"config-id-match"),(self.native,"descriptor-platform-id")):
            i=self.q(obj);row,n,r=self.row(i)
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as path:
                p=Path(path);(p/host.OCI_PLATFORM_FILE).write_bytes(self.raw);(p/host.OCI_CONFIG_FILE).write_bytes(self.cfg)
                reads=[[obj],[obj],[row],[n]] if mode=="config-id-match" else [[obj],[row],[n]]
                with patch.object(host,"MEDIA",p),patch.object(host,"trusted"),patch.object(host,"djson",side_effect=reads) as d:
                    self.assertIs(host.observed_row(self.m,r),row)
                    self.assertEqual([x.args[:2] for x in d.call_args_list],[("image","inspect")]*(2 if mode=="config-id-match" else 1)+[("container","inspect"),("network","inspect")])
                    if mode=="config-id-match":self.assertEqual(d.call_args_list[1].args[-1],self.m["image_id"])
                self.assertEqual(i["id_semantics"],mode)
                self.assertNotEqual(i["platform_digest"],i["config_digest"])
                rec=host.container_record(self.m,r,i)
                with patch.object(host,"doc",return_value=rec):
                    self.assertEqual(host.c_id(self.m,i),r)

    def test_raw_bytes_are_content_addressed_in_both_directions(self):
        for pm,pc in ((self.raw+b" ",self.cfg),(self.raw,self.cfg+b" "), (b"",self.cfg),(self.raw,b"")):
            with self.subTest(sizes=(len(pm),len(pc))),self.assertRaises(host.Refused):host.signed_image_source(self.m,pm,pc)
        other=json.loads(self.raw);other["config"]["size"]+=1
        raw=json.dumps(other).encode()
        with self.assertRaises(host.Refused):host.signed_image_source({**self.m,"image_digest":host.raw_digest(raw)},raw,self.cfg)
    def test_missing_or_changed_layer_chain_is_rejected(self):
        for root in (None,{"Type":"layers","Layers":[]},{"Type":"layers","Layers":list(reversed(self.obj["RootFS"]["Layers"]))},
                     {"Type":"layers","Layers":self.obj["RootFS"]["Layers"][:1]},{"Type":"other","Layers":self.obj["RootFS"]["Layers"]}):
            with self.subTest(root=root),self.assertRaises(host.Refused):self.q({**self.native,"RootFS":root})
    def test_malformed_pinned_configuration_is_not_an_identity(self):
        for field,value in (("architecture","arm64"),("config",{}),("rootfs",{"type":"layers","diff_ids":["wrong"]})):
            cfg=json.loads(self.cfg);cfg[field]=value;cfg=json.dumps(cfg).encode()
            man=json.loads(self.raw);man["config"].update(digest=host.raw_digest(cfg),size=len(cfg));raw=json.dumps(man).encode()
            with self.subTest(field=field),self.assertRaises(host.Refused):
                host.signed_image_source({**self.m,"image_digest":host.raw_digest(raw),"image_id":host.raw_digest(cfg)},raw,cfg)
    def test_runtime_shape_selects_store_contract_not_either_digest(self):
        for obj in ({**self.obj,"Id":self.m["image_digest"]},{**self.native,"Id":self.m["image_id"]},
                    {**self.native,"Id":"sha256:"+"0"*64},{**self.native,"Descriptor":{}},{**self.native,"Descriptor":{**self.desc,"mediaType":[]}},
                    {**self.native,"Descriptor":{**self.desc,"size":len(self.raw)+1}},
                    {**self.native,"Descriptor":{**self.desc,"mediaType":"application/vnd.oci.image.index.v1+json"}},
                    {**self.native,"Descriptor":{**self.desc,"platform":{"os":"linux","architecture":"arm64"}}}):
            with self.subTest(descriptor=obj.get("Descriptor"),image=obj["Id"]),self.assertRaises(host.Refused):self.q(obj)
    def test_foreign_repo_revision_or_local_startup_config_refused(self):
        for patch_ in ({"RepoDigests":[]},{"RepoDigests":[host.REPO+self.m["image_id"]]},
                       {"Config":{**self.obj["Config"],"User":"root"}},{"Config":{**self.obj["Config"],"Cmd":0}},
                       {"Config":{**self.obj["Config"],"Labels":{"org.opencontainers.image.revision":"0"*40}}},
                       {"Config":{**self.obj["Config"],"Env":["LANG=other"]}}):
            with self.subTest(fields=list(patch_)),self.assertRaises(host.Refused):self.q({**self.native,**patch_})
    def test_missing_contradictory_container_descriptor_image_ref_and_enrollment_refused(self):
        i=self.q(self.native);row,n,r=self.row(i)
        for bad in ({"ImageManifestDescriptor":None},{"ImageManifestDescriptor":{**self.desc,"digest":self.m["image_id"]}},
                    {"Image":self.m["image_id"]},{"Id":"1"*64},{"Config":{**row["Config"],"Image":"example:latest"}}):
            with self.subTest(fields=list(bad)),self.assertRaises(host.Refused):
                host.validate_runtime(self.m,{**row,**bad},n,r,identity=i)
        enrolled=host.container_record(self.m,r,i)
        for change in ({"runtime_image_id":self.m["image_id"]},{"rootfs_chain_sha256":"sha256:"+"0"*64},{"id_semantics":"config-id-match"}):
            with patch.object(host,"doc",return_value={**enrolled,**change}),self.assertRaises(host.Refused):host.c_id(self.m,i)
        with patch.object(host,"doc",return_value={"container_id":r,"image_id":self.m["image_id"]}),self.assertRaises(host.Refused):
            host.c_id(self.m,i)
    def test_no_media_means_no_daemon_evaluation(self):
        with tempfile.TemporaryDirectory() as path,patch.object(host,"MEDIA",Path(path)),patch.object(host,"trusted"),patch.object(host,"djson") as d:
            with self.assertRaises(OSError):host.image(self.m)
            d.assert_not_called()

    def test_config_id_requires_a_second_positive_local_resolution(self):
        for other in ([],[{**self.obj,"RepoDigests":[]}],[{**self.obj,"Id":self.m["image_digest"]}]):
            with tempfile.TemporaryDirectory() as path:
                p=Path(path);(p/host.OCI_PLATFORM_FILE).write_bytes(self.raw);(p/host.OCI_CONFIG_FILE).write_bytes(self.cfg)
                with patch.object(host,"MEDIA",p),patch.object(host,"trusted"),patch.object(host,"djson",side_effect=[[self.obj],other]),self.assertRaises(host.Refused):
                    host.image(self.m)

    def test_invalid_nested_facts_are_machine_readable_rc_three_without_tracebacks(self):
        from contextlib import redirect_stdout,redirect_stderr
        import io
        i=self.q(self.native);row,net,rid=self.row(i);owned=host.name(self.m)+"-sealed"
        for change in ({"Config":None},{"Config":[]},{"Config":{**row["Config"],"Labels":None}},
                       {"NetworkSettings":{"Networks":{owned:None}}},{"State":{"Status":"running","Health":None}},
                       {"Mounts":[None]},{"HostConfig":{**row["HostConfig"],"RestartPolicy":None}}):
            out,err=io.StringIO(),io.StringIO()
            def check(argv):return host.validate_runtime(self.m,{**row,**change},net,rid,identity=i)
            with self.subTest(fields=list(change)),patch.object(host,"main",side_effect=check),redirect_stdout(out),redirect_stderr(err):
                self.assertEqual(host.cli(["observe"]),3)
            doc=json.loads(out.getvalue());self.assertEqual((doc["format"],doc["status"]),(1,"BLOCKED"))
            self.assertTrue(doc["reason"]);self.assertEqual(err.getvalue(),"")
