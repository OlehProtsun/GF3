"""Finite diagnostic vocabulary: admit no free text, untrusted ID, path, credential or environment."""
import re

# Include both the OCI's layer at which failure happened and its terminal kernel/engine error.
# A class count or "unknown" is never itself evidence of a particular fix.
PHRASES={
'daemon':'error response from daemon','containerd-task':'failed to create task','shim-task':'failed to create shim task',
'oci-create':'oci runtime create failed','runc-create':'runc create failed','container-process':'unable to start container process',
'container-init':'error during container init','create-process':'creating new parent process','child-pid':'final child',
'init-pipe':'init pipe','spawn-stage':'nsexec','exec-process':'exec user process','executable-not-found':'executable file not found',
'no-such-file':'no such file or directory','not-dir':'not a directory','is-dir':'is a directory','not-found':'not found',
'not-on-path':'not found in $path','invalid-argument':'invalid argument','invalid-value':'invalid value',
'unknown-option':'unknown option','invalid-option':'invalid option','invalid-size':'invalid size','bad-option':'bad option',
'permission':'permission denied','not-permitted':'operation not permitted','not-supported':'not supported','device-not-supported':'no such device',
'not-implemented':'function not implemented','disk-full':'no space left on device','out-of-memory':'cannot allocate memory',
'not-writable':'read-only file system','already-exists':'file exists','busy':'resource busy','not-empty':'not empty',
'resource-unavailable':'resource temporarily unavailable','broken-pipe':'broken pipe','bad-fd':'bad file descriptor',
'not-tty':'inappropriate ioctl for device','too-many-files':'too many open files','deadline':'context deadline exceeded',
'cgroup':'cgroup','cgroup-config':'cgroup configuration','resource-limits':'resource limits','devices-filter':'device filter',
'failed-rlimit':'setting rlimit','sysctl':'sysctl','bpf':'bpf','swap-max':'memory.swap.max','memory-max':'memory.max',
'pids-max':'pids.max','cpu-max':'cpu.max','cgroup-subtree':'cgroup.subtree_control','cgroup-procs':'cgroup.procs',
'mount-rootfs':'mounting rootfs','set-rootfs':'setting up rootfs','mount-source':'mount source','mount-destination':'mount destination',
'create-mountpoint':'create mountpoint','mount-through-procfd':'procfd','mount-setattr':'mount_setattr',
'mount-at2':'openat2','pivot-root':'pivot_root','mount-failure':'error mounting','mount-failed':'failed to mount',
'proc-fs':'/proc','sysfs':'/sys','dev-fs':'/dev','tmpfs':'tmpfs','tmp-path':'/tmp','volume-target':'/data',
'devpts':'devpts','dev-shm':'/dev/shm','mqueue':'mqueue','overlayfs':'overlay','apparmor':'apparmor','seccomp':'seccomp',
'capability':'capabilit','no-new-privs':'no_new_privs','local-logger':'logging driver','logger-init':'initialize logging',
'rootfs':'rootfs','hostname':'hostname','hosts-file':'/etc/hosts','resolver-file':'/etc/resolv.conf','dotnet':'dotnet',
'json-unmarshal':'cannot unmarshal','socket-missing':'connect: no such file','invalid-bootstrap':'bootstrap data',
'unsupported-parameter':'unsupported','namespace':'namespace','shebang':'exec format error','user-lookup':'unable to find user',
'shared-prop':'mount propagation','keyring':'keyring','personality':'personality','syscall':'syscall','device-node':'mknod',
'oom-adjust':'oom_score_adj','runc-pid':'exec.fifo','exited':'exit status','exiting':'exited with','runtime':'runtime',
# Kernel mount/login programs may render unsigned/abbreviated error names.
**{'errno-'+x.lower():x.lower() for x in ('EACCES','EINVAL','EROFS','ENOENT','EPERM','ENOMEM','ENOSPC','EBUSY','EEXIST','ENOSYS','ENOTDIR','ENODEV','ENXIO','ESRCH','EIO','EBADF','EOPNOTSUPP','EAGAIN')}
}
# Emit recognized ordered tokens only, never raw values, paths or opaque material. No dynamic vocabulary.
WORDS=frozenset(('error failed to create creating a an the for of file files directory directories not no such process '
 'unable start set setting init container task shim runtime runc open openat2 openat mount mounted mounting unmount populate '
 'rootfs locked tmpfs nosuid nodev noexec size invalid unknown usage argument value option supported unsupported readonly '
 'read only read-only permission denied operation permitted memory shared bind cgroup device cannot allocate resource '
 'temporarily unavailable system exec executable found namespace flags filesystem path source target could access write '
 'writing existing missing expected got key user group stat statfs fstat mkdir mkdirat dest destination root disk '
 'containerd setup configuring resolving overlay overlayfs propagation mode pid exit status 1 2 22 32 64m '
 'proc procfs sysfs sysctl pids swap max apply applying setting limit limits unable update configuration '
 'controller controllers unrecognized unknown attribute attributes cannot cannot-allocate noexec security '
 'inside open_tree move_mount fsopen fsmount fsconfig mount_setattr clone clone3 setns unshare setrlimit '
 'status exit signal child parent stream process pipe sock socket required named network opts options '
 'workdir cwd working validate validating expected format argument binary data bootstrap returned received '
 'maps mappings chdir mknod apparmor seccomp denied filter bpf map fd fds open-fd binary dotnet source '
 'symlink link resolving through procfd destination command directory not writable must be used instead '
 'bad unsupported required bad option superblock missing filesystem codepage helper program meaning xattr '
 'unsafe procfd mountfd statx lstat missing init configuration rootless mount remount unable securejoin '
 'failed shims v2 string parse numeric parse-value execve exclusive source file descriptor too many levels '
 'file mount response from daemon starting mountpoint mountpoints no-new-privileges no_new_privs mqueue '
 'nsenter reexec homedir had insufficient permissions thread initialize default previous stale local log').split())

def classify(raw):
    if not isinstance(raw,bytes) or len(raw)>131072:raise ValueError('oversized-runtime-diagnostic')
    s=raw.decode('utf-8','replace').lower()
    hits=sorted((s.find(v),k) for k,v in PHRASES.items() if v in s)
    lex=[]
    for word in re.findall(r'[a-z0-9_-]+',s):
        v=word if word in WORDS else '_'
        if v!='_' or not lex or lex[-1]!='_':lex.append(v)
        if len(lex)==256:break
    return {'classes':[k for _,k in hits],'tokens':lex}

def validate_trace(obj):
    if not (type(obj) is dict and set(obj)=={'classes','tokens'} and type(obj['classes']) is list and len(obj['classes'])<=len(PHRASES)
            and all(type(t) is str and t in PHRASES for t in obj['classes']) and type(obj['tokens']) is list and len(obj['tokens'])<=256
            and all(type(t) is str and (t=='_' or t in WORDS) for t in obj['tokens'])):raise ValueError('unbounded-or-freeform-diagnostic')
    return obj
