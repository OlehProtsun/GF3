"""Offline Linux counter deltas and resource semantics; not host telemetry."""
import tempfile
import unittest
from pathlib import Path

from gfctl.core.lab import atomic_json, create_lab
from gfctl.monitor_proc import proc_evidence
from gfctl.monitor_signals import utc
from gfctl.monitoring import sample_lab


T = 1800000000


def document():
    a = {"observed_at":utc(T), "boot_id":"fixture-boot", "stat":"cpu  10 0 5 80 5 0 0 0 10 0",
         "diskstats":"8 0 vda 0 0 200 0 0 0 300 0",
         "net_dev":"  eth0: 1000 0 0 0 0 0 0 0 500 0 0 0 0 0 0 0"}
    b = dict(a, observed_at=utc(T+2), stat="cpu  20 0 10 85 5 0 0 0 20 0",
             diskstats="8 0 vda 0 0 202 0 0 0 304 0\n8 1 vda1 0 0 1000 0 0 0 10000 0",
             net_dev="  eth0: 1400 0 0 0 0 0 0 0 700 0 0 0 0 0 0 0",
             meminfo="MemTotal: 100 kB\nMemFree: 1 kB\nMemAvailable: 70 kB",
             memory_pressure="some avg10=2.23 avg60=2.12 avg300=0.11 total=123",
             blocks=10000, bavail=500, files=1000, favail=200, uptime="1234.03 400.0")
    return {"device":"vda","interface":"eth0","previous":a,"current":b}


class LinuxCounters(unittest.TestCase):
    def test_cpu_ignores_guest_double_count_memory_available_and_one_target_device(self):
        result = {k:v["value"] for k,v in proc_evidence(document(), T+2).items()}
        self.assertEqual(result, {"ram_used_percent":30, "ram_pressure_percent":2.23,"disk_free_percent":5,
                         "inode_free_percent":20,"host_uptime_s":1234.03,"cpu_percent":75,
                         "io_read_bps":512,"io_write_bps":1024,"net_rx_bps":200,"net_tx_bps":100})

    def test_one_capture_reboot_clock_gap_and_reset_never_become_zero(self):
        d = document()
        d["previous"] = None
        self.assertNotIn("cpu_percent",proc_evidence(d,T+2))
        d = document()
        d["previous"]["boot_id"] = "previous-boot"
        self.assertNotIn("net_rx_bps",proc_evidence(d,T+2))
        d = document()
        d["previous"]["observed_at"] = utc(T-30)
        self.assertNotIn("io_read_bps",proc_evidence(d,T+2))
        d = document()
        d["current"]["net_dev"] = "eth0: 99 0 0 0 0 0 0 0 69 0"
        self.assertNotIn("net_rx_bps",proc_evidence(d,T+2))
        d["current"]["observed_at"] = utc(T+4)
        self.assertEqual(proc_evidence(d,T+2),{})

    def test_fixture_integration_no_cpu_sampling_without_live_view(self):
        with tempfile.TemporaryDirectory() as parent:
            root = create_lab(Path(parent))
            atomic_json(root/"monitor-linux-samples.json", document())
            regular = sample_lab(root,now=T+2)
            self.assertEqual(regular["signals"]["ram_pressure_percent"]["value"],2.23)
            self.assertIsNone(regular["signals"]["cpu_percent"]["value"])
            live = sample_lab(root,now=T+2,live=True)
            self.assertEqual(live["signals"]["cpu_percent"]["value"],75)
            self.assertEqual(live["signals"]["cpu_percent"]["source"],"proc.stat")

    def test_linux_collector_reads_only_selected_fixed_counter_files(self):
        from types import SimpleNamespace
        from gfctl.monitor_linux import raw_capture
        with tempfile.TemporaryDirectory() as parent:
            proc=Path(parent)
            (proc/"net").mkdir()
            (proc/"sys/kernel/random").mkdir(parents=True)
            (proc/"stat").write_text("cpu  1 1 1 1 0 0 0 0\ncpu0 1 1 1 1\n")
            (proc/"diskstats").write_text("8 0 vda 0 0 2 0 0 0 5 0\n8 1 vda1 0 0 2 0 0 0 9 0")
            (proc/"net/dev").write_text(" other0: 12 0 0 0 0 0 0 0 45\n eth0: 10 0 0 0 0 0 0 0 40")
            (proc/"sys/kernel/random/boot_id").write_text("00000000-0000-0000-0000-000000000001")
            selected={"device":"vda","interface":"eth0"}
            data=raw_capture(proc,parent,selected,T,{"cpu_percent","io_read_bps","net_tx_bps","disk_free_percent"},
                             statvfs=lambda path: SimpleNamespace(f_blocks=8,f_bavail=4,f_files=6,f_favail=2))
            self.assertNotIn("cpu0",data["stat"])
            self.assertNotIn("other0",data["net_dev"])
            self.assertNotIn("vda1",data["diskstats"])
            self.assertEqual(data["bavail"],4)
            self.assertEqual(data["boot_id"],"00000000-0000-0000-0000-000000000001")
            inactive=raw_capture(proc,parent,selected,T,{"timers"},statvfs=lambda p: self.fail())
            self.assertEqual(inactive,{"observed_at":utc(T)})

    def test_no_linux_collection_when_disposable_machine_identity_blocked(self):
        from unittest.mock import patch
        from gfctl.core.lab import Blocked
        from gfctl.monitor_linux import linux_tick
        with patch("gfctl.adapters.installed_identity.guest",side_effect=Blocked("not disposable")), patch(
                "gfctl.monitor_linux.raw_capture",side_effect=AssertionError):
            with self.assertRaises(Blocked):
                linux_tick(live=True, now=T)

    def test_unknown_device_unavailable_not_sum_of_other_interfaces(self):
        d=document()
        d.update(device="absent",interface="absent")
        r=proc_evidence(d,T+2)
        self.assertNotIn("io_read_bps",r); self.assertNotIn("net_rx_bps",r)
        self.assertEqual(r["cpu_percent"]["observed_at"],utc(T+2))
