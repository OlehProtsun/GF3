"""T13 microbenchmark, not an SSH/Textual benchmark. Default 3x900s, same machine/profile.
    cd tools/gfctl && python -B -m benchmarks.monitor_profiles --seconds 900
Only temporary, synthetic labs. No network, child daemon or production discovery.
"""
import argparse
import ctypes
import json
import multiprocessing as mp
import os
import platform
import sys
import tempfile
import time
from pathlib import Path

from gfctl.core.lab import create_lab
from gfctl.monitor_signals import utc
from gfctl.monitor_store import STORE
from gfctl.monitoring import cli_view, read_snapshot, record_log_batch, sample_lab


def peak_rss():
    if os.name == "nt":
        from ctypes import wintypes
        class Memory(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (k, ctypes.c_size_t) for k in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
        data = Memory()
        data.cb = ctypes.sizeof(data)
        fn = ctypes.windll.psapi.GetProcessMemoryInfo
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(Memory), wintypes.DWORD]
        if not fn(wintypes.HANDLE(-1), ctypes.byref(data), data.cb):
            return None
        return round(data.PeakWorkingSetSize/1024**2, 2)
    import resource
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(rss/(1024**2 if sys.platform=="darwin" else 1024), 2)


def producer(keys, now):
    return {k: {"value":v,"observed_at":utc(now)} for k,v in (
        ("cpu_percent",13),("ram_used_percent",39),("disk_free_percent",61),("private_health","ok"),
        ("public_health","ok"),("db_connectivity","ok"),("maintenance","off")) if k in keys}


def viewer(root, seconds, ready, start, pipe):
    ready.set()
    if not start.wait(30):
        raise SystemExit(2)
    cpu = time.process_time()
    since = time.perf_counter()
    frames, nbytes = 0, 0
    while time.perf_counter()-since < seconds:
        frame = cli_view("monitor", read_snapshot(root))
        nbytes += len(json.dumps(frame, separators=(",",":")).encode())
        frames += 1
        time.sleep(min(2, max(0, seconds-(time.perf_counter()-since))))
    duration = time.perf_counter()-since
    pipe.send({"views":frames,"cpu_percent_one_core":round(100*(time.process_time()-cpu)/duration,3),
               "peak_rss_mib":peak_rss(),"projection_kib_s_not_ssh":round(nbytes/1024/duration,3)})
    pipe.close()


def textual_viewer(root, seconds, ready, start, pipe):
    import asyncio
    from gfctl.tui.app import GFConsole
    from gfctl.tui.lab import LabAdapter

    async def bench():
        nonlocal root
        reads = 0
        def read():
            nonlocal reads
            reads += 1
            return read_snapshot(root)
        app = GFConsole(LabAdapter(read), start="monitor")
        async with app.run_test(size=(120,36)) as pilot:
            await pilot.pause()
            ready.set()
            if not start.wait(30):
                raise RuntimeError("parent did not start")
            prior = reads
            cpu, since = time.process_time(), time.perf_counter()
            await asyncio.sleep(seconds)
            duration = time.perf_counter()-since
            return {"views":reads-prior, "cpu_percent_one_core":round(100*(time.process_time()-cpu)/duration,3),
                    "peak_rss_mib":peak_rss(), "projection_kib_s_not_ssh":None}
    pipe.send(asyncio.run(bench()))
    pipe.close()


def profile(parent, sessions, seconds, textual=False):
    ctx = mp.get_context("spawn")
    root = create_lab(parent)
    sample_lab(root, live=sessions>0, producer=producer)
    start, workers = ctx.Event(), []
    try:
        for _ in range(sessions):
            rd, wr = ctx.Pipe(False)
            ready = ctx.Event()
            child = ctx.Process(target=textual_viewer if textual else viewer, args=(root,seconds,ready,start,wr))
            child.start()
            wr.close()
            workers.append((child,rd,ready))
        if not all(g.wait(30) for _,_,g in workers):
            raise RuntimeError("local viewer failed to start")
        cpu = time.process_time()
        since = time.perf_counter()
        ticks = 0
        start.set()
        while time.perf_counter()-since < seconds:
            sample_lab(root, live=sessions>0, producer=producer)
            ticks += 1
            time.sleep(min(2 if sessions else 15, max(0,seconds-(time.perf_counter()-since))))
        duration = time.perf_counter()-since
        cpu_percent = round(100*(time.process_time()-cpu)/duration,3)
        results = []
        for child,rd,_ in workers:
            child.join(15)
            if child.exitcode != 0 or not rd.poll(1):
                raise RuntimeError("viewer did not exit cleanly")
            results.append(rd.recv())
        return {"sessions":sessions,"seconds":round(duration,2),"collector_ticks":ticks,
                "collector_cpu_percent_one_core":cpu_percent,"viewers":results,
                "history_store_bytes":(root/STORE).stat().st_size,"surviving_viewers":0,
                "ssh_kib_s":None,"full_tui_render_cpu":None}
    finally:
        for child,rd,_ in workers:
            if child.is_alive():
                child.terminate()
            child.join()
            rd.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds",type=int,default=900,choices=range(2,3601),metavar="2..3600")
    parser.add_argument("--textual",action="store_true",help="run actual locked Textual app in its offline headless test driver")
    parser.add_argument("--progress",action="store_true",help="emit UTC profile checkpoints to stderr; stdout remains JSON")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        parent = Path(d)
        # Strip inherited cloud/Git/SSH/Docker/proxy/user configuration before any
        # Python child is spawned. Textual gets a private disposable profile instead.
        sysroot=os.environ.get("SystemRoot") if os.name=="nt" else None
        keep={k:v for k,v in os.environ.items() if k.upper() in ("TMP","TEMP","TMPDIR","SYSTEMROOT","WINDIR")}
        os.environ.clear()
        os.environ.update(keep)
        os.environ.update({"HOME":d,"USERPROFILE":d,"APPDATA":d,"LOCALAPPDATA":d,
                           "XDG_CACHE_HOME":d,"XDG_CONFIG_HOME":d,"PYTHONDONTWRITEBYTECODE":"1"})
        if sysroot:
            os.environ["PATH"]=str(Path(sysroot)/"System32")
        profiles=[]
        for n in (0,1,3):
            if args.progress:
                print(f"{utc(time.time())} start sessions={n} seconds={args.seconds}",file=sys.stderr,flush=True)
            result=profile(parent,n,args.seconds,args.textual)
            profiles.append(result)
            if args.progress:
                print(f"{utc(time.time())} finished sessions={n} seconds={result['seconds']} surviving=0",file=sys.stderr,flush=True)
        root = create_lab(parent)
        since,cpu = time.perf_counter(),time.process_time()
        count = 0
        for _ in range(50):
            count += record_log_batch(root, ("collector_tick" for _ in range(1000)))["accepted"]
        burst = {"offered_codes":50000,"accepted_codes":count,"bounded_newest":512,
                 "wall_s":round(time.perf_counter()-since,3),"cpu_s":round(time.process_time()-cpu,3),
                 "store_bytes":(root/STORE).stat().st_size}
        print(json.dumps({"scope":"Textual headless 120x36, no SSH/PTY" if args.textual else "local synthetic projections, no SSH/Textual/TLS work",
                          "runtime":platform.system()+" Python "+platform.python_version(),"profiles":profiles,
                          "log_pressure":burst},indent=2))


if __name__ == "__main__":
    main()
