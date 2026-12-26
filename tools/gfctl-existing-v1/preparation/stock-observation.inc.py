def daily_docker_store():
    # Fixed local read from the already active daemon. Do not query arbitrary refs,
    # pull/import any image, or infer the chosen target's ID from the running image.
    rows=json.loads(docker("info","--format","{{json .DriverStatus}}"))
    if rows is None:raise Opaque("docker-store-capability-not-observed")
    must(type(rows) is list and len(rows)<=64 and all(
        type(row) is list and len(row)==2 and all(type(v) is str and len(v)<=1024 for v in row)
        for row in rows),"unrecognized-docker-driver-status")
    modes=[row[1] for row in rows if row[0]=="driver-type"]
    must(modes==["io.containerd.snapshotter.v1"],"daily-import-requires-containerd-snapshotter-no-daemon-switch")
    return {"driver_type":"io.containerd.snapshotter.v1","target_descriptor_verified":False}

def _held_lock_ids():
    ids=set()
    for row in read("/proc/locks",1<<20,True).decode("ascii").splitlines():
        m=re.fullmatch(r"\s*\d+:\s+(?:->\s+)?\S+\s+\S+\s+\S+\s+-?\d+\s+([0-9A-Fa-f]+):([0-9A-Fa-f]+):(\d+)\s+\S+\s+\S+\s*",row)
        if not m:raise Opaque("unrecognized-kernel-lock-table")
        ids.add((int(m[1],16),int(m[2],16),int(m[3])))
    return ids

def _lock_parents(p):
    for node in (*reversed(p.parents),p):
        st=node.lstat()
        sticky=node==Path("/run/lock") and bool(st.st_mode&stat.S_ISVTX)
        must(stat.S_ISDIR(st.st_mode) and st.st_uid==st.st_gid==0 and
             (not st.st_mode&0o022 or sticky),"untrusted-stock-lock-parent")

def _observed_lock_pair(paths,uid,gid):  # Fixed production caller; never acquire or create a lock.
    # Check before opening special files; only read the attributes and stable inode
    # identities. O_NOATIME/no data reads. Retain both descriptors across readback.
    with contextlib.ExitStack() as stack:
        held=_held_lock_ids(); observed=[]
        for p in paths:
            _lock_parents(p.parent)
            try: s=p.lstat()
            except FileNotFoundError:raise Mismatch("required-stock-lock-inode-absent-do-not-create") from None
            must(stat.S_ISREG(s.st_mode) and s.st_uid==uid and s.st_gid==gid and
                 s.st_nlink==1 and not s.st_mode&0o022,"untrusted-stock-lock-file")
            fd=os.open(p,R);stack.callback(os.close,fd)
            must(attrs(os.fstat(fd))==attrs(s)==attrs(p.lstat()),"stock-lock-changed")
            must(not ACL.intersection(os.listxattr(fd)),"untrusted-stock-lock-acl")
            observed.append((p,fd,s))
        held.update(_held_lock_ids())
        ids=[]
        for p,fd,s in observed:
            _lock_parents(p.parent)
            must(attrs(s)==attrs(os.fstat(fd))==attrs(p.lstat()),"stock-lock-changed")
            key=(os.major(s.st_dev),os.minor(s.st_dev),s.st_ino)
            must(key not in held,"stock-operation-lock-held-or-waiting")
            ids.append(key)
        must(len(ids)==2 and ids[0]!=ids[1],"distinct-stock-lock-inodes-required")
        return {"trusted_inodes":2,"identity_sha256":digest(json.dumps(ids,separators=(",",":")).encode("ascii")),
                "observed_idle":True,"not_a_fence":True}

def stock_lock_pair():
    return _observed_lock_pair((BASE/"gfctl-prepare.lock",Path("/run/lock/gf3-prod-deploy.lock")),0,0)

def layout_observation():
    # Path metadata only: do not open executables or follow an existing destination, even a dangling alias.
    rootdir(Path("/opt/gf"))
    def classify(path):
        p=Path(path);rootdir(p.parent)
        try:mode=p.lstat().st_mode
        except FileNotFoundError:return "absent"
        return "directory" if stat.S_ISDIR(mode) else "symlink" if stat.S_ISLNK(mode) else "regular" if stat.S_ISREG(mode) else "other"
    return {"checkout":"/opt/gf","live_tool":classify("/opt/gfctl-v2-live-tool"),
            "operator":classify("/opt/gfctl-v2-operator"),"short_command":classify("/usr/local/bin/gfctl-v2"),
            "not_a_trust_or_selection_proof":True}
