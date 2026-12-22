"""Bounded public event history. Only fixed labels, a UTC receipt time and media coverage."""
from . import utc

LIMIT=24
STATES={"backup":"created","offsite-upload":"repository-verified",
        "offsite-verify":"repository-verified","offsite-restore":"private-data-verified"}


def row(kind, at, media):
    return {"kind":kind,"state":STATES[kind],"at_utc":at.isoformat(),
            "full_media":media if type(media) is bool else None}


def valid(entries, as_of):
    if type(entries) is not list or len(entries)>LIMIT:return False
    for value in entries:
        if type(value) is not dict or set(value)!={"kind","state","at_utc","full_media"}:return False
        kind=value["kind"];when=value["at_utc"];full=value["full_media"]
        if type(kind) is not str or kind not in STATES or value["state"]!=STATES[kind]:return False
        if not (full is None or type(full) is bool) or type(when) is not str or len(when)>35:return False
        try:instant=utc(when)
        except (ValueError,TypeError,OverflowError):return False
        if when!=instant.isoformat() or as_of is None or instant>as_of:return False
        as_of=instant
    return True
