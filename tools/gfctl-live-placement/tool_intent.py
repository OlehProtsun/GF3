"""Accept one bounded UI intent over a private Unix packet socket."""
import select
import socket
import time

from live_wire import GEN, HEX32, doc, match, need

MAX_INTENT = 512
INTENTS = frozenset({"update", "tool-rollback", "versions", "deploy", "diagnostics", "monitor",
                     "storage", "lifecycle", "backup", "backup-status", "deploy-receipt",
                     "app-rollback-status", "app-rollback", "quit"})


def receive(channel, *, request, generation, allowed, deadline, clock=time.monotonic):
    """Return intent only. Caller rechecks admission and obtains trusted consent separately."""
    need(channel.family == socket.AF_UNIX
         and channel.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) == socket.SOCK_SEQPACKET,
         "unexpected-tool-intent-channel")
    allowed = frozenset(allowed)
    need(match(HEX32, request) and match(GEN, generation) and allowed <= INTENTS,
         "unexpected-tool-intent-context")
    timeout = deadline - clock()
    need(0 < timeout <= 120 and bool(select.select([channel], [], [], timeout)[0]),
         "tool-intent-expired")
    packet = channel.recv(MAX_INTENT + 1, socket.MSG_DONTWAIT)
    need(0 < len(packet) <= MAX_INTENT, "invalid-tool-intent-size")
    message = doc(packet)
    need(message.keys() == {"kind", "request", "generation", "intent"}
         and message["kind"] == "gfctl-ui-intent/1"
         and message["request"] == request and message["generation"] == generation
         and type(message["intent"]) is str and message["intent"] in allowed
         and clock() < deadline, "invalid-tool-intent")
    return message["intent"]
