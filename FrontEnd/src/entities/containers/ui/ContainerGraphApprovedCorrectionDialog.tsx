import { useLayoutEffect, useRef } from "react";
import type { ShiftCorrectionRequest } from "@entities/shift-corrections/model/types";
import { t } from "@shared/i18n";
import { CloseIcon } from "@shared/ui/icons";
import { ScheduleCorrectionActivityDetail } from "./ScheduleCorrectionActivityDetail";
import detailStyles from "./ContainerGraphScheduleActivityDialog.module.css";
import styles from "./ContainerGraphApprovedCorrectionDialog.module.css";

export function ContainerGraphApprovedCorrectionDialog({ request, onClose }: {
  request: ShiftCorrectionRequest;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  useLayoutEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const trigger = document.activeElement;
    if (!dialog.open) dialog.showModal();
    closeRef.current?.focus({ preventScroll: true });
    return () => {
      if (dialog.open) dialog.close();
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus({ preventScroll: true });
    };
  }, []);

  return <dialog
    ref={ref}
    className={`${styles.dialog} ${detailStyles.compactActivity}`}
    aria-label={t("Shift correction")}
    onCancel={event => { event.preventDefault(); onClose(); }}
    onClick={event => { if (event.target === event.currentTarget) onClose(); }}
  >
    <div className={styles.content}>
      <button ref={closeRef} type="button" className={styles.close} aria-label={t("Close")} onClick={onClose}>
        <CloseIcon size={20} aria-hidden="true" />
      </button>
      <ScheduleCorrectionActivityDetail request={request} timestamp={request.reviewedAtUtc ?? request.createdAtUtc} />
    </div>
  </dialog>;
}
