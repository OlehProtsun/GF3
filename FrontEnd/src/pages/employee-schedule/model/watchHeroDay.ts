// Revalidate once at the server's next Warsaw midnight, not 24h after entering
// the page. A suspended/offline tab catches up when it becomes usable again.
export function watchHeroDay(nextChangeAtUtc: string, refresh: () => void): () => void {
  const expires = Date.parse(nextChangeAtUtc);
  let retryAfter = expires;
  let timer = 0;
  function schedule() {
    window.clearTimeout(timer);
    if (document.visibilityState === "hidden") return;
    const remaining = retryAfter - Date.now();
    // Unreasonable client clocks should not cause a tight polling loop.
    if (remaining > 0) timer = window.setTimeout(schedule, Math.min(remaining, 86_400_000));
    else {
      retryAfter = Date.now() + 60_000;
      refresh();
      timer = window.setTimeout(schedule, 60_000);
    }
  }
  const online = () => { retryAfter = expires; schedule(); };
  schedule();
  document.addEventListener("visibilitychange", schedule);
  window.addEventListener("focus", schedule);
  window.addEventListener("online", online);
  return () => {
    window.clearTimeout(timer);
    document.removeEventListener("visibilitychange", schedule);
    window.removeEventListener("focus", schedule);
    window.removeEventListener("online", online);
  };
}
