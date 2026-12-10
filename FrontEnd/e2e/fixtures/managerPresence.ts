import type { Page, WebSocketRoute } from "@playwright/test";

type LockTarget = { resourceType: string; resourceId: string };
type LockState = LockTarget & {
  isLocked: true;
  lockedByManagerId: number;
  lockedBy: string;
  changedAtUtc: string;
  sequence: number;
};

export async function mockManagerPresence(page: Page, managerId: number, onConnect?: (socket: WebSocketRoute) => void) {
  let sequence = 0;
  await page.route("**/api/realtime/presence/negotiate*", route => route.fulfill({ json: {
    negotiateVersion: 1, connectionId: "fixture-manager", connectionToken: "fixture-manager",
    availableTransports: [{ transport: "WebSockets", transferFormats: ["Text"] }],
  } }));
  await page.routeWebSocket(/\/api\/realtime\/presence\?/, socket => {
    onConnect?.(socket);
    let states: LockState[] = [];
    socket.onMessage(message => {
      for (const frame of String(message).split("\u001e").filter(Boolean)) {
        const request = JSON.parse(frame);
        if (request.protocol) socket.send("{}\u001e");
        if (request.type === 6) socket.send('{"type":6}\u001e');
        if (request.type === 1 && request.invocationId !== undefined) {
          let result: LockState[] | { sequence: number; states: LockState[] } = [];
          if (request.target === "SetManagerEditLocks") {
            sequence += 1;
            states = (request.arguments[0] as LockTarget[]).map(target => ({
              ...target, isLocked: true, lockedByManagerId: managerId, lockedBy: "Manager",
              changedAtUtc: new Date().toISOString(), sequence,
            }));
            result = states;
          } else if (request.target === "GetActiveScheduleEditLocks") {
            result = { sequence, states: states.filter(state => state.resourceType === "schedule") };
          }
          socket.send(JSON.stringify({ type: 3, invocationId: request.invocationId, result }) + "\u001e");
        }
      }
    });
  });
}
