import { useLanguageRevision } from "@shared/i18n/useLanguageRevision";
import { dateTimeFormat, t } from "@shared/i18n";
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Employee } from "@entities/employees";
import type { ShiftSwap } from "@entities/shift-swaps";
import { IosButton } from "@shared/ui/components/IosButton";
import { SearchableSelect, type SearchableSelectOption } from "@shared/ui/components/SearchableSelect";
import { CheckIcon, ChevronRightIcon, ClockIcon, CloseIcon, InformationIcon, ShareIcon, SwapHistoryIcon } from "@shared/ui/icons";
import { CardSection } from "@shared/ui/sections/CardSection";
import activity from "./ContainerGraphActivity.module.css";
import styles from "./ContainerGraphManualColumnsCard.module.css";
import detail from "./ContainerGraphScheduleActivityDialog.module.css";
import { ActivityDateLocation, ActivityDetailHeading, ActivityPeriod, ActivitySurface } from "./ScheduleActivityDetail";
import { activityDate, activityPeriodMinutes, getManualShiftOptions, type ManualColumnShiftOption, type ManualColumnSummary } from "./scheduleActivityRows";

export type ManualColumnShiftPublicationInput = {
  manualColumnId: number;
  dayOfMonth: number;
  fromTime: string;
  toTime: string;
  targetEmployeeId?: number | null;
  allowPartialAcceptance: boolean;
};

export type PendingManualColumnShiftPublication = ManualColumnShiftPublicationInput & {
  clientId: string;
};

type ContainerGraphManualColumnsCardProps = {
  highlightColor?: string;
  highlightSettingDisabled?: boolean;
  onOpenHighlightColorPicker?: () => void;
  columns: ManualColumnSummary[];
  allowSwap?: boolean;
  isSchedulePublished?: boolean;
  year: number;
  month: number;
  employees: Employee[];
  isPublishingShift?: boolean;
  isCancellingPublishedShift?: boolean;
  refreshingPublishedShiftId?: number | null;
  refreshedPublishedShiftId?: number | null;
  publishError?: string | null;
  publishedShifts?: ShiftSwap[];
  pendingPublishedShifts?: PendingManualColumnShiftPublication[];
  headerRightSlot?: ReactNode;
  activitySelection?: { row: ManualActivitySelection | null; timestamp?: number | null; location: string; actionsUnavailable?: boolean; requiresSave?: boolean };
  onPublishShift: (input: ManualColumnShiftPublicationInput) => void;
  onCancelPublishedShift?: (shiftId: number) => void;
  onRefreshPublishedShift?: (shift: ShiftSwap) => void;
  onCancelPendingPublishedShift?: (clientId: string) => void;
};

const dayFormatter = dateTimeFormat("en-GB", { day: "2-digit", month: "short", timeZone: "UTC" });

function formatDay(year: number, month: number, dayOfMonth: number) {
  return dayFormatter.format(new Date(Date.UTC(year, month - 1, dayOfMonth)));
}

function getEmployeeLabel(employee: Employee) {
  const fullName = `${employee.firstName} ${employee.lastName}`.trim();
  return fullName || t("Employee #{0}", employee.id);
}

type ManualActivitySelection =
  | { kind: "available"; item: ManualColumnShiftOption }
  | { kind: "offer"; item: ShiftSwap }
  | { kind: "publish"; item: PendingManualColumnShiftPublication };

export type ScheduleActivityManualProps = Omit<ContainerGraphManualColumnsCardProps,
  "highlightColor" | "highlightSettingDisabled" | "onOpenHighlightColorPicker" | "headerRightSlot" | "activitySelection">;

function manualOfferRefreshState(shift: ShiftSwap) {
  if (shift.isFinished) return "finished";
  // Older log records may omit eligibility. The refresh endpoint validates the offer and its revision.
  return shift.manualOfferRefreshStatus ?? ((shift.refreshedAtUtc ?? shift.createdAtUtc) ? "available" : "unavailable");
}

export function ContainerGraphManualColumnsCard({
  highlightColor, highlightSettingDisabled, onOpenHighlightColorPicker,
  columns, allowSwap = true, isSchedulePublished = true, year, month, employees,
    isPublishingShift = false, isCancellingPublishedShift = false, refreshingPublishedShiftId = null, refreshedPublishedShiftId = null, publishError = null,
  publishedShifts = [], pendingPublishedShifts = [], headerRightSlot, activitySelection,
    onPublishShift, onCancelPublishedShift, onRefreshPublishedShift, onCancelPendingPublishedShift,
}: ContainerGraphManualColumnsCardProps) {
  useLanguageRevision();
  const openOffers = publishedShifts.filter(shift => shift.isManagerCreated && shift.status === "open" && shift.manualColumnId != null);
  const options = activitySelection ? [] : getManualShiftOptions(columns, year, month, openOffers, pendingPublishedShifts);
  const [selectedId, setSelectedId] = useState("");
  const [allowPartialAcceptance, setAllowPartialAcceptance] = useState(false);
  const [targetMode, setTargetMode] = useState<"public" | "private">("public");
  const [targetEmployeeId, setTargetEmployeeId] = useState<number | null>(null);
  const [offeredExpanded, setOfferedExpanded] = useState(false);
  const previousPendingIds = useRef(new Set(pendingPublishedShifts.map(shift => shift.clientId)));
  useEffect(() => {
    if (pendingPublishedShifts.some(shift => !previousPendingIds.current.has(shift.clientId))) setOfferedExpanded(true);
    previousPendingIds.current = new Set(pendingPublishedShifts.map(shift => shift.clientId));
  }, [pendingPublishedShifts]);
  const activeRow = activitySelection?.row;
  const selected = activitySelection ? (activeRow?.kind === "available" ? activeRow.item : null)
    : options.find(option => option.id === selectedId) ?? options[0] ?? null;
  const sortedEmployees = [...employees].sort((a, b) => getEmployeeLabel(a).localeCompare(getEmployeeLabel(b)));
  const employeeNameById = new Map(employees.map(employee => [employee.id, getEmployeeLabel(employee)]));
  const employeeOptions: SearchableSelectOption[] = sortedEmployees.map(employee => ({
    value: String(employee.id), label: getEmployeeLabel(employee), keywords: `${employee.firstName} ${employee.lastName} ${employee.email ?? ""}`,
  }));
  const selectedEmployeeId = sortedEmployees.some(employee => employee.id === targetEmployeeId) ? targetEmployeeId : null;
  const canPublish = allowSwap && isSchedulePublished && !isPublishingShift && selected !== null &&
    !activitySelection?.actionsUnavailable && !activitySelection?.requiresSave &&
    (targetMode === "public" || selectedEmployeeId !== null);
  const publishClick = useRef(false);
  const form = <>
    {!allowSwap ? <p className={styles.notice}>{t("Swaps are not allowed for this schedule. Enable Allow swap in Publication first.")}</p> : null}
    {!isSchedulePublished ? <p className={styles.notice}>{t("Publish the schedule first.")}</p> : null}
    {activitySelection?.requiresSave && <p className={styles.notice}>{t("Save this schedule before adding manual shifts to swap.")}</p>}
    {activitySelection && <strong>{t("Offer to")}</strong>}
    <div className={styles.segments}>
      <button type="button" aria-pressed={targetMode === "public"} onClick={() => setTargetMode("public")}>{t("Everyone")}</button>
      <button type="button" aria-pressed={targetMode === "private"} onClick={() => setTargetMode("private")}>{t("Specific employee")}</button>
    </div>
    {targetMode === "private" ? <SearchableSelect id="manual-shift-target-employee-select" value={selectedEmployeeId === null ? "" : String(selectedEmployeeId)}
      options={employeeOptions} placeholder={employeeOptions.length ? t("Select employee...") : t("No employees available")}
      dropdownTitle={t("Employee list")} searchPlaceholder={t("Search employee...")} emptyMessage={t("No employees match your search.")}
      ariaLabel={t("employee list")} onChange={value => setTargetEmployeeId(value ? Number(value) : null)} /> : null}
    {activitySelection && <strong>{t("Acceptance mode")}</strong>}
    <div className={styles.segments} role="group" aria-label={t("Acceptance mode")}>
      <button type="button" aria-pressed={!allowPartialAcceptance} onClick={() => setAllowPartialAcceptance(false)}>{t("Only the exact shift")}</button>
      <button type="button" aria-pressed={allowPartialAcceptance} onClick={() => setAllowPartialAcceptance(true)}>{t("Allow custom time")}</button>
    </div>
    <p className={styles.muted}>{t("Unclaimed time will remain available as a new offer.")}</p>
    {publishError ? <p className={styles.error} role="alert">{publishError}</p> : null}
    <IosButton className={styles.publishButton} icon={<ShareIcon size={18} />} label={isPublishingShift ? t("Publishing...") : t("Publish shift")} disabled={!canPublish} onClick={() => {
      if (!canPublish || !selected || (activitySelection && publishClick.current)) return;
      if (activitySelection) {
              publishClick.current = true;
              queueMicrotask(() => { publishClick.current = false; });
            }
            onPublishShift({ manualColumnId: selected.manualColumnId, dayOfMonth: selected.dayOfMonth,
              fromTime: selected.fromTime, toTime: selected.toTime, allowPartialAcceptance, targetEmployeeId: targetMode === "private" ? selectedEmployeeId : null });
          }} />
  </>;
  const pendingOffers = (activitySelection ? (activeRow?.kind === "publish" ? [activeRow.item] : []) : pendingPublishedShifts).map(shift => <div className={styles.offer} key={shift.clientId}>
              <span className={styles.shiftText}>{!activitySelection && <strong>{`${formatDay(year, month, shift.dayOfMonth)} · ${shift.fromTime}–${shift.toTime}`}</strong>}
                <small>{t(shift.allowPartialAcceptance ? "Allow custom time" : "Only the exact shift")} · {shift.targetEmployeeId ? t("Private") : t("Public")}{shift.targetEmployeeId ? ` · ${employeeNameById.get(shift.targetEmployeeId) ?? t("Selected employee")}` : ""}</small>
                <span className={`${activity.badge} ${activity.pending}`}><ClockIcon size={12} />{t("Pending save")}</span></span>
              <button type="button" className={styles.quietButton} aria-label={t("Remove shift on {0}", formatDay(year, month, shift.dayOfMonth))} disabled={isPublishingShift || !onCancelPendingPublishedShift} onClick={() => onCancelPendingPublishedShift?.(shift.clientId)}>{t("Remove")}</button>
            </div>);
  const publishedOffers = (activitySelection ? (activeRow?.kind === "offer" ? [activeRow.item] : []) : openOffers).map(shift => {
              const refreshStatus = manualOfferRefreshState(shift);
              const canRefresh = refreshStatus === "available";
              return <div className={styles.offer} key={shift.id}>
              <span className={styles.shiftText}>{!activitySelection && <strong>{`${formatDay(shift.year, shift.month, shift.dayOfMonth)} · ${shift.fromTime.slice(0, 5)}–${shift.toTime.slice(0, 5)}`}</strong>}
                <small>{t(shift.allowPartialAcceptance ? "Allow custom time" : "Only the exact shift")} · {shift.visibility === "private" ? t("Private") : t("Public")}{shift.targetEmployeeName ? ` · ${shift.targetEmployeeName}` : ""}</small>
                <span className={styles.offerStatuses}>
                  <span className={`${activity.badge} ${activity.success}`}><CheckIcon size={12} />{t("Published")}</span>
                  <span className={`${activity.badge} ${refreshStatus === "available" ? activity.pending : refreshStatus === "finished" ? styles.finishedBadge : activity.danger}`}>
                    {refreshStatus === "available" ? <SwapHistoryIcon size={12} /> : refreshStatus === "finished" ? <ClockIcon size={12} /> : <CloseIcon size={12} />}
                    {t(refreshStatus === "available" ? "Offered" : refreshStatus === "finished" ? "Finished" : "Unavailable")}
                  </span>
                </span></span>
                <span className={styles.offerActions}>
                <button type="button" className={styles.refreshButton} aria-label={t("Refresh shift on {0}", formatDay(shift.year, shift.month, shift.dayOfMonth))} disabled={activitySelection?.actionsUnavailable || isPublishingShift || isCancellingPublishedShift || refreshingPublishedShiftId != null || !canRefresh || !onRefreshPublishedShift} onClick={() => onRefreshPublishedShift?.(shift)}>
                  {refreshingPublishedShiftId === shift.id ? <span className={styles.spinner} aria-hidden="true" /> : <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M20 7v5h-5"/><path d="M19 12a7 7 0 1 1-2-4.95L20 12"/></svg>}
                  {refreshingPublishedShiftId === shift.id ? t("Refreshing...") : refreshedPublishedShiftId === shift.id ? t("Refreshed") : t("Refresh")}
                </button>
                <button type="button" className={styles.cancelButton} aria-label={t("Cancel shift on {0}", formatDay(shift.year, shift.month, shift.dayOfMonth))} disabled={activitySelection?.actionsUnavailable || isPublishingShift || isCancellingPublishedShift || refreshingPublishedShiftId != null || !onCancelPublishedShift} onClick={() => onCancelPublishedShift?.(shift.id)}>{isCancellingPublishedShift ? t("Cancelling...") : t("Cancel")}</button>
              </span>
              </div>;
            });

  if (activitySelection) {
    if (!activeRow) return null;
    const { item } = activeRow;
    const offer = activeRow.kind === "offer" ? activeRow.item : null;
    const offerStatus = offer && manualOfferRefreshState(offer);
    return <article className={`${detail.detailContent} ${styles.activityDetail}`}>
      <ActivityDetailHeading title={t(activeRow.kind === "available" ? "Publish shift" : "Manual shift")}
        status={offerStatus === "available" ? "offered" : offerStatus === "finished" ? "expired" : activeRow.kind === "publish" ? "pending" : undefined}
        statusLabel={offerStatus === "finished" ? t("Finished") : undefined} timestamp={offer ? activitySelection.timestamp : undefined} />
      <ActivitySurface>
        <ActivityDateLocation date={activityDate(offer?.year ?? year, offer?.month ?? month, item.dayOfMonth, true)}
          location={offer?.shopName || offer?.scheduleName || activitySelection.location} />
        <ActivityPeriod from={item.fromTime} to={item.toTime} minutes={activityPeriodMinutes(item.fromTime, item.toTime)} />
      </ActivitySurface>
      {activeRow.kind === "available" ? form : <>
        {publishError && <p className={styles.error} role="alert">{publishError}</p>}
        {pendingOffers}{publishedOffers}
      </>}
    </article>;
  }

  const offerCount = openOffers.length + pendingPublishedShifts.length;
  return (
    <CardSection className={`${activity.card} ${styles.card}`} headerClassName={activity.header}
      title={<span className={activity.title} role="heading" aria-level={3}>{t("Manual shifts")} <span className={activity.badge}>{options.length}</span></span>}
      icon={<span className={activity.sectionIcon} aria-hidden="true"><InformationIcon size={18} /></span>}
      headerRightSlot={<>
        {headerRightSlot}
        <button type="button" className={activity.iconButton} aria-label={t("Accepted manual shift highlight color")}
          title={t("Accepted manual shift highlight color")} disabled={highlightSettingDisabled} onClick={onOpenHighlightColorPicker}>
          <span className={activity.swatch} style={{ backgroundColor: highlightColor }} aria-hidden="true" />
        </button>
      </>}>
      <div className={`${activity.stack} ${styles.layout}`}>
        <p className={styles.muted}>{t("Select a shift and publish it for employees to claim.")}</p>
        <section className={styles.panel}>
          <div className={styles.heading}><span>{t("Available shifts")} <span className={styles.badge}>{options.length}</span></span></div>
          {options.length === 0 ? <p className={activity.state}>{t("No available shifts. Enter a time range in the matrix.")}</p> : (
            <div className={styles.shiftList} role="region" aria-label={t("Available shifts")} tabIndex={0}>{options.map(option => (
              <button type="button" key={option.id} className={styles.shift} aria-pressed={selected?.id === option.id} onClick={() => setSelectedId(option.id)}>
                <span aria-hidden="true" className={styles.indicator} />
                <span className={styles.shiftText}><strong>{`${formatDay(year, month, option.dayOfMonth)} · ${option.fromTime}–${option.toTime}`}</strong><small>{option.columnLabel}{option.combined ? ` · ${t("Combined coverage")}` : ""}</small></span>
                <ChevronRightIcon size={14} className={styles.rowChevron} />
              </button>
            ))}</div>
          )}
          {form}
        </section>
        <section className={styles.offeredPanel} aria-label={t("Offered")}>
          <button type="button" className={styles.offeredToggle} aria-expanded={offeredExpanded} onClick={() => setOfferedExpanded(value => !value)}><span className={`${activity.badge} ${activity.pending}`}><SwapHistoryIcon size={17} />{t("Offered")} ({offerCount})</span><ChevronRightIcon size={16} className={styles.offeredChevron} /></button>
          {offeredExpanded ? <div className={styles.list}>
            {offerCount === 0 ? <p className={activity.state}>{t("No offered shifts.")}</p> : null}
            {pendingOffers}
            {publishedOffers}
          </div> : null}
        </section>
      </div>
    </CardSection>
  );
}
