import { useId, useLayoutEffect, useRef } from "react";
import { createPortal } from "react-dom";
import type { ShiftSwap } from "@entities/shift-swaps";
import type { ShiftCorrectionRequest } from "@entities/shift-corrections";
import { activityDate } from "./scheduleActivityRows";
import { dateTimeFormat, t } from "@shared/i18n";
import { ClockIcon, DoubleCheckIcon, GroupIcon, ScheduleIcon } from "@shared/ui/icons";
import { formatHistoryDate, formatHistoryPeriod, getSwapHistoryShifts } from "./shiftSwapHistoryPresentation";
import styles from "./ContainerGraphMatrix.module.css";

const acceptanceFormat = dateTimeFormat("en-GB", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Europe/Warsaw",
});

type CellEvent = { swaps: readonly ShiftSwap[]; correction?: never } | { correction: ShiftCorrectionRequest; swaps?: never };

export function ContainerGraphCellSwapPopover({ anchor, swaps, correction, onClose, onDetails }: CellEvent & {
  anchor: HTMLButtonElement;
  onClose: () => void;
  onDetails: (id: number) => void;
}) {
  const headingId = useId();
  const ref = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const root = ref.current!;
    const panel = panelRef.current!;
    const place = () => {
      const rect = anchor.getBoundingClientRect();
      const margin = 8;
      const below = window.innerHeight - rect.bottom - 2 * margin;
      const above = rect.top - 2 * margin;
      const preferBelow = panel.scrollHeight + 2 <= below || below >= above;
      const anchorCenter = rect.left + rect.width / 2;
      const left = Math.max(margin, Math.min(anchorCenter - root.offsetWidth / 2, window.innerWidth - root.offsetWidth - margin));
      panel.style.maxHeight = `${Math.max(0, preferBelow ? below : above)}px`;
      root.dataset.side = preferBelow ? "below" : "above";
      root.style.setProperty("--swap-popover-anchor", `${Math.max(16, Math.min(anchorCenter - left, root.offsetWidth - 16))}px`);
      root.style.left = `${left}px`;
      root.style.top = `${preferBelow ? rect.bottom + margin : Math.max(margin, rect.top - margin - root.offsetHeight)}px`;
    };
    const dismissOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.contains(event.target) && !anchor.contains(event.target)) {
        if (root.contains(document.activeElement)) anchor.focus({ preventScroll: true });
        onClose();
      }
    };
    const dismissOnScroll = (event: Event) => {
      // A synchronized pane can scroll just after click without moving the trigger.
      if (event.target instanceof Node && !event.target.contains(anchor)) return;
      if (root.contains(document.activeElement)) anchor.focus({ preventScroll: true });
      onClose();
    };
    place();
    root.focus({ preventScroll: true });
    document.addEventListener("pointerdown", dismissOutside, true);
    window.addEventListener("scroll", dismissOnScroll, true);
    window.addEventListener("resize", place);
    return () => {
      document.removeEventListener("pointerdown", dismissOutside, true);
      window.removeEventListener("scroll", dismissOnScroll, true);
      window.removeEventListener("resize", place);
    };
  }, [anchor, onClose]);

  return createPortal(
    <div ref={ref} className={styles.swapPopover} role="dialog" aria-labelledby={headingId} tabIndex={-1}
      onBlur={event => {
        if (event.relatedTarget instanceof Node && !event.currentTarget.contains(event.relatedTarget) &&
          !anchor.contains(event.relatedTarget)) onClose();
      }}
      onMouseDown={event => event.stopPropagation()} onClick={event => event.stopPropagation()}
      onDoubleClick={event => event.stopPropagation()}
      onKeyDown={event => {
        event.stopPropagation();
        if (event.key === "Escape") {
          event.preventDefault();
          anchor.focus({ preventScroll: true });
          onClose();
        }
      }}>
      <div ref={panelRef} className={styles.swapPopoverPanel}>
        {correction && (
          <CorrectionSummary correction={correction} headingId={headingId} onDetails={() => {
            anchor.focus({ preventScroll: true });
            onClose();
            onDetails(correction.id);
          }} />
        )}
        {swaps?.map((swap, eventIndex) => {
          const exchange = swap.requestKind === "exchange";
          const { source, returned } = getSwapHistoryShifts(swap);
          const crossSchedule = exchange && swap.scheduleId !== swap.returnScheduleId;
          const acceptedAt = swap.acceptedAtUtc ? new Date(swap.acceptedAtUtc) : null;
          return (
            <div className={styles.swapPopoverEvent} key={swap.id}>
              <header className={styles.swapPopoverHeader}>
                {eventIndex === 0 && <span className={styles.swapPopoverIcon} aria-hidden="true" />}
                <div>
                  {eventIndex === 0 && <h2 id={headingId}>{t("Swap")}</h2>}
                  <p>{t(exchange ? "Shift exchange" : "Shift transfer")}</p>
                </div>
              </header>
              <div className={styles.swapPopoverRows}>
                <div className={`${styles.swapPopoverRow} ${styles.swapPopoverPeople}`}>
                  <GroupIcon size={17} aria-hidden="true" />
                  <span>{source.employeeName} {exchange ? "↔" : "→"} {swap.acceptedByEmployeeName || t("Unknown employee")}</span>
                </div>
                {(exchange ? [source, returned] : [source]).map((shift, index) => {
                  const schedule = shift.scheduleName?.trim();
                  const shop = shift.shopName?.trim();
                  const location = [schedule, shop?.toLocaleLowerCase() === schedule?.toLocaleLowerCase() ? null : shop]
                    .filter(Boolean).join(" · ");
                  return (
                    <div className={styles.swapPopoverRow} key={index}>
                      <ScheduleIcon size={17} aria-hidden="true" />
                      <span>{formatHistoryDate(shift)} · {formatHistoryPeriod(shift).replace("–", " – ")}
                        {crossSchedule && location && ` · ${location}`}
                      </span>
                    </div>
                  );
                })}
                <div className={styles.swapPopoverRow}>
                  <ClockIcon size={17} aria-hidden="true" />
                  <span>{t("When was accepted:")} {acceptedAt && Number.isFinite(+acceptedAt) ? acceptanceFormat.format(acceptedAt) : t("Unknown")}</span>
                </div>
              </div>
              <button type="button" className={styles.swapPopoverDetails} onClick={() => {
                anchor.focus({ preventScroll: true });
                onClose();
                onDetails(swap.id);
              }}>{t("Details")}</button>
            </div>
          );
        })}
      </div>
    </div>, document.body,
  );
}

function CorrectionSummary({ correction, headingId, onDetails }: {
  correction: ShiftCorrectionRequest; headingId: string; onDetails: () => void;
}) {
  const reviewedAt = correction.reviewedAtUtc ? new Date(correction.reviewedAtUtc) : null;
  const original = correction.requestType === "removeShift"
    ? correction.originalShifts?.map(slot => `${slot.fromTime} – ${slot.toTime}`).join(", ") || "–"
    : correction.originalFromTime && correction.originalToTime
      ? `${correction.originalFromTime} – ${correction.originalToTime}` : t("Day off");
  const approved = correction.requestedFromTime && correction.requestedToTime
    ? `${correction.requestedFromTime} – ${correction.requestedToTime}` : t("Day off");
  return (
    <div className={styles.swapPopoverEvent}>
      <header className={styles.swapPopoverHeader}>
        <span className={`${styles.swapPopoverIcon} ${styles.approvedPopoverIcon}`} aria-hidden="true"><DoubleCheckIcon size={28} /></span>
        <div><h2 id={headingId}>{t("Correction approved")}</h2>
          <p>{activityDate(correction.year, correction.month, correction.dayOfMonth, true)}</p></div>
      </header>
      <div className={styles.swapPopoverRows}>
        <div className={`${styles.swapPopoverRow} ${styles.swapPopoverPeople}`}>
          <GroupIcon size={17} aria-hidden="true" /><span>{correction.employeeName}</span>
        </div>
        <div className={styles.swapPopoverRow}>
          <ScheduleIcon size={17} aria-hidden="true" /><span>{original} → {approved}</span>
        </div>
        <div className={styles.swapPopoverRow}>
          <ClockIcon size={17} aria-hidden="true" />
          <span>{t("When was accepted:")} {reviewedAt && Number.isFinite(+reviewedAt) ? acceptanceFormat.format(reviewedAt) : t("Unknown")}</span>
        </div>
      </div>
      <button type="button" className={styles.swapPopoverDetails} onClick={onDetails}>{t("Details")}</button>
    </div>
  );
}
