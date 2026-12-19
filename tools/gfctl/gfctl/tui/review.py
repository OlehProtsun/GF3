"""Export synthetic review evidence only (never imported by the runtime CLI)."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path

from .app import GFConsole
from datetime import timedelta
from .model import DemoAdapter, ORIGIN, PAGES


def visible(app):
    # Textual's native final compositor after layout, not a second fake renderer.
    return "\n".join(strip.text for strip in app.screen._compositor.render_strips())


def offline_svg(svg):
    # Rich's default SVG refers to remotely hosted fonts. The review pack is offline.
    svg = re.sub(r"@font-face\s*\{[^}]*\}", "", svg)
    if re.search(r"(?:href|src)\s*=\s*['\"](?:https?:|file:|data:)",svg,re.I) or "url('https://" in svg:
        raise ValueError("unexpected external asset in synthetic render")
    return svg



EXTRAS=(("history","history-details"),("confirm","expired-plan"),("maintenance","active-maintenance"),
    ("dashboard","disconnected"),("rollback","unknown-compatibility"),("failure","after-write"),
    ("deploy","permission-denied"),("deploy","two-operations"),("rollback","rollback-after"),
    ("failure","uncertain-journal"),("backups","newer-backup"),("backups","restore-failed"),
    ("backups","restore-succeeded"),("backups","offsite-lost"),("backups","offsite-expired"),
    ("backups","strict-rpo"))


def provenance(workspace, expected, draft):
    """Review-only local reads; never imported by the in-memory runtime."""
    import subprocess
    from gfctl.core.release_sequence import __file__ as phase_source
    root=Path(workspace).resolve()
    for path in (__file__,phase_source):
        if not Path(path).resolve().is_relative_to(root):
            raise ValueError("imported review code is not from the specified checkout")
    def git(*args):
        return subprocess.check_output(["git","-C",str(root),*args],text=True).strip()
    actual=git("rev-parse","HEAD")
    if not re.fullmatch(r"[a-f0-9]{40}",actual) or (expected and expected!=actual):
        raise ValueError("specified revision does not match the local checkout")
    dirty=bool(git("status","--porcelain","--untracked-files=normal"))
    if dirty and not draft:
        raise ValueError("render release evidence from a clean checkout, or explicitly mark --draft")
    return {"revision":actual,"state":"draft" if draft else "verified clean checkout","worktree_dirty":dirty}


async def export(directory, meta):
    directory=Path(directory)
    directory.mkdir(parents=True,exist_ok=True)
    manifest=[]
    cases=[((120,36),p,None) for p in list(PAGES)[:16]]+[((80,24),p,None) for p in ("dashboard","progress","confirm")]
    cases += [((120,36),p,c) for p,c in EXTRAS]
    for size,page,case in cases:
        model=DemoAdapter()
        model.fixture(page,case)
        app=GFConsole(model,start=page,ticking=False)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            text=visible(app)
            if "DEMO" not in text or PAGES[page] not in text or model.scenario not in text:
                raise RuntimeError(f"unrecognizable {page}/{model.scenario} at {size}")
            svg=offline_svg(app.export_screenshot(title=f"GFCTL DEMO / {PAGES[page]} / {model.scenario}",simplify=True))
        stem=f"{size[0]}x{size[1]}-"+("case-"+case if case else page)
        for ext,value in (("txt",text),("svg",svg)):
            (directory/f"{stem}.{ext}").write_text(value,encoding="utf-8",newline="\n")
        manifest.append({"screen":page,"size":size,"case":model.scenario,"simulated_at":(ORIGIN+timedelta(seconds=model.now)).isoformat(),
            "revision":meta["revision"],"file":stem+".svg","sha256":hashlib.sha256(svg.encode()).hexdigest(),
            "text_sha256":hashlib.sha256(text.encode()).hexdigest()})
    if len({r["file"] for r in manifest})!=len(manifest):
        raise ValueError("duplicate render filename")
    (directory/"revision.json").write_text(json.dumps(meta,indent=2)+"\n",encoding="ascii")
    (directory/"index.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="ascii")
    cards="".join(f'<figure><a href="{m["file"]}"><img alt="{PAGES[m["screen"]]} / {m["case"]}" src="{m["file"]}"></a>'
        f'<figcaption>{PAGES[m["screen"]]} · {m["case"]} · {m["size"][0]} x {m["size"][1]}</figcaption></figure>' for m in manifest)
    (directory/"index.html").write_text('<!doctype html><meta charset="utf-8"><title>GFCTL | DEMO review</title>'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<style>body{background:#10191f;color:#dfede8;font:16px system-ui;margin:32px auto;max-width:1450px;padding:0 20px}'
        'main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(445px,100%),1fr));gap:26px}figure{margin:0}'
        'img{width:100%;height:auto}figcaption{color:#8bd1bd}h1{font-size:30px}</style>'
        '<h1>GFCTL / Demo screen review</h1><p>16 wide screens, 3 compact views and '+str(len(EXTRAS))+
        ' named scenarios. All inputs are synthetic; click a view for full size.</p><p>Source: '+meta["revision"]+
        ' / '+meta["state"]+'</p><main>'+cards+'</main>',encoding="utf-8")
    return manifest


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Export native synthetic terminal renders outside version control.")
    parser.add_argument("--out",required=True,type=Path)
    parser.add_argument("--workspace",default=Path.cwd(),type=Path)
    parser.add_argument("--revision",help="Require this full commit to equal the locally imported source")
    parser.add_argument("--draft",action="store_true",help="Mark a preliminary, non-qualification gallery")
    parser.add_argument("--color-preview",action="store_true",help="Emulate a color terminal in this exporter only")
    args=parser.parse_args()
    if args.color_preview:
        os.environ.pop("NO_COLOR",None)
        os.environ.pop("GFCTL_ASCII",None)
        os.environ["TERM"]="xterm-256color"
    print(f"Exported {len(asyncio.run(export(args.out,provenance(args.workspace,args.revision,args.draft))))} DEMO renders")
