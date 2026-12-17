import type { ShiftSwap } from "@entities/shift-swaps";
import { dateTimeFormat, t } from "@shared/i18n";

const dayMs = 86_400_000;
const warsawTime = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Europe/Warsaw", year: "numeric", month: "numeric", day: "numeric",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});

const deadlineFormatter = dateTimeFormat("en-GB", {
  timeZone: "Europe/Warsaw", dateStyle: "medium", timeStyle: "short", hourCycle: "h23",
});

export const deadlinePassedMessage = "The automatic cancellation deadline has passed for this shift.";

function warsawCalendarTime(instant: number) {
  const parts = Object.fromEntries(warsawTime.formatToParts(instant).map(part => [part.type, Number(part.value)]));
  // Count Warsaw calendar days, including 23- and 25-hour days.
  const day = new Date(0);
  day.setUTCFullYear(parts.year, parts.month - 1, parts.day);
  day.setUTCHours(parts.hour, parts.minute, parts.second, new Date(instant).getUTCMilliseconds());
  return day.getTime();
}

export function getSwapLifecycleTime(swap: ShiftSwap, key: "overdueAtUtc" | "autoCancelAtUtc") {
  return swap.isManagerCreated || swap.visibility !== "public" ? NaN : Date.parse(swap[key] ?? "");
}

export function getSwapCountdown(swap: ShiftSwap, now: number) {
  const overdue = getSwapLifecycleTime(swap, "overdueAtUtc");
  const deadline = getSwapLifecycleTime(swap, "autoCancelAtUtc");
  if (swap.status !== "open" || !(now >= overdue) || !(deadline > overdue)) return null;

  const remaining = warsawCalendarTime(deadline) - warsawCalendarTime(now);
  return {
    label: now >= deadline ? t("Automatic cancellation due")
      : remaining < dayMs ? t("Less than 1 day until cancellation")
        : remaining < 2 * dayMs ? t("1 day until cancellation")
          : t("{0} days until cancellation", Math.floor(remaining / dayMs)),
    deadline: deadlineFormatter.format(deadline),
  };
}
