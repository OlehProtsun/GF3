"""Host selector vocabulary shared by the public CLI and the offline controller."""
from .lab import HOSTS

PROFILES = {**dict.fromkeys(HOSTS, "lab"), "staging": "example", "production-example": "example"}
SCENARIOS = ("new", "disk-loss", "planned-move")
