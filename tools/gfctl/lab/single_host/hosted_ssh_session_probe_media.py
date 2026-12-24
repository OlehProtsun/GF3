"""Reduced data-free boot media projection. Original Canonical OS, package plan, cloud-init and QMP prefix are unchanged."""
import hashlib, stat, zipfile
from qualification import need
ORIGINAL_LIST="for n in ('seed','distribution.py','manager-name','manager-password','fixture.json','offhost-oci.json','offhost-oci.json.sig','producer.json','issuer.gpg','installed-oci-manifest.json','installed-oci-config.json','application.oci.tar'):"
ONLY="for n in ('application.oci.tar',):"
SIZE=310364744
ARCHIVE='02804ec3fee9eeecd1b5ec2fd2b7cef2ba028e2a0eea9995174ec26c59b48bc8'
INNER_SIZE=310362112
OCI='3a52204b22c8255d751ef3aaa95ce4a96a032ea957354c90638494632974b283'
def first_media_only(preserved):
    # Caller has already verified the full historical controller SHA before extraction.
    need(preserved.count(ORIGINAL_LIST)==1 and ONLY not in preserved,'inexact-data-free-media-projection')
    return preserved.replace(ORIGINAL_LIST,ONLY,1)
def stage(tmp):
    archive=tmp/'ssh-probe-input'/'original.zip'
    s=archive.lstat();need(stat.S_ISREG(s.st_mode) and not archive.is_symlink() and s.st_size==SIZE and archive.parent.resolve(strict=True)==archive.parent,'unexpected-OCI-input')
    with archive.open('rb') as f:need(hashlib.file_digest(f,'sha256').hexdigest()==ARCHIVE,'unverified-original-OCI-archive')
    dst=tmp/'gf3-r3-hosted-input';dst.mkdir(mode=0o700);out=dst/'application.oci.tar'
    with zipfile.ZipFile(archive) as z:
        need(len(z.infolist())==4 and set(z.namelist())=={'application.oci.tar','oci.json','producer.json','SHA256SUMS'},'unverified-original-members')
        m=z.getinfo(out.name);need(not m.is_dir() and m.file_size==INNER_SIZE,'unverified-original-OCI')
        n=0;h=hashlib.sha256()
        with z.open(m) as rd,out.open('xb') as wr:
            while b:=rd.read(1<<20):
                n+=len(b);need(n<=INNER_SIZE,'unverified-original-OCI');wr.write(b);h.update(b)
        need(n==INNER_SIZE and h.hexdigest()==OCI,'unverified-original-OCI')
    need({p.name for p in dst.iterdir()}=={'application.oci.tar'},'unexpected-first-media-input')
