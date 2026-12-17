import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { useQuery } from "@tanstack/react-query";
import type { EmployeeSchedule } from "@entities/employee-schedule";
import { employeeScheduleApi } from "@entities/employee-schedule/api/employeeScheduleApi";
import type { ShiftSwap, ShiftSwapScheduleSnapshot } from "@entities/shift-swaps";
import { queryKeys } from "@shared/api/queryKeys";
import { dateTimeFormat, translateServerMessage, t } from "@shared/i18n";
import { parseFlexibleTimeRangeList } from "@shared/lib/timeRange";
import { ErrorBanner } from "@shared/ui/components/ErrorBanner";
import { CloseIcon, EmployeeIcon, EyeIcon, InfoIcon, NoteIcon, ShopIcon, SwapOffersIcon } from "@shared/ui/icons";
import { SwapScrollRegion } from "./SwapScrollRegion";
import { useSwapModalEnvironment } from "./useSwapModalEnvironment";
import { swapMinutes, swapTime, type SwapPeriod } from "./SwapShiftPickerDialog";
import { reviewShiftDate, type ReviewShift } from "../model/swapReview";
import { SwapReviewSections, type SwapReviewDay, type SwapReviewParty } from "./SwapCreateWizard";
import reviewStyles from "./SwapCreateWizard.module.css";
import styles from "./SwapOfferDetailsDialog.module.css";

const rejectionTime = dateTimeFormat("en-GB", { dateStyle: "medium", timeStyle: "short", timeZone: "Europe/Warsaw" });

export function SwapOfferDetailsDialog({ swap, currentEmployeeId, currentEmployeeName = "", schedules = [], busy, error, onClose, onAccept, onCancel, onReject, confirmation, returnFocusRef }: {
  swap: ShiftSwap; currentEmployeeId: number | null; currentEmployeeName?: string; schedules?: EmployeeSchedule[]; busy: boolean; error?: string | null;
  onClose: () => void; onAccept: (swap: ShiftSwap, claimedPeriod?: SwapPeriod) => void; onCancel: (swap: ShiftSwap) => void;
  onReject?: (swap: ShiftSwap) => void; confirmation?: ReactNode;
  returnFocusRef?: RefObject<HTMLElement | null>;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const headingId = useId();
  const confirmationRef = useRef<HTMLDivElement>(null);
  const rejectButtonRef = useRef<HTMLButtonElement>(null);
  const confirming = Boolean(confirmation);
  useEffect(() => {
    if (!confirming) return;
    confirmationRef.current?.querySelector("button")?.focus({ preventScroll: true });
    const button = rejectButtonRef.current;
    return () => { if (button?.isConnected) button.focus({ preventScroll: true }); };
  }, [confirming]);
  useSwapModalEnvironment(dialogRef, returnFocusRef);
  const exchange = swap.requestKind === "exchange";
  const flexible = !exchange && swap.allowPartialAcceptance;
  const windows = swap.eligibleClaimWindows ?? [];
  const fullAllowed = swap.canAcceptFull ?? swap.canAccept;
  const [custom, setCustom] = useState(Boolean(flexible && !fullAllowed));
  const [period, setPeriod] = useState<SwapPeriod>(flexible && !fullAllowed && windows[0] ? windows[0] : { fromTime: swap.fromTime, toTime: swap.toTime });
  const allowed = (value: SwapPeriod) => /^([01]\d|2[0-3]):[0-5]\d$/.test(value.fromTime) && /^([01]\d|2[0-3]):[0-5]\d$/.test(value.toTime) &&
    value.fromTime < value.toTime && windows.some(window => value.fromTime >= window.fromTime && value.toTime <= window.toTime);
  const held = swap.isAwaitingManagerApproval || swap.approvalPendingForCurrentEmployee;
  const valid = !flexible || (custom ? allowed(period) : fullAllowed);
  const selectedWindow = windows.find(window => period.fromTime >= window.fromTime && period.toTime <= window.toTime);
  const creator = swap.isCreatedByCurrentEmployee || (currentEmployeeId !== null && currentEmployeeId === swap.fromEmployeeId);
  const recipient = !creator && currentEmployeeId !== null && (currentEmployeeId === swap.targetEmployeeId ||
    currentEmployeeId === swap.acceptedByEmployeeId || (!exchange && swap.status === "open" && swap.visibility === "public"));
  const giver = swap.isManagerCreated ? swap.manualColumnName || t("Open shift") : swap.fromEmployeeName;
  const target = swap.targetEmployeeName || t(swap.visibility === "public" && swap.targetEmployeeId == null ? "Everyone" : "Not available");
  const unavailable = swap.acceptanceUnavailableReason || (creator ? "This is your own swap offer." :
    swap.isScheduleLocked ? "Schedule is locked while a manager is editing it." : "Not available");
  const status = swap.status === "open" ? t(held ? "Awaiting manager approval" : "Open offer") : t(swap.status === "accepted" ? "Accepted" : swap.status === "rejected" ? "Rejected swap" : "Cancelled");
  const open = swap.status === "open";
  const showAccept = open && !creator && !held && swap.canAccept &&
    (!swap.requiresManagerApproval || swap.canRequestManagerApproval === true);
  const canReject = open && recipient && swap.visibility === "private" && swap.canReject && !swap.isManagerCreated;
  const canCancel = open && swap.canCancel;
  const rejectedAt = swap.rejectedAtUtc ? Date.parse(swap.rejectedAtUtc) : NaN;
  const metadata = (
    <dl className={styles.metadata}>
      {([[t("Request type"), t(exchange ? "Swap shifts" : "Give shift"), SwapOffersIcon], [t("From"), giver || t("Not available"), EmployeeIcon],
        [t("Target"), target, EmployeeIcon], [t("Location"), swap.shopName || swap.containerName || t("Not available"), ShopIcon],
        [t("Visibility"), t(swap.visibility === "private" ? "Private" : "Public"), EyeIcon], [t("Status"), status, NoteIcon],
        ...(swap.acceptedByEmployeeName ? [[t("Accepted by"), swap.acceptedByEmployeeName, EmployeeIcon] as const] : []),
        ...(swap.status === "rejected" && swap.targetEmployeeName ? [[t("Rejected by"), swap.targetEmployeeName, EmployeeIcon] as const] : []),
        ...(Number.isFinite(rejectedAt) ? [[t("Rejected at"), rejectionTime.format(rejectedAt), NoteIcon] as const] : [])] as const).map(([label, value, Icon]) =>
        <div key={label}><dt><Icon size={17} className={Icon === ShopIcon ? styles.shopIcon : undefined} /><span>{label}</span></dt><dd>{value}</dd></div>)}
    </dl>
  );
  return createPortal(<dialog ref={dialogRef} className={styles.dialog} aria-labelledby={headingId}
    onCancel={event => { event.preventDefault(); if (!busy && !confirming) onClose(); }}
    onClick={event => { if (event.target === event.currentTarget && !busy && !confirming) onClose(); }}>
    <div className={styles.shell} inert={confirming}>
      <header className={styles.header}><h2 id={headingId}>{t("Offer details")}</h2>
        <button type="button" disabled={busy} aria-label={t("Close")} onClick={onClose}><CloseIcon size={20} /></button></header>
      <SwapScrollRegion layout="independent" className={styles.body} tabIndex={0} role="region" aria-label={t("Review details")}>
        {metadata}
        {error && <ErrorBanner dismissible={false}>{error}</ErrorBanner>}
        <OfferReview swap={swap} schedules={schedules} employeeId={currentEmployeeId} employeeName={currentEmployeeName}
          giver={giver} target={target} creator={creator} recipient={recipient}
          claimed={showAccept && flexible && custom && allowed(period) ? period : undefined} />
        {flexible && swap.status === "open" && <p className={styles.info}><InfoIcon size={20} />{t("Allow custom time")}</p>}
        {showAccept && flexible && <section className={styles.claim} aria-label={t("Claim period")}>
          {!fullAllowed && <p>{t("You already work during part of this shift; you can claim {0}.", windows.map(window => `${window.fromTime}–${window.toTime}`).join(", "))}</p>}
          <div className={styles.claimModes}>
            {fullAllowed && <button type="button" aria-pressed={!custom} onClick={() => setCustom(false)}>{t("Full shift")}</button>}
            <button type="button" aria-pressed={custom} onClick={() => { setCustom(true); if (!allowed(period) && windows[0]) setPeriod(windows[0]); }}>{t("Custom period")}</button>
          </div>
          {custom && <>
            <output className={styles.selectedPeriod} aria-label={t("Claim period")}>{period.fromTime}–{period.toTime}</output>
            {windows.length > 1 && <div className={styles.claimWindows} role="group" aria-label={t("Available claim windows")}>
              {windows.map(window => <button type="button" key={`${window.fromTime}:${window.toTime}`} aria-pressed={selectedWindow === window} onClick={() => setPeriod(window)}>{window.fromTime}–{window.toTime}</button>)}
            </div>}
            <div className={styles.timeControls}>
              <div className={styles.timeCards}>
              {(["fromTime", "toTime"] as const).map(edge => <div className={styles.timeCard} key={edge}>
                <label htmlFor={`${headingId}-${edge}`}>{t(edge === "fromTime" ? "From" : "To")}</label>
                <div className={styles.timeValue}>
                  <input id={`${headingId}-${edge}`} type="time" step={900} min={selectedWindow?.fromTime} max={selectedWindow?.toTime} value={period[edge]} onChange={event => setPeriod({ ...period, [edge]: event.target.value })} />
                  <ClockIcon />
                </div>
                <div className={styles.timeButtons}>
                  <button type="button" aria-label={t("Decrease {0}", t(edge === "fromTime" ? "From" : "To"))} disabled={!allowed({ ...period, [edge]: swapTime(swapMinutes(period[edge]) - 15) })} onClick={() => setPeriod({ ...period, [edge]: swapTime(swapMinutes(period[edge]) - 15) })}>−</button>
                  <span aria-hidden="true" />
                  <button type="button" aria-label={t("Increase {0}", t(edge === "fromTime" ? "From" : "To"))} disabled={!allowed({ ...period, [edge]: swapTime(swapMinutes(period[edge]) + 15) })} onClick={() => setPeriod({ ...period, [edge]: swapTime(swapMinutes(period[edge]) + 15) })}>+</button>
                </div>
              </div>)}
              </div>
              <p className={styles.helper}>{t("Unclaimed time will remain available as a new offer.")}</p>
            </div>
            {!allowed(period) && <p role="alert">{t("Choose one continuous period inside an available claim window.")}</p>}
          </>}
        </section>}
        {swap.status === "open" && !swap.canAccept && <p className={styles.info}>{translateServerMessage(unavailable)}</p>}
        {held ? <p role="status">{t(swap.approvalPendingForCurrentEmployee ? "Awaiting manager approval" : "This offer is awaiting manager approval.")}</p> : null}
        {held || swap.requiresManagerApproval ? <p>{t("This offer is unavailable to others while manager approval is pending.")}</p> : null}
      </SwapScrollRegion>
      {(!open || showAccept || canReject || canCancel) && <footer className={[styles.footer, canReject && showAccept && styles.privateActions].filter(Boolean).join(" ")}>
        {open ? <>
          {canReject && <button type="button" className={styles.reject} ref={rejectButtonRef}
            disabled={busy} onClick={() => onReject?.(swap)}><CloseIcon size={18} />{t("Reject")}</button>}
          {showAccept && <button type="button" className={styles.primary} aria-busy={busy} disabled={!valid || busy} onClick={() => onAccept(swap, flexible && custom ? period : undefined)}>{t(swap.requiresManagerApproval ? "Request manager approval" : "Accept shift")}<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M4 12h16m-6-6 6 6-6 6" /></svg></button>}
          {canCancel && <button type="button" disabled={busy} onClick={() => onCancel(swap)}>{t("Cancel offer")}</button>}
        </> : <span>{status}</span>}
      </footer>}
    </div>
    {confirming && <div ref={confirmationRef} onKeyDown={event => {
      if (event.key === "Escape") event.preventDefault();
    }}>{confirmation}</div>}
  </dialog>, document.body);
}

function OfferReview({ swap, schedules, employeeId, employeeName, giver, target, creator, recipient, claimed }: {
  swap: ShiftSwap; schedules: EmployeeSchedule[]; employeeId: number | null;
  employeeName: string; giver: string; target: string; creator: boolean; recipient: boolean; claimed?: SwapPeriod;
}) {
  const open = swap.status === "open";
  const accepted = swap.status === "accepted";
  const sourceSchedule = useOfferSchedule(open ? swap.scheduleId : null, schedules);
  const returnSchedule = useOfferSchedule(open && swap.requestKind === "exchange" ? swap.returnScheduleId : null, schedules);
  const comparisonSchedules = schedules.filter(schedule => schedule.publicationStatus === "public");
  for (const schedule of [sourceSchedule, returnSchedule]) {
    if (schedule?.publicationStatus === "public" && !comparisonSchedules.some(item => item.id === schedule.id)) comparisonSchedules.push(schedule);
  }
  const sourcePeriod = claimed ?? swap;
  const source: ReviewShift = {
    scheduleId: swap.scheduleId, scheduleName: swap.scheduleName, shopName: swap.shopName || swap.containerName,
    year: swap.year, month: swap.month, dayOfMonth: swap.dayOfMonth,
    fromTime: sourcePeriod.fromTime, toTime: sourcePeriod.toTime,
    durationMinutes: durationMinutes(sourcePeriod.fromTime, sourcePeriod.toTime) ?? (!claimed && !accepted && Number.isFinite(swap.shiftHours) ? swap.shiftHours * 60 : null),
  };
  const returned: ReviewShift | null = swap.requestKind === "exchange" ? {
    scheduleId: swap.returnScheduleId ?? 0, scheduleName: swap.returnScheduleName ?? "", shopName: swap.returnShopName ?? "",
    year: swap.returnYear ?? 0, month: swap.returnMonth ?? 0, dayOfMonth: swap.returnDayOfMonth ?? 0,
    fromTime: swap.returnFromTime ?? "", toTime: swap.returnToTime ?? "",
    durationMinutes: swap.returnShiftHours == null ? durationMinutes(swap.returnFromTime, swap.returnToTime) : swap.returnShiftHours * 60,
  } : null;
  const archived = [
    { shift: source, before: swap.beforeSnapshot, after: swap.afterSnapshot },
    ...(returned ? [{ shift: returned, before: swap.returnBeforeSnapshot, after: swap.returnAfterSnapshot }] : []),
  ];
  const sourceId = swap.fromEmployeeId ?? (accepted && swap.isManagerCreated ? -(swap.manualColumnId || 1) : null);
  const recipientId = accepted ? swap.acceptedByEmployeeId ?? swap.targetEmployeeId ?? null
    : swap.targetEmployeeId ?? (recipient ? employeeId : null);
  const isCurrentRecipient = recipient && recipientId !== null && recipientId === employeeId;
  const recordedRecipient = accepted ? swap.acceptedByEmployeeName ||
    archived.flatMap(({ before, after }) => [...(before?.rows ?? []), ...(after?.rows ?? [])])
      .find(row => row.employeeId === recipientId)?.employeeName : null;
  const recipientName = recordedRecipient ||
    (isCurrentRecipient ? employeeName : "") ||
    (recipientId === swap.targetEmployeeId ? swap.targetEmployeeName : "") ||
    (recipientId === null && !accepted ? target : t("Not available"));
  const from: SwapReviewParty = {
    id: sourceId, name: (creator ? employeeName : "") || giver || t("Not available"), give: source, receive: returned,
    custom: open && isCurrentRecipient ? Boolean(claimed) : undefined,
    isCurrent: creator, label: t(creator ? "Your shift (you give)" : isCurrentRecipient ? "Employee shift (they give)" : "Offered shift"),
  };
  const to: SwapReviewParty = {
    id: recipientId, name: recipientName, give: returned, receive: source, receivedCustom: from.custom,
    isCurrent: isCurrentRecipient, label: t(isCurrentRecipient ? "Shift you receive" : "Recipient"),
  };
  const parties = isCurrentRecipient ? [to, from] : [from, to];
  const transfers = archived.map(({ shift }) => shift);
  const dates = [...new Set(transfers.map(reviewShiftDate).filter(date => date !== null))].sort();
  const dailyChanges = parties.map(party => open || accepted ? dates.map(date => accepted
    ? projectHistoricalDay(archived, party, date)
    : projectOpenDay(comparisonSchedules, transfers, party, date,
      party === from ? swap.scheduleSlotId : swap.returnScheduleSlotId)) : []);
  const initials = parties[1].id !== null ? parties[1].name.trim().split(/\s+/).slice(0, 2).map(word => Array.from(word)[0]).join("") : "";
  return <div className={`${styles.review} ${reviewStyles.reviewLayout}`}>
    <SwapReviewSections parties={parties} initials={initials} dailyChanges={dailyChanges} historical={!open} />
  </div>;
}

function useOfferSchedule(scheduleId: number | null | undefined, schedules: EmployeeSchedule[]) {
  return useQuery({
    queryKey: queryKeys.employeeSchedules.publicDetail(scheduleId ?? 0),
    queryFn: ({ signal }) => employeeScheduleApi.getPublic(scheduleId!, signal),
    enabled: Boolean(scheduleId && !schedules.some(schedule => schedule.id === scheduleId && schedule.publicationStatus === "public")),
  }).data;
}

function projectOpenDay(
  schedules: EmployeeSchedule[], transfers: ReviewShift[], party: SwapReviewParty, date: string, outgoingSlotId?: number | null,
): SwapReviewDay {
  const [year, month, dayOfMonth] = date.split("-").map(Number);
  const unavailable = { employeeId: party.id, date, before: null, after: null };
  if (party.id === null || transfers.some(shift => !reviewShiftDate(shift))) return unavailable;
  const affected = transfers.filter(shift => reviewShiftDate(shift) === date);
  const published = schedules.filter(schedule => schedule.publicationStatus === "public" && schedule.year === year && schedule.month === month);
  const outgoing = party.give && reviewShiftDate(party.give) === date ? party.give : null;
  const incoming = party.receive && reviewShiftDate(party.receive) === date ? party.receive : null;
  const assigned = published.flatMap(schedule => schedule.slots
    .filter(slot => party.id !== null && slot.employeeId === party.id && slot.dayOfMonth === dayOfMonth && slot.status === "ASSIGNED")
    .map(slot => ({ slot, interval: {
      scheduleId: schedule.id, scheduleName: schedule.name, shopName: schedule.shopName,
      fromTime: slot.fromTime, toTime: slot.toTime, kind: "unchanged" as const,
    } })));
  const matchesOutgoing = ({ slot, interval }: typeof assigned[number]) => outgoing && slot.id === outgoingSlotId &&
    interval.scheduleId === outgoing.scheduleId && interval.fromTime <= outgoing.fromTime && interval.toTime >= outgoing.toTime;
  const known = affected.every(shift => durationMinutes(shift.fromTime, shift.toTime) !== null &&
    published.some(schedule => schedule.id === shift.scheduleId)) &&
    published.some(schedule => affected.some(shift => shift.scheduleId === schedule.id) &&
    schedule.employees?.some(employee => employee.employeeId === party.id)) &&
    !published.some(schedule => schedule.relatedScheduleAssignments?.some(assignment =>
      assignment.employeeId === party.id && assignment.dayOfMonth === dayOfMonth &&
      !published.some(other => other.id === assignment.scheduleId))) &&
    (!outgoing || assigned.some(matchesOutgoing));
  if (!known) return unavailable;
  const before = assigned.map(({ interval }) => interval);
  const after = assigned.flatMap<NonNullable<SwapReviewDay["after"]>[number]>(({ slot, interval }) => {
    if (!outgoing || !matchesOutgoing({ slot, interval })) return [interval];
    const remaining: NonNullable<SwapReviewDay["after"]> = [];
    if (interval.fromTime < outgoing.fromTime) remaining.push({ ...interval, toTime: outgoing.fromTime, kind: "changed" });
    if (interval.toTime > outgoing.toTime) remaining.push({ ...interval, fromTime: outgoing.toTime, kind: "changed" });
    return remaining;
  });
  if (incoming) {
    after.push({ scheduleId: incoming.scheduleId, scheduleName: incoming.scheduleName, shopName: incoming.shopName,
      fromTime: incoming.fromTime, toTime: incoming.toTime, kind: "received" });
  }
  return { employeeId: party.id, date, before: before.sort(byTime), after: after.sort(byTime) };
}

type ArchivedSchedule = { shift: ReviewShift; before?: ShiftSwapScheduleSnapshot | null; after?: ShiftSwapScheduleSnapshot | null };

function projectHistoricalDay(schedules: ArchivedSchedule[], party: SwapReviewParty, date: string): SwapReviewDay {
  const inMonth = schedules.filter(({ shift }) => reviewShiftDate(shift)?.slice(0, 7) === date.slice(0, 7));
  const scheduleIds = [...new Set(inMonth.map(({ shift }) => shift.scheduleId))];
  const readSide = (side: "before" | "after") => {
    const intervals = scheduleIds.map(id => {
      const entries = inMonth.filter(({ shift }) => shift.scheduleId === id);
      const row = entries.flatMap(entry => entry[side]?.rows ?? []).find(row => row.employeeId === party.id);
      if (!row) return null;
      const ranges = parseFlexibleTimeRangeList(row.dayValues[Number(date.slice(-2))] ?? "");
      const { scheduleId, scheduleName, shopName } = entries[0].shift;
      return ranges?.map(({ from, to }) => ({
        scheduleId, scheduleName: scheduleName || t("Not available"), shopName, fromTime: from, toTime: to, kind: "unchanged" as const,
      })) ?? null;
    });
    const available = intervals.filter(interval => interval !== null);
    return { intervals: available.length ? available.flat().sort(byTime) : null, incomplete: available.length !== intervals.length };
  };
  const before = readSide("before");
  const after = readSide("after");
  return { employeeId: party.id, date, before: before.intervals, after: after.intervals,
    beforeIncomplete: before.incomplete, afterIncomplete: after.incomplete };
}

function byTime(a: SwapPeriod, b: SwapPeriod) {
  return a.fromTime.localeCompare(b.fromTime) || a.toTime.localeCompare(b.toTime);
}

function ClockIcon() {
  return <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 6v6l4 2" /></svg>;
}

function durationMinutes(from?: string | null, to?: string | null): number | null {
  if (!from || !to || !/^([01]\d|2[0-3]):[0-5]\d$/.test(from) || !/^([01]\d|2[0-3]):[0-5]\d$/.test(to)) return null;
  const duration = swapMinutes(to) - swapMinutes(from);
  return duration > 0 ? duration : null;
}
