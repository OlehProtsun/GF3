"""Functional volume-admission contracts. Linux/installed Docker proof is a separate gate."""
from contextlib import contextmanager
from copy import deepcopy
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_installed_bootstrap import fixture, host, objects, legacy_identity


class VolumeEnrollmentTests(unittest.TestCase):
    def test_application_receives_exact_independent_binds(self):
        m, _ = fixture()
        mounts = host.compose(m, "1" * 96)["services"]["app"]["volumes"]
        self.assertEqual(len(mounts), 3)
        got = {x["target"]: (x["source"].replace("\\", "/"), x["read_only"]) for x in mounts}
        self.assertEqual(got, {
            "/data": (host.datadir(m).as_posix(), False),
            "/run/gfctl/enrolled-generation": ("/etc/gfctl-v2/enrolled-generation", True),
            "/run/gfctl/enrolled-volume": ("/etc/gfctl-v2/enrolled-volume", True),
        })
        for mount in mounts:
            self.assertEqual(mount["bind"], {"create_host_path": False, "propagation": "rprivate"})

    def test_docker_inspection_refuses_old_mounts_and_wrong_volume_source_or_mode(self):
        m, row, net, cid = objects()
        binds = row["Mounts"]
        target = "/run/gfctl/enrolled-volume"
        self.assertIs(host.validate_runtime(m, row, net, cid, identity=legacy_identity(m)), row)
        old = [x for x in binds if x["Destination"] != target]
        for extra in ([], [{"Type": "bind", "Source": str(host.datadir(m) / ".gfctl-volume-id"),
                            "Destination": target, "RW": False, "Propagation": "rprivate"}],
                      [{"Type": "bind", "Source": str(host.ETC / "enrolled-volume"),
                        "Destination": target, "RW": True, "Propagation": "rprivate"}]):
            with self.subTest(extra=extra), self.assertRaises(host.Refused):
                host.validate_runtime(m, {**row, "Mounts": old + extra}, net, cid, identity=legacy_identity(m))

    def test_effective_compose_must_keep_all_three_distinct_noncreating_binds(self):
        m, _ = fixture()
        binds = host.compose(m, "1" * 96)["services"]["app"]["volumes"]
        host.check_compose_binds(m, binds)
        for change in (lambda x: x.pop(), lambda x: x.__setitem__(1, x[0]),
                       lambda x: x[0].update(read_only=True),
                       lambda x: x[-1].update(source="wrong"),
                       lambda x: x[-1].update(read_only=False),
                       lambda x: x[-1]["bind"].pop("create_host_path"),
                       lambda x: x[-1]["bind"].pop("propagation"),
                       lambda x: x[-1]["bind"].update(create_host_path=True)):
            altered = deepcopy(binds)
            change(altered)
            with self.assertRaises(host.Refused):
                host.check_compose_binds(m, altered)

    def test_distro_effective_omission_is_not_a_raw_default_or_authority(self):
        m,_=fixture();raw=host.compose(m,"1"*96)["services"]["app"]["volumes"];effective=deepcopy(raw)
        for v in effective:v["bind"].pop("create_host_path")
        host.checked_bind_projection(m,raw,effective,version=lambda:"2.40.3+ds1-0ubuntu1")
        host.checked_bind_projection(m,raw,raw,version=lambda:self.fail("must not request an exception for explicit flags"))
        with self.assertRaisesRegex(host.Refused,"unknown Compose"):host.checked_bind_projection(m,raw,effective,version=lambda:"unreviewed")
        with self.assertRaises(host.Refused):host.checked_bind_projection(m,effective,effective,version=lambda:"2.40.3")
        for change in (lambda x:x[0]["bind"].update(create_host_path=True),lambda x:x[-1]["bind"].update(create_host_path=None),
                       lambda x:x[-1]["bind"].update(create_host_path=0),lambda x:x[1]["bind"].update(selinux="Z"),
                       lambda x:x[0]["bind"].update(propagation="rshared"),lambda x:x[0].update(source="/different"),
                       lambda x:x[-1].update(read_only=False),lambda x:x.append(x[0]),lambda x:x.pop()):
            wrong=deepcopy(effective);change(wrong)
            with self.assertRaises(host.Refused):host.checked_bind_projection(m,raw,wrong,version=lambda:"2.40.3")
        self.assertTrue(all("create_host_path" not in v["bind"] for v in effective))
    def test_anchor_set_rechecks_volume_database_and_readable_generation_file(self):
        m,_=fixture()
        with tempfile.TemporaryDirectory() as t,patch.object(host,"ETC",Path(t)):
            p=Path(t)/"enrolled-generation";p.write_bytes(b"v2\n")
            vals=[SimpleNamespace(st_dev=1,st_ino=i,st_mode=stat.S_IFREG|0o444,st_uid=i==0 and 1654 or 0) for i in range(4)]
            with patch.object(host,"volume",return_value=vals[:2]),patch.object(host,"trusted",return_value=vals[2]),patch.object(host,"enrolled_volume",return_value=vals[3]):
                observed=host.bind_anchors(m);self.assertEqual(len(observed),4)
                vals[1].st_ino+=50;self.assertNotEqual(observed,host.bind_anchors(m))
                p.write_bytes(b"v1\n")
                with self.assertRaises(host.Refused):host.bind_anchors(m)
    def test_expected_stamp_is_from_enrollment_not_directory_or_db(self):
        m, _ = fixture()
        self.assertEqual(host.volume_stamp(m), b"a" * 32)
        for value in ("a" * 32, "vol-" + "A" * 32, "vol-" + "a" * 31, "VOL-" + "a" * 32):
            with self.subTest(value=value), self.assertRaises(host.Refused):
                host.volume_stamp({**m, "volume_id": value})

    @contextmanager
    def _marker_reader(self, source, m, **stats):
        # Actual bytes and read-only Windows/Linux file descriptor; synthetic POSIX ownership and
        # directory-relative open on Windows. The separate Linux-only test uses the real openat.
        raw_open = os.open
        raw_fstat = os.fstat
        directory_handle = 871
        def open_at(name, flags, *, dir_fd):
            self.assertEqual((name, dir_fd), (".gfctl-volume-id", directory_handle))
            self.assertFalse(flags & (os.O_CREAT | os.O_WRONLY | os.O_RDWR | os.O_TRUNC))
            return raw_open(source, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        def fstat(fd):
            real = raw_fstat(fd)
            data = dict(st_uid=0, st_mode=stat.S_IFREG | 0o444, st_nlink=1,
                        st_dev=m["volume_device"], st_size=real.st_size)
            return SimpleNamespace(**{**data, **stats})
        with patch.object(host.os, "O_NOFOLLOW", getattr(os, "O_NOFOLLOW", 0), create=True), \
             patch.object(host.os, "O_NONBLOCK", getattr(os, "O_NONBLOCK", 0), create=True), \
             patch.object(host.os, "open", side_effect=open_at), patch.object(host.os, "fstat", side_effect=fstat):
            yield directory_handle

    def test_marker_accepts_the_app_format_and_never_adopts_missing_or_foreign_data(self):
        m, _ = fixture()
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / ".gfctl-volume-id"
            for content in (None, b"a" * 32, b"a" * 32 + b"\n", b"b" * 32, b"vol-" + b"a" * 32,
                            b"A" * 32, b"a" * 32 + b"\r\n", b"a" * 32 + b"\x00"):
                if content is not None:
                    path.write_bytes(content)
                with self.subTest(content=content), self._marker_reader(path, m) as directory:
                    if content in (b"a" * 32, b"a" * 32 + b"\n"):
                        host.check_volume_marker(m, directory)
                    else:
                        with self.assertRaises(host.Refused):
                            host.check_volume_marker(m, directory)
                self.assertEqual(path.read_bytes() if path.exists() else None, content)

    def test_marker_metadata_checked_before_acceptance(self):
        m, _ = fixture()
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / ".gfctl-volume-id"
            path.write_bytes(b"a" * 32 + b"\n")
            for bad in ({"st_uid": 1654}, {"st_nlink": 2}, {"st_dev": m["volume_device"] + 1},
                        {"st_mode": stat.S_IFREG | 0o666}, {"st_mode": stat.S_IFREG | 0o400}):
                with self.subTest(bad=bad), self._marker_reader(path, m, **bad) as directory, self.assertRaises(host.Refused):
                    host.check_volume_marker(m, directory)

    def test_existing_or_ambiguous_enrollment_not_rewritten_on_retry(self):
        m, _ = fixture()
        with tempfile.TemporaryDirectory() as t, patch.object(host, "ETC", Path(t)):
            independent = Path(t) / "enrolled-volume"
            def trust(path, **kwargs):
                return path.stat()
            def create_once(path, data, mode):
                self.assertEqual(mode, 0o444)
                with path.open("xb") as f:
                    f.write(data)
                path.chmod(mode)  # Match create_record rather than inheriting the caller's umask.
            with patch.object(host, "trusted", side_effect=trust), patch.object(host, "create_record", side_effect=create_once) as create:
                with self.assertRaises((FileNotFoundError, host.Refused)):
                    host.enrolled_volume(m)
                self.assertFalse(independent.exists())
                host.enrolled_volume(m, install=True)
                self.assertEqual(independent.read_bytes(), b"a" * 32 + b"\n")
                # A second install and reads recheck rather than replacing the inode.
                before = independent.stat()
                host.enrolled_volume(m, install=True)
                host.enrolled_volume(m)
                self.assertEqual(independent.stat().st_ino, before.st_ino)
                for wrong in (b"b" * 32 + b"\n", b"", b"vol-" + b"a" * 32):
                    # The controlled corruption is test setup; the read-only record is restored
                    # before invoking the installed check, including on Windows/non-root POSIX.
                    independent.chmod(0o644)
                    try:
                        independent.write_bytes(wrong)
                    finally:
                        independent.chmod(0o444)
                    with self.assertRaises(host.Refused):
                        host.enrolled_volume(m, install=True)
                    self.assertEqual(independent.read_bytes(), wrong)
                self.assertEqual(create.call_count, 1)

    @unittest.skipUnless(os.name == "posix" and os.geteuid() == 0, "root POSIX disk semantics only")
    def test_actual_new_and_restored_synthetic_volumes_require_their_own_prepared_stamps(self):
        # Local disposable temp trees only; signed inode constraints are real. No system
        # mount, container or SSH. /tmp parents are not representative of the installed role.
        for scenario, value in (("new", "a"), ("disk-loss", "c")):
            m, _ = fixture()
            m.update(scenario=scenario, volume_id="vol-" + value * 32)
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as t, \
                 patch.object(host, "BASE", Path(t)), patch.object(host, "trusted", side_effect=lambda p, **kw: p.lstat()):
                primary = host.datadir(m)
                primary.mkdir(parents=True, mode=0o700)
                os.chown(primary, 1654, 1654)
                database = primary / "SQLite.db"
                database.write_bytes(b"SQLite format 3\x00" + bytes(100))
                os.chown(database, 1654, 1654)
                database.chmod(0o600)
                m.update(volume_inode=primary.stat().st_ino, volume_device=primary.stat().st_dev,
                         db_inode=database.stat().st_ino, db_device=database.stat().st_dev)
                marker = primary / ".gfctl-volume-id"
                with self.assertRaises(host.Refused):
                    host.volume(m)
                self.assertFalse(marker.exists())
                marker.write_bytes((value * 32 + "\n").encode("ascii"))
                marker.chmod(0o444)
                host.volume(m)
                # Same record format as ordinary GF3 startup, but the ID from another
                # enrolled volume must refuse before any mutation.
                with self.assertRaises(host.Refused):
                    host.volume({**m, "volume_id": "vol-" + "e" * 32})
                self.assertEqual(marker.read_bytes(), (value * 32 + "\n").encode("ascii"))
