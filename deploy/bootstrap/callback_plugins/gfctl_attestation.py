"""Capture the one nonsecret final attestation, never Ansible logs, stdout, env or credentials."""
import json
import os

from ansible.plugins.callback import CallbackBase


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "stdout"
    CALLBACK_NAME = "gfctl_attestation"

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
