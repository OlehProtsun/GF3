import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { t } from "@shared/i18n";
import { useDropdownPosition } from "@shared/lib/useDropdownPosition";
import { CheckIcon, ClockIcon, DoubleCheckIcon, SwapOffersIcon } from "@shared/ui/icons";
import { getGraphCellKey } from "@entities/containers/model/graphWorkspace";
import { getScheduleStatusKinds, getScheduleStatusTone, type ScheduleShiftStatus } from "./scheduleShiftStatuses";
import styles from "./PendingCorrectionBadge.module.css";

const presentations = {
  correctionPending: { title: () => t("Correction requested"), tone: "correction", Icon: ClockIcon,
    description: () => t("This shift has a pending correction request and is waiting for manager approval.") },
  swapPending: { title: () => t("Swap pending"), tone: "open", Icon: SwapOffersIcon,
    description: () => t("This shift has been offered for a swap and is waiting for acceptance.") },
  correctionApproved: { title: () => t("Correction approved"), tone: "corrected", Icon: DoubleCheckIcon,
    description: () => t("A manager approved a correction for this day and updated the schedule.") },
  swapCompleted: { title: () => t("Swap completed"), tone: "accepted", Icon: CheckIcon,
    description: () => t("This shift was successfully transferred or exchanged.") },
} as const;

export function ScheduleShiftBadges({ status, label }: { status: ScheduleShiftStatus; label?: string }) {
  const [portalRoot, setPortalRoot] = useState<Element | null>(null);
  const open = portalRoot !== null;
  const id = useId();
  const anchorRef = useRef<HTMLButtonElement>(null);
  const bubbleRef = useRef<HTMLDivElement>(null);
  const position = useDropdownPosition(open, anchorRef, bubbleRef, "down", 250);
  const kinds = getScheduleStatusKinds(status);
  const tone = getScheduleStatusTone(status);
  const titles = kinds.map(kind => presentations[kind].title());

  useEffect(() => {
    if (!open) return;
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node &&
        !anchorRef.current?.contains(event.target) && !bubbleRef.current?.contains(event.target)) setPortalRoot(null);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setPortalRoot(null);
        anchorRef.current?.focus({ preventScroll: true });
      }
    };
    document.addEventListener("pointerdown", closeOutside);
    document.addEventListener("keydown", closeOnEscape, true);
    return () => {
      document.removeEventListener("pointerdown", closeOutside);
      document.removeEventListener("keydown", closeOnEscape, true);
    };
  }, [open]);

  if (!kinds.length) return null;

  return <>
    <button ref={anchorRef} type="button" className={styles.trigger} aria-label={titles.join(" · ")} aria-description={label}
      aria-expanded={open} aria-controls={open ? id : undefined} onClick={event => setPortalRoot(open ? null : event.currentTarget.closest("dialog[open]") ?? document.body)}>
      {kinds.map(kind => {
        const { Icon, tone: iconTone } = presentations[kind];
        return <span key={kind} className={styles.badge} data-tone={iconTone} aria-hidden="true"><Icon size={13} /></span>;
      })}
    </button>
    {portalRoot && createPortal(
      <div ref={bubbleRef} id={id} style={position} className={styles.bubble} data-tone={tone} role="status">
        <div role="list" className={styles.messages}>{kinds.map(kind => <div role="listitem" key={kind}>
          <strong>{presentations[kind].title()}</strong><p>{presentations[kind].description()}</p>
        </div>)}</div>
      </div>, portalRoot,
    )}
  </>;
}

export function buildScheduleStatusAdornments(statuses: ReturnType<typeof import("./scheduleShiftStatuses").buildScheduleShiftStatuses>) {
  return new Map([...statuses].flatMap(([day, rows]) => [...rows].map(([id, status]) => [
    getGraphCellKey(id, day), {
      content: <ScheduleShiftBadges status={status} label={t("{0} day {1}", status.label, day)} />,
      tone: getScheduleStatusTone(status),
      count: getScheduleStatusKinds(status).length,
    },
  ] as const)));
}
