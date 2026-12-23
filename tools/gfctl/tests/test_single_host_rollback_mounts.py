"""Regression for Docker inspect returning the same effective mounts in different order."""
from copy import deepcopy
from itertools import permutations
import sys
from types import SimpleNamespace
import unittest

if sys.platform=="linux":
    from gfctl.adapters import single_host_rollback as rb


@unittest.skipUnless(sys.platform=="linux","Linux single-host rollback")
class ProtectedMounts(unittest.TestCase):
    def setUp(self):
        self.rows=[{"Type":"bind","Source":"/srv/"+str(i),"Destination":target,"Mode":"ro" if i else "rw",
                    "RW":not i,"Propagation":"rprivate","Future":{"ordered":["a","b"]}}
                   for i,target in enumerate(("/var/log/nginx/gf3-security","/etc/nginx/conf.d/default.conf",
                                           "/etc/nginx/gf3-security","/etc/nginx/certs/fullchain.pem","/etc/nginx/certs/privkey.pem"))]
        self.host={"RestartPolicy":{"Name":"unless-stopped"},"Binds":["first","second"]}
        self.nginx={"Id":"1"*64,"Image":"sha256:"+"2"*64,"State":{"Running":True,"StartedAt":"unchanged"},
                    "HostConfig":self.host,"Mounts":self.rows}
        net="gf3-internal"
        self.runtime=SimpleNamespace(r=SimpleNamespace(container=lambda _:self.nginx,timer_state=lambda:(True,True),
            NETWORK=net,docker_json=lambda *_:[{"Name":net,"Driver":"bridge","Id":"3"*64}]))

    def fingerprint(self,rows):
        # Exercise the actual stock protected() used both before and after the writer stop.
        self.nginx["Mounts"]=rows
        return rb.Installed.protected(self.runtime)["nginx_host_sha256"]

    def test_all_permutations_preserve_full_rows_without_changing_input(self):
        expected=self.fingerprint(self.rows)
        original=deepcopy(self.rows)
        # The old formulation gave different digests to the same live topology.
        self.assertNotEqual(rb.backup.digest([self.rows,self.host]),rb.backup.digest([self.rows[::-1],self.host]))
        for perm in permutations(self.rows):
            rows=list(perm)
            self.assertEqual(self.fingerprint(rows),expected)
            self.assertEqual(rows,list(perm))
        actual=rb.canonical_mount_rows(self.rows)
        self.assertEqual(actual,sorted(original,key=lambda row:row["Destination"]))
        self.assertEqual(self.rows,original)

    def test_modifications_to_any_known_or_unknown_field_remain_observable(self):
        expected=self.fingerprint(self.rows)
        for key,new in [("Source","/different"),("Destination","/different"),("Type","volume"),
                        ("RW",False),("Mode","ro"),("Propagation","rshared"),("Future",{"ordered":["b","a"]}),
                        ("AddedByNewDocker",True)]:
            with self.subTest(key=key):
                rows=deepcopy(self.rows);rows[0][key]=new
                self.assertNotEqual(self.fingerprint(rows),expected)
        rows=deepcopy(self.rows);del rows[0]["Future"]
        self.assertNotEqual(self.fingerprint(rows),expected)
        self.assertNotEqual(self.fingerprint(self.rows[1:]),expected)
        self.assertNotEqual(self.fingerprint([*self.rows,{"Type":"tmpfs","Destination":"/extra","RW":False}]),expected)
        self.host["Binds"].reverse()
        self.assertNotEqual(self.fingerprint(self.rows),expected)

    def test_duplicate_or_malformed_destinations_never_reduce_to_one_row(self):
        for rows in [None,{},[],[None],[{}],[{"Destination":None}],[{"Destination":123}],
                     *[[{"Destination":s}] for s in ("","relative","/","//bad","/a/","/a//b","/a/./b","/a/../b","/a\nb")],
                     [self.rows[0],self.rows[0]],[self.rows[0],{**self.rows[0],"RW":False}],
                     [{"Destination":"/"+str(i)} for i in range(257)]]:
            with self.subTest(rows=repr(rows)[:150]),self.assertRaises(rb.Blocked):
                self.fingerprint(rows)


if __name__=="__main__":
    unittest.main()
