import type { ShiftSwapOfferPreview } from "@entities/shift-swaps";

export type ReviewShift = Pick<ShiftSwapOfferPreview["source"],
  "scheduleId" | "scheduleName" | "shopName" | "year" | "month" | "dayOfMonth" | "fromTime" | "toTime"> & {
    durationMinutes: number | null;
  };

export function reviewShiftDate({ year, month, dayOfMonth }: ReviewShift) {
  if (year < 1) return null;
  const date = `${String(year).padStart(4, "0")}-${String(month).padStart(2, "0")}-${String(dayOfMonth).padStart(2, "0")}`;
  const time = new Date(`${date}T00:00:00Z`);
  return Number.isFinite(time.getTime()) && time.toISOString().startsWith(`${date}T`) ? date : null;
}
