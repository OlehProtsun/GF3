"""Serve already validated OCI objects read-only on the isolated daemon's loopback interface.
Only the exact signed platform manifest is addressable. There is no tag, index, synthetic manifest or push API.
"""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json,re,tarfile,threading,hashlib
from pathlib import Path
from contextlib import contextmanager, closing

@contextmanager
def exact_pull_source(archive,platform,manifest,tls=None):
    content={}
    with tarfile.open(archive,mode="r:") as t:
        for d in [platform,manifest["config"]["digest"],*(l["digest"] for l in manifest["layers"])]:
            if not re.fullmatch(r"sha256:[0-9a-f]{64}",d): raise ValueError("invalid digest")
            f=t.getmember("blobs/sha256/"+d[7:])
            if not f.isfile() or not 0<f.size<=2<<30: raise ValueError("nonregular or oversized OCI object")
            content[d]=(f.offset_data,f.size)
    seen=set()
    class Data(BaseHTTPRequestHandler):
        def log_message(self,*_): pass
        def do_HEAD(self): self.respond(False)
        def do_GET(self): self.respond(True)
        def respond(self,send):
            path=self.path.split("?",1)[0]
            if path=="/v2/":
                self.send_response(200);self.send_header("Docker-Distribution-Api-Version","registry/2.0");self.send_header("Content-Length","0");self.end_headers();return
            match=re.fullmatch(r"/v2/gfctl-disposable/(manifests|blobs)/(sha256:[0-9a-f]{64})",path)
            if not match: self.send_error(404);return
            what,d=match.groups()
            if d not in content or (what=="manifests")!=(d==platform): self.send_error(404);return
            pos,n=content[d];first=0;last=n-1
            header=self.headers.get("Range")
            if header:
                g=re.fullmatch(r"bytes=([0-9]+)-([0-9]*)",header)
                if not g: self.send_error(416);return
                first=int(g[1]);last=int(g[2]) if g[2] else n-1
                if not 0<=first<=last<n: self.send_error(416);return
            self.send_response(206 if header else 200)
            self.send_header("Docker-Distribution-Api-Version","registry/2.0")
            self.send_header("Docker-Content-Digest",d);self.send_header("Accept-Ranges","bytes")
            self.send_header("Content-Type","application/vnd.oci.image.manifest.v1+json" if what=="manifests" else "application/octet-stream")
            self.send_header("Content-Length",str(last-first+1))
            if header:self.send_header("Content-Range",f"bytes {first}-{last}/{n}")
            self.end_headers()
            if send:
                seen.add(d)
                with archive.open("rb") as stream:
                    stream.seek(pos+first);rem=last-first+1
                    while rem:
                        b=stream.read(min(rem,256<<10))
                        if not b: raise OSError("short OCI source")
                        self.wfile.write(b);rem-=len(b)
    with ThreadingHTTPServer(("127.0.0.1",5000),Data) as s:
        if tls is not None:
            import ssl
            if not isinstance(tls,ssl.SSLContext) or tls.protocol!=ssl.PROTOCOL_TLS_SERVER:raise RuntimeError("local TLS server context required")
            s.socket=tls.wrap_socket(s.socket,server_side=True)
        if s.server_address!=("127.0.0.1",5000):raise RuntimeError("local only")
        th=threading.Thread(target=s.serve_forever,daemon=True);th.start()
        try:yield seen
        finally:s.shutdown();th.join(2)
