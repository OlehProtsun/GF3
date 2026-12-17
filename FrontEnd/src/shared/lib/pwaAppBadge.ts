let appliedCount: number | undefined;
let pendingCount: number | undefined;
let updating = false;

export function updatePwaAppBadge(count: number) {
  pendingCount = count;
  if (!updating) void applyPendingBadge();
}

async function applyPendingBadge() {
  updating = true;
  try {
    while (pendingCount !== undefined) {
      const count = pendingCount;
      pendingCount = undefined;
      if (count === appliedCount || typeof navigator === "undefined") continue;

      try {
        if (count === 0 && typeof navigator.clearAppBadge === "function") {
          await navigator.clearAppBadge();
        } else if (typeof navigator.setAppBadge === "function") {
          await navigator.setAppBadge(count);
        } else {
          continue;
        }
        appliedCount = count;
      } catch {
        // Retry on a subsequent update if the browser declined this one.
        appliedCount = undefined;
      }
    }
  } finally {
    updating = false;
  }
}
