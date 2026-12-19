"""Compare redacted operator-supplied inventory, never fetch a host or print its config."""
import re
from gfctl.core.lab import Blocked

LEGACY={
    "1":("Status","status"),"2":("Doctor","doctor"),"3":("Logs","logs"),"4":("Storage","storage"),
    "5":("Cleanup","cleanup plan"),"6":("Local backup","backup create"),"7":("Offsite backups","offsite status"),
    "8":("Backup offsite now","offsite upload"),"9":("SSL certificate","cert status"),"10":("Monitoring check","monitor"),
    "11":("Deploy PROD2","deploy plan"),"12":("Rollback instructions ONLY","rollback plan"),
    "13":("Not installed in historical menu; repository patch only","deploy rehearse"),
}
TOOLS={"gfstorage.sh":"storage","gfcleanup.sh":"cleanup plan","gfoffsite.sh":"offsite status","gfcheck.sh":"doctor",
       "gf3_guard.py":"Guard","gf3_prepare_release.py":"release candidate","gf3_maintenance.py":"maintenance",
       "gf3_release.py":"release executor","gf3-guard.timer":"Guard timer","certbot.timer":"certificate renewal"}


def compare_inventory(expected,actual):
    if not isinstance(expected,dict) or not isinstance(actual,dict):
        raise Blocked("redacted name to digest inventory required")
    for d in (expected,actual):
        if any(k not in TOOLS or not isinstance(v,str) or not re.fullmatch(r"[a-f0-9]{64}",v) for k,v in d.items()):
            raise Blocked("use sanitized known names and SHA-256 values only")
    return {k:"unknown" if k not in actual or k not in expected else "match" if actual[k]==expected[k] else "changed"
            for k in sorted(TOOLS)}
