"""Shared policy floor for the installed signed release lane and its read-only storage projection."""
from typing import NamedTuple
MAX_DB_BYTES=384<<20
class Floor(NamedTuple):
    database_within_limit:bool
    required_bytes:int
    required_free_inodes:int
def release_floor(database_bytes,working_bytes,media_count):
    if any(type(n) is not int or n<0 for n in (database_bytes,working_bytes,media_count)):
        raise ValueError("unavailable release footprint")
    return Floor(database_bytes<=MAX_DB_BYTES,(2<<30)+12*working_bytes,2048+10*media_count)
