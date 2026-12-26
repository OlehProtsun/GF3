def checked_readiness_inputs(report):
    checks=report.get("checks")
    need(type(checks) is dict,"Missing current read-only readiness report")
    # Explicit type checks: bool/int are interchangeable under ordinary Python dict equality.
    acl=checks.get("install_parent_acl")
    need(type(acl) is dict and acl.get("state")=="PASS" and type(acl.get("value")) is dict
         and set(acl["value"])=={"path","access_acl_absent","default_acl_absent","root_owned_and_not_group_other_writable"}
         and acl["value"]["path"]=="/opt" and all(acl["value"][k] is True for k in ("access_acl_absent","default_acl_absent","root_owned_and_not_group_other_writable")),
         "Missing exact /opt ACL-free placement observation; STOP")
    ds=checks.get("daily_docker_store")
    need(type(ds) is dict and ds.get("state")=="PASS" and type(ds.get("value")) is dict
         and set(ds["value"])=={"driver_type","target_descriptor_verified"}
         and ds["value"]["driver_type"]=="io.containerd.snapshotter.v1" and ds["value"]["target_descriptor_verified"] is False,
         "Missing observed compatible Docker image store; target digest must be independently verified later")
    lk=checks.get("stock_lock_pair")
    need(type(lk) is dict and lk.get("state")=="PASS" and type(lk.get("value")) is dict and
         set(lk["value"])=={"trusted_inodes","identity_sha256","observed_idle","not_a_fence"} and
         type(lk["value"]["trusted_inodes"]) is int and lk["value"]["trusted_inodes"]==2 and lk["value"]["observed_idle"] is True and lk["value"]["not_a_fence"] is True and
         type(lk["value"]["identity_sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}",lk["value"]["identity_sha256"]) and lk["value"]["identity_sha256"]!="0"*64,
         "Missing both physical idle stock lock inodes; no creation, unlock or writer permission")
