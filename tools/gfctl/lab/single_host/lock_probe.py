"""Independent, read-only-descriptor contention check for pre-existing fixture locks."""
import fcntl, json, os, stat, subprocess, sys
from pathlib import Path

FLAGS=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC
CHILD=r"""
import errno, fcntl, json, os, stat, sys
expected=json.loads(sys.argv[1]); flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC
out=[]
for p,d,i in expected:
    fd=os.open(p,flags)
    try:
        s=os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or (s.st_dev,s.st_ino)!=(d,i):raise SystemExit(4)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as e:
            if e.errno not in (errno.EAGAIN,errno.EACCES):raise
            out.append("contended")
        else:out.append("acquired")
    finally:os.close(fd)
print(json.dumps(out))
"""

def icon(x):
    return {"device":x[1],"inode":x[2]}

def run(prepare,deploy):
    """Call only within qualified disposable guest or private temp unit tests; never create a lock."""
    paths=(Path(prepare),Path(deploy)); held=[]; identities=[]
    for p in paths:
        if p.resolve(strict=True)!=p:raise ValueError("foreign fixture lock destination")
    def child(expect):
        result=subprocess.run([sys.executable,"-I","-B","-c",CHILD,json.dumps(identities)],
                              close_fds=True,check=True,timeout=4,capture_output=True,stdin=subprocess.DEVNULL,
                              env={"PATH":"/usr/bin:/bin","LANG":"C","HOME":"/nonexistent"})
        if len(result.stdout)>128 or json.loads(result.stdout)!=[expect,expect]:
            raise ValueError("contradictory independent fixture lock result")
    try:
        for p in paths:
            fd=os.open(p,FLAGS);held.append(fd)
            s=os.fstat(fd)
            if (not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_uid!=os.geteuid()
                or s.st_mode&0o022 or (s.st_dev,s.st_ino) in {(r[1],r[2]) for r in identities}):
                raise ValueError("unknown fixture lock ownership or alias")
            identities.append([str(p),s.st_dev,s.st_ino])
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        child("contended")
    finally:
        for fd in reversed(held):os.close(fd)
    child("acquired")
    return {"prepare":icon(identities[0]),"deploy":icon(identities[1]),
            "order":["prepare","deploy"],"external_contention_test":True}
