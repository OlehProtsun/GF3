"""Prepare an owned synthetic fixture and a pinned prior lab-only artifact on an ephemeral GitHub runner."""
import base64, datetime, hashlib, io, json, os, re, secrets, shutil, sqlite3, subprocess, sys, tarfile, zipfile
from pathlib import Path
from contextlib import closing

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[3]
TARGET=Path("/root/gf3-oci-consumer")
DATA=Path("/run/gf3-evening-media")
PROD="3da3c9d10177e75ceeb9508dcecfe7fd06049492"
UID="aabbccddeeff00112233445566778899"
assert os.getenv("GITHUB_ACTIONS")=="true" and os.getenv("RUNNER_ENVIRONMENT")=="github-hosted" and os.getenv("GITHUB_REPOSITORY")=="OlehProtsun/GF3"
assert os.environ["GITHUB_REF"] in ("refs/heads/codex/gf3-r4-lab-offline-consumer","refs/heads/codex/gf3-r4-lab-nested-ubuntu","refs/heads/codex/gf3-r4-lab-native-installed-a","refs/heads/codex/gf3-r4-lab-release-native-consumer")
assert os.geteuid()!=0 and not Path("/opt/gf").exists()
def sha(p):
    with p.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()
dest=Path(os.environ["RUNNER_TEMP"])/"gf3-r3-hosted-input"
dest.mkdir(mode=0o700)
def artifact(i,r,s,h,digest,size,branch):
    url="repos/OlehProtsun/GF3/actions/artifacts/"+str(i)
    api=json.loads(subprocess.check_output(["gh","api",url]))
    assert api["id"]==i and api["digest"]=="sha256:"+digest and api["size_in_bytes"]==size and not api["expired"]
    wf=api["workflow_run"]
    assert wf["id"]==r and wf["repository_id"]==wf["head_repository_id"]==1086715477 and wf["head_sha"]==s and wf["head_branch"]==branch
    assert api["name"]==h
    p=dest/(str(i)+".zip")
    with p.open("xb") as f: subprocess.run(["gh","api",url+"/zip"],stdout=f,check=True)
    assert p.stat().st_size==size and sha(p)==digest
    return zipfile.ZipFile(p)

with artifact(17447070793,50821646278,"252a41c029e4d0c72ef9a21bf9b3935e5d5d93d3","r4-lab-stock-r3-oci-50821646278-1","02804ec3fee9eeecd1b5ec2fd2b7cef2ba028e2a0eea9995174ec26c59b48bc8",310364744,"codex/gf3-r4-lab-oci-r3-pilot") as z:
    assert len(z.infolist())==4 and set(z.namelist())=={"application.oci.tar","oci.json","producer.json","SHA256SUMS"}
    item=z.getinfo("application.oci.tar")
    assert item.file_size==310362112
    with z.open(item) as f, (dest/"application.oci.tar").open("xb") as out: shutil.copyfileobj(f,out,1<<20)
assert sha(dest/"application.oci.tar")=="3a52204b22c8255d751ef3aaa95ce4a96a032ea957354c90638494632974b283"
x=json.loads((HERE/"public-receipts.json").read_bytes())
assert set(x)=={"issuer.gpg","offhost-oci.json.sig","offhost-oci.json","producer.json"}
for n,b in x.items(): (dest/n).write_bytes(base64.b64decode(b,validate=True))
assert sha(dest/"issuer.gpg")=="0335c682ab849a0f44baaddb063f93269c80ef2b2afeec88e378f5b8e7bb6015" and sha(dest/"producer.json")=="78861604bf317a66eb79c64257e07fe0aae1a974ae44f4bd42c2f5ac1689047f"
with tarfile.open(dest/"application.oci.tar","r:") as t:
    binding=json.loads((dest/"offhost-oci.json").read_bytes())
    for name,key in [("installed-oci-manifest.json","image_digest"),("installed-oci-config.json","image_id")]:
        d=binding[key];assert re.fullmatch("sha256:[0-9a-f]{64}",d);member=t.getmember("blobs/sha256/"+d[7:])
        assert member.isfile() and member.size<1<<20
        (dest/name).write_bytes(t.extractfile(member).read());assert sha(dest/name)==d[7:]
with artifact(17376136643,50646739667,"efcfda06c29f3b934a1769bfab59060b824014e1","gf3-reviewed-prod2-baseline-3","62169273c9d0400c0f8a64f67ac5781c9b8facadcab3b3b28a0ee0e62d1fefae",876170,"codex/gf3-ci-matrix-qualified-source") as z:
    assert len(z.namelist())==len(set(z.namelist()))
    src="employee-hero/prefixes/prefix-1.db"; g="employee-hero/communication-gifs/"+UID+".gif"
    assert z.getinfo(src).file_size==827392 and z.getinfo(g).file_size==42
    seed=dest/"seed";seed.mkdir();media=seed/"communication-gifs";media.mkdir()
    f=seed/"SQLite.db";f.write_bytes(z.read(src));gf=media/(UID+".gif");gf.write_bytes(z.read(g))
assert sha(gf)=="ef1955ae757c8b966c83248350331bd3a30f658ced11f387f8ebf05ab3368629"
# New throwaway manager, never exported. GF3 will perform its actual policy/auth verification via localhost.
a="lab-"+secrets.token_hex(8);pw=f"{secrets.randbelow(1000000):06d}";salt=secrets.token_bytes(16)
encoded="$".join(("pbkdf2-sha256","100000",base64.b64encode(salt).decode(),base64.b64encode(hashlib.pbkdf2_hmac("sha256",pw.encode(),salt,100000,32)).decode()))
with closing(sqlite3.connect(f)) as db:
    assert db.execute('select count(*) from "__EFMigrationsHistory"').fetchone()==(90,)
    assert db.execute('select count(*) from manager_account').fetchone()==(0,) and db.execute('select count(*) from communication_message').fetchone()==(0,)
    now=datetime.datetime.now(datetime.timezone.utc);st=now.isoformat()
    acct=db.execute('INSERT INTO manager_account(language,username,display_name,password_hash,is_system,password_updated_at_utc,created_at_utc,updated_at_utc) VALUES (?,?,?,?,?,?,?,?)',('en',a,'Synthetic QA',encoded,0,st,st,st)).lastrowid
    import uuid
    marker={"Key":str(uuid.UUID(UID)),"FileName":"test-only.gif","Size":42,"ContentType":"image/gif"}
    db.execute('INSERT INTO communication_message(title,body,deadline_at_utc,created_at_utc,created_by_manager_id,created_by_manager_name,visible_from_utc,gif_attachment_json) VALUES (?,?,?,?,?,?,?,?)',('Synthetic private fixture','Disposable QA record',(now+datetime.timedelta(days=2)).isoformat(),st,acct,'Synthetic QA',(now-datetime.timedelta(minutes=1)).isoformat(),json.dumps(marker,separators=(',',':'))))
    db.commit()
    assert db.execute('pragma integrity_check').fetchall()==[('ok',)] and not db.execute('pragma foreign_key_check').fetchall()
(dest/"manager-name").write_text(a);(dest/"manager-password").write_text(pw)
(dest/"fixture.json").write_text(json.dumps(dict(database_sha256=sha(f),original_gif_sha256=sha(gf))))
assert not list(seed.glob('SQLite.db-*'))
for src,name in [(HERE/"distribution.py","distribution.py"),(HERE/"runtime.py","runtime.py"),(HERE/"bridge.py","create-proxy-bridge.py"),(REPO/"deploy/bootstrap/roles/gfctl_installed/files/installed_host.py","installed_host.py")]:
    shutil.copyfile(src,dest/name)
print("Pinned stock image, original artifact receipts and fresh private synthetic fixture prepared; no secrets exported.")
