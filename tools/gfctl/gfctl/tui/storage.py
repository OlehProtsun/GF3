"""Read-only presentation of the installed Storage service."""
from .model import Row, View, safe
from .storage_offsite import SECTIONS, navigation, offsite_view

UNKNOWN = "Unknown"
MODES = ("Overview", "What grew", "Protected", "History")
STATES = {"recommended": "Recommended", "review": "Separate review",
          "protected": "Protected", "unknown": "Unknown / not selectable"}


def quantity(value, *, delta=False):
    if type(value) is not int or (not delta and value < 0):
        return UNKNOWN
    prefix = "+" if delta and value > 0 else ""
    for unit, scale in (("GiB", 2**30), ("MiB", 2**20), ("KiB", 2**10)):
        if abs(value) >= scale:
            return f"{prefix}{value / scale:.2f} {unit}"
    return f"{prefix}{value} B"


def count(value):
    return f"{value:,}" if type(value) is int and value >= 0 else UNKNOWN


def items(document, key, *, bound=100):
    values = document.get(key) if isinstance(document, dict) else None
    return [v for v in values[:bound] if isinstance(v, dict)] if isinstance(values, list) else []


def object_ids(data):
    import re
    return tuple(dict.fromkeys(
        obj["id"] for obj in items(data,"objects")
        if isinstance(obj.get("id"),str) and re.fullmatch(r"gfart-[0-9a-f]{32}",obj["id"])
        and obj.get("status")=="recommended" and obj.get("selectable") is True
    ))


def epoch_display(value):
    from datetime import datetime, timezone
    if type(value) is int and 0<=value<4_102_444_800:
        return datetime.fromtimestamp(value,timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return safe(value,34) if isinstance(value,str) else UNKNOWN


def _meter(fs):
    available,total=fs.get("available_bytes"),fs.get("capacity_bytes")
    if type(available) is not int or type(total) is not int or not 0 <= available <= total or total <= 0:
        return UNKNOWN
    used=100*(total-available)/total
    fill=min(10,max(0,int(used//10)))
    return "["+"#"*fill+"."*(10-fill)+f"] {used:.0f}%"


def _order(records, key):
    return sorted(records,key=lambda x:(type(x.get(key)) is not int,
                  -x.get(key) if type(x.get(key)) is int else 0,safe(x.get("label"))))


def storage_view(summary, scan, selection, mode, order, scan_id):
    available=summary if isinstance(summary,dict) else {}
    data=scan if isinstance(scan,dict) else {}
    recommended=object_ids(data)
    progress=data.get("progress") if isinstance(data.get("progress"),dict) else {}
    rows=navigation("Local Storage")+[
        Row("scan-start","Analyze storage","Start bounded analysis",
            "Builds a read-only inventory on demand. Opening or refreshing never starts an analysis."),
        Row("scan-cancel","Cancel analysis","Request stop" if scan_id and data.get("state")=="running" else "No active scan",
            "Stops future scanning work without erasing a previous result."),
        Row("storage-sort","Sort largest","Growth" if order=="growth" else "Allocated blocks","Enter changes the sort order."),
        Row("storage-mode","Section",safe(mode,30),"Enter changes the section: Overview, What grew, Protected, History."),
        Row("storage-select","Select recommended",f"{len(selection)} selected / {len(recommended)} eligible",
            "Only independently classified disposable, owned objects may be selected. Select at most 16."),
        Row("cleanup-selected","Review cleanup","Review exact plan" if selection else "Blocked: no objects selected",
            "Review identities, estimates, irreversible effects, skips, and expiry before confirming."),
        Row("storage-observed","Latest measurement",safe(available.get("measured_at",data.get("measured_at")),42),
            "Shared filesystem summary; detailed analysis may have been collected at a different time."),
        Row("storage-scan-state","Analysis state",safe(data.get("state","not started"),64),
            f"Objects: {count(progress.get('objects'))}/{count(progress.get('object_limit'))}; "
            f"elapsed: {count(progress.get('task_elapsed_ms',progress.get('elapsed_ms')))} ms; "
            f"thread CPU: {count(progress.get('task_thread_cpu_ms',progress.get('thread_cpu_ms')))} ms."),
    ]
    eligible={obj["id"]:obj.get("allocated_bytes") for obj in items(data,"objects")
              if isinstance(obj.get("id"),str) and obj["id"] in recommended}
    estimate=(sum(eligible.values()) if data.get("state")=="complete"
              and all(type(value) is int and value>=0 for value in eligible.values()) else None)
    rows.append(Row("estimate-recommended","Estimated cleanup",quantity(estimate),
                    "Allocated blocks of explicitly recommended, distinct objects only. Actual capacity is measured after cleanup."))
    notices=data.get("notices") if isinstance(data.get("notices"),list) else available.get("notices")
    for i,notice in enumerate((notices if isinstance(notices,list) else [])[:12]):
        if isinstance(notice,str):
            rows.append(Row(f"storage-notice-{i}","Storage observation",safe(notice,52),safe(notice,220)))
        elif isinstance(notice,dict):
            rows.append(Row(f"storage-notice-{i}","Storage observation",safe(notice.get("code"),48),
                            safe(notice.get("reason",notice.get("message")),220)))
    systems=items(available,"filesystems",bound=30) or items(data,"filesystems",bound=30)
    for i,fs in enumerate(systems):
        roles=fs.get("roles") if isinstance(fs.get("roles"),list) else []
        rows.append(Row(f"fs-{i}",safe(fs.get("label"),22),
            f"{_meter(fs)} / {quantity(fs.get('available_bytes'))} available / {count(fs.get('free_inodes'))} free inodes",
            f"Roles: {', '.join(safe(x,24) for x in roles[:8]) or UNKNOWN}. "
            f"Accounted {quantity(fs.get('accounted_allocated_bytes'))}; unaccounted {quantity(fs.get('unaccounted_bytes'))}. "
            f"Available change: day {quantity(fs.get('available_delta_day_bytes'),delta=True)}; "
            f"week {quantity(fs.get('available_delta_week_bytes'),delta=True)}. Shared mount roles are not added."))
    for i,res in enumerate(items(data,"reservations",bound=30) or items(available,"reservations",bound=30)):
        rows.append(Row(f"reserve-{i}",safe(res.get("operation"),22),safe(res.get("state"),32),
            "Estimated cleanup is not counted as available capacity."))
        for j,fs in enumerate(items(res,"filesystems",bound=10)):
            rows.append(Row(f"reserve-{i}-{j}",safe(fs.get("filesystem"),22),
              f"Peak {quantity(fs.get('peak_bytes'))}; shortfall {quantity(fs.get('deficit_bytes'))}",
              f"Reserve {quantity(fs.get('reserve_bytes'))}; available {quantity(fs.get('available_bytes'))}."))
        for j,why in enumerate((res.get("missing") if isinstance(res.get("missing"),list) else [])[:10]):
            rows.append(Row(f"reserve-reason-{i}-{j}","Unknown input",safe(why,50),"No space requirement is assumed."))
    if mode=="History":
        for i,event in enumerate(items(data,"history",bound=50) or items(available,"history",bound=50)):
            measured=event.get("filesystems") if isinstance(event.get("filesystems"),dict) else {}
            at=epoch_display(event.get("at",event.get("measured_at")))
            rows.append(Row(f"storage-history-{i}",at,f"{len(measured)} filesystems",
                            "Release "+safe(event.get("release"),42)+". A previous boot is not a new scan."))
            for j,(fs,values) in enumerate(list(measured.items())[:12]):
                if isinstance(values,list) and len(values)==2:
                    rows.append(Row(f"storage-history-{i}-{j}",safe(fs,26),
                                    quantity(values[0])+" available / "+count(values[1])+" free inodes",at))
    else:
        key="delta_release_bytes" if order=="growth" or mode=="What grew" else "allocated_bytes"
        for i,cat in enumerate(_order(items(data,"categories"),key)):
            status=STATES.get(cat.get("status"),UNKNOWN)
            if cat.get("anomalous_growth") is True:status+=" / unusual growth"
            if mode=="Protected" and cat.get("status") not in {"protected","unknown"}:
                continue
            rows.append(Row(f"category-{i}",safe(cat.get("label"),28),
               f"{quantity(cat.get('allocated_bytes'))} / {quantity(cat.get('delta_release_bytes'),delta=True)} / {status}",
               f"Daily {quantity(cat.get('delta_day_bytes'),delta=True)}; weekly {quantity(cat.get('delta_week_bytes'),delta=True)}. "
               f"Logical: {quantity(cat.get('logical_bytes'))}. Estimated recovery: {quantity(cat.get('reclaimable_bytes'))}. "
               f"{safe(cat.get('reason'),80)}. Category completeness: {safe(cat.get('coverage'),24)}."))
        for i,obj in enumerate(_order(items(data,"objects"),key)):
            raw=obj.get("id")
            eligible=raw in recommended
            if mode=="Protected" and obj.get("status") not in {"protected","unknown"}:
                continue
            clickable="object:"+raw if eligible else f"object-unknown-{i}"
            selected="Selected / " if raw in selection else ""
            status=STATES.get(obj.get("status"),UNKNOWN)
            rows.append(Row(clickable,safe(obj.get("label"),25),
                f"{selected}{quantity(obj.get('allocated_bytes'))} / {status}",
                ("Select or remove with Enter. " if eligible else "Read-only. ")+
                f"Age {count(obj.get('age_seconds'))} s. {safe(obj.get('reason'),80)}. The viewer never sends a filesystem path."))
    title=f"{safe(available.get('host_id',data.get('host_id')),30)} / {safe(available.get('environment',data.get('environment')),16)} / {mode}"
    return View(title,tuple(rows),"Read-only until a fresh exact plan is confirmed. Allocated blocks, logical size, estimated cleanup and actual free space are distinct.")


class StorageSession:
    """One viewer state; no hidden starts, selections or plan replays."""
    def __init__(self):
        self.summary={}
        self.scan={}
        self.scan_id=None
        self.selection=set()
        self.mode="Overview"
        self.order="allocated"
        self.host=None
        self.result=None
        self.section=SECTIONS[0]
        self.offsite={}

    def reset(self):
        self.summary={}
        self.scan={}
        self.selection.clear()
        self.result=None
        self.offsite={}

    def _checked(self,reply,host,scan_id=None):
        from gfctl.core.lab import Blocked
        if (not isinstance(reply,dict) or reply.get("schema_version")!=1
                or reply.get("host_id")!=host or reply.get("environment")!="lab"
                or (scan_id is not None and reply.get("scan_id")!=scan_id)):
            raise Blocked("Storage evidence did not match the installed host")
        return reply

    def refresh(self,call,host):
        from re import fullmatch
        if host!=self.host:
            self.reset()
            self.scan_id=None
            self.host=host
        if self.section!="Local Storage":
            self.refresh_offsite(call,host)
            return
        self.summary=self._checked(call("storage-summary",{}),host)
        candidate=self.summary.get("scan_id")
        if isinstance(candidate,str) and fullmatch(r"[a-f0-9]{32}",candidate) and candidate!=self.scan_id:
            self.scan_id=candidate  # Attach read-only; never start a second scan.
            self.scan={}
            self.selection.clear()  # A newer scan is a different object-review context.
        if self.scan_id and self.scan.get("state") in {None,"running"}:
            self.scan=self._checked(call("storage-show",{"id":self.scan_id}),host,self.scan_id)
            self.selection.intersection_update(object_ids(self.scan))
        if self.mode=="History":
            report=self._checked(call("storage-history",{}),host)
            self.summary={**self.summary,"history":items(report,"history",bound=50)}

    def refresh_offsite(self,call,host):
        from gfctl.core.lab import Blocked, Dependency
        self.offsite={}
        try:
            observation=call("offsite-observations",{})
            if (isinstance(observation,dict) and observation.get("kind")=="gfctl.offsite-observations"
                    and observation.get("version")==1 and observation.get("host_id",host)==host):
                self.offsite=observation
        except (Blocked,Dependency,OSError,RuntimeError,ValueError,TypeError,KeyError):
            return  # Unenrolled or absent evidence is Unknown, never measuring this Box.

    def choose(self,key,call,host):
        from gfctl.core.lab import Blocked
        from re import fullmatch
        if key in {"storage-section:"+str(i) for i in range(len(SECTIONS))}:
            self.section=SECTIONS[int(key.partition(":")[2])]
            self.refresh(call,host)
            return "Storage view updated. No remote storage was contacted."
        if self.section!="Local Storage":
            raise Blocked("Offsite views are read-only")
        if key=="scan-start":
            if self.scan.get("state")=="running":
                raise Blocked("An analysis is already running on this host")
            scanned=self._checked(call("storage-start",{}),host)
            identifier=scanned.get("scan_id")
            if not isinstance(identifier,str) or not fullmatch(r"[a-f0-9]{32}",identifier):
                raise Blocked("No verified Storage scan ID returned")
            self.scan_id,self.scan=identifier,scanned
            self.selection.clear()
            return "Started one bounded analysis. No files are removed."
        if key=="scan-cancel":
            if not self.scan_id or self.scan.get("state")!="running":
                raise Blocked("No active Storage scan to cancel")
            receipt=call("storage-cancel",{"id":self.scan_id})
            if (not isinstance(receipt,dict) or receipt.get("schema_version")!=1 or receipt.get("kind")!="StorageCancel"
                    or receipt.get("id")!=self.scan_id or receipt.get("state") not in {"cancellation-requested","cancelled","complete","partial","failed"}):
                raise Blocked("Storage cancellation was not acknowledged")
            self.scan=self._checked(call("storage-show",{"id":self.scan_id}),host,self.scan_id)
            return "Cancellation requested; revisit the verified scan state."
        if key=="storage-sort":
            self.order="growth" if self.order=="allocated" else "allocated"
            return "Sort updated."
        if key=="storage-mode":
            self.mode=MODES[(MODES.index(self.mode)+1)%len(MODES)]
            if self.mode=="History":
                self.refresh(call,host)
            return "Storage view updated."
        if key=="storage-select":
            ids=object_ids(self.scan)
            if len(ids)>16:
                raise Blocked("Select up to 16 individually; the viewer will not silently truncate the list")
            self.selection=set(ids) if self.selection!=set(ids) else set()
            return f"{len(self.selection)} explicitly selected."
        if key.startswith("object:"):
            obj=key.partition(":")[2]
            if obj not in object_ids(self.scan):
                raise Blocked("The selected object is not actionable")
            if obj in self.selection:
                self.selection.remove(obj)
            elif len(self.selection)<16:
                self.selection.add(obj)
            else:
                raise Blocked("At most 16 objects may be selected")
            return f"{len(self.selection)} explicitly selected."
        return ""

    def ready(self):
        return bool(self.section=="Local Storage" and self.scan_id and self.scan.get("state") in {"complete","partial"} and self.selection
                    and self.selection<=set(object_ids(self.scan)))

    def review(self,call,host):
        from gfctl.contracts import validate
        from gfctl.core.lab import Blocked
        if not self.ready():
            raise Blocked("Choose eligible objects from a completed analysis")
        candidates=sorted(self.selection)
        doc=validate(call("storage-plan",{"scan_id":self.scan_id,"ids":candidates}))
        target=doc.get("target",{})
        if (doc.get("kind")!="OperationPlan" or doc.get("action")!="cleanup"
                or doc.get("host_id")!=host or doc.get("environment")!="lab"
                or target.get("scan_id")!=self.scan_id or target.get("ids")!=candidates
                or target.get("component")!="storage" or not doc.get("risks")):
            raise Blocked("Storage plan did not match the exact reviewed selection")
        return doc

    def page(self):
        if self.section!="Local Storage":return offsite_view(self.offsite,self.section,self.host)
        return storage_view(self.summary,self.scan,self.selection,self.mode,self.order,self.scan_id)
