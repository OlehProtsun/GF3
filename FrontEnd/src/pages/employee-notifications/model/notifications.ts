import { dateTimeFormat, t } from "@shared/i18n";
import type { ShiftSwap } from "@entities/shift-swaps";
import type { EmployeeSchedule } from "@entities/employee-schedule";
import type { EmployeeAvailabilityGroup } from "@entities/employee-availability";
import type { ShiftCorrectionRequest } from "@entities/shift-corrections";
import {
  getEmployeeAvailabilityNotificationId,
  getEmployeeOpenShiftNotificationId,
  getEmployeeOpenShiftScheduleNotificationId,
  getEmployeeScheduleNotificationId,
  getEmployeeSwapAcceptedNotificationId,
  getEmployeeSwapRejectedNotificationId,
  getEmployeeSwapNotificationId,
  getEmployeeSwapOverdueNotificationId,
} from "@shared/lib/employeeNotificationReadState";

export type NotificationTone = "schedule" | "availability" | "swap";

export type EmployeeRealtimeNotificationLike = {
  id: string;
  kind: "schedule" | "availability" | "shiftSwap";
  reason: string;
  occurredAtUtc: string;
  containerId?: number | null;
  graphId?: number | null;
  scheduleId?: number | null;
  availabilityId?: number | null;
  shiftSwapId?: number | null;
};

export type EmployeeNotificationItem = {
  id: string;
  readIds: string[];
  title: string;
  body: string;
  meta: string;
  tone: NotificationTone;
  occurredAtUtc?: string | null;
  expiresAtUtc?: string;
  actionPath: string;
  actionLabel: string;
};

export type EmployeeNavNotificationTarget = "alerts" | "availability" | "schedule" | "swap";

export const employeeNotificationRetentionMs = 5 * 24 * 60 * 60 * 1000;

export function getEmployeeNotificationExpiryAtMs(value?: string | null) {
  if (!value) {
    return null;
  }

  const occurredAtMs = new Date(value).getTime();
  return Number.isNaN(occurredAtMs) ? null : occurredAtMs + employeeNotificationRetentionMs;
}

export function formatEmployeeNotificationExpiry(value?: string | null, nowMs = Date.now(), expiresAtUtc?: string) {
  const expiresAtMs = expiresAtUtc ? Date.parse(expiresAtUtc) : getEmployeeNotificationExpiryAtMs(value);
  if (expiresAtMs === null) {
    return t("This notification will be deleted automatically after 5 days.");
  }

  const remainingMs = expiresAtMs - nowMs;
  if (remainingMs <= 0) {
    return t("This notification is being deleted.");
  }

  const totalMinutes = Math.max(1, Math.ceil(remainingMs / 60_000));
  const days = Math.floor(totalMinutes / (24 * 60));
  const hours = Math.floor((totalMinutes % (24 * 60)) / 60);
  const minutes = totalMinutes % 60;

  if (days > 0) {
    return t("This notification will be deleted in {0}d{1}.", days, hours > 0 ? ` ${t("{0}h", hours)}` : "");
  }

  if (hours > 0) {
    return t("This notification will be deleted in {0}h{1}.", hours, minutes > 0 ? ` ${t("{0}m", minutes)}` : "");
  }

  return t("This notification will be deleted in {0}m.", minutes);
}

const dayFormatter = dateTimeFormat("en-GB", {
  day: "2-digit",
  month: "short",
  timeZone: "UTC",
});

const notificationTimeFormatter = dateTimeFormat("en-GB", {
  day: "2-digit",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
});

const monthFormatter = dateTimeFormat("en-GB", {
  month: "long",
  timeZone: "UTC",
});

function formatMonth(year: number, month: number) {
  return `${monthFormatter.format(new Date(Date.UTC(year, month - 1, 1)))} ${year}`;
}

const deadlineFormatter = dateTimeFormat("en-GB", {
  day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
  hourCycle: "h23", timeZone: "Europe/Warsaw",
});

function formatDeadline(value: string) {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "";
  const parts = Object.fromEntries(deadlineFormatter.formatToParts(date).map(part => [part.type, part.value]));
  return `${parts.day}.${parts.month} ${parts.hour}:${parts.minute}`;
}

function contextLine(name: string, context: string) {
  return `„${Array.from(name).slice(0, 24).join("")}” · ${context}`;
}

function shiftContext(name: string, year: number, month: number, day: number, extra?: string) {
  const date = `${String(day).padStart(2, "0")}.${String(month).padStart(2, "0")}.${year}`;
  return contextLine(name, extra ? `${date} · ${extra}` : date);
}

function swapContext(swap: ShiftSwap) {
  const interval = swap.fromTime && swap.toTime ? `${swap.fromTime}–${swap.toTime}` : undefined;
  return shiftContext(swap.scheduleName, swap.year, swap.month, swap.dayOfMonth, interval);
}

export function formatSwapDay(swap: Pick<ShiftSwap, "year" | "month" | "dayOfMonth">) {
  return dayFormatter.format(new Date(Date.UTC(swap.year, swap.month - 1, swap.dayOfMonth)));
}

export function formatNotificationTime(value?: string | null) {
  if (!value) {
    return t("Current");
  }

  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? t("Just now") : notificationTimeFormatter.format(date);
}

export function isOpenShiftPostedNotification(event: EmployeeRealtimeNotificationLike) {
  return event.kind === "shiftSwap" && event.reason === "manager-manual-shift-offer-created";
}

function uniqueIds(ids: Array<string | null | undefined>) {
  return [...new Set(ids.filter((id): id is string => Boolean(id)))];
}

function getRelatedScheduleId(event: EmployeeRealtimeNotificationLike) {
  return event.scheduleId ?? event.graphId ?? null;
}

function getOpenShiftSwapReadIds(swap: Pick<ShiftSwap, "id" | "scheduleId">) {
  return uniqueIds([
    getEmployeeOpenShiftNotificationId(swap.id),
  ]);
}

function getOpenShiftEventReadIds(event: EmployeeRealtimeNotificationLike, swap: ShiftSwap | null) {
  const relatedScheduleId = getRelatedScheduleId(event);

  return uniqueIds([
    event.id,
    ...(swap ? getOpenShiftSwapReadIds(swap) : []),
    event.shiftSwapId != null ? getEmployeeOpenShiftNotificationId(event.shiftSwapId) : null,
    relatedScheduleId != null ? getEmployeeOpenShiftScheduleNotificationId(relatedScheduleId) : null,
    relatedScheduleId != null ? getEmployeeOpenShiftNotificationId(relatedScheduleId) : null,
    event.shiftSwapId == null && relatedScheduleId == null ? getEmployeeOpenShiftNotificationId(null) : null,
  ]);
}

export function isEmployeeNotificationRead(item: Pick<EmployeeNotificationItem, "id" | "readIds">, readIds: Set<string>) {
  return item.readIds.some(id => readIds.has(id)) || readIds.has(item.id);
}

export function countUnreadEmployeeNotifications(
  items: readonly EmployeeNotificationItem[],
  readIds: Set<string>,
) {
  return items.filter(item => !isEmployeeNotificationRead(item, readIds)).length;
}

export function countUnreadNews(items: readonly { isRead: boolean }[]) {
  return items.filter(item => item.isRead === false).length;
}

export function isWithinEmployeeNotificationRetention(value?: string | null, nowMs = Date.now()) {
  const expiresAtMs = getEmployeeNotificationExpiryAtMs(value);
  return expiresAtMs !== null && nowMs < expiresAtMs;
}

export function buildOpenShiftLiveNotification(
  event: EmployeeRealtimeNotificationLike,
  swap: ShiftSwap | null,
): EmployeeNotificationItem {
  const relatedScheduleId = getRelatedScheduleId(event);
  const readIds = getOpenShiftEventReadIds(event, swap);
  const id = swap
    ? getEmployeeOpenShiftNotificationId(swap.id)
    : event.shiftSwapId != null
      ? getEmployeeOpenShiftNotificationId(event.shiftSwapId)
      : relatedScheduleId != null
        ? getEmployeeOpenShiftScheduleNotificationId(relatedScheduleId)
        : event.id || getEmployeeOpenShiftNotificationId(null);

  return {
    id,
    readIds,
    title: t("Open shift"),
    body: swap ? swapContext(swap) : formatNotificationTime(event.occurredAtUtc),
    meta: "",
    tone: "swap",
    occurredAtUtc: event.occurredAtUtc,
    actionPath: (swap?.id ?? event.shiftSwapId) != null ? `/swap?swapId=${swap?.id ?? event.shiftSwapId}` : "/swap",
    actionLabel: t("Open swap"),
  };
}

export function buildOpenShiftSnapshotNotification(swap: ShiftSwap): EmployeeNotificationItem {
  const id = getEmployeeOpenShiftNotificationId(swap.id, swap.refreshedAtUtc);
  return {
    id,
    readIds: swap.refreshedAtUtc ? [id] : getOpenShiftSwapReadIds(swap),
    title: t("Open shift"),
    body: swapContext(swap),
    meta: "",
    tone: "swap",
    occurredAtUtc: swap.refreshedAtUtc ?? swap.createdAtUtc,
    actionPath: `/swap?swapId=${swap.id}`,
    actionLabel: t("Open swap"),
  };
}

export function getNotificationSortValue(item: Pick<EmployeeNotificationItem, "occurredAtUtc">) {
  if (!item.occurredAtUtc) {
    return 0;
  }

  const parsed = new Date(item.occurredAtUtc).getTime();
  return Number.isNaN(parsed) ? 0 : parsed;
}

function findSchedulePublicationEvent(
  notifications: EmployeeRealtimeNotificationLike[],
  scheduleId: number,
) {
  return notifications.find(event =>
    event.kind === "schedule" &&
    event.reason === "manager-schedule-published" &&
    getRelatedScheduleId(event) === scheduleId,
  );
}

function findAvailabilityPublicationEvent(
  notifications: EmployeeRealtimeNotificationLike[],
  availabilityId: number,
) {
  return notifications.find(event =>
    event.kind === "availability" &&
    event.reason === "manager-availability-published" &&
    event.availabilityId === availabilityId,
  );
}

function findSwapEvent(
  notifications: EmployeeRealtimeNotificationLike[],
  swap: Pick<ShiftSwap, "id" | "scheduleId">,
  reasons: readonly string[],
  allowScheduleFallback = false,
) {
  return notifications.find(event =>
    event.kind === "shiftSwap" &&
    (
      event.shiftSwapId === swap.id ||
      (allowScheduleFallback && event.shiftSwapId == null && getRelatedScheduleId(event) === swap.scheduleId)
    ) &&
    reasons.includes(event.reason),
  );
}

function buildScheduleNotification(
  schedule: EmployeeSchedule,
  event?: EmployeeRealtimeNotificationLike,
): EmployeeNotificationItem {
  const id = getEmployeeScheduleNotificationId(schedule.id, schedule.publishedAtUtc);
  return {
    id,
    readIds: [id],
    title: t("New schedule"),
    body: contextLine(schedule.name, formatMonth(schedule.year, schedule.month)),
    meta: "",
    tone: "schedule",
    occurredAtUtc: schedule.publishedAtUtc ?? event?.occurredAtUtc ?? null,
    actionPath: "/schedule",
    actionLabel: t("Open schedule"),
  };
}

function buildAvailabilityNotification(
  availability: EmployeeAvailabilityGroup,
  event?: EmployeeRealtimeNotificationLike,
  nowMs = Date.now(),
): EmployeeNotificationItem {
  const id = availability.notificationId ?? getEmployeeAvailabilityNotificationId(availability.id, availability.visibleFromUtc, availability.publishedAtUtc);
  const closed = Boolean(availability.visibleToUtc && new Date(availability.visibleToUtc).getTime() < nowMs);
  const deadline = !closed && availability.visibleToUtc ? formatDeadline(availability.visibleToUtc) : "";
  return {
    id,
    readIds: [id],
    title: t(closed ? "Availability closed" : "Availability is open"),
    body: contextLine(availability.name, formatMonth(availability.year, availability.month)) +
      (deadline ? ` · ${t("until {0}", deadline)}` : ""),
    meta: "",
    tone: "availability",
    occurredAtUtc: availability.notificationId ? availability.notificationOccurredAtUtc
      : availability.notificationOccurredAtUtc ?? availability.visibleFromUtc ?? event?.occurredAtUtc ?? null,
    actionPath: "/availability",
    actionLabel: t("Open availability"),
  };
}

function buildSwapAvailableNotification(
  swap: ShiftSwap,
  event?: EmployeeRealtimeNotificationLike,
): EmployeeNotificationItem {
  if (swap.isManagerCreated) {
    const item = buildOpenShiftSnapshotNotification(swap);
    if (swap.refreshedAtUtc) return item;
    return {
      ...item,
      readIds: uniqueIds([...item.readIds, event?.id]),
      occurredAtUtc: item.occurredAtUtc,
    };
  }

  const id = getEmployeeSwapNotificationId(swap.id);
  return {
    id,
    readIds: uniqueIds([id, event?.id]),
    title: t("Shift swap available"),
    body: swapContext(swap),
    meta: "",
    tone: "swap",
    occurredAtUtc: swap.createdAtUtc,
    actionPath: `/swap?swapId=${swap.id}`,
    actionLabel: t("Open swap"),
  };
}

function buildAcceptedOwnSwapNotification(
  swap: ShiftSwap,
  event?: EmployeeRealtimeNotificationLike,
): EmployeeNotificationItem {
  const id = getEmployeeSwapAcceptedNotificationId(swap.id);
  return {
    id,
    readIds: uniqueIds([id, event?.id]),
    title: t("Shift accepted"),
    body: swapContext(swap),
    meta: "",
    tone: "swap",
    occurredAtUtc: swap.acceptedAtUtc ?? swap.createdAtUtc,
    actionPath: `/swap?swapId=${swap.id}`,
    actionLabel: t("View swap"),
  };
}

function buildRejectedOwnSwapNotification(swap: ShiftSwap): EmployeeNotificationItem {
  const id = getEmployeeSwapRejectedNotificationId(swap.id);
  return {
    id,
    readIds: [id],
    title: t("Offer rejected"),
    body: t("Your private swap offer was rejected by {0}.", swap.targetEmployeeName || t("Unknown employee")),
    meta: [swapContext(swap), swap.shopName].filter(Boolean).join(" · "),
    tone: "swap",
    occurredAtUtc: swap.rejectedAtUtc,
    actionPath: `/swap?swapId=${swap.id}`,
    actionLabel: t("View swap offer"),
  };
}

const swapOverdueDeadlineFormatter = new Intl.DateTimeFormat("pl-PL", {
  timeZone: "Europe/Warsaw", day: "2-digit", month: "2-digit", year: "numeric",
  hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

function buildOverdueOwnSwapNotification(swap: ShiftSwap, now: number): EmployeeNotificationItem | null {
  if (swap.isManagerCreated || swap.visibility !== "public" || !swap.isCreatedByCurrentEmployee ||
      !isWithinEmployeeNotificationRetention(swap.overdueNotifiedAtUtc, now)) return null;
  const deadline = Date.parse(swap.autoCancelAtUtc ?? "");
  if (swap.status === "open" && (!Number.isFinite(deadline) || Date.parse(swap.overdueAtUtc ?? "") > now)) return null;

  const id = getEmployeeSwapOverdueNotificationId(swap.id);
  const date = `${String(swap.dayOfMonth).padStart(2, "0")}.${String(swap.month).padStart(2, "0")}.${swap.year}`;
  let body: string;
  if (swap.status !== "open") {
    body = t("Your offer for {0} went overdue. You can view the closed offer in swap history.", date);
  } else if (deadline <= now) {
    body = t("Your offer for {0} is overdue. Its automatic cancellation deadline has passed.", date);
  } else {
    body = t("Your offer for {0} is overdue. It will be automatically cancelled on {1}. You can cancel it yourself before then.", date, swapOverdueDeadlineFormatter.format(deadline));
  }

  return {
    id,
    readIds: [id],
    title: t("Your offer is overdue"),
    body,
    meta: "",
    tone: "swap",
    occurredAtUtc: swap.overdueNotifiedAtUtc,
    actionPath: `/swap?swapId=${swap.id}`,
    actionLabel: t("View swap"),
  };
}

export function buildEmployeeNotificationItems(
  realtimeNotifications: EmployeeRealtimeNotificationLike[],
  swaps: ShiftSwap[],
  schedules: EmployeeSchedule[],
  availabilityGroups: EmployeeAvailabilityGroup[],
  nowMs = Date.now(),
  corrections: readonly ShiftCorrectionRequest[] = [],
  employeeId?: number | null,
) {
  const items: EmployeeNotificationItem[] = [];
  for (const correction of corrections) {
    if (correction.employeeId !== employeeId || !correction.reviewedAtUtc ||
        (correction.status !== "approved" && correction.status !== "rejected")) continue;
    const id = `correction-${correction.status}:${correction.id}`;
    const from = correction.requestedFromTime ?? correction.originalFromTime;
    const to = correction.requestedToTime ?? correction.originalToTime;
    const period = correction.requestType === "removeShift" ? t("Day off") : from && to ? `${from}–${to}` : undefined;
    items.push({
      id, readIds: [id], tone: "schedule", occurredAtUtc: correction.reviewedAtUtc,
      title: t(correction.status === "approved" ? "Correction approved" : "Correction rejected"),
      body: shiftContext(correction.scheduleName, correction.year, correction.month, correction.dayOfMonth, period),
      meta: "", actionPath: "/schedule", actionLabel: t("Open schedule"),
    });
  }
  const latestOpenSwapByScheduleId = new Map<number, ShiftSwap>();

  swaps.forEach(swap => {
    if (swap.status !== "open") {
      return;
    }

    const current = latestOpenSwapByScheduleId.get(swap.scheduleId);
    if (!current || getNotificationSortValue({ occurredAtUtc: swap.refreshedAtUtc ?? swap.createdAtUtc }) >
      getNotificationSortValue({ occurredAtUtc: current.refreshedAtUtc ?? current.createdAtUtc })) {
      latestOpenSwapByScheduleId.set(swap.scheduleId, swap);
    }
  });

  schedules.forEach(schedule => {
    items.push(buildScheduleNotification(schedule, findSchedulePublicationEvent(realtimeNotifications, schedule.id)));
  });

  availabilityGroups.forEach(availability => {
    if (availability.visibleFromUtc && new Date(availability.visibleFromUtc).getTime() > nowMs) return;
    const publication = buildAvailabilityNotification(
      availability,
      findAvailabilityPublicationEvent(realtimeNotifications, availability.id),
      nowMs,
    );
    items.push(publication);

    // The API and push worker use the same employee-specific schedule. The existing
    // inbox clock advances stages even if this availability query is still cached.
    if (availability.isAutomatic || availability.employeeLastModifiedAtUtc ||
        !availability.visibleToUtc || !(nowMs < Date.parse(availability.visibleToUtc))) return;
    const reminder = availability.reminders?.find(stage =>
      Date.parse(stage.occurredAtUtc) <= nowMs && nowMs < Date.parse(stage.expiresAtUtc));
    if (reminder) {
      items.push({
        ...publication,
        id: reminder.notificationId,
        readIds: [reminder.notificationId],
        title: t("Availability reminder · {0}h", reminder.hours),
        occurredAtUtc: reminder.occurredAtUtc,
        expiresAtUtc: reminder.expiresAtUtc,
      });
    }
  });

  swaps.forEach(swap => {
    if (swap.status === "rejected" && swap.isCreatedByCurrentEmployee && swap.visibility === "private" &&
        !swap.isManagerCreated && isWithinEmployeeNotificationRetention(swap.rejectedAtUtc, nowMs)) {
      items.push(buildRejectedOwnSwapNotification(swap));
    }
    const overdue = buildOverdueOwnSwapNotification(swap, nowMs);
    if (overdue) items.push(overdue);
    if (
      swap.status === "open" &&
      !swap.isCreatedByCurrentEmployee &&
      (!swap.refreshedAtUtc || !swap.isAwaitingManagerApproval) &&
      isWithinEmployeeNotificationRetention(swap.refreshedAtUtc ?? swap.createdAtUtc, nowMs)
    ) {
      items.push(buildSwapAvailableNotification(
        swap,
        findSwapEvent(
          realtimeNotifications,
          swap,
          ["employee-swap-created", "manager-manual-shift-offer-created"],
          latestOpenSwapByScheduleId.get(swap.scheduleId)?.id === swap.id,
        ),
      ));
    }

    if (
      swap.status === "accepted" &&
      swap.isCreatedByCurrentEmployee &&
      isWithinEmployeeNotificationRetention(swap.acceptedAtUtc, nowMs)
    ) {
      items.push(buildAcceptedOwnSwapNotification(
        swap,
        findSwapEvent(realtimeNotifications, swap, ["employee-swap-accepted"]),
      ));
    }
  });

  return [...new Map(items.map(item => [item.id, item])).values()]
    .filter(item => isWithinEmployeeNotificationRetention(item.occurredAtUtc, nowMs) && getNotificationSortValue(item) <= nowMs)
    .sort((left, right) => getNotificationSortValue(right) - getNotificationSortValue(left) || (left.id < right.id ? -1 : left.id > right.id ? 1 : 0))
    .slice(0, 80);
}

export function getUnreadEmployeeNotificationTargets(
  notifications: EmployeeRealtimeNotificationLike[],
  swaps: ShiftSwap[],
  schedules: EmployeeSchedule[],
  availabilityGroups: EmployeeAvailabilityGroup[],
  readNotificationIds: Set<string>,
  nowMs = Date.now(),
): Record<EmployeeNavNotificationTarget, boolean> {
  const unreadItems = buildEmployeeNotificationItems(
    notifications,
    swaps,
    schedules,
    availabilityGroups,
    nowMs,
  ).filter(item => !isEmployeeNotificationRead(item, readNotificationIds));

  return {
    alerts: unreadItems.length > 0,
    availability: unreadItems.some(item => item.tone === "availability"),
    schedule: unreadItems.some(item => item.tone === "schedule"),
    swap: unreadItems.some(item => item.tone === "swap"),
  };
}
