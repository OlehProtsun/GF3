"""Installed path admission and real-config decoding. These pure tests do not claim a Linux installation."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[3]
BOOT=ROOT/"deploy/bootstrap"
ROLE=BOOT/"roles/gfctl_installed"
s=importlib.util.spec_from_file_location("gfctl_installed_host",ROLE/"files/installed_host.py")
host=importlib.util.module_from_spec(s)
s.loader.exec_module(host)

def fixture():
    m={"format":1,"host_id":"lab-a","vm_uuid":"11111111-2222-4333-8444-555555555555","machine_id":"6"*32,
       "run_id":"7"*32,"instance":"8"*32,"installation_id":"99999999-2222-4333-8444-555555555555","volume_id":"vol-"+"a"*32,
       "release":"b"*40,"image_id":"sha256:"+"c"*64,"image_digest":"sha256:"+"d"*64,"schema_sha256":"e"*64,
       "volume_device":23,"volume_inode":42,"db_device":23,"db_inode":4345,"backup_manifest_sha256":None,"scenario":"new",
       "files":{host.WHEEL:"f"*64,"lab-tls.crt":"1"*64,"lab-tls.key":"2"*64},"signer":"A"*40,"generation":"v2",
       "isolation":"internal-only-no-shares","volume_type":"preexisting-synthetic"}
    c={k:m[k] for k in ("instance","volume_id","backup_manifest_sha256","installation_id","signer","image_digest")}
    c.update(kind="gfctl-disposable-vm",host="lab-a",run=m["run_id"],uuid=m["vm_uuid"],block_external_egress=True,
             independent_console=True,delivery_sinks="loopback-only",v1_disabled=True,
             qualified_guest={"distribution":"Ubuntu","version":"26.04","architecture":"amd64","qualification":"candidate-only"})
    return m,c

def legacy_identity(m):
    # Used only by unrelated runtime option/bind tests. The complete byte/daemon chain has its own integration tests.
    return {"platform_digest":m["image_digest"],"config_digest":m["image_id"],"runtime_image_id":m["image_id"],
            "manifest_size":1234,"rootfs_chain_sha256":"sha256:"+"e"*64,"id_semantics":"config-id-match"}

def image_fixture():
    m,_=fixture()
    def raw(x):return json.dumps(x,sort_keys=True,separators=(",",":")).encode()
    layers=["sha256:"+"1"*64,"sha256:"+"2"*64]
    run={"Entrypoint":["dotnet","WebApi.dll"],"User":"app","WorkingDir":"/app","Env":["LANG=C"],
         "Labels":{"org.opencontainers.image.revision":m["release"]}}
    cfg=raw({"os":"linux","architecture":"amd64","rootfs":{"type":"layers","diff_ids":layers},"config":run})
    m["image_id"]=host.raw_digest(cfg)
    man=raw({"mediaType":host.OCI_MANIFEST,"schemaVersion":2,
        "config":{"mediaType":host.OCI_CONFIG,"digest":m["image_id"],"size":len(cfg)},
        "layers":[{"mediaType":"application/vnd.oci.image.layer.v1.tar+gzip","digest":"sha256:"+c*64,"size":100} for c in ("a","b")]})
    m["image_digest"]=host.raw_digest(man)
    obj={"Id":m["image_id"],"RepoDigests":[host.REPO+m["image_digest"]],"Os":"linux","Architecture":"amd64",
         "Config":run,"RootFS":{"Type":"layers","Layers":layers}}
    return m,man,cfg,obj

def objects():
    m,_=fixture(); nm=host.name(m);cfg=host.compose(m,"1"*96)["services"]["app"];rid="a9"*32
    net={"Id":"b9"*32,"Name":nm+"-sealed","Driver":"bridge","Internal":True,"Scope":"local","Ingress":False,
         "Attachable":False,"Labels":host.labels(m),"Containers":{rid:{"EndpointID":"9c"*32,"IPv4Address":host.LAB_APP_IP+"/28","IPv6Address":""}},
         "IPAM":{"Driver":"default","Config":[{"Subnet":host.LAB_CIDR,"Gateway":host.LAB_GATEWAY}]}}
    row={"Id":rid,"Name":"/"+nm+"-app","Image":m["image_id"],"Path":"dotnet","Args":["WebApi.dll"],
         "Config":{"Image":cfg["image"],"WorkingDir":"/app","User":"1654:1654","Labels":cfg["labels"],
                   "Env":[k+"="+v for k,v in cfg["environment"].items()]},
         "State":{"Status":"running","Running":True},
         "HostConfig":{"NetworkMode":nm+"-sealed","ReadonlyRootfs":True,"Privileged":False,
                       "PortBindings":{},
                       "RestartPolicy":{"Name":"no"},"CapDrop":["ALL"],"SecurityOpt":["no-new-privileges:true"],
                       "Tmpfs":{"/tmp":"rw,noexec,nosuid,nodev,size=48m"}},
         "NetworkSettings":{"Ports":{"8080/tcp":None},"Networks":{nm+"-sealed":{"NetworkID":net["Id"],
             "IPAMConfig":{"IPv4Address":host.LAB_APP_IP},"IPAddress":host.LAB_APP_IP,"Gateway":host.LAB_GATEWAY,
             "IPPrefixLen":28,"EndpointID":"9c"*32}}},
         "Mounts":[{"Type":"bind","Source":b["source"],"Destination":b["target"],"RW":not b["read_only"],"Propagation":"rprivate"} for b in cfg["volumes"]]}
    return m,row,net,rid

class InstallTests(unittest.TestCase):
    def test_final_peer_check_requires_both_records_and_the_approved_plan(self):
        m,_=fixture();boot="11111111-2222-4333-8444-555555555555";pin="1"*64
        grant=host.writer_identity(m,boot,pin)
        with patch.object(host,"guest",return_value=m),patch.object(host,"verify_peers",side_effect=lambda m:{}) as check_peers, \
                patch.object(host.Path,"read_text",return_value=boot),patch.object(host,"creation") as create,patch.object(host,"doc") as read:
            read.side_effect=FileNotFoundError()
            with self.assertRaises(FileNotFoundError):host.main(["verify-writer",pin])
            read.side_effect=None;read.return_value=grant
            with self.assertRaises(host.Refused):host.main(["verify-writer","2"*64])
            check_peers.reset_mock()
            self.assertTrue(host.main(["verify-writer",pin])["writer_enrolled_for_current_boot"])
            check_peers.assert_called_once_with(m)
            check_peers.side_effect=host.Refused("peer access changed")
            with self.assertRaises(host.Refused):host.main(["verify-writer",pin])
            create.assert_not_called()
        play=(ROLE/"tasks/main.yml").read_text()
        self.assertLess(play.index("verify-peers]"),play.index("enroll-writer,"))
        self.assertLess(play.index("enroll-writer,"),play.index("verify-writer,"))
        self.assertLess(play.index("verify-writer,"),play.index("GFCTL_INSTALL_RECEIPT="))

    def test_writer_readback_never_renews_a_missing_or_mismatched_permit(self):
        m,_=fixture();boot="11111111-2222-4333-8444-555555555555";pin="1"*64
        grant=host.writer_identity(m,boot,pin)
        with patch.object(host.Path,"read_text",return_value=boot),patch.object(host,"creation") as create,patch.object(host,"doc") as read:
            read.side_effect=[grant,grant,grant]
            self.assertTrue(host.enrolled_writer(m)["writer_enrolled_for_current_boot"])
            for stale in ({"boot_id":"old"},{"approved_plan_sha256":"a"*64},{"volume_id":"other"}):
                read.side_effect=[grant,grant,{**grant,**stale}]
                with self.assertRaises(host.Refused):host.enrolled_writer(m)
            read.side_effect=[grant,grant,FileNotFoundError()]
            with self.assertRaises(FileNotFoundError):host.enrolled_writer(m)
            create.assert_not_called()

    def test_peer_kernel_probe_fails_closed_on_missing_or_malformed_result(self):
        from subprocess import CompletedProcess
        with patch.object(host,"execute") as run:
            for rc,out,err,expected in ((0,b"denied\n",b"",False),(0,b"writable\n",b"",True),
                    (1,b"denied\n",b"",None),(0,b"",b"",None),(0,b"denied\n",b"error",None)):
                run.return_value=CompletedProcess([],rc,out,err)
                self.assertIs(host.peer_access("gfctl-runner","/run/docker.sock"),expected)
                argv=run.call_args.args[0]
                self.assertEqual(argv[:8],["/usr/sbin/runuser","-u","gfctl-runner","--","/usr/bin/python3","-I","-B","-c"])
                compile(argv[8],"peer_probe","exec")

    def test_sudo_requires_exact_negative_list_for_the_requested_peer(self):
        from subprocess import CompletedProcess
        denied=b"User gfctl-runner is not allowed to run sudo on gf3-lab.\n"
        with patch.object(host.platform,"node",return_value="gf3-lab"),patch.object(host,"execute") as run:
            for rc,out,err,ok in ((0,denied,b"",True),(1,b"",denied,True),(1,b"",b"",False),
                                  (0,b"User gfctl-runner may run the following commands",b"",False),
                                  (0,denied,b"warning",False),(1,denied+b"ALL",b"",False),
                                  (2,denied,b"",False),(0,denied.replace(b"runner",b"proxy"),b"",False),
                                  (0,denied.replace(b"gf3-lab",b"other"),b"",False)):
                run.return_value=CompletedProcess([],rc,out,err)
                self.assertEqual(host.sudo_denied("gfctl-runner"),ok)
                run.assert_called_with(["/usr/bin/sudo","-n","-l","-U","gfctl-runner"],check=False)

    def test_exact_independent_guest_contract(self):
        m,c=fixture();self.assertIs(host.validate(m,c),m)
    def test_removed_hard_conditions(self):
        m,c=fixture()
        for k in ("independent_console","block_external_egress","v1_disabled"):
            with self.subTest(k=k),self.assertRaises(host.Refused):host.validate(m,{**c,k:False})
    def test_swapped_disk_instance_machine_signer(self):
        m,c=fixture()
        for k in ("host","run","uuid","installation_id","volume_id","signer","instance","image_digest","backup_manifest_sha256"):
            with self.subTest(k=k),self.assertRaises(host.Refused):host.validate(m,{**c,k:"replacement"})
    def test_not_promoted_to_supported_ubuntu(self):
        m,c=fixture()
        for q in ({},{"distribution":"Ubuntu","version":"24.04"},{"distribution":"Ubuntu","version":"26.04","architecture":"amd64","qualification":"supported"}):
            with self.subTest(q=q),self.assertRaises(host.Refused):host.validate(m,{**c,"qualified_guest":q})
        self.assertIn("['22.04', '24.04']",(BOOT/"site.yml").read_text())
    def test_unknown_profile_or_untrusted_artifact_path(self):
        m,c=fixture()
        for change in ({"host_id":"production"},{"files":{**m["files"],"../x.whl":"1"*64}},{"volume_type":"create-if-missing"},
                       {"db_device":False},{"db_inode":0},{"db_device":99},{"generation":"v1"},{"scope":"yes"}):
            with self.subTest(change=list(change)),self.assertRaises(host.Refused):host.validate({**m,**change},c)
    def test_backup_manifest_mandatory_for_recovery(self):
        m,c=fixture()
        for mode in ("planned-move","disk-loss"):
            with self.assertRaises(host.Refused):host.validate({**m,"scenario":mode},c)
            updated={**m,"scenario":mode,"backup_manifest_sha256":"1"*64}
            self.assertIs(host.validate(updated,{**c,"backup_manifest_sha256":"1"*64}),updated)
    def test_cannot_inject_or_merge_commands(self):
        for arg in ([],["start;uname"],["start","extra"],["docker"],["/bin/sh"]):
            with self.assertRaises(host.Refused),patch.object(host,"guest",side_effect=AssertionError):
                host.main(arg)
    def test_duplicate_json_fields(self):
        with self.assertRaises(host.Refused):json.loads('{"x":1,"x":2}',object_pairs_hook=host.pairs)
    def test_publisher_positive(self):
        fp="C"*40
        row=f"[GNUPG:] VALIDSIG {fp} 2026-01-10 1234567 0 4 0 1 10 00 {fp}"
        host.verified_signature(row,fp)
    def test_publisher_alternatives_and_weak_digest_refused(self):
        fp="C"*40
        row=f"[GNUPG:] VALIDSIG {fp} 2026-01-10 1234567 0 4 0 1 10 00 {fp}"
        for mutated in (row.replace("C","D"),row+"\n"+row,row+"\n[GNUPG:] REVKEYSIG X",row.replace(" 10 "," 2 "),""):
            with self.subTest(row=mutated[-7:]),self.assertRaises(host.Refused):host.verified_signature(mutated,fp)
    def test_distinct_ssh_credentials(self):
        names=("gfctl-operator","gfctl-viewer","gfctl-backup-operator","gfctl-restore-operator")
        keys={n:"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI"+v*43 for n,v in zip(names,"ABCD")}
        self.assertEqual(host.operator_keys({"operator_keys":keys}),keys)
        for v in (keys[names[1]],"ssh-ed25519 short","comment ssh-ed25519 "+("x"*65)):
            with self.assertRaises(host.Refused):host.operator_keys({"operator_keys":{**keys,names[0]:v}})
    def test_real_compose_not_the_inspection_profile(self):
        m,_=fixture(); cfg=host.compose(m,"1"*96);app=cfg["services"]["app"]
        self.assertEqual(["dotnet","WebApi.dll"],app["entrypoint"]);self.assertEqual("never",app["pull_policy"])
        self.assertEqual(host.REPO+m["image_digest"],app["image"]);self.assertNotIn("build",app)
        host.check_compose_endpoint(app);self.assertNotIn("ports",app);self.assertTrue(cfg["networks"]["sealed"]["internal"])
        self.assertTrue(all(not v["bind"]["create_host_path"] for v in app["volumes"]))
        marker=next(v for v in app["volumes"] if v["target"]=="/run/gfctl/enrolled-generation")
        self.assertTrue(marker["read_only"]);self.assertEqual("/etc/gfctl-v2/enrolled-generation",marker["source"].replace("\\","/"))
        self.assertEqual("false",app["environment"]["Push__Enabled"])
        self.assertIn("/bin/false",(BOOT/"roles/gfctl_lab_runtime/templates/compose.yml.j2").read_text())
    def test_merged_full_container_admitted(self):
        m,row,n,r=objects();self.assertIs(n,host.validate_net(m,n));self.assertIs(row,host.validate_runtime(m,row,n,r,identity=legacy_identity(m)))
    def test_direct_unpublished_bridge_has_three_bound_endpoint_views(self):
        m,row,net,r=objects(); owned=host.name(m)+"-sealed"
        def admit(f,g):return host.validate_runtime(m,f,g,r,identity=legacy_identity(m))
        for kind,bad in (("IPAMConfig",{"IPv4Address":"172.30.246.3"}),("IPAddress","172.30.246.3"),
                         ("Gateway","198.51.100.1"),("EndpointID","4"*64),("IPPrefixLen",24)):
            f=deepcopy(row);f["NetworkSettings"]["Networks"][owned][kind]=bad
            with self.subTest(kind=kind),self.assertRaises(host.Refused):admit(f,net)
        for peer,ports in (({},{}),({r:{"EndpointID":"9c"*32,"IPv4Address":"172.30.246.3/28"}},{}),
                           (net["Containers"],{"8080/tcp":[{"HostIp":"127.0.0.1","HostPort":"18080"}]})):
            f=deepcopy(row);f["NetworkSettings"]["Ports"]=ports
            with self.assertRaises(host.Refused):admit(f,{**net,"Containers":peer})
        f=deepcopy(row);f["State"]={"Status":"created","Running":False}
        end=f["NetworkSettings"]["Networks"][owned];end.update(IPAddress="",EndpointID="",NetworkID="",IPPrefixLen=0,Gateway="")
        self.assertIs(f,admit(f,{**net,"Containers":{}}))
        with self.assertRaises(host.Refused):admit(f,net)
        with self.assertRaises(host.Refused):host.check_compose_endpoint({"networks":{"sealed":{"ipv4_address":host.LAB_APP_IP}},"ports":["8080"]})
        for service in ("gfctl-lab-nginx.service","gfctl-lab-release@.service"):
            unit=(ROLE/"files"/service).read_text()
            self.assertEqual(["localhost",host.LAB_APP_IP+"/32"],[x.split("=",1)[1] for x in unit.splitlines() if x.startswith("IPAddressAllow=")])
            self.assertIn("IPAddressDeny=any",unit)
        nginx=(ROLE/"files/private-nginx.conf").read_text()
        self.assertIn("listen 127.0.0.1:18443 ssl;",nginx);self.assertIn(f"proxy_pass http://{host.LAB_APP_IP}:{host.LAB_APP_PORT};",nginx)
    def test_native_152_empty_iprange_and_reserved_stopped_ipv4_are_not_live_peers(self):
        m,row,n,r=objects();owned=host.name(m)+"-sealed"
        fixed={"Subnet":host.LAB_CIDR,"Gateway":host.LAB_GATEWAY,"IPRange":""}
        observed={**n,"EnableIPv4":True,"EnableIPv6":False,"Options":{},"Containers":{},
                  "IPAM":{"Driver":"default","Options":None,"Config":[fixed]}}
        self.assertIs(host.validate_net(m,observed),observed)
        for part in ({"IPRange":"172.30.246.0/29"},{"IPRange":None},{"IPRange":0},
                     {"AuxiliaryAddresses":{"foreign":"172.30.246.7"}},{"Gateway":"172.30.246.4"}):
            with self.subTest(part=part),self.assertRaises(host.Refused):
                host.validate_net(m,{**observed,"IPAM":{**observed["IPAM"],"Config":[{**fixed,**part}]}})
        for change in ({"EnableIPv6":True},{"EnableIPv4":False},{"Options":{"unexpected":"value"}},
                       {"IPAM":{**observed["IPAM"],"Config":[fixed,fixed]}},{"IPAM":{**observed["IPAM"],"Options":{"unexpected":"value"}}}):
            with self.subTest(change=change),self.assertRaises(host.Refused):host.validate_net(m,{**observed,**change})
        f=deepcopy(row);f["State"]={"Status":"created","Running":False};end=f["NetworkSettings"]["Networks"][owned]
        end.update(EndpointID="",NetworkID="",IPAddress=host.LAB_APP_IP,IPPrefixLen=0,Gateway="",GlobalIPv6PrefixLen=0)
        end["IPAMConfig"]={"IPv4Address":host.LAB_APP_IP,"IPv6Address":""}
        self.assertIsNone(host.check_endpoint(m,f,observed))
        for change in ({"IPAddress":"172.30.246.3"},{"IPPrefixLen":28},{"IPPrefixLen":False},{"Gateway":host.LAB_GATEWAY},
                       {"NetworkID":"d"*64},{"EndpointID":"e"*64},{"GlobalIPv6PrefixLen":64},{"IPv6Gateway":"::1"}):
            bad=deepcopy(f);bad["NetworkSettings"]["Networks"][owned].update(change)
            with self.subTest(change=change),self.assertRaises(host.Refused):host.check_endpoint(m,bad,observed)
        with self.assertRaises(host.Refused):host.check_endpoint(m,f,{**observed,"Containers":{r:{"EndpointID":"f"*64}}})
        with self.assertRaises(host.Refused):host.check_endpoint(m,{**f,"State":row["State"]},observed)
        for k,v in (("NetworkID",n["Id"]),("IPAddress","")):
            bad=deepcopy(f);bad["NetworkSettings"]["Networks"][owned][k]=v
            with self.assertRaises(host.Refused):host.check_endpoint(m,bad,observed)
        after=deepcopy(f);after["State"]["Status"]="exited"
        with self.assertRaises(host.Refused):host.check_endpoint(m,after,observed)
        after["NetworkSettings"]["Networks"][owned].update(NetworkID=n["Id"],IPAddress="")
        self.assertIsNone(host.check_endpoint(m,after,observed))
        live=deepcopy(row);e=live["NetworkSettings"]["Networks"][owned]
        e.update(Gateway="",IPAMConfig={"IPv4Address":host.LAB_APP_IP,"IPv6Address":""})
        self.assertIsNone(host.check_endpoint(m,live,{**observed,"Containers":n["Containers"]}))
        e["Gateway"]=host.LAB_GATEWAY
        with self.assertRaises(host.Refused):host.check_endpoint(m,live,{**observed,"Containers":n["Containers"]})

    def test_foreign_volume_docker_socket_extra_bind_or_generation_missing(self):
        m,row,n,r=objects()
        for replace in (lambda x: x.pop(),lambda x:x[0].update(Source="/unknown"),
                        lambda x:x.append({"Type":"bind","Source":"/run/docker.sock","Destination":"/socket","RW":True,"Propagation":"rprivate"}),
                        lambda x:x[1].update(RW=True),lambda x:x[0].update(Propagation="shared")):
            b=deepcopy(row);replace(b["Mounts"])
            with self.assertRaises(host.Refused):host.validate_runtime(m,b,n,r,identity=legacy_identity(m))
    def test_unsafe_capabilities_port_or_namespace(self):
        m,row,n,r=objects()
        for k,v in (("Privileged",True),("PortBindings",{"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"18080"}]}),
                    ("VolumesFrom",["x"]),("ExtraHosts",["x"]),("CapAdd",["SYS_ADMIN"]),("Devices",["x"]),("GroupAdd",["docker"]),
                    ("PidMode","host"),("IpcMode","host"),("NetworkMode","host"),("UTSMode","host"),("PublishAllPorts",True),
                    ("Binds",["/other"]),("SecurityOpt",["seccomp:unconfined"]),("Tmpfs",{"/run":"rw"})):
            with self.subTest(k=k),self.assertRaises(host.Refused):
                host.validate_runtime(m,{**row,"HostConfig":{**row["HostConfig"],k:v}},n,r,identity=legacy_identity(m))
    def test_image_changes_or_altered_native_program_refused(self):
        m,row,n,r=objects()
        for vals in ({"Image":"another"},{"Path":"sh"},{"Args":["other"]},{"Id":"3"*64},{"Name":"other"}):
            with self.subTest(v=vals),self.assertRaises(host.Refused):host.validate_runtime(m,{**row,**vals},n,r,identity=legacy_identity(m))
    def test_disabled_generation_in_container_refused(self):
        m,row,n,r=objects()
        row["Config"]["Env"]=[s for s in row["Config"]["Env"] if not s.startswith("DatabaseStartup__Generation=")]
        with self.assertRaises(host.Refused):host.validate_runtime(m,row,n,r,identity=legacy_identity(m))
    def test_misbound_network_or_new_foreign_container(self):
        m,row,n,r=objects()
        for delta in ({"IPAM":{}},{"EnableIPv6":True},{"Internal":False},{"Driver":"host"},{"Labels":{}},{"Name":"other"},{"Attachable":True}):
            with self.assertRaises(host.Refused):host.validate_net(m,{**n,**delta})
        with self.assertRaises(host.Refused):host.validate_runtime(m,row,{**n,"Containers":{r:{}, "d"*64:{}}},r,identity=legacy_identity(m))
    def test_missing_signed_data_never_created(self):
        with tempfile.TemporaryDirectory() as t,patch.object(host,"BASE",Path(t)):
            m,_=fixture()
            with self.assertRaises((OSError,ValueError)):host.volume(m)
            self.assertEqual(list(Path(t).iterdir()),[])
    def test_fixed_privilege_subject_and_targets(self):
        ps=(ROLE/"files/gfctl-lab.rules").read_text()
        self.assertIn('subject.user !== "gfctl-runner"',ps);self.assertEqual(ps.count("polkit.Result.YES"),2)
        for bad in ("sudo","docker","reboot","poweroff","reload-daemon","startTransientUnit"):
            self.assertNotIn(bad,ps)
        self.assertIn('verb === "start"',ps)
        self.assertIn("runuser",(ROLE/"tasks/main.yml").read_text())
    def test_install_uses_plan_and_actual_receipt_not_dummy(self):
        task=(ROLE/"tasks/main.yml").read_text()
        self.assertIn("gfctl_ready.rc == 0",task);self.assertLess(task.index("gfctl_ready.rc == 0"),task.index("GFCTL_INSTALL_RECEIPT="))
        self.assertIn("gfctl_approved_plan_sha256",task);self.assertIn("nobody",task)
        self.assertNotIn("host-control-fixture",task)
        self.assertNotIn("gfctl_installed",(BOOT/"site.yml").read_text())
    def test_role_commands_cannot_route_through_legacy_menu(self):
        # Inspect actual operative argv (not a comment/README). One missed monitor
        # invocation made installation of a pristine host run the v1-only name.
        import re
        recipe=(ROLE/"tasks/main.yml").read_text(encoding="utf-8")
        installed=re.findall(r"(?m)^    dest: (/usr/local/bin/gfctl[^\s]*)$",recipe)
        self.assertEqual(installed,["/usr/local/bin/gfctl-v2"])
        commands=re.findall(r"(?m)^    argv: \[([^\n]*)\]$",recipe)
        operator_rows=[r for r in commands if "/usr/local/bin/gfctl" in r]
        self.assertTrue(any("--json, monitor" in r for r in operator_rows))
        for row in operator_rows:
            self.assertIn("--, "+installed[0]+", --json, ",row)
            self.assertNotRegex(row,r"/usr/local/bin/gfctl(?:,|\s|$)")

    def test_recovery_stage_accepts_only_bound_restore_and_view_uids(self):
        base,_=fixture();m={**base,"host_id":"lab-b","scenario":"disk-loss","backup_manifest_sha256":"9"*64}
        bound={**{k:m[k] for k in ("host_id","instance","run_id","vm_uuid","machine_id")},"roles":{"1003":["view"],"1004":["view","restore"]}}
        host.staging_bindings(m,bound,"1003","1004")
        for changed in ({"host_id":"lab-a"},{"scenario":"new"},{"backup_manifest_sha256":None}):
            with self.subTest(changed=changed),self.assertRaises(host.Refused):host.staging_bindings({**m,**changed},bound,"1003","1004")
        for roles in ({**bound["roles"],"1005":["view","operate"]},{"1004":["view","restore","release"],"1003":["view"]},
                      {"1003":["view","restore"],"1004":["view"]}):
            with self.subTest(roles=roles),self.assertRaises(host.Refused):host.staging_bindings(m,{**bound,"roles":roles},"1003","1004")
        for key in ("host_id","instance","run_id","vm_uuid","machine_id"):
            with self.subTest(k=key),self.assertRaises(host.Refused):host.staging_bindings(m,{**bound,key:"wrong"},"1003","1004")

    def test_staged_target_never_admits_a_started_restarted_or_foreign_container(self):
        m,row,_,rid=objects();row["State"]={"Status":"created","Running":False};host.stage_idle(m,row,rid,b"")
        for change in ({"State":{"Status":"exited","Running":False}},{"State":{"Status":"running","Running":True}},
                       {"State":{"Status":"created","Running":0}},{"Id":"a"*64},{"HostConfig":{"RestartPolicy":{"Name":"unless-stopped"}}}):
            with self.subTest(change=change),self.assertRaises(host.Refused):host.stage_idle(m,{**row,**change},rid,b"")
        with self.assertRaises(host.Refused):host.stage_idle(m,row,rid,b"foreign-container")

    def test_recovery_target_never_enters_new_writer_play(self):
        src=(ROLE/"tasks/main.yml").read_text(encoding="utf-8");stage=(ROLE/"tasks/restore-private.yml").read_text(encoding="utf-8")
        self.assertLess(src.index("restore-private.yml"),src.index("ansible.builtin.meta: end_host"))
        self.assertLess(src.index("ansible.builtin.meta: end_host"),src.index("enroll-writer"))
        for unit in ("gfctl-lab-release.socket","gfctl-lab-app.service","gfctl-lab-nginx.service","gfctl-lab-monitor.service","enroll-writer","GFCTL_INSTALL_RECEIPT="):
            self.assertNotIn(unit,stage)
        self.assertIn("name: gfctl-lab.socket",stage);self.assertLess(stage.index("stage-check"),stage.index("state: started"))
        self.assertLess(stage.index("stage-ready"),stage.index("GFCTL_STAGE_RECEIPT="))
        self.assertIn("not gfctl_private_target or item.dst in",src)

    def test_signed_optional_distro_packages_are_run_and_arch_bound(self):
        m,_=fixture();pin="e"*64
        row={"name":"acl","version":"2.3.2-1","architecture":"amd64","file":"acl_2.3.2-1_amd64.deb","sha256":"1"*64}
        d={"format":1,"purpose":"offline-disposable-packages","run_id":m["run_id"],"host_id":m["host_id"],"vm_uuid":m["vm_uuid"],
           "manifest_sha256":pin,"distribution":"ubuntu-26.04","architecture":"amd64","policy_rc_sha256":"a"*64,"packages":[row]}
        self.assertEqual(host.package_plan(d,m,pin),[row])
        for r in ({**row,"name":"-option"},{**row,"file":"../pkg.deb"},{**row,"architecture":"arm64"},{**row,"sha256":"x"}):
            with self.assertRaises(host.Refused):host.package_plan({**d,"packages":[r]},m,pin)
        for delta in ({"host_id":"lab-b"},{"packages":[row,row]},{"architecture":"arm64"},{"run_id":"unrelated"}):
            with self.assertRaises(host.Refused):host.package_plan({**d,**delta},m,pin)
    def test_boot_bound_grant_is_not_a_two_host_transfer(self):
        m,_=fixture();boot="12345678-2222-4333-8444-555555555555";pin="d"*64
        original=host.writer_identity(m,boot,pin)
        self.assertEqual(original["phase"],"WRITES_MAY_RESUME")
        self.assertNotEqual(original,host.writer_identity(m,"22345678-2222-4333-8444-555555555555",pin))
        self.assertNotEqual(original,host.writer_identity(m,boot,"c"*64))
        for scenario,h in (("disk-loss","lab-b"),("planned-move","lab-b"),("new","lab-b"),("disk-loss","lab-a")):
            with self.assertRaisesRegex(host.Refused,"external writer fence"):host.writer_identity({**m,"host_id":h,"scenario":scenario},boot,pin)
    def test_no_unapproved_provision_or_writer_renewal(self):
        for args in (["provision"],["enroll-writer"],["enroll-writer","not-a-digest"],["packages","-p"]):
            with self.assertRaises(host.Refused),patch.object(host,"guest",side_effect=AssertionError):
                host.main(args)
        task=(ROLE/"tasks/main.yml").read_text()
        self.assertLess(task.index("enroll-writer"),task.index("ansible.builtin.systemd_service"))
        self.assertIn("item != 'gfctl-lab-app.service'",task)
    def test_offline_manifest_approval_is_rechecked_before_provision(self):
        task=(ROLE/"tasks/main.yml").read_text()
        self.assertIn("verified.manifest_sha256",task)
        self.assertIn("gfctl_pinned.manifest_sha256",task)
    def test_preexisting_wrong_image_prevents_provision(self):
        m,man,cfg,base=image_fixture()
        with tempfile.TemporaryDirectory() as td,patch.object(host,"MEDIA",Path(td)),patch.object(host,"trusted"):
            (Path(td)/host.OCI_PLATFORM_FILE).write_bytes(man);(Path(td)/host.OCI_CONFIG_FILE).write_bytes(cfg)
            with patch.object(host,"djson",return_value=[base]):
                self.assertEqual(host.image(m)["runtime_image_id"],m["image_id"])
            for bad in ({"Id":"other"},{"RepoDigests":[]},{"Architecture":"arm64"},{"Config":{"Entrypoint":["/bin/false"]}}):
                with patch.object(host,"djson",return_value=[{**base,**bad}]),self.assertRaises(host.Refused):host.image(m)
    def test_real_built_core_wheel_is_accepted_offline(self):
        builder_spec=importlib.util.spec_from_file_location("build_gfctl_for_install",ROOT/"tools/gfctl/wheel_backend.py")
        builder=importlib.util.module_from_spec(builder_spec)
        builder_spec.loader.exec_module(builder)
        with tempfile.TemporaryDirectory() as tmp:
            wheel=Path(tmp)/builder.build_wheel(tmp)
            host.core_wheel(wheel)
    def test_unknown_environment_or_app_connection_override_blocked(self):
        m,row,n,r=objects()
        for val in ("GF3_CONNECTION_STRING=Data Source=/tmp/other.db","SMTP__Host=other","LD_PRELOAD=/override",
                    "DatabaseStartup__Generation=v1"):
            with self.subTest(key=val.split("=")[0]),self.assertRaises(host.Refused):
                host.validate_runtime(m,{**row,"Config":{**row["Config"],"Env":[*row["Config"]["Env"],val]}},n,r,identity=legacy_identity(m))
    def test_ordinary_native_health_not_spa_or_maintenance_json(self):
        from unittest.mock import MagicMock
        for code,typ,body,ok in ((200,"application/json; charset=utf-8",b'{"status":"ok","canConnect":true}',True),
                                 (200,"text/html",b"OK",False),(200,"application/json",b'{"status":"ok","canConnect":true,"schemaVerified":true}',False),
                                 (503,"application/json",b'{"status":"ok","canConnect":true}',False),(200,"application/json",b"bad",False)):
            conn=MagicMock()
            resp=conn.getresponse.return_value;resp.status=code;resp.read.return_value=body;resp.getheader.return_value=typ
            with self.subTest(code=code,typ=typ,body=body),patch.object(host.http.client,"HTTPConnection",return_value=conn):
                self.assertIs(host.local_health(False),ok)
                self.assertEqual(conn.request.call_args.args[:2],("GET","/api/health"))
    def test_reviewed_tui_pin_copy(self):
        self.assertEqual((ROLE/"files/tui.lock").read_text().splitlines(),(ROOT/"tools/gfctl/requirements-tui.lock").read_text().splitlines())

if __name__=="__main__":
    unittest.main()
