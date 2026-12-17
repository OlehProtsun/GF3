import type { MouseEvent } from "react";
import { t } from "@shared/i18n";
import { ExcelIcon, PdfDocumentIcon } from "@shared/ui/icons";
import styles from "./ProfileExportActions.module.css";

type ProfileExportActionsProps = {
  excelLabel?: string;
  pdfLabel?: string;
  isExcelPending?: boolean;
  isPdfPending?: boolean;
  disabled?: boolean;
  className?: string;
  onExportExcel: () => void;
  onExportPdf: (event: MouseEvent<HTMLButtonElement>) => void;
};

function joinClassNames(...values: Array<string | false | null | undefined>) {
  return values.filter(Boolean).join(" ");
}

export function ProfileExportActions({
  excelLabel = t("Export to Excel"),
  pdfLabel = t("Export schedule to PDF"),
  isExcelPending = false,
  isPdfPending = false,
  disabled = false,
  className,
  onExportExcel,
  onExportPdf,
}: ProfileExportActionsProps) {
  const isBusy = isExcelPending || isPdfPending;
  const buttonsDisabled = disabled || isBusy;

  return (
    <div className={joinClassNames(styles.actions, className)}>
      <span className={styles.label}>{t("Export")}</span>

      <div className={styles.buttonRow}>
        <button
          type="button"
          aria-label={isExcelPending ? t("Preparing Excel export") : excelLabel}
          title={isExcelPending ? t("Preparing Excel export") : excelLabel}
          disabled={buttonsDisabled}
          className={joinClassNames(
            styles.actionButton,
            styles.excelButton,
            isExcelPending && styles.actionButtonPending,
          )}
          onClick={onExportExcel}
        >
          <ExcelIcon size={17} />
        </button>

        <button
          type="button"
          aria-label={isPdfPending ? t("Preparing PDF...") : pdfLabel}
          title={isPdfPending ? t("Preparing PDF...") : pdfLabel}
          aria-busy={isPdfPending}
          disabled={buttonsDisabled}
          className={joinClassNames(
            styles.actionButton,
            styles.pdfButton,
            isPdfPending && styles.actionButtonPending,
          )}
          onClick={onExportPdf}
        >
          <PdfDocumentIcon size={17} />
        </button>
      </div>
    </div>
  );
}
