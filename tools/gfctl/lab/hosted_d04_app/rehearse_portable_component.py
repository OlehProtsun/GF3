"""Read-only-by-design transport rehearsal with generated data and an ephemeral B key.

Explicit Linux integration test, not KVM or a data restore. Requires exact Restic.
"""
import argparse
import base64
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from unittest.mock import patch

from gfctl.core.backup import capture, manifest_digest
import portable_handoff as handoff
from source_app_witness import gif_bytes

A = "12345678-1000-4321-8000-0123456789ab"
B = "87654321-2000-4321-8000-abcdef654321"
BOOT = "12341178-1000-4321-8000-0123456789ab"
IDS = {"seed":"a"*32,"new":"b"*32}


def openssl(*args, data=None):
    p = subprocess.run(["/usr/bin/openssl",*args], input=data, capture_output=True, check=False, timeout=30)
    assert p.returncode==0
    return p.stdout


def require_refusal(test):
    try:
        test()
    except (ValueError, OSError):
        return
    raise AssertionError("an invalid handoff was accepted")


def no_network_verify(work, archive, pin, escrow, cert, key, restic):
    scope = os.stat("/proc/self/ns/net").st_ino
    body = """import json, os, socket, sys
from pathlib import Path
import portable_handoff as handoff
assert os.stat('/proc/self/ns/net').st_ino != int(sys.argv[1])
assert {line.split(':',1)[0].strip() for line in Path('/proc/net/dev').read_text().splitlines()[2:]} == {'lo'}
assert not any(line.strip() and not line.startswith('Iface') for line in Path('/proc/net/route').read_text().splitlines())
with open('/proc/net/ipv6_route') as routes:
    assert not any(row.split()[-1] != 'lo' for row in routes if row.strip())
work,archive,pin,escrow,cert,key,restic,expected=sys.argv[2:]
print(json.dumps(handoff.verify_capsule(Path(work),Path(archive),pin,Path(escrow),Path(cert),Path(key),Path(restic),expected)))
"""
    import portable_handoff
    env = {"PATH":"/usr/bin:/bin", "PYTHONPATH":os.pathsep.join(
        (str(Path(portable_handoff.__file__).parent), os.environ["PYTHONPATH"])), "LC_ALL":"C"}
    proc = subprocess.run(["/usr/bin/unshare","--user","--map-current-user","--net","--",sys.executable,
                           "-B","-c",body,str(scope),str(work),str(archive),pin,str(escrow),str(cert),str(key),str(restic),B],
                          env=env,capture_output=True,check=True,timeout=150)
    return json.loads(proc.stdout)


def corrupt_pack(archive, target, resigned):
    with zipfile.ZipFile(archive) as original:
        doc = json.loads(original.read("handoff.json"))
        data_name = next(n for n in doc["repository_files"] if n.startswith("repository/data/"))
        data = bytearray(original.read(data_name))
        data[len(data)//2] ^= 1
        if resigned:
            doc["repository_files"][data_name]["sha256"] = hashlib.sha256(data).hexdigest()
        with zipfile.ZipFile(target,"x") as changed:
            for name in original.namelist():
                blob = (handoff.canonical(doc) if name=="handoff.json" else
                        data if name==data_name else original.read(name))
                changed.writestr(handoff.zip_entry(name),blob)


def qualify(restic):
    with tempfile.TemporaryDirectory(prefix="gfctl-portable-component-") as td, \
         tempfile.TemporaryDirectory(prefix="gfctl-b-custody-") as bd:
        root,bhome=Path(td),Path(bd)
        cert, key = bhome/"recipient.pem", bhome/"b-only-key.pem"
        openssl("req","-newkey","rsa:3072","-x509","-days","1","-noenc","-batch",
                "-subj","/CN=Synthetic D04 B Only","-keyout",str(key),"-out",str(cert))
        public=cert.read_bytes()
        spki=openssl("pkey","-pubin","-outform","DER",data=openssl("x509","-noout","-pubkey",data=public))
        bind={"format":handoff.BINDING,"vm_uuid":B,"spki_sha256":hashlib.sha256(spki).hexdigest(),
              "public_sha256":hashlib.sha256(public).hexdigest()}
        names=("source","vault","work","transport","escrow","readback","negatives")
        paths={k: root/k for k in names}
        for v in paths.values():v.mkdir(mode=0o700)
        source=paths["source"]
        media=source/"communication-gifs";media.mkdir(mode=0o700)
        db=source/"SQLite.db"
        with closing(sqlite3.connect(db)) as sql:
            sql.executescript('CREATE TABLE "__EFMigrationsHistory" (MigrationId TEXT PRIMARY KEY, ProductVersion TEXT);'
                              'CREATE TABLE communication_message (id INTEGER PRIMARY KEY, gif_attachment_json TEXT);')
            sql.executemany('INSERT INTO "__EFMigrationsHistory" VALUES (?,?)',[(f"{20261222000000+i:014d}_Fixture","9.0.0") for i in range(90)])
            evidence={}
            for slot,n in IDS.items():
                filename=n+".gif"
                data=gif_bytes(n)[1]
                handoff.durable(media/filename,data)
                sql.execute('INSERT INTO communication_message(gif_attachment_json) VALUES (?)',
                            (json.dumps({"Key":n,"Size":len(data),"ContentType":"image/gif"}),))
                evidence[slot]={"member":"communication-gifs/"+filename,"size":len(data),"sha256":hashlib.sha256(data).hexdigest()}
            sql.commit()
        db.chmod(0o600)
        sealed=capture(paths["vault"],db,release=handoff.APP,image_digest=handoff.OCI,kind="full-dr")
        facts={"tool_sha":handoff.TOOL,"app_sha":handoff.APP,"image_digest":handoff.OCI,"vm_uuid":A,"boot_id":BOOT,
               "synthetic_run_id":"1"*32,"enrollment_manifest_sha256":"2"*64,"backup_id":sealed.name,
               "manifest_sha256":manifest_digest(sealed),"media":evidence}
        raw_parts={"manifest":sealed/"manifest.json","sqlite":sealed/"SQLite.db",
                   **{k:sealed/f["member"] for k,f in evidence.items()}}
        pulls=[]
        def part_at(part,offset):
            pulls.append((part,offset))
            data=raw_parts[part].read_bytes()
            return {"format":handoff.CHUNK,"part":part,"offset":offset,"total":len(data),
                    "bytes":base64.b64encode(data[offset:offset+handoff.BLOCK]).decode("ascii")}
        args=(paths["work"],paths["transport"],paths["escrow"],restic)
        require_refusal(lambda:handoff.build(*args,public,dict(bind,vm_uuid=A),facts,part_at))
        require_refusal(lambda:handoff.build(*args,public+b"invalid",bind,facts,part_at))
        assert not pulls
        result=handoff.build(*args,public,bind,facts,part_at)
        assert pulls[0]==("manifest",0) and set(k for k,_ in pulls)==set(handoff.PARTS)
        assert list(paths["work"].iterdir())==[] and set(x.name for x in paths["transport"].iterdir())=={"portable-restic.zip","portable-handoff.json"}
        archive=paths["transport"]/"portable-restic.zip"
        escrow=paths["escrow"]/"recovery-key.cms"
        assert set(x.name for x in paths["escrow"].iterdir())=={escrow.name}
        with zipfile.ZipFile(archive) as z:
            assert set(z.namelist())-{n for n in z.namelist() if handoff.REPO_PATH.fullmatch(n)}=={"handoff.json"}
            assert all(b"SQLite format 3" not in z.read(n) for n in z.namelist())
        # Reader takes only ciphertext, the separately delivered B-bound envelope and the B key.
        # Move the synthetic A and its vault out of the reader path; do not restore any content.
        source.rename(root/"detached-source")
        paths["vault"].rename(root/"detached-vault")
        readback=paths["readback"]
        profile = openssl("cms","-cmsout","-print","-inform","DER",data=escrow.read_bytes())
        assert all(tag in profile for tag in (b"id-smime-ct-authEnvelopedData",b"aes-256-gcm",b"rsaesOaep",b"sha256"))
        assert not source.exists() and not paths["vault"].exists()
        positive=no_network_verify(readback,archive,result["capsule_sha256"],escrow,cert,key,restic)
        assert positive==result and not positive["d04_qualified"] and not positive["restore_tested"]
        for wrong in ("sha256","b","escrow"):
            different_escrow=escrow
            if wrong=="escrow":
                different_escrow=paths["negatives"]/"other-envelope"
                handoff.durable(different_escrow,b"foreign-envelope")
            require_refusal(lambda:handoff.verify_capsule(readback,archive,
                "0"*64 if wrong=="sha256" else result["capsule_sha256"],different_escrow,cert,key,restic,A if wrong=="b" else B))
        badzip=paths["negatives"]/"archive-with-foreign-member.zip"
        badzip.write_bytes(archive.read_bytes());badzip.chmod(0o600)
        with zipfile.ZipFile(badzip,"a") as z:
            z.writestr(handoff.zip_entry("repository/../outside"),b"untrusted test")
        require_refusal(lambda:handoff.verify_capsule(readback,badzip,handoff.digest_file(badzip)[1],
                                                     escrow,cert,key,restic,B))
        for variant in (False,True):
            modified=paths["negatives"]/("modified-pack-reinventoried.zip" if variant else "modified-pack.zip")
            corrupt_pack(archive,modified,variant)
            try:
                handoff.verify_capsule(readback,modified,handoff.digest_file(modified)[1],escrow,cert,key,restic,B)
            except ValueError as fault:
                assert ("Restic did not complete" if variant else "ciphertext entry differs from inventory") in str(fault)
            else:
                raise AssertionError("altered encrypted pack was accepted")
        other_cert, other_key=bhome/"other.pem",bhome/"other-key.pem"
        openssl("req","-newkey","rsa:3072","-x509","-days","1","-noenc","-batch",
                "-subj","/CN=Unrelated LAB Recipient","-keyout",str(other_key),"-out",str(other_cert))
        def rejected_decryption(cert_path,key_path,data):
            cmd=["/usr/bin/openssl","cms","-decrypt","-binary","-inform","DER",
                 "-recip",str(cert_path),"-inkey",str(key_path)]
            response=subprocess.run(cmd,input=data,capture_output=True,timeout=30)
            assert response.returncode != 0
        rejected_decryption(other_cert,other_key,escrow.read_bytes())
        require_refusal(lambda:handoff.verify_capsule(readback,archive,result["capsule_sha256"],escrow,
                                                     cert,other_key,restic,B))
        require_refusal(lambda:handoff.verify_capsule(readback,archive,result["capsule_sha256"],escrow,
                                                     other_cert,other_key,restic,B))
        damaged=bytearray(escrow.read_bytes());damaged[-1]^=1
        rejected_decryption(cert,key,damaged)
        # Replace the synthetic intake paths immediately after the verifier has
        # checked them. Only the exact pinned buffers/descriptor may be used.
        race_archive=paths["negatives"]/"race-archive.zip"
        race_escrow=paths["negatives"]/"race-escrow.cms"
        race_key=paths["negatives"]/"race-private.pem"
        handoff.durable(race_archive,archive.read_bytes())
        handoff.durable(race_escrow,escrow.read_bytes())
        handoff.durable(race_key,key.read_bytes())
        replaced=[]
        real_zip=zipfile.ZipFile
        real_openssl=handoff.openssl
        def zip_after_check(stream, *args, **kwargs):
            assert isinstance(stream, io.BytesIO)
            race_archive.write_bytes(b"synthetic path replacement after pin")
            replaced.append("archive")
            return real_zip(stream,*args,**kwargs)
        def decrypt_after_check(args, data=None, *, source_fds=()):
            if args[:2]==["cms","-decrypt"]:
                race_escrow.write_bytes(b"synthetic path replacement after pin")
                replacement=paths["negatives"]/"wrong-key-inode"
                handoff.durable(replacement,other_key.read_bytes())
                os.replace(replacement,race_key)
                assert len(source_fds)==1
                replaced.extend(("escrow","private-key-inode"))
            return real_openssl(args,data,source_fds=source_fds)
        with patch.object(handoff.zipfile,"ZipFile",side_effect=zip_after_check), \
             patch.object(handoff,"openssl",side_effect=decrypt_after_check):
            assert handoff.verify_capsule(readback,race_archive,result["capsule_sha256"],race_escrow,
                                          cert,race_key,restic,B)==result
        assert replaced==["archive","escrow","private-key-inode"]
        require_refusal(lambda:handoff.verify_capsule(readback,race_archive,result["capsule_sha256"],race_escrow,
                                                     cert,race_key,restic,B))
        return {"result":"PASS","stock_restic_read_data":True,"separate_b_test_key":True,
                "same_bytes_and_descriptor_after_intake_path_replacement":True,
                "reader_fresh_network_namespace_loopback_only":True,"source_old_paths_absent":True,
                "recovery_negative_cases":13,"capsule_bytes":archive.stat().st_size,
                "restore_tested":False,"physical_B":False}


if __name__ == "__main__":
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument("--restic",type=Path,required=True)
    print(json.dumps(qualify(args.parse_args().restic),sort_keys=True))
