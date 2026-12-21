"""Version-2 installed observation identities: platform, configuration and observed Docker IDs never alias implicitly."""
import re
from gfctl.core.lab import Blocked

KEYS=("platform_digest","config_digest","runtime_image_id","id_semantics","rootfs_chain_sha256")
DIGEST=re.compile(r"sha256:[0-9a-f]{64}")

def evidence(source):
    if type(source) is not dict:
        raise Blocked("missing versioned installed image identity")
    fields={k:source.get(k) for k in KEYS}
    if not all(type(fields[k]) is str and DIGEST.fullmatch(fields[k]) for k in KEYS if k!="id_semantics"):
        raise Blocked("incomplete installed platform, config, runtime or rootfs identity")
    platform,config=fields["platform_digest"],fields["config_digest"]
    if platform==config:
        raise Blocked("platform and config identities are ambiguous")
    if fields["id_semantics"]=="config-id-match":
        expected=config
    elif fields["id_semantics"]=="descriptor-platform-id":
        expected=platform
    else:
        raise Blocked("unqualified installed runtime identity semantics")
    if fields["runtime_image_id"]!=expected:
        raise Blocked("observed runtime ID contradicts the qualified evidence")
    return fields
