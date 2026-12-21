"""Strict receipts for isolated Docker Production-mode rehearsals; no commands are run on import."""
import json


def check_logging(log):
    # The local driver defaults to compression, which requires at least two files.
    options = log.get("Config", {})
    if log.get("Type") != "local" or any(options.get(k) != v for k, v in
            (("max-size", "1m"), ("max-file", "1"), ("compress", "false"))):
        raise RuntimeError("Unexpected rehearsal log rotation policy")


def check_refusal(code, text, reason):
    # The application emits one fixed line, before hosted services. Docker errors
    # (125), timeouts, permission failures and arbitrary nonzero exits are NOT evidence.
    markers = [line.strip() for line in text.splitlines() if line.startswith("GFCTL_V2_REFUSED ")]
    if str(code).strip() != "78" or markers != ["GFCTL_V2_REFUSED " + reason]:
        raise RuntimeError(f"Expected application refusal {reason}/78, saw exit {str(code).strip()} and {markers!r}")


def check_private(code, text, mode):
    receipts=[]
    for line in text.splitlines():
        if line.startswith("{"):
            try: value=json.loads(line)
            except ValueError: continue
            if isinstance(value,dict) and value.get("gfctl") == "v2": receipts.append(value)
    required={"gfctl":"v2", "mode":mode, "schemaVerified":True, "workersStarted":False}
    if str(code).strip() != "0" or receipts != [required]:
        raise RuntimeError(f"No verified workerless {mode} receipt")
