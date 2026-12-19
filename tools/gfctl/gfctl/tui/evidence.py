"""Pure, per-session evidence for the synthetic demo. Never queries a live host."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Point:
    key: str
    kind: str
    at: int
    full: bool
    offsite: bool
    origin: str

@dataclass(frozen=True)
class Attempt:
    key: str
    point: str
    at: int
    ok: bool

    @property
    def reference(self):
        return f"{self.key} / {self.point}"


class DemoLedger:
    def __init__(self):
        self.points = [
            Point("B16","routine full",-20*3600,True,True,"scheduler"),
            Point("B17","routine full",-30*60,True,True,"scheduler"),
            Point("I18","partial",-10*60,False,False,"scheduler"),
        ]
        self.attempts=[Attempt("R16","B16",-19*3600,True)]
        self.offsite_online=True
        self.interval_minutes=30
        self.max_remote_minutes=120
        self.profile="lab-standard"
        self.io_gap=True
        self.power_console=False

    def capture(self,key,at,kind="routine full",origin="scheduler"):
        if self.point(key):
            raise ValueError("duplicate demo backup id")
        # A local final sealed point is not evidence of an independent offsite upload.
        point=Point(key,kind,at,True,kind=="routine full" and self.offsite_online,origin)
        self.points.append(point)
        return point

    def note_restore(self,key,source,at,ok):
        point=self.point(source)
        if not point or (ok and not point.full):
            raise ValueError("restore source is not an eligible full point")
        if any(a.key==key for a in self.attempts):
            raise ValueError("duplicate demo restore id")
        self.attempts.append(Attempt(key,source,at,ok))

    def point(self,key):
        return next((p for p in self.points if p.key==key),None)

    @property
    def regular(self):
        return max((p for p in self.points if p.full and p.kind=="routine full"),key=lambda p:p.at)

    @property
    def last_restore(self):
        return max((a for a in self.attempts if a.ok),key=lambda a:a.at,default=None)

    def restore_text(self):
        return self.last_restore.reference if self.last_restore else "Unknown / no verified restore"

    def rpo(self,now):
        remote=max((p for p in self.points if p.full and p.offsite),key=lambda p:p.at,default=None)
        if not self.offsite_online:
            return ("UNKNOWN / offsite unavailable",remote)
        if not remote:
            return ("BREACH / no verified full offsite point",None)
        return ("MET" if now-remote.at<=self.max_remote_minutes*60 else "BREACH / overdue",remote)

    def warnings(self,now):
        issues=[]
        if self.io_gap:
            issues.append(("io-gap","I/O sample gap","One missing measurement; never interpolate."))
        if not self.power_console:
            issues.append(("power","Recovery console","No verified secondary console. Host shutdown remains disabled."))
        if self.rpo(now)[0]!="MET":
            issues.append(("remote","Offsite recovery goal","Check independent location and last verified full point."))
        return issues
