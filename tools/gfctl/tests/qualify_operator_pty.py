"""LAB: foreground Linux PTY timing of the assembled wheel. Simulated entry admission, no mutations.
Usage: python qualify_operator_pty.py ABSOLUTE_PRIVATE_INSTALLED_LIB; no SSH or installation authority.
"""
import fcntl
import json
import os
from pathlib import Path
import platform
import pty
import resource
import select
import statistics
import struct
import subprocess
import sys
import termios
import time

CHILD='''import sys
sys.path.append(sys.argv[1])
from gfctl.adapters import single_host_deploy as stock
from gfctl.tui.single_host_deploy import run_managed
# Only the fixed LAB admission is substituted. Metrics and UI use the wheel's real paths.
stock.status=lambda:{'kind':stock.KIND,'owner':'v2','active':None,'generation':1,'operation_state':'idle'}
def refuse(*x): raise RuntimeError('No real action permitted in PTY performance witness')
stock.plan=stock.apply=refuse
raise SystemExit(run_managed(lambda:None))
'''

def sample(lib,width,height,hold):
    start=time.monotonic(); master,slave=pty.openpty()
    fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',height,width,0,0))
    cpus=sorted(os.sched_getaffinity(0))[:2]
    def limits():
        os.setsid();fcntl.ioctl(0,termios.TIOCSCTTY,0)
        os.sched_setaffinity(0,cpus);resource.setrlimit(resource.RLIMIT_AS,(4<<30,4<<30))
    proc=subprocess.Popen([sys.executable,'-I','-S','-B','-c',CHILD,str(lib)],stdin=slave,stdout=slave,stderr=slave,
        cwd='/',env={'PATH':'/usr/bin:/bin','HOME':'/nonexistent','TERM':'xterm-256color','LC_ALL':'C.UTF-8'},preexec_fn=limits)
    os.close(slave);out=b''
    def expect(word):
        nonlocal out
        limit=time.monotonic()+8
        while time.monotonic()<limit:
            if word in out:return True
            if proc.poll() is not None:break
            if select.select([master],[],[],.15)[0]:
                try:b=os.read(master,65536)
                except OSError:break
                out=(out+b)[-180000:]
        return False
    def ticks():
        a=(Path(f'/proc/{proc.pid}/stat').read_text()).rsplit(')',1)[1].split()
        return int(a[11])+int(a[12])
    try:
        assert expect(b'GF3 Control'),'no first screen';first=time.monotonic()-start
        # First draw intentionally starts unknown; feed is a Debian host without enrolled GF3.
        time.sleep(1.0);t0=time.monotonic();cpu=ticks()
        until=t0+hold
        while time.monotonic()<until:
            if select.select([master],[],[],min(.1,until-time.monotonic()) if until>time.monotonic() else 0)[0]:
                try:out=(out+os.read(master,65536))[-180000:]
                except OSError:break
        span=time.monotonic()-t0
        cpu_pct=100*(ticks()-cpu)/os.sysconf('SC_CLK_TCK')/span
        hwm=int(next(v.split()[1] for v in Path(f'/proc/{proc.pid}/status').read_text().splitlines() if v.startswith('VmHWM:')))
        out=b'';os.write(master,b'm'); assert expect('[5] Після reboot'.encode()),'monitoring not rendered'
        os.write(master,b'3'); assert expect('Guard'.encode()),'no Guard panel'
        out=b'';os.write(master,b'\x1b');assert expect(b'GF3 Control'),'Escape did not return to home'
        os.write(master,b'q');finish=time.monotonic()+5
        # A real PTY has a small kernel write buffer. Drain terminal teardown while awaiting exit.
        while proc.poll() is None and time.monotonic()<finish:
            if select.select([master],[],[],.06)[0]:
                try:os.read(master,65536)
                except OSError:break
        need=proc.wait(timeout=.75);assert need==0,need
        return {'size':[width,height],'first_frame_s':round(first,4),'idle_span_s':round(span,3),
                'foreground_idle_percent_one_core':round(cpu_pct,3),'peak_rss_kib':hwm}
    finally:
        if proc.poll() is None:proc.kill();proc.wait()
        os.close(master)

if __name__=='__main__':
    lib=Path(sys.argv[1]).resolve();assert (lib/'gfctl/tui/single_host_deploy.py').is_file()
    rows=[sample(lib,*( (80,24) if i%2==0 else (120,36) ),hold=5) for i in range(5)]
    print(json.dumps({'method':'real local PTY / stock wheel menu with synthetic admission; no SSH, Ubuntu VM, authenticated owner, GF3 or remote recipients',
        'os':platform.freedesktop_os_release().get('PRETTY_NAME'),'kernel':platform.release(),'python':platform.python_version(),
        'child_cpu_affinity':2,'child_virtual_address_limit_gib':4,'samples':rows,
        'p50_first_frame_s':statistics.median(r['first_frame_s'] for r in rows),
        'p50_idle_cpu_pct_one_core':statistics.median(r['foreground_idle_percent_one_core'] for r in rows),
        'p50_peak_mib':round(statistics.median(r['peak_rss_kib'] for r in rows)/1024,2)},sort_keys=True))
