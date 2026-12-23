"""One disposable browser dependency/launch probe. Never a GF3 build, CI gate or deployment."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import time

SUBJECT = "a2a2abbe19677e1abc9740741632450cbf6bbea3"
BRANCH = "refs/heads/codex/gf3-v20-apt-mirror-probe-1223"
HELPER = ".github/scripts/hosted_browser_mirror.py"
HELPER_SHA = "84c1d57cb3bae5a6a925f41ff996c1b7fa41ce494dd75e1d5ad2a4eb4ba491b8"
LOCK_SHA = "d4a16466868fa18bd49d3b008bb6f7d2db1e605bb594dfe13b926b3a25adffbf"
MIRRORS = Path("/etc/apt/apt-mirrors.txt")
SOURCES = Path("/etc/apt/sources.list.d/ubuntu.sources")
KEYRING = Path("/usr/share/keyrings/ubuntu-archive-keyring.gpg")
POCKETS = {"noble", "noble-updates", "noble-security", "noble-backports"}
STAGES = ("preflight", "npm", "os-deps", "binary", "launch")
PACKAGES = ("fonts-ipafont-gothic", "fonts-freefont-ttf")
LAUNCH = r'''
const engine = process.env.ENGINE;
if (!['chromium','webkit'].includes(engine)) throw Error('engine');
const browser = await (await import('playwright'))[engine].launch({headless:true, timeout:30000});
try {
  const page = await (await browser.newContext({offline:true,serviceWorkers:'block'})).newPage();
  let requests=0; page.on('request', () => requests++);
  await page.setContent('<title>Ubuntu dependency probe</title><p id="result">6 x 7</p>');
  const value = await page.locator('#result').evaluate(n => n.innerText === '6 x 7' ? 6*7 : 0);
  if (value !== 42 || await page.title() !== 'Ubuntu dependency probe' || requests !== 0) throw Error('offline-render');
  console.log(JSON.stringify({version:browser.version(), rendered_value:value, network_requests:requests}));
} finally { await browser.close(); }
'''


class Refused(Exception):
    pass


def check(ok, reason):
    if not ok:
        raise Refused(reason)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cap(argv, cwd=None, timeout=30):
    return sp.check_output(argv, cwd=cwd, stdin=sp.DEVNULL, env={**os.environ,"LC_ALL":"C"}, timeout=timeout).decode().strip()


def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def save(path, d):
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d,sort_keys=True,indent=2)+"\n")
    os.replace(tmp,path)


def apt_config():
    dump=cap(["/usr/bin/apt-config","dump"])
    for k,v in re.findall(r'^([^ \t]+)\s+"([^"]*)";\s*$',dump,re.M):
        k,v=k.lower(),v.lower()
        if k in {"apt::get::allowunauthenticated","acquire::allowinsecurerepositories",
                 "acquire::allowdowngradetoinsecurerepositories","acquire::allowweakrepositories"}:
            check(v in {"false","0","no","off"}, "APT-unauthenticated-mode")
        if k in {"acquire::check-date","acquire::check-valid-until"} or k.endswith(("::verify-peer","::verify-host")):
            check(v in {"true","1","yes","on"}, "APT-verification-disabled")
    return {"package_auth_bypasses":False, "ubuntu_sources_sha256":sha(SOURCES), "ubuntu_keyring_sha256":sha(KEYRING)}


def verify_indexes():
    # An APT source stanza pointing to a key is not itself proof of a good signature.
    found={}
    for path in sorted(Path("/var/lib/apt/lists").glob("*_InRelease")):
        if path.stat().st_size>4*1024*1024:
            continue
        raw=path.read_bytes()
        if not re.search(rb"^Origin: Ubuntu\r?$",raw,re.M) or not re.search(rb"^Codename: noble\r?$",raw,re.M):
            continue
        m=re.search(rb"^Suite: (noble(?:-[a-z]+)?)\r?$",raw,re.M)
        if not m or m[1].decode() not in POCKETS:
            continue
        pocket=m[1].decode()
        digest=hashlib.sha256(raw).hexdigest()
        check(pocket not in found or found[pocket]==digest,"different-copies-of-Ubuntu-suite")
        check(sp.run(["/usr/bin/gpgv","--keyring",str(KEYRING),str(path)],stdin=sp.DEVNULL,stdout=sp.DEVNULL,
                     stderr=sp.DEVNULL,timeout=15).returncode==0,"unsigned-Ubuntu-index")
        found[pocket]=digest
    check(set(found)==POCKETS,"missing-signed-Ubuntu-suite")
    return found


def samples():
    found={}
    for p in PACKAGES:
        status,version,arch=cap(["/usr/bin/dpkg-query","-W","-f=${Status}|${Version}|${Architecture}",p]).split("|")
        check(status=="install ok installed" and re.fullmatch(r"[a-zA-Z0-9.+:~-]{1,90}",version)
              and arch in {"all","amd64"},"required-sample-package-not-installed")
        data=cap(["/usr/bin/apt-cache","show",p+"="+version])
        digests=set(re.findall(r"^SHA256: ([0-9a-f]{64})$",data,re.M))
        check(len(digests)==1,"no-unambiguous-index-record-for-installed-package")
        found[p]={"installed_version":version,"architecture":arch,"index_deb_sha256":digests.pop()}
    return found


def lock_versions(front):
    pkgs=json.loads((front/"package-lock.json").read_bytes())["packages"]; out={}
    for name in ("@playwright/test","playwright","playwright-core"):
        key="node_modules/"+name
        p=pkgs[key]; version=json.loads((front/key/"package.json").read_bytes())["version"]
        check(p["version"]==version=="1.65.1" and p["resolved"].startswith("https://registry.npmjs.org/")
              and re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==",p["integrity"]),"wrong-pinned-Playwright-package")
        out[name]=version
    return out


def run(stage):
    env=os.environ; engine=env.get("ENGINE"); root=Path(env["GITHUB_WORKSPACE"]); subject=root/"subject"; front=subject/"FrontEnd"
    check(engine in {"chromium","webkit"} and env.get("GITHUB_REF")==BRANCH and env.get("GITHUB_EVENT_NAME")=="push"
          and env.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and env.get("RUNNER_ENVIRONMENT")=="github-hosted"
          and env.get("RUNNER_OS")=="Linux" and env.get("RUNNER_ARCH")=="X64","wrong-isolated-runner")
    check(re.fullmatch(r"[0-9a-f]{40}",env["GITHUB_SHA"]) and all(env[k].isdigit() for k in ("GITHUB_RUN_ID","GITHUB_RUN_ATTEMPT")),
          "missing-run-identity")
    p=root/"evidence"/(engine+".json"); p.parent.mkdir(exist_ok=True)
    identity={"kind":"gf3-isolated-browser-os-qualification/1","engine":engine,"source":SUBJECT,"harness":env["GITHUB_SHA"],
              "run_id":env["GITHUB_RUN_ID"],"attempt":env["GITHUB_RUN_ATTEMPT"],"application_test":False,"release_authorized":False}
    d=json.loads(p.read_bytes()) if p.is_file() else {**identity,"stages":{}}
    check(all(d.get(k)==v for k,v in identity.items()),"different-probe-evidence")
    if stage=="seal":
        for rec in d["stages"].values():
            if rec["status"]=="running":
                rec.update(status="interrupted",wall_s=round(time.time()-rec["start_epoch"],2))
        d["complete"]=set(d["stages"])==set(STAGES) and all(rec["status"]=="passed" for rec in d["stages"].values())
        save(p,d); check(d["complete"],"probe-incomplete"); return
    check(stage in STAGES and set(d["stages"])==set(STAGES[:STAGES.index(stage)]) and
          all(v["status"]=="passed" for v in d["stages"].values()),"missing-prior-stage")
    rec=d["stages"][stage]={"status":"running","started_utc":utc(),"start_epoch":time.time()}; t=time.monotonic(); save(p,d)
    try:
        if stage=="preflight":
            check(cap(["git","rev-parse","HEAD"],subject)==SUBJECT and cap(["git","rev-parse","HEAD"],root/"probe")==env["GITHUB_SHA"]
                  and cap(["git","rev-parse","HEAD^"],root/"probe")==SUBJECT,"unexpected-checkout")
            check(sha(subject/HELPER)==HELPER_SHA and sha(front/"package-lock.json")==LOCK_SHA,"candidate-blob-mismatch")
            check(cap(["/usr/bin/lsb_release","-sc"])=="noble","non-Noble-runner")
            src=SOURCES.read_text()
            checks=[s for s in src.splitlines() if s.strip() and not s.lstrip().startswith("#")]
            signed=[s.partition(":")[2].strip() for s in checks if s.lower().startswith("signed-by:")]
            check(signed and all(x==str(KEYRING) for x in signed) and not any(s.lower().startswith(
                  ("trusted:","allow-insecure:","allow-weak:","allow-downgrade-to-insecure:")) for s in checks),
                  "standard-signed-Ubuntu-sources-required")
            rec.update(helper_sha256=HELPER_SHA,lockfile_sha256=LOCK_SHA,apt_before=apt_config(),mirror_before_sha256=sha(MIRRORS))
        elif stage=="npm":
            sp.run(["npm","ci"],cwd=front,check=True)
            rec["locked_npm_packages"]=lock_versions(front)
        elif stage=="os-deps":
            before=d["stages"]["preflight"]
            rec["mirror_selection"]=cap(["/usr/bin/python3","-I","-S","-B",str(subject/HELPER)])
            rec["mirror_after_sha256"]=sha(MIRRORS)
            azure=before["mirror_before_sha256"]=="e0d6b0af979e4662d16357a27ae456cc6f21e26da031540f4df8706ebed1d583"
            changed=before["mirror_before_sha256"]!=rec["mirror_after_sha256"]
            allowable={"Playwright APT: official HTTPS Ubuntu archive first; original Azure and security fallbacks retained",
                       "Playwright APT: unchanged (runner mirror list or signed sources differ)"}
            check(rec["mirror_selection"] in allowable,"unexpected-selector-state")
            check(changed==(azure and rec["mirror_selection"].startswith("Playwright APT: official")),"unexpected-mirror-rewrite")
            if changed:
                check(MIRRORS.read_bytes()==b"http://azure.archive.ubuntu.com/ubuntu/\tpriority:2\nhttps://archive.ubuntu.com/ubuntu/\tpriority:1\nhttps://security.ubuntu.com/ubuntu/\tpriority:3\n","incorrect-active-mirror-priorities")
            rec["azure_reordering_observed"]=changed
            save(p,d)
            sp.run(["./node_modules/.bin/playwright","install-deps",engine],cwd=front,check=True)
            rec["apt_after"]=apt_config()
            check(before["apt_before"]==rec["apt_after"],"APT-source-or-trust-changed")
            rec["verified_Ubuntu_InRelease"]=verify_indexes()
            rec["sample_installed_packages"]=samples()
        elif stage=="binary":
            sp.run(["./node_modules/.bin/playwright","install",engine],cwd=front,check=True)
            rec["browser_revision_catalog_sha256"]=sha(front/"node_modules/playwright-core/browsers.json")
        elif stage=="launch":
            r=json.loads(cap(["node","--input-type=module","-e",LAUNCH],front,timeout=60))
            check(set(r)=={"version","rendered_value","network_requests"} and re.fullmatch(r"[0-9][A-Za-z0-9.()+ _-]{0,80}",r["version"])
                  and r["rendered_value"]==42 and r["network_requests"]==0,"unexpected-browser-result")
            rec["real_browser"]=r
        rec["status"]="passed"
    except Exception as e:
        rec.update(status="failed",reason=str(e) if isinstance(e,Refused) else type(e).__name__)
        raise
    finally:
        rec.update(ended_utc=utc(),wall_s=round(time.monotonic()-t,2)); save(p,d)


if __name__=="__main__":
    try:
        check(len(sys.argv)==2 and sys.argv[1] in (*STAGES,"seal"),"unknown-fixed-probe-phase"); run(sys.argv[1])
    except Exception as e:
        print("Isolated browser probe stopped:", str(e) if isinstance(e,Refused) else type(e).__name__,file=sys.stderr)
        raise SystemExit(1)
