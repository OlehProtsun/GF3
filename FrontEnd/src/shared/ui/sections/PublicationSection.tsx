import { useId, type ReactNode } from "react";
import { t } from "@shared/i18n";
import { EyeIcon, GroupIcon, LockIcon, SwapHistoryIcon } from "@shared/ui/icons";
import { CardSection } from "./CardSection";
import styles from "./PublicationSection.module.css";

type PublicationStatus = "private" | "public";

type PublicationSectionProps = {
  status: PublicationStatus;
  savedStatus?: PublicationStatus;
  hasUnsavedChanges: boolean;
  employeeIds: readonly number[];
  publicAudienceHint: string;
  statusLabel: string;
  title?: string;
  headerRightSlot?: ReactNode;
  children?: ReactNode;
  onStatusChange: (status: PublicationStatus) => void;
};

const statuses = ["private", "public"] as const;

function statusText(status: PublicationStatus) {
  return status === "public" ? t("Public") : t("Private");
}

export function PublicationSection({
  status,
  savedStatus,
  hasUnsavedChanges,
  employeeIds,
  publicAudienceHint,
  statusLabel,
  title = t("Publication"),
  headerRightSlot,
  children,
  onStatusChange,
}: PublicationSectionProps) {
  const radioName = useId();
  const employeeCount = new Set(employeeIds.filter(id => Number.isInteger(id) && id > 0)).size;
  const isPublic = status === "public";
  const StatusIcon = isPublic ? EyeIcon : LockIcon;
  const audienceHint = employeeCount === 0
    ? t("No employees assigned.")
    : isPublic ? publicAudienceHint : t("Will have access after publication.");
  const statusHint = savedStatus === undefined
    ? t("Not saved yet")
    : savedStatus !== status ? t("Saved as {0}. The selected status takes effect after saving.", statusText(savedStatus)) : null;

  return (
    <CardSection
      className={styles.card}
      title={title}
      icon={<EyeIcon size={18} className={styles.headerIcon} />}
      headerRightSlot={headerRightSlot}
    >
      <div className={styles.layout}>
        <div className={styles.segments} role="radiogroup" aria-label={statusLabel}>
          {statuses.map(value => (
            <label key={value} className={styles.segment}>
              <input
                type="radio"
                name={radioName}
                value={value}
                checked={status === value}
                onChange={() => onStatusChange(value)}
              />
              <span>{statusText(value)}</span>
            </label>
          ))}
        </div>

        <div className={styles.summary}>
          <div className={styles.summaryRow}>
            <GroupIcon size={18} className={styles.rowIcon} />
            <div className={styles.rowContent}>
              <div className={styles.label}>{t("Audience")}</div>
              <strong className={styles.employeeCount}>{employeeCount === 1 ? t("1 employee") : t("{0} employees", employeeCount)}</strong>
              <div className={styles.hint}>{audienceHint}</div>
            </div>
          </div>
          <div className={styles.summaryRow}>
            <SwapHistoryIcon size={18} className={styles.rowIcon} />
            <div className={styles.rowContent}>
              <div className={styles.label}>{t("Status")}</div>
              <div className={styles.badges}>
                <span className={styles.badge} data-public={isPublic}>
                  <StatusIcon size={13} />
                  {statusText(status)}
                </span>
                {hasUnsavedChanges && <span className={styles.unsavedBadge}>{t("Unsaved changes")}</span>}
              </div>
              {statusHint && <div className={styles.hint}>{statusHint}</div>}
            </div>
          </div>
        </div>

        {children}
      </div>
    </CardSection>
  );
}
