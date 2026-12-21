"""Generate a private one-day TLS chain for the fixed, disposable test DNS name."""
from pathlib import Path
import os,subprocess
DNS="gf3-v1-lab.invalid"
def issue(tls,openssl="openssl"):
    tls.mkdir(mode=0o700)
    empty=tls/"empty.cnf";empty.write_text("",encoding="ascii")
    env={**os.environ,"OPENSSL_CONF":str(empty.resolve())}
    def call(*args):
        p=subprocess.run([str(x) for x in (openssl,*args)],cwd=tls,env=env,stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
        if p.returncode:raise ValueError("fixed synthetic TLS chain could not be issued or strictly verified")
    call("req","-x509","-newkey","rsa:2048","-sha256","-nodes","-days","1","-keyout","ca.key","-out","lab-ca.pem",
         "-subj","/CN=GF3 disposable lab CA","-addext","basicConstraints=critical,CA:TRUE,pathlen:0",
         "-addext","keyUsage=critical,keyCertSign,cRLSign","-addext","subjectKeyIdentifier=hash")
    call("req","-new","-newkey","rsa:2048","-nodes","-keyout","tls.key","-out","tls.csr","-subj","/CN="+DNS)
    (tls/"san.ext").write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
      "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:"+DNS+"\n",encoding="ascii")
    call("x509","-req","-in","tls.csr","-CA","lab-ca.pem","-CAkey","ca.key","-CAcreateserial","-days","1","-sha256","-out","tls.crt","-extfile","san.ext")
    for name in ("ca.key","tls.key"):(tls/name).chmod(0o600)
    call("verify","-x509_strict","-purpose","sslserver","-verify_hostname",DNS,"-CAfile","lab-ca.pem","tls.crt")
