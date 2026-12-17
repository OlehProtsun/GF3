import { useEffect, useRef, type RefObject } from "react";
import { createPortal } from "react-dom";
import { t } from "@shared/i18n";
import { IosButton } from "@shared/ui/components/IosButton";
import { CheckIcon, ClockIcon } from "@shared/ui/icons";
import { SwapScrollRegion } from "./SwapScrollRegion";
import { useSwapModalEnvironment } from "./useSwapModalEnvironment";
import styles from "./SwapCreateWizard.module.css";

export function SwapResultPanel({ title, message, note, status, completed = false, onDone }: {
  title: string;
  message?: string;
  note?: string;
  status: string;
  completed?: boolean;
  onDone: () => void;
}) {
  return <>
    <SwapScrollRegion layout="independent" className={styles.successScroll}>
      <div className={styles.success}>
        <span className={styles.successIcon} aria-hidden="true"><CheckIcon size={28} /></span>
        <h2 tabIndex={-1} data-subview-heading>{title}</h2>
        {message && <p>{message}</p>}
        {note && <p>{note}</p>}
        <span className={styles.successStatus} data-completed={completed || undefined}>
          {completed ? <CheckIcon size={14} /> : <ClockIcon size={14} />}{status}
        </span>
      </div>
    </SwapScrollRegion>
    <footer className={styles.successFooter}>
      <IosButton className={styles.successDone} label={t("Done")} size="compact" onClick={onDone} />
    </footer>
  </>;
}

export function SwapAcceptanceResult({ outcome, returnFocusRef, onDone }: {
  outcome: "completed" | "manager" | "rejected";
  returnFocusRef: RefObject<HTMLElement | null>;
  onDone: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const rejected = outcome === "rejected";
  const completed = outcome !== "manager";
  const title = t(rejected ? "Offer rejected" : completed ? "Swap accepted successfully!" : "Request sent for approval");
  useSwapModalEnvironment(ref, returnFocusRef);
  useEffect(() => {
    ref.current?.querySelector<HTMLElement>("[data-subview-heading]")?.focus({ preventScroll: true });
  }, []);

  return createPortal(<dialog ref={ref} className={styles.dialog} aria-label={title} onCancel={event => {
    event.preventDefault();
    onDone();
  }}>
    <div className={styles.shell}>
      <SwapResultPanel title={title} completed={completed}
        message={rejected ? t("The private swap offer was successfully rejected.") : undefined}
        note={rejected ? t("Your schedule stays the same.") : undefined}
        status={t(rejected ? "The sender has been notified." : completed ? "Completed" : "Pending manager approval")} onDone={onDone} />
    </div>
  </dialog>, document.body);
}
