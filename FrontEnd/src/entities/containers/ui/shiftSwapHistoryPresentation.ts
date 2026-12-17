import type { ShiftSwap } from "@entities/shift-swaps";
import { dateTimeFormat, t } from "@shared/i18n";
import { getGraphCellKey, normalizeGraphSwapCellValue, type GraphMatrixCellMap } from "../model/graphWorkspace";

export const DEFAULT_SWAP_HIGHLIGHT_COLOR = "#BBF7D0";
export const DEFAULT_MANUAL_SWAP_HIGHLIGHT_COLOR = "#BAE6FD";

export function getActiveGraphSwapEventsByCell(
  swaps: readonly ShiftSwap[],
  scheduleId: number | null,
  year: number,
  month: number,
  cellMap: GraphMatrixCellMap,
  protectedValues?: ReadonlyMap<string, string>,
) {
  const result = new Map<string, ShiftSwap[]>();
  for (const swap of swaps) {
    if (swap.status !== "accepted") continue;
    for (const cell of swap.activeGraphCells ?? []) {
      if (cell.scheduleId !== scheduleId || cell.year !== year || cell.month !== month) continue;
      const key = getGraphCellKey(cell.employeeId, cell.dayOfMonth);
      if (normalizeGraphSwapCellValue(protectedValues?.get(key) ?? cellMap[key] ?? "") !==
        normalizeGraphSwapCellValue(cell.value)) continue;
      const events = result.get(key);
      if (!events) result.set(key, [swap]);
      else if (!events.some(item => item.id === swap.id)) events.push(swap);
    }
  }
  return result;
}

export function isCrossScheduleExchange(swap: ShiftSwap) {
  return swap.requestKind === "exchange" && swap.returnScheduleId != null &&
    swap.returnScheduleId > 0 && swap.returnScheduleId !== swap.scheduleId;
}

export function getSwapHistoryShifts(swap: ShiftSwap) {
  return {
    source: {
      employeeName: swap.fromEmployeeName,
      scheduleName: swap.scheduleName,
      shopName: swap.shopName,
      year: swap.year,
      month: swap.month,
      day: swap.dayOfMonth,
      from: swap.fromTime,
      to: swap.toTime,
      hours: swap.shiftHours,
    },
    returned: {
      employeeName: swap.acceptedByEmployeeName || swap.targetEmployeeName,
      scheduleName: swap.returnScheduleName,
      shopName: swap.returnShopName,
      year: swap.returnYear,
      month: swap.returnMonth,
      day: swap.returnDayOfMonth,
      from: swap.returnFromTime,
      to: swap.returnToTime,
      hours: swap.returnShiftHours,
    },
  };
}

export type SwapHistoryShift = ReturnType<typeof getSwapHistoryShifts>["source" | "returned"];

export function getHistoryMonth({ year, month }: SwapHistoryShift) {
  if (!year || !month || !Number.isInteger(year) || !Number.isInteger(month) ||
    year < 1 || year > 9999 || month < 1 || month > 12) return null;
  return { year, month };
}

export function formatHistoryDate(shift: SwapHistoryShift) {
  const graph = getHistoryMonth(shift);
  if (!graph || !shift.day || !Number.isInteger(shift.day) || shift.day < 1 || shift.day > 31) {
    return t("Not available");
  }
  const date = new Date(0);
  date.setUTCFullYear(graph.year, graph.month - 1, shift.day);
  if (date.getUTCMonth() !== graph.month - 1) return t("Not available");

  return dateTimeFormat("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" }).format(date);
}

export function formatHistoryPeriod({ from, to }: SwapHistoryShift) {
  return from && to ? `${from.slice(0, 5)}–${to.slice(0, 5)}` : t("Not available");
}
