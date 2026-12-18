import type { ReactNode } from "react";
import type { ShiftCorrectionRequest } from "@entities/shift-corrections/model/types";
import { formatHoursMinutes } from "@entities/containers/model/statistics";
import { formatShiftCorrectionDelta, formatShiftCorrectionOriginalShifts, shiftCorrectionOriginalMinutes } from "@entities/shift-corrections/model/presentation";
import { dateTimeFormat, getLocale, t } from "@shared/i18n";
import { ArrowRightIcon, ClockIcon } from "@shared/ui/icons";
import { createIcon } from "@shared/ui/icons/createIcon";
import { ActivityDateLocation, ActivityDetailHeading, ActivityPerson } from "./ScheduleActivityDetail";
import styles from "./ContainerGraphScheduleActivityDialog.module.css";

const ActivityCommentIcon = createIcon("M5 4h14a2.5 2.5 0 0 1 2.5 2.5V15a2.5 2.5 0 0 1-2.5 2.5h-7L7 21v-3.5H5A2.5 2.5 0 0 1 2.5 15V6.5A2.5 2.5 0 0 1 5 4Z");
const shiftDateFormatter = dateTimeFormat("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });
const fullDuration = (minutes: number) => minutes % 60 === 0 ? t("{0}h", minutes / 60) : formatHoursMinutes(minutes);

function formatActivityShiftDay(request: ShiftCorrectionRequest) {
  const formatted = shiftDateFormatter.format(new Date(Date.UTC(request.year, request.month - 1, request.dayOfMonth)));
  return formatted[0].toLocaleUpperCase(getLocale()) + formatted.slice(1);
}

/** Shared correction details contain no queries or mutation hooks. Only the editor supplies review actions. */
export function ScheduleCorrectionActivityDetail({ request, timestamp, pendingActions }: {
  request: ShiftCorrectionRequest;
  timestamp?: number | string | null;
  pendingActions?: ReactNode;
}) {
  const removesShift = request.requestType === "removeShift";
  const addsShift = request.isDayOffRequest || request.requestType === "addShift";
  const original = !addsShift && request.originalFromTime && request.originalToTime
    ? { fromTime: request.originalFromTime, toTime: request.originalToTime } : null;
  const requested = !removesShift && request.requestedFromTime && request.requestedToTime
    ? { fromTime: request.requestedFromTime, toTime: request.requestedToTime } : null;
  const originalDuration = shiftCorrectionOriginalMinutes(removesShift ? request.originalShifts ?? [] : original ? [original] : []);
  const requestedDuration = shiftCorrectionOriginalMinutes(requested ? [requested] : []);
  const durationDelta = requestedDuration - originalDuration;
  return <article className={styles.detailContent}>
    <ActivityDetailHeading title={removesShift ? t("Day off requested") : t("Shift correction")} status={request.status} timestamp={timestamp} />
    <div className={styles.correctionIdentity}>
      <ActivityPerson name={request.employeeName} details={
        <ActivityDateLocation date={formatActivityShiftDay(request)} location={request.shopName || request.scheduleName} outline />
      } />
    </div>
    <div className={styles.correctionCard}>
      <div className={styles.correctionComparison}>
        <div><span>{t("Activity current shift")}</span><strong>{removesShift || original ? formatShiftCorrectionOriginalShifts(request) : addsShift ? t("Day off") : "-"}</strong>
          {(removesShift || original || addsShift) && <small>{fullDuration(originalDuration)}</small>}
        </div>
        <span className={styles.comparisonArrow} aria-hidden="true"><ArrowRightIcon size={22} /></span>
        <div><span>{t("Activity requested shift")}</span><strong>{requested ? `${requested.fromTime} – ${requested.toTime}` : removesShift ? t("Day off") : "-"}</strong>
          {(requested || removesShift) && <small>{fullDuration(requestedDuration)}</small>}
        </div>
      </div>
      {durationDelta !== 0 && <div className={styles.delta}><ClockIcon size={18} />{t("Duration change")} {formatShiftCorrectionDelta(durationDelta)}</div>}
    </div>
    {request.comment?.trim() && <div className={styles.comment}>
      <ActivityCommentIcon size={29} fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" />
      <div><strong>{t("Comment")}</strong><p>{request.comment}</p></div>
    </div>}
    {request.status === "pending" ? pendingActions
      : <p className={styles.muted}>{request.reviewedByManagerName ? t("Reviewed by {0}", request.reviewedByManagerName) : t("Reviewed")}</p>}
  </article>;
}
