"""A short-lived localhost-only OpenSSH transport for the isolated installed PTY; never touches /etc/ssh."""
from contextlib import contextmanager, ExitStack
from pathlib import Path
import os, re, shlex, socket, subprocess as sp, time
import native as n

def client(mode):
    n.need(mode in ("menu","transport"),"unreviewed isolated SSH command")
    qa=n.R/"loopback-ssh";port=n.data(qa/"port.json")["port"]
    n.need(type(port)is int and 1024<port<65536,"invalid local bound SSH port")
    return ["/usr/bin/ssh","-tt","-F","/dev/null","-p",str(port),"-o","ConnectTimeout=5","-o","ConnectionAttempts=1","-o","BatchMode=yes",
        "-o","IdentitiesOnly=yes","-o","IdentityAgent=none","-o","ClearAllForwardings=yes","-o","ControlMaster=no","-o","ControlPath=none",
        "-o","ForwardAgent=no","-o","StrictHostKeyChecking=yes","-o","GlobalKnownHostsFile=/dev/null","-o","UserKnownHostsFile="+str(qa/"known_hosts"),
        "-i",str(qa/"client"),"root@127.0.0.1",mode]

@contextmanager
def isolated():
    n.runtime_source();qa=n.R/"loopback-ssh";n.mkdir(qa);server=Path("/usr/sbin/sshd")
    n.need(server.is_file() and server.stat().st_uid==0 and not server.stat().st_mode & 0o022,"stock OpenSSH server not available; never use public SSH")
    # OpenSSH's safe, empty privilege-separation runtime, not a host service configuration.
    unit=Path("/run/sshd")
    if not unit.exists():unit.mkdir(mode=0o755)
    n.need(unit.is_dir() and not unit.is_symlink() and unit.stat().st_uid==0 and not unit.stat().st_mode&0o022,"unsafe privilege-separation directory")
    for role in ("client","host"):
        n.cmd("/usr/bin/ssh-keygen","-q","-t","ed25519","-N","","-f",qa/role)
    with socket.socket() as sock:sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
    n.write(qa/"port.json",{"port":port});n.need(port>1024,"unprivileged local port required")
    key=b" ".join((qa/"client.pub").read_bytes().split()[:2])
    n.write(qa/"authorized_keys",b'from="127.0.0.1",restrict,pty,command="'+str(qa/"force.sh").encode()+b'" '+key+b'\n')
    host=b" ".join((qa/"host.pub").read_bytes().split()[:2]);n.write(qa/"known_hosts",("[127.0.0.1]:"+str(port)+" ").encode()+host+b"\n")
    env_args=["PATH=/usr/bin:/bin:/usr/sbin:/sbin","HOME=/root","LC_ALL=C.UTF-8","TERM=xterm-256color"]
    for k in ("GITHUB_RUN_ID","GITHUB_RUN_ATTEMPT","GITHUB_REPOSITORY","GITHUB_REF","GITHUB_EVENT_NAME","RUNNER_ENVIRONMENT","GF3_BRIDGE_LAB"):
        env_args.append(k+"="+os.environ[k])
    script='#!/bin/sh\nset -efu\ncase "${SSH_ORIGINAL_COMMAND:-}" in menu|transport) mode=$SSH_ORIGINAL_COMMAND ;; *) exit 126;; esac\nexec '+shlex.join(
        ["/usr/bin/env","-i",*env_args,"/usr/bin/python3","-I","-S","-B",str(n.HERE/"ssh_native.py")])+' "$mode"\n'
    n.write(qa/"force.sh",script.encode(),0o700)
    cfg=(f"ListenAddress 127.0.0.1:{port}\nAddressFamily inet\nHostKey {qa/'host'}\nPidFile {qa/'pid'}\n"
         f"AuthorizedKeysFile {qa/'authorized_keys'}\nAllowUsers root@127.0.0.1\nPermitRootLogin forced-commands-only\n"
         "PasswordAuthentication no\nKbdInteractiveAuthentication no\nAuthenticationMethods publickey\nUsePAM yes\nPermitTTY yes\n"
         "DisableForwarding yes\nPermitUserEnvironment no\nPermitUserRC no\nUseDNS no\nPrintMotd no\nX11Forwarding no\nStrictModes yes\n"
         "LogLevel ERROR\nMaxAuthTries 1\nMaxSessions 1\n")
    n.write(qa/"config",cfg.encode())
    n.cmd(server,"-t","-f",qa/"config")
    with (qa/"private-sshd.log").open("xb") as err:
        proc=sp.Popen([server,"-D","-e","-f",qa/"config"],stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=err,close_fds=True)
        try:
            until=time.monotonic()+10
            while proc.poll() is None and time.monotonic()<until:
                with socket.socket() as sock:
                    sock.settimeout(.18)
                    if sock.connect_ex(("127.0.0.1",port))==0:
                        n.need(sock.recv(100).startswith(b'SSH-2.0-OpenSSH_'),"unexpected loopback daemon");break
                time.sleep(.15)
            else:raise ValueError("private loopback SSH daemon did not start")
            # Two independent SSH handshakes, PTY allocation and clean exit on the same fresh server.
            for _ in range(2):
                out=sp.run(client("transport"),stdin=sp.DEVNULL,capture_output=True,timeout=22,check=False)
                n.need(out.returncode==0 and b"GF3 LAB SSH terminal verified" in out.stdout,"actual loopback root SSH authentication failed")
            n.append("ssh-handshake",strict_host_key=True,ephemeral_client_key=True,real_authenticated_pty=True,reconnections=1,
                     public_listener=False,production_identity=False)
            yield
        finally:
            if proc.poll() is None:proc.terminate()
            proc.wait(timeout=10)
