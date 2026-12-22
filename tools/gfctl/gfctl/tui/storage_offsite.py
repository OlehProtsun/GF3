"""Presentation only: unverified provider data remain unknown."""
from datetime import datetime, timezone
from gfctl.contracts import offsite_access, offsite_history, offsite_inventory, utc
from .model import Row, View, safe

SECTIONS=("Local Storage","Offsite Storage","Backup History","Restore Verification")


def _block(doc,key):
    child=doc.get(key)
    return child if isinstance(child,dict) else {}


def _integer(value):
    return f"{value:,}" if type(value) is int and value>=0 else "Unknown"


def _seconds(value):
    if type(value) not in (int,float) or not 0<=value<10**9:
        return "Unknown"
    if value>=3600:return f"{value/3600:.2f} h"
    if value>=60:return f"{value/60:.2f} min"
    return f"{value:.2f}".rstrip("0").rstrip(".")+" s"


def _truth(value):
    return "Yes" if value is True else "No" if value is False else "Unknown"


def navigation(section):
    return [Row("storage-section:"+str(i),key,"Current" if key==section else "Open",
                "Switch view. No backup, retention or cleanup action runs.")
            for i,key in enumerate(SECTIONS)]


def _forecast(usage,state):
    """Bounded advisory trend; missing measurements or falling usage give no date."""
    from gfctl.contracts import utc
    if state!="observed":return "Unavailable"
    capacity=usage.get("capacity_bytes")
    raw=usage.get("growth_samples")
    if type(capacity) is not int or capacity<=0 or not isinstance(raw,list):return "Unavailable"
    points={}
    for point in raw[-30:]:
        if not isinstance(point,dict):continue
        used=point.get("used_bytes")
        if type(used) is not int or not 0<=used<=capacity:continue
        try:
            points[utc(point.get("observed_utc"))]=used
        except ValueError:
            continue
    seq=sorted(points.items())
    if len(seq)<3 or len({v for _,v in seq})<2:return "Unavailable"
    first,end=seq[0],seq[-1]
    days=(end[0]-first[0]).total_seconds()/86400
    rate=(end[1]-first[1])/days if days>=2 else 0
    if rate<=0 or end[1]!=usage.get("used_bytes"):return "Unavailable"
    remaining=(capacity-end[1])/rate
    return f"~{remaining:.1f} days at observed rate" if remaining<=3650 else "Beyond 10 years at observed rate"


def offsite_view(doc,section,host,*,now=None):
    from .storage import quantity
    visible=doc if isinstance(doc,dict) and doc.get("kind")=="gfctl.offsite-observations" and doc.get("version")==1 else {}
    state=safe(visible.get("state","unknown"),24)
    rows=navigation(section)
    src=_block(visible,"source")
    use=_block(visible,"usage")
    hist=_block(visible,"history")
    verify=_block(visible,"verification")
    rpo=_block(visible,"rpo")
    rto=_block(visible,"rto")
    retention=_block(visible,"retention")
    avail=_block(visible,"availability")
    reconciled=(src.get("observation")==offsite_inventory.RECONCILED and avail.get("state")=="reachable"
                and state not in ("blocked","unknown"))
    rpo_age=rpo.get("verified_capture_age_seconds") if reconciled else None
    alert_codes=visible.get("alerts")
    rows.extend((
        Row("offsite-state","Observation state",state,
            "Cached read-only evidence. Unknown or stale is never rendered as current or zero."),
        Row("offsite-source","Measured source",safe(src.get("observation"),42),
            "Declared source: "+safe(src.get("declaration"),32)+". An operator declaration is not capacity evidence."),
        Row("offsite-as-of","Observed at",safe(visible.get("as_of_utc"),42),
            "The age of the observation is distinct from the age of a recoverable capture."),
    ))
    if reconciled and isinstance(alert_codes,list) and offsite_inventory.MISSING in alert_codes:
        rows.append(Row("offsite-missing-copy","Backup alert","Verified upload absent",
                        "A newer complete inventory of the same repository omitted a previously verified snapshot. "
                        "The cause is unknown; no deletion was performed."))
    if section=="Offsite Storage":
        for key,label in (("used_bytes","Used"),("free_bytes","Available"),("capacity_bytes","Total capacity")):
            rows.append(Row("offsite-"+key,label,quantity(use.get(key)),"Only measured provider or LAB filesystem data."))
        rows.extend((
            Row("offsite-quota-time","Capacity measured",safe(use.get("observed_utc"),42)),
            Row("offsite-forecast","Capacity forecast",_forecast(use,state),
                "Advisory linear projection uses at least three measured points spanning two days; no forecast from declarations."),
            Row("offsite-count","Repository snapshots",_integer(hist.get("snapshot_count")),
                "Repository snapshots are distinct from verified uploads and the provider's Box snapshots."),
            Row("physical-offsite","Independent offsite placement",_truth(src.get("physical_offsite_verified")),
                "Separate virtual guests running on one physical test runner are not geographic proof."),
        ))
    elif section=="Backup History":
        for key,label in (("capture_count","Local captures"),("verified_upload_count","Verified offsite uploads"),
                          ("snapshot_count","Repository snapshots"),("missed_hours","Missed hourly captures")):
            rows.append(Row("history-"+key,label,_integer(hist.get(key))))
        for key,label in (("last_capture_utc","Latest local capture"),("last_verified_upload_utc","Latest successful upload (history)")):
            rows.append(Row("history-"+key,label,safe(hist.get(key),42)))
        labels={"backup":"Local backup","offsite-upload":"Offsite upload","offsite-verify":"Repository check","offsite-restore":"Private restore"}
        statuses={"created":"Created","repository-verified":"Repository verified","private-data-verified":"Private data verified"}
        entries=hist.get("entries",[])
        try:as_of=utc(visible["as_of_utc"])
        except (ValueError,TypeError,KeyError,OverflowError):as_of=None
        if entries and offsite_history.valid(entries,as_of):
            for i,event in enumerate(entries):
                media=event["full_media"]
                extent="full media" if media is True else ("not full media" if media is False else "media coverage unknown")
                rows.append(Row("offsite-event-"+str(i),labels[event["kind"]],event["at_utc"],
                                statuses[event["state"]]+"; "+extent+"."))
        else:
            rows.append(Row("offsite-event-summary","Recent backup events","No verified rows available",
                            "Older or unavailable reports can contain totals without individual receipts."))
        for i,tick in enumerate((use.get("growth_samples") if isinstance(use.get("growth_samples"),list) else [])[:50]):
            if isinstance(tick,dict):
                rows.append(Row("offsite-growth-"+str(i),"Capacity history",quantity(tick.get("used_bytes")),
                                safe(tick.get("observed_utc"),42)))
        alerts=visible.get("alerts")
        for i,code in enumerate((alerts if isinstance(alerts,list) else [])[:16]):
            if code!=offsite_inventory.MISSING:
                rows.append(Row("offsite-alert-"+str(i),"Backup alert",safe(code,52),"A missed verified backup is not a successful point."))
        rows.append(Row("retention-mode","Retention","Audit only" if retention.get("audit_only") is True else "Unknown",
                        "This screen never forgets or prunes snapshots."))
    else:
        read,deny=offsite_access.current(visible,now or datetime.now(timezone.utc))
        rows.extend((
            Row("verify-stage","Restore verification",safe(verify.get("stage"),35),"Check and actual restoration are distinct."),
            Row("verify-date","Latest verified restore",safe(verify.get("last_private_restore_utc"),42)),
            Row("verify-repo-check","Latest repository check",safe(verify.get("last_repo_check_utc"),42)),
            Row("verify-media","Media included",_truth(verify.get("full_media"))),
            Row("verify-read","Independent read credentials (v2)",_truth(read),
                "LAB reader used an independent restore key and its write challenge was denied."),
            Row("verify-delete","v2 writer denied deletion",_truth(deny),
                "Sampled LAB writer only: denied on an existing canary; independent reads matched before and after. Not repository-wide immutability."),
            Row("verify-read-proof","Last v2 read proof (historical)",safe(verify.get("read_proof_utc"),42)),
            Row("verify-delete-proof","Last v2 denial proof (historical)",safe(verify.get("delete_proof_utc"),42)),
            Row("verify-legacy-delete","Legacy v1 deletion protection","Unknown",
                "The v2 exercise does not test the legacy backup account or provider administrators."),
            Row("rpo-target","RPO target",_seconds(rpo.get("target_seconds")),"Target, not actual recovery point age."),
            Row("rpo-observed","Age of verified present full copy",_seconds(rpo_age),
                "Requires a newer complete signed inventory of the same repository. Upload history is not proof of presence."),
            Row("rto-observed","Measured restore duration",_seconds(rto.get("measured_seconds")),
                "Scope: "+safe(rto.get("scope"),40)+". Private data restore does not include service recovery."),
        ))
    return View(safe(host,28)+" / "+section,tuple(rows),
                "Read-only. No contact with a provider is initiated by this view. Incomplete evidence stays unknown.")
