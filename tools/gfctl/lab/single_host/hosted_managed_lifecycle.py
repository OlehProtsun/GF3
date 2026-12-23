"""Only the separately signed disposable VM can exercise the *installed* lifecycle UI.

There is no CLI, repair/bootstrap, production authority, synthetic PASS, arbitrary
path/command or replacement effect. A single terminal can only Restart OR
Stop→Start the exact same post-rollback application with existing signed EF92.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import time
import qualification as q
import managed_target_entry as release
import managed_target_fixtures as fixtures
import hosted_dashboard_guest as viewer

CLOSED="4967efe8d66d1e5d27022ff944c54cdd83cb47d1"
RING={"v2-lifecycle-restart":("app-restart",),"v2-lifecycle-pair":("app-stop","app-start")}
SOCK=Path("/run/docker.sock")
CLI=("/usr/bin/docker","--host=unix:///run/docker.sock")
DATA=Path("/var/lib/docker/volumes")
RELEASE=Path("/var/lib/gf3-deploy")
INNER="gf3_gf3-internal"
EDGE="gf3_lab-loopback-ingress"
APP="gf3-gf3-app-1"
NGINX="gf3-nginx-1"


def check(ok):
    q.need(ok,"native-managed-lifecycle-physical-proof-unavailable")


def sid(lease,action):
    check(q.match(q.H32,lease) and action in ("app-start","app-stop","app-restart"))
    return q.sha(q.canon({"kind":"gfctl-isolated-app-lifecycle-request/1","arm":lease,"action":action}))[:32]


def binding(g,basis=None):
    """This independent signer attests to exactly one physical experiment, never a production grant."""
    check(g["verb"]=="arm-terminal" and g["action"] in RING and q.match(q.H32,g["request"]))
    return {"kind":"gfctl-native-existing-v1-lifecycle-test/1","scope":"single-disposable-installed-app-only",
            "programs":g["programs_sha256"],"product":q.SOURCE,"request":g["request"],"vm_uuid":g["vm_uuid"],
            "actions":list(RING[g["action"]]),"requests":{a:sid(g["request"],a) for a in RING[g["action"]]},
            "release":CLOSED,"schema_source":"two-signer-OCI-slot","machine_sha256":g["machine_sha256"],
            "boot_sha256":g["boot_sha256"],"expires":g["expires"],"owner_grant_sha256":q.sha(q.canon(g)),
            "basis_sha256":g["basis_sha256"],"test_only":True,"production_authorized":False,"canonical_ci_authorized":False}


def validate_role(g,owner_key,passives,extra):
    key=q.read(q.KEYS/"managed-lifecycle.pem",512);raw=q.canon(binding(g))
    check(len(passives)==2 and len({q.pub_id(k) for k in (key,owner_key,*passives)})==4
          and q.verify(raw,extra,key)==q.record(raw))


def parsed(raw):
    def pairs(xs):
        m=dict(xs);check(len(m)==len(xs));return m
    check(0<len(raw)<2<<20)
    val=json.loads(raw,object_pairs_hook=pairs);check(type(val) is dict);return val


def docker(kind,name):
    check((kind=="container" and name in (APP,NGINX)) or (kind=="network" and name in (INNER,EDGE)))
    return parsed(q.query(*CLI,kind,"inspect","--format","{{json .}}","--",name))


def compose_for_volume(raw,vol):
    # Compose's local resource key can differ from its verified external name.
    cfg=parsed(raw)
    check(set(cfg["services"])=={"gf3-app","nginx"} and type(cfg["volumes"]) is dict)
    rows=cfg["services"]["gf3-app"]["volumes"];check(type(rows) is list and all(type(r) is dict for r in rows))
    data,=[r for r in rows if r.get("target")=="/data"]
    key=data.get("source")
    check(key in ("gf3-data",vol) and data.get("type")=="volume" and set(cfg["volumes"])=={key}
          and cfg["volumes"][key]=={"external":True,"name":vol})
    # This is alias resolution, not a synthesized mount: every actual bind row and option remains unmodified.
    data["source"]=vol
    return cfg


def network(app,nginx,running):
    from gfctl.adapters import single_host_lifecycle_admission as a
    internal=docker("network",INNER);edge=docker("network",EDGE)
    check(internal["Internal"] is True and edge["Driver"]=="bridge" and edge["Internal"] is False
          and edge["Name"]==EDGE and q.match(q.H64,edge["Id"]) and edge["Id"]!=internal["Id"] and
          edge["Options"]["com.docker.network.bridge.enable_ip_masquerade"]=="false"
          and [x["Subnet"] for x in edge["IPAM"]["Config"]]==["172.29.77.0/29"]
          and set(edge["Containers"])=={nginx["Id"]} and set(nginx["NetworkSettings"]["Networks"])=={INNER,EDGE})
    ext=nginx["NetworkSettings"]["Networks"][EDGE];ports=nginx["NetworkSettings"]["Ports"]
    check(ext["NetworkID"]==edge["Id"] and q.match(q.H64,ext["EndpointID"]) and
          edge["Containers"][nginx["Id"]]["EndpointID"]==ext["EndpointID"] and
          ports["443/tcp"]==[{"HostIp":"127.0.0.1","HostPort":"18443"}] and
          all(v is None or k=="443/tcp" for k,v in ports.items()) and q.match(q.H64,internal["Id"]))
    # The sole separately verified nginx-only loopback endpoint never joins the GF3 data plane.
    only_data_bridge={**nginx,"NetworkSettings":{**nginx["NetworkSettings"],"Networks":{INNER:nginx["NetworkSettings"]["Networks"][INNER]}}}
    cidrs=internal["IPAM"]["Config"]
    check(len(cidrs)==1 and ":" not in cidrs[0]["Subnet"])
    a.read_topology(app,only_data_bridge,internal,[internal["Id"],cidrs[0]["Subnet"]],INNER,running)
    return internal["Id"],q.sha(q.canon([edge["Id"],ext,ports,cidrs]))


def real_guard():
    import hosted_owner_guest as owner
    paths=[owner.ROOT_FILES[x] for x in ("guard_timer","guard_service","guard")]
    for unit in paths[:2]:
        props=q.query("/usr/bin/systemctl","show",unit.name,"--property=NeedDaemonReload,FragmentPath,DropInPaths")
        fields=[s.split("=",1) for s in props.splitlines()]
        check(len(fields)==3 and dict(fields)=={"NeedDaemonReload":"no","FragmentPath":str(unit),"DropInPaths":""})
    check(all(q.query("/usr/bin/systemctl",verb,paths[0].name)==v for verb,v in
              (("is-active","active"),("is-enabled","enabled"))))
    dig=[q.sha(q.read(p,2<<20)) for p in paths]
    check(dig==[owner.ORIGINAL[x] for x in ("guard_timer","guard_service","guard")])
    return q.sha(q.canon(dig))


class Lab:
    """Fixed signed owner/hypervisor/lifecycle role upstream. Role cannot substitute for physical data checks."""
    def __init__(self,ct,g,where,w,p,keys,observed):
        from gfctl.adapters import single_host_lifecycle_admission as a
        import hosted_owner_guest as owner
        self.ct=ct;self.g=g;self.where=where;self.observed=observed;self.applied=[]
        self.role=lambda:owner.admit_held_operation(ct,g,where,w,p,keys)
        self.admit()
        check(q.match(r"gf3ev-adoption-[a-f0-9]{8}",where["hostname"]) and
              g["verb"]=="arm-terminal" and g["action"] in RING and g["request"]!="0"*32
              and observed["https_db_ok"] is True and observed["media_count"]>0 and observed["release"]==CLOSED)
        self.seq=RING[g["action"]];self.generation=ct.load()["generation"]
        self.vol="gf3-analogue-"+where["hostname"][-8:];self.root=DATA/self.vol/"_data"
        self.ca=Path("/root")/("gf3-v1-qual-"+where["hostname"][-8:])/"tls/lab-ca.pem"
        self.receipts={act:sid(g["request"],act) for act in self.seq}
        check(all(r not in ct.load()["requests"] for r in self.receipts.values()))
        self.slot=fixtures.slot(q.read(release.META/"native.zip",fixtures.NATIVE[1]),CLOSED)
        check(len(self.slot.ef_ids)==92 and self.slot.schema==observed["schema"]
              and observed["ef_sha256"]==q.sha(q.canon(self.slot.ef_ids))
              and self.slot.guest_uuid!=where["vm_uuid"] and q.local_binding("machine",self.slot.guest_machine)!=where["machine_sha256"]
              and observed["app_image"] in (self.slot.platform,self.slot.config))
        self.ef=a.w.ef.history_stamp(self.slot.ef_ids)
        self.sock=SOCK.stat()
        check(stat.S_ISSOCK(self.sock.st_mode) and self.sock.st_uid==0
              and os.path.samestat(self.sock,Path("/var/run/docker.sock").stat()))
        cur=self.current();check(cur["state"]=="running")
        import hosted_managed_release as effects
        # The authenticated installed read-only boot producer is active now on this same kernel,
        # not a bind manufactured immediately before status or after a reboot.
        boot=effects.mirror_view(where)
        check(boot['kernel_readonly'] is True and boot['boot']==ct.boot_id() and boot['unit_enabled_and_active'] is True)
        self.base=self.runtime(cur)
        check(all(x["value"]=="ok" for k,x in self.health(time.time()).items() if k in a.native.HEALTH_FIELDS))
        self.admit()

    def admit(self):
        # This fixed verifier reopens the three signatures, immutable test media, current boot, consumed one-shot
        # arm, reset-proof role and existing entry lease. It does NOT call app/DB health while the app is stopped.
        self.role()
        check(self.g["action"] in RING and self.g["issued"]<=time.time()<self.g["expires"] and
              self.g["boot_sha256"]==q.local_binding("boot",self.ct.boot_id()))

    def current(self):
        from gfctl.adapters import single_host_lifecycle as n
        check(os.path.samestat(self.sock,SOCK.stat()) and os.path.samestat(self.sock,Path("/var/run/docker.sock").stat()))
        r=q.query(*CLI,"container","inspect","--format",n.FMT,"--",APP).split("|")
        check(len(r)==7 and [r[0],r[1],r[2]]==[self.observed["app"],self.observed["app_image"],CLOSED]
              and r[6]==f"volume,{self.vol},{self.root},true;" and self.root==self.root.resolve(strict=True))
        m=self.root.lstat();v=(self.root/"SQLite.db").lstat()
        check(stat.S_ISDIR(m.st_mode) and stat.S_ISREG(v.st_mode) and v.st_nlink==1 and v.st_dev==m.st_dev
              and self.observed["db_inode"]==[v.st_dev,v.st_ino]
              and self.observed["volume"]=={"mount_device":m.st_dev,"mount_inode":m.st_ino})
        return n.checked_state({"container":r[0],"image":r[1],"revision":r[2],"state":r[3],"started_at":r[4],"restart_policy":r[5],
                 "boot":self.ct.boot_id(),"mount_dev":m.st_dev,"mount_ino":m.st_ino,"db_dev":v.st_dev,"db_ino":v.st_ino})

    def runtime(self,cur):
        """Exact release, Compose next-start, both live networks, local Docker and Guard. Never write."""
        import hosted_owner_guest as owner
        from hosted_managed_release import protected_nginx_mounts
        from gfctl.adapters import single_host_lifecycle_admission as a
        app=docker("container",APP);ng=docker("container",NGINX);s=app["State"]
        run=cur["state"]=="running";active=RELEASE/"active";directory=active.resolve(strict=True)
        check(active.is_symlink() and active.lstat().st_uid==0 and directory.parent==RELEASE and
              directory.name.startswith("release-") and owner.lab_git("remote")=="" and
              owner.lab_git("rev-parse","--verify","HEAD")==CLOSED and owner.lab_git("rev-parse","--verify","HEAD^{tree}")==self.slot.tree)
        rel=q.read(directory/"release.json",1<<20);raw=q.read(directory/"compose.json",2<<20)
        check(parsed(rel)["sha"]==CLOSED and cur["container"]==app["Id"] and cur["image"]==app["Image"]
              and app["Config"]["Labels"]["org.opencontainers.image.revision"]==CLOSED and
              s["Status"]==cur["state"] and s["StartedAt"]==cur["started_at"] and s["Running"] is run
              and s["Dead"] is False and s["Restarting"] is False and s["Paused"] is False and
              ng["Id"]==self.observed["nginx"] and ng["Image"]==self.observed["nginx_image"] and
              ng["State"]["Running"] is True and ng["HostConfig"]["RestartPolicy"]["Name"]=="unless-stopped")
        ids=q.query(*CLI,"ps","--all","--quiet","--no-trunc","--filter","volume="+self.vol).splitlines()
        check(ids==[app["Id"]])  # Known orphans sharing this data are unsafe even when stopped.
        image=q.query(*CLI,"image","inspect","--format",'{{.Id}}|{{index .Config.Labels "org.opencontainers.image.revision"}}|{{.Os}}|{{.Architecture}}',"--",app["Image"]).split("|")
        check(len(image)==4 and image[0]==cur["image"] and image[0] in (self.slot.platform,self.slot.config)
              and image[1:]==[CLOSED,"linux","amd64"])
        inside,other=network(app,ng,run)
        policy=a.runtime_policy(app,self.slot.schema,self.vol,self.root,a.STARTUP,compose=compose_for_volume(raw,self.vol))
        if run:
            check(type(s["Pid"]) is int and s["Pid"]>0 and s.get("Health",{}).get("Status")=="healthy");finished=None
        else:finished=a.exit_stamp(app)
        pinned=q.sha(q.canon([policy,q.sha(rel),q.sha(raw),inside,other,ng["State"]["StartedAt"],
                              ng["HostConfig"],protected_nginx_mounts(ng["Mounts"]),self.slot.platform,self.slot.config]))
        return {"pid":s["Pid"],"finished":finished,"runtime":pinned,"policy":policy,"network":inside,"guard":real_guard()}

    def health(self,now):
        from gfctl.adapters import single_host_lifecycle as n
        text=q.query(*CLI,"container","inspect","--format",
                '{{.Id}}|{{.State.Status}}|{{with index .State "Health"}}{{.Status}}{{end}}',"--",APP).split("|")
        check(len(text)==3 and text[0]==self.observed["app"])
        if text[1:]==["running","healthy"]:
            try:return viewer.tls_health(self.ca,now,lambda v,t:{"value":v,"observed":t})
            except (OSError,ValueError):pass  # bounded observations only; never retry the command
        return {k:{"value":"pending"} for k in n.HEALTH_FIELDS}

    def evidence(self,ct,plan,cur,phase,*,fds):
        from gfctl.adapters import single_host_lifecycle_admission as a
        self.admit()
        root=a.state_binding(ct,plan,cur,phase,fds);ing=ct.current_v2_ingress()
        action="app-"+plan["action"]
        check(root["generation"]==self.generation and action in self.seq and action==self.seq[len(self.applied)]
              and plan["request_id"]==self.receipts[action] and cur==self.current())
        info=self.runtime(cur);check(all(info[k]==self.base[k] for k in ("runtime","policy","network","guard")))
        hist,schema,writers,closed=a.read_data(plan,cur,phase,source=self.root,mirror=a.w.RO_VOLUME,runtime=info,
                                               until=time.monotonic()+a.w.BUDGET)
        check(self.runtime(cur)==info and cur==self.current() and ct.current_v2_ingress()==ing
              and a.state_binding(ct,plan,cur,phase,fds)==root)
        self.admit()
        return a.from_inputs(plan,cur,phase,facts={"history":self.ef,"schema":self.slot.schema,
             "nginx_id":self.observed["nginx"],"nginx_image":self.observed["nginx_image"],
             "network_id":info["network"],"guard":info["guard"]},hist=hist,schema=schema,writers=writers,
             seal=closed,runtime=info,expires=self.g["expires"])

    def status(self):
        self.admit();root=self.ct.load();c=self.current();actions=[]
        if root["owner"]=="v2" and root["active"] is None and len(self.applied)<len(self.seq):
            act=self.seq[len(self.applied)]
            if (act=="app-start")==(c["state"]=="exited"):actions.append(act)
        return {"owner":root["owner"],"generation":root["generation"],"active":root["active"],"state":c["state"],"can_review_actions":actions}

    def plan(self,action):
        from gfctl.adapters import single_host_lifecycle_control as b
        check(action in self.status()["can_review_actions"])
        return b.plan_operation(self.ct,action,self.receipts[action],b.WithHeldLocks(self.evidence),current=self.current)

    def apply(self,envelope,word):
        from gfctl.adapters import single_host_lifecycle_control as b
        action=envelope["plan"]["action"]
        check(action in self.status()["can_review_actions"] and word==b.ACTIONS[action].upper()
              and envelope["plan"]["request"]==self.receipts[action])
        result=b.apply_operation(self.ct,envelope,b.native.digest(envelope["plan"]),b.WithHeldLocks(self.evidence),
                                 current=self.current,health=self.health)
        check(result["replayed_readback"] is False and result["receipt"]["status"]=="lifecycle-completed" and
              result["receipt"]==self.ct.load()["requests"][self.receipts[action]])
        self.applied.append(action)
        return result

    def inspect_request(self,rid):
        check(q.match(q.H32,rid) and rid in self.receipts.values());self.admit()
        row=self.ct.load()["requests"].get(rid)
        if row is None:return {"request":rid,"status":"not-admitted"}
        check(row["action"] in self.receipts and self.receipts[row["action"]]==rid)
        return {"request":rid,"status":row["status"],"action":row["action"]}


def run(ct,g,where,w,p,keys,observed):
    # Caller already entered the verified installed slot, acquired the durable terminal
    # flock and consumed the triple-signed arm. Running this file from the checkout is not entry.
    from gfctl.tui.single_host_deploy import ManagedConsole,Button,ModalScreen
    from gfctl.tui.single_host_lifecycle import AppSession,LifecycleMenu,LAB_CAPTION,review_at_terminal
    import hosted_owner_guest as owner
    check(Path(__file__)==q.MEDIA/"qualification/hosted_managed_lifecycle.py" and
          all(os.isatty(fd) for fd in (0,1,2)) and os.geteuid()==os.getuid()==0
          and g["action"] in RING and ct.load()["active"] is None)
    worker=Lab(ct,g,where,w,p,keys,observed)
    session=AppSession(worker.generation,worker.admit,ct.load,lambda:worker,LAB_CAPTION)
    class OnlyApplication(ManagedConsole):
        TITLE="GF3 v2 · Ізольований LAB"
        def _draw(self):
            super()._draw()
            for b in self.query(Button):
                b.disabled=not (b.id=="operator-application" and len(worker.applied)<len(worker.seq) and
                                self.ownership["owner"]=="v2" and self.ownership["active"] is None)
        def action_application(self):
            self.menu_prefix=False
            if (not self.busy and not isinstance(self.screen,ModalScreen) and
                    not self.query_one("#operator-application",Button).disabled):
                self.push_screen(LifecycleMenu(session),self._application_selected)
        def action_review(self): return
        def action_deploy_receipt(self): return
        def _operator_dialog(self,kind,*,inspect,action=None):
            if (self.busy or kind!="Application" or inspect or action not in worker.status()["can_review_actions"]):return
            self.busy=True; self._draw()
            with self.suspend():
                code=review_at_terminal(session,action)
                check(code==0 and worker.applied and worker.applied[-1]==action)
                input("LAB_LIFECYCLE_ENTER_TO_CLOSE_"+action.upper()+": ")
            self.ownership=ct.load();self.busy=False;self.note="LAB_APP_CONFIRMED_"+action.upper();self._draw()
    panel=OnlyApplication(ct.load(),worker.admit);panel.run()
    check(worker.applied==list(worker.seq) and ct.load()["active"] is None and owner.side(where)==observed
          and worker.current()["state"]=="running")
    for action,rid in worker.receipts.items():
        check(worker.inspect_request(rid)=={"request":rid,"action":action,"status":"lifecycle-completed"})
    return 0
