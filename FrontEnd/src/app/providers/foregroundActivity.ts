// Only retain whether a trusted interaction occurred recently. Never read or transmit event contents.
export const foregroundPulseIntervalMs = 30_000;
const recentInteractionMs = 45_000;

export function createForegroundActivitySender({
  canSend, send, now = () => performance.now(),
}: {
  canSend: () => boolean;
  send: () => void;
  now?: () => number;
}) {
  let lastInteraction: number | null = null;
  let lastAttempt = -Infinity;

  function check() {
    const current = now();
    if (!canSend() || lastInteraction === null || current - lastInteraction > recentInteractionMs ||
      current - lastAttempt < foregroundPulseIntervalMs) return;
    lastAttempt = current;
    send();
  }

  return {
    interact(event: Pick<Event, "isTrusted">) {
      if (!event.isTrusted) return;
      lastInteraction = now();
      check();
    },
    clearInteraction() { lastInteraction = null; },
    check,
  };
}
