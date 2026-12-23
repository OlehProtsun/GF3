"""Terminal API for one fixed app; no service, target, timeout, path or executable argument."""
import secrets

from gfctl.adapters import single_host_backup as backup, single_host_deploy as stock
from gfctl.adapters import single_host_lifecycle as native, single_host_lifecycle_control as bridge


def status():
    """Cheap structural view, never admission/positive health. Plan does full checks."""
    c=backup.open_controller()
    root=c.load()
    state="unavailable"; actions=[]
    if root["owner"]=="v2" and root["active"] is None:
        now=native.read_current()
        if now["boot"]==c.boot_id():
            state=now["state"]
            actions=[k for k,v in bridge.ACTIONS.items() if native.ACTIONS[v][0]==state]
    return {"owner":root["owner"],"generation":root["generation"],"active":root["active"],
            "state":state,"can_review_actions":actions}


def plan(action):
    bridge.require(type(action) is str and action in bridge.ACTIONS,"unknown application action")
    return bridge.plan_operation(backup.open_controller(),action,secrets.token_hex(16))


def apply(envelope,confirmation):
    bridge.require(type(envelope) is dict and envelope.keys()==bridge.ENVELOPE and
                   type(envelope["plan"]) is dict,"invalid lifecycle review")
    p=envelope["plan"];a=p.get("action")
    bridge.require(type(a) is str and a in bridge.ACTIONS and confirmation==bridge.ACTIONS[a].upper(),
                   "exact application confirmation required")
    return bridge.apply_operation(backup.open_controller(),envelope,native.digest(p))


def inspect_request(request):
    """No effect, plan, replay, or implicit reconciliation (also after SSH loss/reboot)."""
    bridge.require(stock.exact(request,32),"invalid application request")
    c=backup.open_controller()
    root=c.load()
    row=root["requests"].get(request)
    if row is None:return {"request":request,"status":"not-admitted"}
    bridge.require(row["action"] in bridge.ACTIONS and row["status"] in
                   {"running","live-intent","refused-before-live-intent","lifecycle-completed"},
                   "request is not a typed application lifecycle result")
    return {"request":request,"action":row["action"],"status":row["status"]}
