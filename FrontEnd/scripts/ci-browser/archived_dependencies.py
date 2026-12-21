"""Overlap npm ci and the official Playwright OS/browser installer on a fresh diagnostic runner."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import time


def bootstrap(lock):
    # The scratch npm ci verifies the same tarball/integrity as the application's npm ci.
    if lock.get("lockfileVersion") != 3:
        raise ValueError("Needs a reviewed npm v3 lock")
    packages=lock["packages"]
    node=packages["node_modules/playwright-core"]
    version=node["version"]
    if not (re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",version) and
            packages["node_modules/playwright"]["dependencies"]["playwright-core"] == version and
            packages["node_modules/@playwright/test"]["version"] == packages["node_modules/playwright"]["version"] == version and
            node["resolved"] == f"https://registry.npmjs.org/playwright-core/-/playwright-core-{version}.tgz" and
            str(node.get("integrity","")).startswith("sha512-") and len(base64.b64decode(node["integrity"][7:],validate=True))==64 and
            node.get("bin")=={"playwright-core":"cli.js"} and not any(node.get(k) for k in (
                "dependencies","optionalDependencies","peerDependencies","bundleDependencies","hasInstallScript","link"))):
        raise ValueError("Unsupported Playwright distribution; do not guess a browser version")
    package={"name":"gf3-archived-browser-bootstrap","version":"0.0.0","private":True,"dependencies":{"playwright-core":version}}
    entry={k:v for k,v in node.items() if k not in ("dev","devOptional","optional","peer")}
    scratch={"name":package["name"],"version":"0.0.0","lockfileVersion":3,"requires":True,
             "packages":{"":dict(package),"node_modules/playwright-core":entry}}
    return package,scratch


def prepare(front,temp,engine):
    if engine not in ("webkit","chromium") or "GH_TOKEN" in os.environ or "GITHUB_TOKEN" in os.environ:
        raise ValueError("Unexpected engine or credentials in browser preparation")
    lock=json.loads((front/"package-lock.json").read_bytes())
    package,scratch=bootstrap(lock)
    temp.mkdir(exist_ok=False)
    for name,obj in (("package.json",package),("package-lock.json",scratch)):
        (temp/name).write_text(json.dumps(obj),encoding="utf-8")
    npm="npm.cmd" if os.name=="nt" else "npm"
    base=[npm,"ci","--prefer-offline","--no-audit","--fund=false"]
    start=time.monotonic()
    def step(tag,cmd,directory):
        t=time.monotonic()
        subprocess.run(cmd,cwd=directory,check=True,timeout=240)
        print(f"{tag}: {time.monotonic()-t:.2f}s",flush=True)
    def install_browser():
        step("Locked browser bootstrap",base+["--ignore-scripts"],temp)
        step("Official OS and browser installer",["node","node_modules/playwright-core/cli.js","install","--with-deps",engine],temp)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(step,"Locked application npm ci",base,front)
        b=pool.submit(install_browser)
        a.result();b.result()
    for file in ("package.json","browsers.json","cli.js"):
        actual=front/"node_modules/playwright-core"/file
        if actual.read_bytes()!=(temp/"node_modules/playwright-core"/file).read_bytes():
            raise ValueError("Installed browser bootstrap differs from application lock: "+file)
    print(f"Verified both branches; end-to-end dependency time: {time.monotonic()-start:.2f}s",flush=True)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("frontend",type=Path);cli.add_argument("scratch",type=Path);cli.add_argument("engine",choices=("webkit","chromium"))
    args=cli.parse_args()
    prepare(args.frontend.resolve(),args.scratch.resolve(),args.engine)
