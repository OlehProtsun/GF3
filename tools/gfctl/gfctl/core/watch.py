"""Read-only reconnect loop, emits bounded independent pages (never resubmits an effect)."""
import time
from gfctl.core.lab import Dependency

def pages(fetch,identity,*,after=0,limit=20,seconds=180,poll=1,clock=time.monotonic,sleep=time.sleep):
    deadline=clock()+seconds
    cursor=after; retried=0
    while True:
        try:
            page=fetch(identity,cursor,limit)
        except (Dependency,ConnectionError,TimeoutError):
            retried+=1
            if clock()>=deadline:
                yield {"operation_id":None,"events":[],"next_cursor":cursor,"state":"DISCONNECTED",
                       "resume_by":identity,"terminal":False,"reconnects":retried}; return
            sleep(min(poll,max(0,deadline-clock()))); continue
        page={**page,"reconnects":retried,"resume_by":identity}
        yield page
        if page["gap"] or not page["operation_id"]: return
        cursor=page["next_cursor"]
        if page["terminal"] and not page["has_more"]:return
        if clock()>=deadline:return
        if not page["has_more"]:sleep(min(poll,max(0,deadline-clock())))
