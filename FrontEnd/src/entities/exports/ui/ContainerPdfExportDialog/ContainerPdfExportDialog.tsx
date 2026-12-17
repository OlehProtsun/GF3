import { useCallback, useId, useLayoutEffect, useRef, useState } from "react";
import { numberFormat, t } from "@shared/i18n";
import { CheckIcon, ClockIcon, CloseIcon, DatabaseIcon, EmployeeIcon, PdfDocumentIcon, ShopIcon, WarnIcon } from "@shared/ui/icons";
import type { Graph } from "@entities/containers/model/types";
import { exportsApi } from "../../api/exportsApi";
import { buildGraphExportFallbackFilename, downloadExportFile, getExportErrorMessage } from "../../lib/download";
import type { ExportFile } from "../../model/types";
import styles from "./ContainerPdfExportDialog.module.css";

export type PdfExportSchedule = Pick<Graph, "id" | "name" | "month" | "year" | "lastUpdatedAtUtc"> & {
  shopName?: string;
  employeeCount?: number;
  assignedHoursText?: string;
};

type PdfExportItem = {
  schedule: PdfExportSchedule;
} & (
  | { status: "pending" | "loading" }
  | { status: "ready"; file: ExportFile }
  | { status: "error"; error: string }
);

type Props = {
  containerId: number;
  containerName: string;
  schedules: readonly PdfExportSchedule[];
  trigger?: HTMLButtonElement;
  onClose: () => void;
};

function matchesSchedule(item: PdfExportItem, schedule: PdfExportSchedule) {
  const previous = item.schedule;
  return previous.id === schedule.id && previous.lastUpdatedAtUtc === schedule.lastUpdatedAtUtc
    && previous.name === schedule.name && previous.month === schedule.month && previous.year === schedule.year;
}

function DownloadIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3v12m-5-5 5 5 5-5M4 19h16" />
    </svg>
  );
}

function RefreshIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M20 4v5h-5M4 20v-5h5M4.6 9a8 8 0 0 1 13.1-3.1L20 9M4 15l2.3 3.1A8 8 0 0 0 19.4 15" />
    </svg>
  );
}

export function ContainerPdfExportDialog({ containerId, containerName, schedules, trigger, onClose }: Props) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const backdropPressed = useRef(false);
  const activeBatch = useRef<AbortController | null>(null);
  const initialSchedules = useRef(schedules);
  const titleId = useId();
  const descriptionId = useId();
  const [items, setItems] = useState<PdfExportItem[]>(() =>
    schedules.map(schedule => ({ schedule, status: "pending" })),
  );
  const [downloadErrors, setDownloadErrors] = useState<ReadonlySet<number>>(() => new Set());
  const [bulkAttempted, setBulkAttempted] = useState(false);

  const prepare = useCallback(async (nextItems: PdfExportItem[]) => {
    if (activeBatch.current) return;

    const controller = new AbortController();
    const { signal } = controller;
    activeBatch.current = controller;
    setItems(nextItems);
    try {
      for (const item of nextItems) {
        if (signal.aborted) return;
        if (item.status !== "pending") continue;

        const { schedule } = item;
        const updateItem = (next: PdfExportItem) => {
          setItems(current => current.map(entry => entry.schedule.id === schedule.id ? next : entry));
        };

        updateItem({ schedule, status: "loading" });
        try {
          const file = await exportsApi.exportGraphPdf(containerId, schedule.id, signal);
          if (!signal.aborted) updateItem({ schedule, status: "ready", file });
        } catch (error) {
          if (!signal.aborted) {
            const fallback = t("Could not prepare PDF.");
            updateItem({ schedule, status: "error", error: getExportErrorMessage(error, fallback) });
          }
        }
      }
    } finally {
      if (activeBatch.current === controller) activeBatch.current = null;
    }
  }, [containerId]);

  useLayoutEffect(() => {
    const dialog = dialogRef.current!;
    const previouslyFocused = trigger ?? document.activeElement;
    dialog.showModal();
    closeRef.current?.focus();
    let mounted = true;
    queueMicrotask(() => {
      if (mounted) {
        void prepare(initialSchedules.current.map(schedule => ({ schedule, status: "pending" })));
      }
    });

    return () => {
      mounted = false;
      activeBatch.current?.abort();
      activeBatch.current = null;
      dialog.close();
      if (previouslyFocused instanceof HTMLElement && previouslyFocused.isConnected) previouslyFocused.focus();
    };
  }, [prepare, trigger]);

  const dismiss = () => {
    activeBatch.current?.abort();
    onClose();
  };

  const readyItems = items.filter(item => item.status === "ready");
  const failed = items.filter(item => item.status === "error").length;
  const completed = readyItems.length + failed;
  const total = items.length;
  const preparing = completed < total;
  const status = preparing ? t("Preparing documents") : total === 0 ? t("No documents to export")
    : failed === 0 ? t("Ready to download") : readyItems.length > 0
      ? t("Some PDFs could not be prepared") : t("Could not prepare PDFs");
  const progressLabel = t("Prepared {0} of {1} documents", readyItems.length, total);

  const refreshItems = schedules.map<PdfExportItem>(schedule => {
    const ready = readyItems.find(item => matchesSchedule(item, schedule));
    return ready ?? { schedule, status: "pending" };
  });
  const canRefresh = !preparing && (refreshItems.some(item => item.status === "pending") || refreshItems.length !== total);

  const refresh = () => {
    if (activeBatch.current) return;
    setDownloadErrors(new Set());
    setBulkAttempted(false);
    void prepare(refreshItems);
  };

  const download = (item: (typeof readyItems)[number]) => {
    const { id, name, year, month } = item.schedule;
    let failedToStart = false;
    try {
      downloadExportFile(item.file, buildGraphExportFallbackFilename("pdf", `${name}-${id}`, year, month));
    } catch {
      failedToStart = true;
    }
    setDownloadErrors(current => {
      const next = new Set(current);
      if (failedToStart) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  return (
    <dialog
      ref={dialogRef}
      className={styles.dialog}
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      aria-describedby={descriptionId}
      onCancel={event => {
        event.preventDefault();
        dismiss();
      }}
      onPointerDown={event => { backdropPressed.current = event.target === event.currentTarget; }}
      onClick={event => {
        if (backdropPressed.current && event.target === event.currentTarget) dismiss();
        backdropPressed.current = false;
      }}
    >
      <div className={styles.surface}>
        <header className={styles.header}>
          <span className={styles.heroIcon}><PdfDocumentIcon size={20} /></span>
          <div className={styles.heading}>
            <h2 id={titleId}>{t("PDF export")}</h2>
            <p id={descriptionId}>{containerName} · {t("{0} documents", total)}</p>
          </div>
          <button ref={closeRef} type="button" className={styles.close} aria-label={t("Close")} onClick={dismiss}>
            <CloseIcon size={16} />
          </button>
        </header>

        <div className={styles.progress} data-failed={!preparing && failed > 0}>
          <div className={styles.progressHeading}>
            <span className={styles.statusIcon}>
              {preparing ? <ClockIcon size={14} /> : failed > 0 ? <WarnIcon size={14} /> : <CheckIcon size={14} />}
            </span>
            <span role="status">{status}<span className={styles.srOnly}>{!preparing ? `. ${progressLabel}` : ""}</span></span>
            <strong aria-hidden="true">{completed} / {total}</strong>
          </div>
          <div className={styles.progressTrack} role="progressbar" aria-label={t("PDF preparation progress")}
            aria-valuemin={0} aria-valuemax={total || 1} aria-valuenow={completed}
            aria-valuetext={t("{0} of {1} documents processed", completed, total)}>
            <div className={styles.progressFill} style={{ width: `${total ? (completed / total) * 100 : 0}%` }} />
          </div>
        </div>

        <ul className={styles.documents} aria-label={t("PDF documents")}>
          {items.map((item, index) => {
            const { id, name, month, year } = item.schedule;
            const metadata = schedules.find(schedule => schedule.id === id) ?? item.schedule;
            const error = item.status === "error" ? item.error : null;

            return (
              <li key={id} className={styles.card}>
                <span className={styles.documentIcon} data-color={index % 4}><PdfDocumentIcon size={18} /></span>
                <div className={styles.cardDetails}>
                  <h3>{name} <span>({String(month).padStart(2, "0")}/{year})</span></h3>
                  <div className={styles.metadata}>
                    {metadata.shopName && <span><ShopIcon size={13} />{metadata.shopName}</span>}
                    {metadata.employeeCount !== undefined && <span><EmployeeIcon size={13} />{t("{0} employees", metadata.employeeCount)}</span>}
                    {metadata.assignedHoursText && <span><ClockIcon size={13} />{metadata.assignedHoursText}</span>}
                    {item.status === "ready" && <span><DatabaseIcon size={13} />{t("{0} KB", numberFormat(undefined, { maximumFractionDigits: 1 }).format(item.file.blob.size / 1024))}</span>}
                  </div>
                  {item.status === "pending" && <p className={styles.cardStatus}>{t("Waiting to prepare PDF")}</p>}
                  {item.status === "loading" && <p className={styles.cardStatus}>{t("Preparing PDF...")}</p>}
                  {error !== null && <p className={styles.error}>{error}</p>}
                  {downloadErrors.has(id) && <p className={styles.error} role="alert">{t("Could not start the download. Try again.")}</p>}
                </div>
                {item.status === "ready" && (
                  <button type="button" className={styles.download} aria-label={t("Download PDF · {0}", name)} onClick={() => download(item)}>
                    <DownloadIcon />{t("Download")}
                  </button>
                )}
                {item.status === "error" && (
                  <button type="button" className={styles.download} disabled={preparing}
                    aria-label={t("Retry PDF · {0}", name)}
                    onClick={() => void prepare(items.map(entry =>
                      entry === item ? { schedule: metadata, status: "pending" } : entry,
                    ))}>
                    <RefreshIcon />{t("Retry")}
                  </button>
                )}
              </li>
            );
          })}
        </ul>

        <footer className={styles.footer}>
          {bulkAttempted && <p className={styles.downloadNotice} role="status">
            {t("If your browser blocks multiple downloads, allow them or download each PDF individually.")}
          </p>}
          <div className={styles.footerActions}>
            <button type="button" className={styles.refresh} disabled={!canRefresh} onClick={refresh}>
              <span><RefreshIcon /></span>{t("Refresh")}
            </button>
            <button type="button" className={styles.downloadAll} disabled={readyItems.length === 0} onClick={() => {
              setBulkAttempted(true);
              readyItems.forEach(download);
            }}>
              <DownloadIcon />{t("Download all ({0})", readyItems.length)}
            </button>
          </div>
        </footer>
      </div>
    </dialog>
  );
}
