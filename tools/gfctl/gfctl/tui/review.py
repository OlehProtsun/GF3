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
from .model import DemoAdapter, PAGES


def visible(app):
    # Textual's native final compositor after layout, not a second fake renderer.
    return "\n".join(strip.text for strip in app.screen._compositor.render_strips())


def offline_svg(svg):
    # Rich's default SVG refers to remotely hosted fonts. The review pack is offline.
    svg = re.sub(r"@font-face\s*\{[^}]*\}", "", svg)
    if re.search(r"(?:href|src)\s*=\s*['\"](?:https?:|file:|data:)",svg,re.I) or "url('https://" in svg:
        raise ValueError("unexpected external asset in synthetic render")
    return svg


async def export(directory):
    directory=Path(directory)
    directory.mkdir(parents=True,exist_ok=True)
    manifest=[]
    for size, names in [((120,36),list(PAGES)[:16]),((80,24),["dashboard","progress","confirm"])]:
        for page in names:
            model=DemoAdapter()
            model.fixture(page)
            app=GFConsole(model,start=page,ticking=False)
            async with app.run_test(size=size) as pilot:
                await pilot.pause()
                text=visible(app)
                if "DEMO" not in text or PAGES[page] not in text:
                    raise RuntimeError(f"unrecognizable {page} at {size}")
                svg=offline_svg(app.export_screenshot(title=f"GFCTL DEMO / {PAGES[page]}",simplify=True))
            stem=f"{size[0]}x{size[1]}-{page}"
            for ext,value in (("txt",text),("svg",svg)):
                (directory/f"{stem}.{ext}").write_text(value,encoding="utf-8",newline="\n")
            manifest.append({"screen":page,"size":size,"file":stem+".svg",
                "sha256":hashlib.sha256(svg.encode()).hexdigest()})
    (directory/"index.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="ascii")
    cards="".join(f'<figure><a href="{m["file"]}"><img alt="{PAGES[m["screen"]]}" src="{m["file"]}"></a>'
                  f'<figcaption>{PAGES[m["screen"]]} / {m["size"][0]} x {m["size"][1]}</figcaption></figure>' for m in manifest)
    (directory/"index.html").write_text('<!doctype html><meta charset="utf-8"><title>GFCTL | DEMO review</title>'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<style>body{background:#10191f;color:#dfede8;font:16px system-ui;margin:32px auto;max-width:1450px;padding:0 20px}'
        'main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(445px,100%),1fr));gap:26px}figure{margin:0}'
        'img{width:100%;height:auto}figcaption{color:#8bd1bd}h1{font-size:30px}</style>'
        '<h1>GFCTL / Demo screen review</h1><p>16 wide screens and 3 compact views. All inputs are synthetic. '
        'Select an image for full size.</p><main>'+cards+'</main>',encoding="utf-8")
    return manifest


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Export 16 + 3 synthetic GFCTL terminal renders outside Git.")
    parser.add_argument("--out",required=True,type=Path)
    parser.add_argument("--color-preview",action="store_true",help="Render a simulated color terminal in this exporter only")
    args=parser.parse_args()
    if args.color_preview:
        os.environ.pop("NO_COLOR",None)
        os.environ.pop("GFCTL_ASCII",None)
        os.environ["TERM"]="xterm-256color"
    print(f"Exported {len(asyncio.run(export(args.out)))} DEMO renders")
