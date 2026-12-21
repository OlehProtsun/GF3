"""Capture the one nonsecret final attestation, never Ansible logs, stdout, env or credentials."""
import json
import os

from ansible.plugins.callback import CallbackBase


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "stdout"
    CALLBACK_NAME = "gfctl_attestation"

    def _failure(self,result,event):
        # The controller supplies only its fixed public vocabulary to this separate Ansible
        # interpreter. Do not retain human diagnostics, args, invocation, secrets or any
        # unknown task/item string. This record never substitutes for the success callback.
        if result._host.get_name() not in ("localhost",os.environ["GFCTL_ATTEST_HOST"]):return
        spec=json.loads(os.environ["GFCTL_FAILURE_VOCAB"])
        task=getattr(result._task,"name","");stage=spec["stages"].get(task,"unclassified") if isinstance(task,str) else "unclassified"
        data=result._result; private=getattr(result._task,"no_log",False) or data.get("_ansible_no_log")
        rc=data.get("rc") if not private else None
        doc={"event":event,"stage":stage,"rc":rc if type(rc) is int and 0<=rc<=255 else None,"reason":None,"unit":None}
        if stage=="start-services" and not private and data.get("item") in spec["units"]:doc["unit"]=data["item"]
        if not private and stage in {"qualify-media","admission","preflight","provision","enroll-writer","ready","peer-preflight","verify-peers","restore-verify","restore-idle","packages"}:
            raw=data.get("stdout")
            if isinstance(raw,str) and len(raw)<=4096:
                try:obj=json.loads(raw)
                except (ValueError,TypeError):obj=None
                if type(obj) is dict and set(obj)=={"format","status","reason"} and type(obj["format"]) is int and obj["format"]==1 and obj["status"]=="BLOCKED" and isinstance(obj["reason"],str):
                    doc["reason"]=spec["reasons"].get(obj["reason"])
        path=os.environ["GFCTL_ATTEST_PATH"]+".failure"
        try:fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_NOFOLLOW",0),0o600)
        except FileExistsError:return
        with os.fdopen(fd,"w",encoding="utf-8") as out:
            json.dump(doc,out,sort_keys=True,allow_nan=False);out.flush();os.fsync(out.fileno())

    def v2_runner_on_failed(self,result,ignore_errors=False):
        if not ignore_errors:self._failure(result,"failed")

    def v2_runner_item_on_failed(self,result):
        self._failure(result,"failed")

    def v2_runner_on_unreachable(self,result):
        self._failure(result,"unreachable")

    def v2_runner_on_ok(self, result):
        action = getattr(result._task, "action", "")
        if action not in ("debug", "ansible.builtin.debug", "ansible.legacy.debug"):
            return
        msg = result._result.get("msg")
        prefixes=("GFCTL_INSTALL_RECEIPT=","GFCTL_STAGE_RECEIPT=")
        if not isinstance(msg,str) or not msg.startswith(prefixes) or len(msg)>4000:
            return
        if result._host.get_name() != os.environ["GFCTL_ATTEST_HOST"]:
            return
        prefix=next(p for p in prefixes if msg.startswith(p))
        data=json.loads(msg[len(prefix):])
        # Do not log secrets or general Ansible diagnostics. Repeated matches are ambiguous.
        fields = ("status","host_id","run_id","installation_id","volume_id","container_id",
                  "image_digest","service","generation","private_healthy","proxy_healthy","approved_plan_sha256")
        if prefix=="GFCTL_STAGE_RECEIPT=":
            fields=tuple(x for x in fields if x not in ("private_healthy","proxy_healthy"))+("scenario","backup_manifest_sha256",
                 "application_started","writer_enabled","restore_completed")
        doc={k:data[k] for k in fields if k in data}
        path = os.environ["GFCTL_ATTEST_PATH"]
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            # stdout callbacks may swallow exceptions, so leave a durable rejection as well.
            fd = os.open(path + ".duplicate", os.O_CREAT | os.O_WRONLY, 0o600)
            os.close(fd)
            return
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(doc, out, sort_keys=True, allow_nan=False)
