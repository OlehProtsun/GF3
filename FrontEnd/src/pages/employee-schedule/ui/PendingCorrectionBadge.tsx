import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { t } from "@shared/i18n";
import { useDropdownPosition } from "@shared/lib/useDropdownPosition";
import { CheckIcon, ClockIcon, DoubleCheckIcon, SwapOffersIcon } from "@shared/ui/icons";
import { getGraphCellKey } from "@entities/containers/model/graphWorkspace";
import { getScheduleStatusKinds, getScheduleStatusTone, type ScheduleShiftStatus } from "./scheduleShiftStatuses";
import styles from "./PendingCorrectionBadge.module.css";

const presentations = {
  correctionPending: { title: "Correction requested", tone: "correction", Icon: ClockIcon,
    description: "This shift has a pending correction request and is waiting for manager approval." },
  swapPending: { title: "Swap pending", tone: "open", Icon: SwapOffersIcon,
    description: "This shift has been offered for a swap and is waiting for acceptance." },
  correctionApproved: { title: "Correction approved", tone: "corrected", Icon: DoubleCheckIcon,
    description: "A manager approved a correction for this day and updated the schedule." },
  swapCompleted: { title: "Swap completed", tone: "accepted", Icon: CheckIcon,
    description: "This shift was successfully transferred or exchanged." },
} as const;

export function ScheduleShiftBadges({ status, label }: { status: ScheduleShiftStatus; label?: string }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const anchorRef = useRef<HTMLButtonElement>(null);
  const bubbleRef = useRef<HTMLDivElement>(null);
  const position = useDropdownPosition(open, anchorRef, bubbleRef, "down", 250);
  const kinds = getScheduleStatusKinds(status);
  const tone = getScheduleStatusTone(status);
  const titles = kinds.map(kind => t(presentations[kind].title));

  useEffect(() => {
    if (!open) return;
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node &&
        !anchorRef.current?.contains(event.target) && !bubbleRef.current?.contains(event.target)) setOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setOpen(false);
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
      aria-expanded={open} aria-controls={open ? id : undefined} onClick={() => setOpen(value => !value)}>
      {kinds.map(kind => {
        const { Icon, tone: iconTone } = presentations[kind];
        return <span key={kind} className={styles.badge} data-tone={iconTone} aria-hidden="true"><Icon size={13} /></span>;
      })}
    </button>
    {open && createPortal(
      <div ref={bubbleRef} id={id} style={position} className={styles.bubble} data-tone={tone} role="status">
        <div role="list" className={styles.messages}>{kinds.map(kind => <div role="listitem" key={kind}>
          <strong>{t(presentations[kind].title)}</strong><p>{t(presentations[kind].description)}</p>
        </div>)}</div>
      </div>, anchorRef.current?.closest("dialog[open]") ?? document.body,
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
