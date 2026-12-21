"""Lab-only guard substitute over fixed protected synthetic files; never included in the product."""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys

from gfctl.adapters.installed_identity import guest, trusted_file
from gfctl.adapters.installed_storage import Storage
from gfctl.adapters.linux_lab import main
from gfctl.core.lab import read_private
from gfctl.core.storage_objects import Catalog, need

CONTROL=Path("/opt/gfctl-storage-witness")
MARK=CONTROL/"enable-synthetic-guard"
CONFIG=json.loads(trusted_file(CONTROL/"control.json",limit=32768))
STOCK=Storage.guard


def check(path, record):
    s=path.lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_ino==record["inode"] and s.st_dev==record["device"] and
         s.st_size==record["size"],"synthetic protected identity changed")
    with path.open("rb") as file:
        need(hashlib.file_digest(file,"sha256").hexdigest()==record["sha256"],"synthetic protected bytes changed")


def control(self):
    # Until independent refusal is captured, use the unmodified stock guard.
    if not MARK.is_file():
        return STOCK(self)
    marker=json.loads(trusted_file(MARK))
    need(self.root == Path(CONFIG["root"]) and marker=={"kind":"synthetic-protected-inventory","run":CONFIG["ctx"]["run"]},
         "wrong synthetic component guard")
    for data in CONFIG["files"].values():
        check(Path(data["path"]),data)
    db=Path(CONFIG["files"]["database"]["path"])
    with sqlite3.connect(db.as_uri()+"?mode=ro&immutable=1",uri=True) as con:
        need(con.execute("PRAGMA quick_check").fetchall()==[("ok",)] and
             con.execute("SELECT v FROM sentinel").fetchall()==[("synthetic-only-preserve",)],
             "synthetic SQLite fails readback")
    return {"health":True,"container":"synthetic-guard-no-real-gf3-container","backup":"gf-"+"a"*32,
            "backup_manifest":CONFIG["files"]["backup_manifest"]["sha256"],
            "backup_observation":"test-only hashed local fixtures; not signed backup or restore",
            "rollback_images":"present","protected_image_readback":{"status":"synthetic-protected-sentinels"},
            "rollback_observation":"test-only hashed release sentinels; not signed or deployed Docker images"}


def seed():
    conf=guest()
    need(str(CONFIG["root"])==conf["root"] and conf["run_id"]==CONFIG["ctx"]["run"] and os.geteuid()==CONFIG["runner_uid"],
         "invalid test worker identity")
    cat=Catalog(conf["root"])
    ordinal=Path(conf["root"])/"component-test-seeded"
    if os.path.lexists(ordinal):
        receipt=read_private(ordinal,limit=1024)
        need(isinstance(receipt,dict) and set(receipt)=={"expired","fresh"} and
             all(isinstance(v,str) and re.fullmatch("gfart-[0-9a-f]{32}",v) for v in receipt.values()) and
             receipt["fresh"]!=receipt["expired"] and receipt["fresh"] in cat.read()["items"],
             "unknown single-use fixture provenance; never publish again")
        return
    # A deterministic valid JSON analysis envelope with a bounded synthetic padded field.
    # It goes through the stock only-authoritative producer: this is not a cache registration API.
    body=b'{"version":1,"test":"'+ b"x"*(16<<20)+b'"}\n'
    key=cat.publish("1"*32,[body],ttl=0)
    keep=cat.publish("2"*32,[b'{"version":1,"test":"preserve fresh superseding object"}'],ttl=3600)
    need(key!=keep and cat.read()["current"]==keep,"cache was not superseded")
    with ordinal.open("x") as f:json.dump({"expired":key,"fresh":keep},f)
    fs=cat.inspect()
    need({x["id"] for x in fs if x["selectable"]}=={key},"not exactly one proven allocated cache")


seed()
Storage.guard=control
sys.exit(main([]))
