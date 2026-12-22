#!/usr/bin/env python3
"""Build a baseline-only, disposable v1 media tree. Never launches a guest or an installer."""
import argparse, ast, gzip, hashlib, io, json, os, re, stat, subprocess, sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
OLD="386a4177457804024a6015316d3ec0d322f726f9"
R3="3da3c9d10177e75ceeb9508dcecfe7fd06049492"
R3_TREE="a0bf238fb368d59d23ad5334f275da8280f37902"
APP_ARCH="3a52204b22c8255d751ef3aaa95ce4a96a032ea957354c90638494632974b283"
NGINX_ARCH="8028cc0a5c6bdf8137347a94860f9047c310e058a0ca18b275e7b534bef4d4de"
GIF="ef1955ae757c8b966c83248350331bd3a30f658ced11f387f8ebf05ab3368629"
MENU="582200f62900359d7e7593ba430c3d35ce10129e47842826bd585bab9b7b995a"
MENU_GZ="4ca6a6aecfffd208039f0d5f26d32aaf53bff0633ed6333edcd8b1ce403a3a8a"
OLD_FILES={
    "guest_cycle.py":"dabd98521cedd68118b35db962e9c68ca0ee048e71d8f796afa0a9f4d732d006",
    "assemble_stack.py":"84b7e4fea2a15fed145a3cf93fb410f5d6b9d4fa3ca256f9bf517f07c1f91977",
    "verify_restore.py":"598d73eec92ae17cd7267ec3ff2376565d628a4f05284a6965c7b052866eb568",
    "verified_nginx.py":"3d44f2651e12c88d47bf03781d0c9dc4036a6dd9dcc86a8a6842a669eb8ece86",
    "linked_gif.py":"f50907b81ab38a2085404d2f333dac0986208c6def7bc86fec2c0f1caf7f8bed",
}
GUARD_PINS={
    "gf3_prepare_release.py":"f1e30af2fa45ed254558008e7550f52b5df2c8009f28661cb915024f107e16c9",
    "gf3_release.py":"528cb72d40bf1f5df0b7cfb31461566e4071306b3398e98ff8181616099ddf4e",
    "gf3_maintenance.py":"318b96620fa41a22a83a8ea10f857a09fedae710f202067ceeb22feb8c7c0c28",
    "gf3_guard.py":"9ca23ea687268ff39d25c8c5951dbc5678f29d24bd95dd1e911b379eff1d5b91",
    "gf3-guard.service":"0981e50ffceaed4bbc5a41f7f7bc284b4aabba3675b8986b5d0c6e3ea2bfbe4e",
    "gf3-guard.timer":"cf467e8b0b63ecc526d055f0252e132608079cd09db1b540e7ab96a9518bcf81",
}
ALLOW_CONST={"M","FIRST","INSTALL","ETC","R3","TREE","APP_ARCH","MNF","CFG","GIF","MENU","SAFE"}
ALLOW_FN={"need","h","fh","canon","cmd","val","j","write","is_ro","boot","mid","dmi",
          "nonempty_assertions","check_helper_inputs","protected_root","primary_setup","guard","independent"}
REMOVE_OLD_TRUST='''    # Bootstrap authority package keys originate on a distinct runner private dir; no private key enters this VM.
    for p in (ETC,ETC/"trust"):p.mkdir(mode=0o755)
    for n in ("publisher.pem","observations.pem","lab-authority.pem"):
        write(ETC/"trust"/n,(M/"trust"/n).read_bytes(),0o444)
'''
ENV={"PATH":"/usr/bin:/bin","LANG":"C","HOME":"/nonexistent","GIT_CONFIG_GLOBAL":"/dev/null",
     "GIT_CONFIG_SYSTEM":"/dev/null","GIT_TERMINAL_PROMPT":"0","GIT_OPTIONAL_LOCKS":"0",
     "GIT_ALLOW_PROTOCOL":"","GIT_NO_LAZY_FETCH":"1"}

def need(ok,msg):
    if not ok:raise ValueError(msg)
def sha(b):return hashlib.sha256(b).hexdigest()
def canon(d):return json.dumps(d,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode()
def git(repo,*cli,body=None):
    return subprocess.run(["/usr/bin/git","-C",str(repo),*cli],input=body,
        stdin=None if body is not None else subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
        env=ENV,timeout=120,check=True).stdout
def read_blob(repo,ref,name,limit):
    raw=git(repo,"cat-file","blob",ref+":"+name)
    need(0<len(raw)<=limit,"source object outside fixture bound")
    return raw
def publish(path,raw):
    with path.open("xb") as f:f.write(raw);f.flush();os.fsync(f.fileno())
    path.chmod(0o444)
def file_input(path,size,identity):
    st=path.lstat()
    need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and path.absolute()==path.resolve()
         and st.st_size==size,"untrusted or wrong-sized offline dependency")
    with path.open("rb") as f:raw=f.read(size+1)
    need(len(raw)==size and sha(raw)==identity,"offline dependency checksum does not match approved bytes")
    return raw

def baseline_guest(old,tail):
    """Reuse exact historical baseline code; exclude the retired operator/issuer interface."""
    need(sha(old)==OLD_FILES["guest_cycle.py"],"wrong pinned guest source")
    text=old.decode("utf8")
    keep=[];constants=set();functions=set()
    for node in ast.parse(old).body:
        if isinstance(node,ast.Assign):
            name=node.targets[0].id if len(node.targets)==1 and isinstance(node.targets[0],ast.Name) else None
            if name in ALLOW_CONST:
                keep.append(ast.get_source_segment(text,node));constants.add(name)
        elif isinstance(node,ast.FunctionDef) and node.name in ALLOW_FN:
            # get_source_segment retains original internal comments and line indentation.
            sample=ast.get_source_segment(text,node)
            if node.name=="primary_setup":
                need(sample.count(REMOVE_OLD_TRUST)==1,"old installer trust boundary changed")
                sample=sample.replace(REMOVE_OLD_TRUST,"")
                # Track only fixed, reviewed fixture stages; never expose guest output.
                checkpoints = (
                    ("    need(not any(os.path.lexists", "baseline-freshness"),
                    ("    fx=M/", "baseline-image"),
                    ("    w.mkdir(", "baseline-seed"),
                    ('    cmd("git","init",', "baseline-git"),
                    ('    for p in ("/usr/local/libexec/gf3"', "baseline-legacy-files"),
                    ('    for n in ("assemble_stack.py","verify_restore.py"):', "baseline-stack"),
                    ('    return {"setup":True,', "baseline-incumbent-health"),
                )
                for marker, phase in checkpoints:
                    need(sample.count(marker)==1,"old fixture checkpoint boundary changed")
                    sample=sample.replace(marker,f'    globals()["BASELINE_PHASE"]={phase!r}\n'+marker)
                start='        cmd("/usr/bin/python3","-I","-B",fx/n,'
                need(sample.count(start)==1,"old fixture helper checkpoint boundary changed")
                sample=sample.replace(start,'        globals()["BASELINE_PHASE"]={"assemble_stack.py":"baseline-stack","verify_restore.py":"baseline-restore"}[n]\n'+start)
                old_call='        cmd("/usr/bin/python3","-I","-B",fx/n,extra={"GF3_TEST_NONCE":nonce},timeout=790)'
                need(sample.count(old_call)==1,"old fixture helper invocation changed")
                sample=sample.replace(old_call,'        run_baseline_helper(n,nonce)')
            keep.append(sample);functions.add(node.name)
    need(constants==ALLOW_CONST and functions==ALLOW_FN,"unreviewed fixture structure")
    prefix="import hashlib,io,json,os,platform,re,sqlite3,stat,subprocess,sys,tarfile,time\nfrom pathlib import Path\n"
    out=(prefix+"\n\n".join(keep)+"\n\n"+tail.decode("utf8")).encode()
    compile(out,"generated-single-host-baseline.py","exec")
    return out

def build(a):
    need(sys.platform=="linux" and os.geteuid()!=0,"use a disposable unprivileged builder")
    need(re.fullmatch(r"[a-f0-9]{40}",a.candidate) and
         git(a.product,"rev-parse","HEAD").decode().strip()==a.candidate,"exact candidate checkout required")
    need(git(a.history,"rev-parse",R3+"^{tree}").decode().strip()==R3_TREE,"exact old synthetic release unavailable")
    for n,pin in GUARD_PINS.items():
        need(sha(read_blob(a.history,R3,"deploy/security/"+n,2<<20))==pin,"historical v1 identity differs")
    inputs={}
    for n,pin in OLD_FILES.items():
        b=read_blob(a.history,OLD,"tools/gfctl-install/lab/"+n,512<<10)
        need(sha(b)==pin,"unexpected frozen native fixture input")
        inputs[n]=b
    menu_archive=read_blob(a.history,OLD,"tools/gfctl-install/lab/v1-menu.gz",256<<10)
    need(sha(menu_archive)==MENU_GZ,"wrong menu origin")
    with gzip.GzipFile(fileobj=io.BytesIO(menu_archive)) as f:menu=f.read((256<<10)+1)
    need(len(menu)==28812 and sha(menu)==MENU,"v1 menu is not an allowed stock identity")
    objects=git(a.history,"rev-list","--objects","--no-object-names",R3+"^{tree}").splitlines()+[R3.encode()]
    need(len(objects)==len(set(objects)) and all(re.fullmatch(b"[a-f0-9]{40}",i) for i in objects),"bad immutable source list")
    pack=git(a.history,"pack-objects","--stdout","--threads=1","--no-reuse-delta",body=b"\n".join(objects)+b"\n")
    need(0<len(pack)<60<<20,"unexpected immutable source pack size")
    file_bytes={n:inputs[n] for n in OLD_FILES if n!="guest_cycle.py"}
    file_bytes.update({"v1-menu":menu,"source.pack":pack,
        "baseline-only.py":baseline_guest(inputs["guest_cycle.py"],(HERE/"guest_tail.py").read_bytes()),
        "lock_probe.py":(HERE/"lock_probe.py").read_bytes()})
    if a.nginx_oci:file_bytes["nginx.oci.tar"]=file_input(a.nginx_oci,28538880,NGINX_ARCH)
    a.out.mkdir(mode=0o700)
    fixture=a.out/"fixture";fixture.mkdir(mode=0o700)
    for n,b in sorted(file_bytes.items()):publish(fixture/n,b)
    doc={"kind":"gfctl-native-v1-baseline-kit/1","scope":"isolated-existing-v1-single-host-lab","candidate":a.candidate,
         "status":"MEDIA_CONTENTS_READY_NOT_BOOTED" if a.nginx_oci else "BLOCKED_MISSING_PINNED_NGINX_OCI",
         "r3":R3,"tree":R3_TREE,"source_pack_sha256":sha(pack),"nginx_sha256":NGINX_ARCH,
         "media_sha256":GIF,"first_media_gf3_oci_sha256":APP_ARCH,"legacy_fixture_source":OLD,
         "files":{n:sha(b) for n,b in sorted(file_bytes.items())},
         "test_authority_only":True,"native_acceptance":False,"writer_authorized":False}
    publish(a.out/"inventory.json",canon(doc))
    print(json.dumps({**doc,"inventory_sha256":sha(canon(doc))},sort_keys=True))

def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--product",type=Path,required=True)
    p.add_argument("--history",type=Path,required=True)
    p.add_argument("--candidate",required=True)
    p.add_argument("--nginx-oci",type=Path)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    build(a)

if __name__=="__main__":main()
