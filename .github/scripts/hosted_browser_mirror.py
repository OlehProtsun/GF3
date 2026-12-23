"""Prefer the runner image's official HTTPS Ubuntu archive on known Azure Noble runners."""
import os
from pathlib import Path
import platform
import re
import stat
import subprocess


MIRRORS = Path("/etc/apt/apt-mirrors.txt")
SOURCES = Path("/etc/apt/sources.list.d/ubuntu.sources")
# Exact 144-byte list from actions/runner-images ubuntu24/20261129.29.
# Do not derive URLs, repositories or keys from workflow input or downloaded text.
AZURE = b"http://azure.archive.ubuntu.com/ubuntu/\tpriority:1\n"
ARCHIVE = b"https://archive.ubuntu.com/ubuntu/\tpriority:2\n"
SECURITY = b"https://security.ubuntu.com/ubuntu/\tpriority:3\n"
ORIGINAL = AZURE + ARCHIVE + SECURITY
PREFERRED = AZURE.replace(b":1\n", b":2\n") + ARCHIVE.replace(b":2\n", b":1\n") + SECURITY
# Only an exact full mirrorlist matches this fixed GNU sed expression, even if a
# writer changes the file between the initial read and sed. No workflow text enters it.
def sed_lines(value):
    return value.decode("ascii").replace("\t", r"\t").replace("\n", r"\n")

EDIT = ("/usr/bin/sed", "--null-data", "--in-place", "-e",
        "s|^" + sed_lines(ORIGINAL).replace(".", "[.]") + "$|" + sed_lines(PREFERRED) + "|", "--")



def hosted(env, release):
    return (env.get("GITHUB_ACTIONS"), env.get("RUNNER_ENVIRONMENT"), env.get("RUNNER_OS"),
            env.get("RUNNER_ARCH"), release.get("ID"), release.get("VERSION_ID")) == (
            "true", "github-hosted", "Linux", "X64", "ubuntu", "24.04")


def image_file(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        s = os.fstat(fd)
        if not (stat.S_ISREG(s.st_mode) and s.st_uid == s.st_gid == 0 and
                s.st_nlink == 1 and not s.st_mode & 0o022 and 0 < s.st_size <= limit):
            return b""
        return os.read(fd, limit + 1)
    finally:
        os.close(fd)


def known_sources(raw):
    """Match the image's Ubuntu sources. Extra or folded fields stay untouched."""
    suites = []
    for para in re.split(rb"\n[ \t]*\n", raw):
        lines = [s for s in para.splitlines() if s.strip() and not s.lstrip().startswith(b"#")]
        if not lines:
            continue
        fields = {}
        for line in lines:
            key, colon, val = line.partition(b":")
            if not colon or key in fields or key != key.strip():
                return False
            fields[key] = val.strip()
        if (set(fields) != {b"Types", b"URIs", b"Suites", b"Components", b"Signed-By"}
                or fields[b"Types"] != b"deb"
                or fields[b"URIs"] != b"mirror+file:/etc/apt/apt-mirrors.txt"
                or sorted(fields[b"Components"].split()) != [b"main", b"multiverse", b"restricted", b"universe"]
                or fields[b"Signed-By"] != b"/usr/share/keyrings/ubuntu-archive-keyring.gpg"):
            return False
        suites.extend(fields[b"Suites"].split())
    return sorted(suites) == [b"noble", b"noble-backports", b"noble-security", b"noble-updates"]


def configure():
    try:
        if not hosted(os.environ, platform.freedesktop_os_release()):
            return "unchanged (not GitHub-hosted Ubuntu 24.04 x64)"
    except OSError:
        return "unchanged (runner OS unavailable)"
    try:
        mirrors = image_file(MIRRORS, 2048)
        if mirrors != ORIGINAL or not known_sources(image_file(SOURCES, 32768)):
            return "unchanged (runner mirror list or signed sources differ)"
    except OSError:
        return "unchanged (stock mirror files unavailable)"
    # Fixed unprivileged selector; only this literal sed operation is elevated.
    # No key, source stanza, package selection or apt/dpkg transaction is modified.
    subprocess.run(("/usr/bin/sudo", "-n", *EDIT, str(MIRRORS)), check=True, timeout=10)
    if image_file(MIRRORS, 2048) != PREFERRED:
        raise RuntimeError("Ubuntu mirror priority change could not be verified")
    return "official HTTPS Ubuntu archive first; original Azure and security fallbacks retained"


if __name__ == "__main__":
    print("Playwright APT: " + configure(), flush=True)
