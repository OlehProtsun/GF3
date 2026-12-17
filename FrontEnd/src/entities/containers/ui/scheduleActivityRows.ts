import type { ShiftCorrectionRequest } from "@entities/shift-corrections";
import type { ContractShiftApproval } from "@entities/shift-swap-approvals";
import type { ShiftSwap } from "@entities/shift-swaps";
import { filterAcceptedShiftSwapHistory } from "@entities/shift-swaps/model/history";
import { dateTimeFormat, getLocale, t } from "@shared/i18n";
import { CheckIcon, ClockIcon, CloseIcon, ScheduleIcon, SwapOffersIcon } from "@shared/ui/icons";
import type { PendingManualColumnShiftPublication } from "./ContainerGraphManualColumnsCard";
import { DEFAULT_MANUAL_SWAP_HIGHLIGHT_COLOR, DEFAULT_SWAP_HIGHLIGHT_COLOR } from "./shiftSwapHistoryPresentation";
import { enumerateManualShiftOptions } from "../model/manualShiftIntervals";

export const statusLabels = {
  pending: () => t("Pending"), approved: () => t("Approved"), accepted: () => t("Accepted"), rejected: () => t("Rejected"),
  cancelled: () => t("Cancelled"), expired: () => t("Expired"), offered: () => t("Offered"), available: () => t("Available"),
} as const;

export const statusIcons = {
  pending: ClockIcon, approved: CheckIcon, accepted: CheckIcon, rejected: CloseIcon,
  cancelled: CloseIcon, expired: ClockIcon, offered: SwapOffersIcon, available: ScheduleIcon,
};

export function activityPeriodMinutes(from: string, to: string) {
  function toMinutes(value: string) {
    const [hour, minute] = value.split(":").map(Number);
    return hour * 60 + minute;
  }
  const duration = toMinutes(to) - toMinutes(from);
  return duration < 0 ? duration + 1440 : duration;
}

export const activityColorDefaults = { correction: "#FDE68A", manual: DEFAULT_MANUAL_SWAP_HIGHLIGHT_COLOR, swap: DEFAULT_SWAP_HIGHLIGHT_COLOR };

export type ManualColumnSummary = {
  source?: "generated-unfilled";
  columnId: number;
  label: string;
  cells: Record<string, string>;
};

export type ManualColumnShiftOption = {
  id: string;
  manualColumnId: number;
  columnLabel: string;
  dayOfMonth: number;
  fromTime: string;
  toTime: string;
  rawValue: string;
  combined: boolean;
};

function getDaysInMonth(year: number, month: number) {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

export function getManualShiftOptions(
  columns: ManualColumnSummary[], year: number, month: number, openOffers: ShiftSwap[], pendingPublishedShifts: PendingManualColumnShiftPublication[],
) {
  const groups = columns.map((column, index) => ({ columnLabel: column.label.trim() || t("Manual column {0}", index + 1) }));
  return columns.flatMap((column, columnIndex) => Object.entries(column.cells).flatMap(([day, rawValue]) => {
    const dayOfMonth = Number(day);
    if (!Number.isInteger(dayOfMonth) || dayOfMonth < 1 || dayOfMonth > getDaysInMonth(year, month)) return [];
    const reserved = [...openOffers, ...pendingPublishedShifts].filter(shift => shift.manualColumnId === column.columnId && shift.dayOfMonth === dayOfMonth)
      .map(shift => ({ fromTime: shift.fromTime.slice(0, 5), toTime: shift.toTime.slice(0, 5) }));
    return enumerateManualShiftOptions(rawValue, reserved).map(period => ({ ...period, manualColumnId: column.columnId, dayOfMonth,
      columnIndex, columnLabel: groups[columnIndex].columnLabel, rawValue,
      id: `${column.columnId}:${day}:${period.fromTime}:${period.toTime}:${period.occurrence}:${period.combined}` } satisfies ManualColumnShiftOption & { columnIndex: number; combined: boolean; occurrence: number }));
  })).sort((a, b) => a.dayOfMonth - b.dayOfMonth || a.fromTime.localeCompare(b.fromTime) || a.columnIndex - b.columnIndex);
}



export type ActivityTab = "all" | "corrections" | "manual" | "swaps";
type Row =
  | { kind: "correction"; item: ShiftCorrectionRequest }
  | { kind: "contract"; item: ContractShiftApproval }
  | { kind: "swap"; item: ShiftSwap }
  | { kind: "offer"; item: ShiftSwap }
  | { kind: "publish"; item: PendingManualColumnShiftPublication }
  | { kind: "available"; item: ManualColumnShiftOption };

export type ActivityRow = Row & {
  key: string;
  status: ShiftCorrectionRequest["status"] | ContractShiftApproval["status"] | "accepted" | "offered" | "available";
  title: string;
  subtitle: string;
  searchable: string;
  timestamp: number | null;
};

export const activityDate = (year: number, month: number, day: number, full = false) =>
  dateTimeFormat("en-GB", { day: "2-digit", month: "short", year: full ? "numeric" : undefined, timeZone: "UTC" })
    .format(new Date(Date.UTC(year, month - 1, day)));

// All activity dates use the same local calendar as the schedule's business clock.
const activityZone = "Europe/Warsaw";
const activityCalendar = new Intl.DateTimeFormat("en-CA", {
  timeZone: activityZone, year: "numeric", month: "2-digit", day: "2-digit", calendar: "iso8601", numberingSystem: "latn",
});
const clock = new Intl.DateTimeFormat("en-GB", { timeZone: activityZone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

export function activityDayKey(timestamp: number) {
  const parts = activityCalendar.formatToParts(timestamp);
  const component = (key: string) => parts.find(part => part.type === key)?.value ?? "";
  return `${component("year")}-${component("month")}-${component("day")}`;
}

export const activityClock = (timestamp: number) => clock.format(timestamp);
const dateFormatters = new Map<string, Intl.DateTimeFormat>();
export function activityCalendarDate(timestamp: number) {
  const locale = getLocale();
  let formatter = dateFormatters.get(locale);
  if (!formatter) {
    formatter = new Intl.DateTimeFormat(locale, { timeZone: activityZone, day: "2-digit", month: "short", year: "numeric" });
    dateFormatters.set(locale, formatter);
  }
  return formatter.format(timestamp);
}

function parseActivityTimestamp(value?: string | null) {
  // A date-only or zoneless input is not an authoritative audit timestamp.
  if (!value || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/i.test(value)) return null;
  const utc = Date.parse(value);
  return Number.isFinite(utc) ? utc : null;
}

function statusTimestamp(row: Row): string | null | undefined {
  switch (row.kind) {
    case "correction":
    case "contract":
      switch (row.item.status) {
        case "pending": return row.item.createdAtUtc;
        case "cancelled": return row.item.cancelledAtUtc;
        case "approved":
        case "rejected": return row.item.reviewedAtUtc;
        // The API does not expose a distinct expiry time.
        default: return null;
      }
    case "swap": return row.item.acceptedAtUtc;
    case "offer": return row.item.refreshedAtUtc ?? row.item.createdAtUtc;
    default: return null;
  }
}

export function getSwapActivityTimestamp(swap: ShiftSwap) {
  switch (swap.status) {
    case "open": return parseActivityTimestamp(swap.refreshedAtUtc ?? swap.createdAtUtc);
    case "accepted": return parseActivityTimestamp(swap.acceptedAtUtc);
    case "cancelled": return parseActivityTimestamp(swap.cancelledAtUtc);
    case "rejected": return parseActivityTimestamp(swap.rejectedAtUtc);
  }
}

export function groupActivityTimeline<T extends { timestamp: number | null; kind?: string }>(rows: readonly T[], todayKey: string) {
  // Subtract a calendar day from the ISO key, not 24 hours from the current instant.
  const yesterday = new Date(Date.parse(todayKey + "T00:00:00Z") - 86_400_000).toISOString().slice(0, 10);
  const days = new Map<string, { key: string; label: string; date: string | null; rows: T[] }>();
  for (const row of rows) {
    const key = row.timestamp === null ? row.kind === "publish" ? "draft" : "unknown" : activityDayKey(row.timestamp);
    let group = days.get(key);
    if (!group) {
      const date = row.timestamp === null ? null : activityCalendarDate(row.timestamp);
      const label = key === todayKey ? t("Today") : key === yesterday ? t("Yesterday") :
        key === "draft" ? t("Pending save") : date ?? t("Unknown date");
      group = { key, label, date: date !== label ? date : null, rows: [] };
      days.set(key, group);
    }
    group.rows.push(row);
  }
  return [...days.values()];
}

function dateTerms(year: number, month: number, day: number) {
  const dd = String(day).padStart(2, "0");
  const mm = String(month).padStart(2, "0");
  return [activityDate(year, month, day, true), `${dd}.${mm}.${year}`, `${dd}/${mm}/${year}`, `${year}-${mm}-${dd}`];
}

export const swapType = (swap: ShiftSwap) => swap.requestKind === "exchange" ? "Shift exchange" : "Shift transfer";
export const swapTypeLabel = (swap: ShiftSwap) => t(swapType(swap) === "Shift exchange" ? "Shift exchange" : "Shift transfer");

export function buildActivityRows({
  corrections, contracts, swaps, offers, publishes, options, year, month, employeeNames, schedule, shop,
}: {
  corrections: readonly ShiftCorrectionRequest[]; contracts: ContractShiftApproval[]; swaps: ShiftSwap[]; offers: ShiftSwap[];
  publishes: PendingManualColumnShiftPublication[]; options: ManualColumnShiftOption[]; year: number; month: number;
  employeeNames: Map<number, string>; schedule: string; shop: string;
}) {
  type Meta = Omit<ActivityRow, keyof Row>;
  function metadata(key: string, status: Meta["status"], title: string, subtitle: string, terms: unknown[], row?: Row): Meta {
    const at = row && statusTimestamp(row);
    const timestamp = parseActivityTimestamp(at);
    const actualDate = timestamp === null ? [] : [activityCalendarDate(timestamp), activityClock(timestamp), activityDayKey(timestamp)];
    return { key, status, title, subtitle, searchable: [title, subtitle, ...terms, ...actualDate, at].join(" ").toLocaleLowerCase(),
      timestamp };
  }
  const rows: ActivityRow[] = [
    ...corrections.map(item => ({
      kind: "correction" as const, item,
      ...metadata(`correction:${item.id}`, item.status, item.employeeName,
        t("Shift correction"),
        [...dateTerms(item.year, item.month, item.dayOfMonth), item.shopName, item.scheduleName, item.originalFromTime,
          item.originalToTime, item.requestedFromTime, item.requestedToTime, ...((item.originalShifts ?? []).flatMap(shift => [shift.fromTime, shift.toTime]))],
        { kind: "correction", item }),
    })),
    ...contracts.map(item => ({
      kind: "contract" as const, item,
      ...metadata(`contract:${item.id}`, item.status, item.employeeName,
        t("Contract approval"),
        [...dateTerms(item.year, item.month, item.dayOfMonth), item.fromEmployeeName, item.toEmployeeName, item.shopName,
          item.scheduleName, item.fromTime, item.toTime, item.returnFromTime, item.returnToTime,
          ...(item.returnYear && item.returnMonth && item.returnDayOfMonth ? dateTerms(item.returnYear, item.returnMonth, item.returnDayOfMonth) : [])],
        { kind: "contract", item }),
    })),
    ...swaps.filter(item => item.status === "accepted").map(item => {
      const exchange = item.requestKind === "exchange";
      const days = dateTerms(item.year, item.month, item.dayOfMonth);
      if (exchange && item.returnYear && item.returnMonth && item.returnDayOfMonth)
        days.push(...dateTerms(item.returnYear, item.returnMonth, item.returnDayOfMonth));
      return {
        kind: "swap" as const, item,
        ...metadata(`swap:${item.id}`, "accepted",
          `${item.fromEmployeeName || t("Unknown employee")} ${exchange ? "⇄" : "→"} ${item.acceptedByEmployeeName || item.targetEmployeeName || t("Unknown employee")}`,
          swapTypeLabel(item), [...days, item.fromTime, item.toTime], { kind: "swap", item }),
      };
    }),
    ...offers.map(item => ({
      kind: "offer" as const, item,
      ...metadata(`offer:${item.id}`, "offered", `${item.fromTime.slice(0, 5)} – ${item.toTime.slice(0, 5)}`,
        [activityDate(item.year, item.month, item.dayOfMonth), item.shopName || item.scheduleName].filter(Boolean).join(" · "),
        [...dateTerms(item.year, item.month, item.dayOfMonth), item.scheduleName, item.shopName, item.targetEmployeeName], { kind: "offer", item }),
    })),
    ...publishes.map(item => ({
      kind: "publish" as const, item,
      ...metadata(`publish:${item.clientId}`, "pending", `${item.fromTime} – ${item.toTime}`,
        [activityDate(year, month, item.dayOfMonth), shop || schedule].filter(Boolean).join(" · "),
        [...dateTerms(year, month, item.dayOfMonth), shop, schedule, employeeNames.get(item.targetEmployeeId ?? 0)]),
    })),
  ];
  rows.sort((a, b) => (b.timestamp ?? -Infinity) - (a.timestamp ?? -Infinity) ||
    Number(b.status === "pending") - Number(a.status === "pending") || a.key.localeCompare(b.key));
  const available: ActivityRow[] = options.map(item => ({
    kind: "available", item,
    ...metadata(`available:${item.id}`, "available", `${item.fromTime} – ${item.toTime}`,
      [activityDate(year, month, item.dayOfMonth), shop || schedule, item.columnLabel, item.combined && t("Combined coverage")].filter(Boolean).join(" · "),
      [...dateTerms(year, month, item.dayOfMonth), schedule, shop]),
  }));
  return { rows, available };
}

export function activityTabMatches(row: ActivityRow, tab: ActivityTab) {
  if (tab === "all") return row.kind !== "available";
  if (tab === "corrections") return row.kind === "correction" || row.kind === "contract";
  if (tab === "swaps") return row.kind === "swap";
  return row.kind === "offer" || row.kind === "publish" || row.kind === "available";
}

export function matchesActivitySearch(row: ActivityRow, search: string) {
  return search.trim().toLocaleLowerCase().replace(/(\d:\d{2})\s*[-–—]\s*(?=\d{1,2}:)/g, "$1 ").split(/\s+/)
    .every(term => row.searchable.includes(term)
    || (row.kind === "swap" && filterAcceptedShiftSwapHistory([row.item], term).length > 0));
}
