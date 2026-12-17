import type { ReactNode } from "react";
import { formatHoursMinutes } from "@entities/containers/model/statistics";
import type { ShiftSwap } from "@entities/shift-swaps";
import { dateTimeFormat, t } from "@shared/i18n";
import { ArrowRightIcon, ClockIcon, EyeIcon, ScheduleIcon, ShopIcon, SwapOffersIcon } from "@shared/ui/icons";
import { createIcon } from "@shared/ui/icons/createIcon";
import { activityCalendarDate, activityClock, statusIcons, statusLabels, swapTypeLabel, type ActivityRow } from "./scheduleActivityRows";
import { formatHistoryDate, getSwapHistoryShifts, type SwapHistoryShift } from "./shiftSwapHistoryPresentation";
import styles from "./ContainerGraphScheduleActivityDialog.module.css";

const CalendarOutline = createIcon("M8 3v4m8-4v4M3 9h18M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2Z");

export function ActivityCalendarIcon({ size }: { size: number }) {
  return <CalendarOutline size={size} fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" />;
}

export function ActivityStatus({ status, label }: { status: ActivityRow["status"]; label?: string }) {
  const Icon = statusIcons[status];
  return <span className={styles.status} data-status={status}><Icon size={19} />{label ?? statusLabels[status]()}</span>;
}

export function ActivityDetailHeading({ title, status, statusLabel, timestamp }: { title: string; status?: ActivityRow["status"]; statusLabel?: string; timestamp?: number | string | null }) {
  return <header className={styles.detailHeading}>
    <h3>{title}</h3>
    {status && <ActivityStatus status={status} label={statusLabel} />}
    {typeof timestamp === "string" && Number.isFinite(Date.parse(timestamp)) && <time dateTime={timestamp}><ClockIcon size={17} />
      {dateTimeFormat("en-GB", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }).format(new Date(timestamp))}
    </time>}
    {(typeof timestamp === "number" || timestamp === null) && <div className={styles.eventTime}>
      <ClockIcon size={17} aria-hidden="true" />
      <span>{t("Event time")}</span>
      {timestamp === null ? <span>{t("Unknown date")}</span> :
        <time dateTime={new Date(timestamp).toISOString()}>{activityCalendarDate(timestamp)} · {activityClock(timestamp)}</time>}
    </div>}
  </header>;
}

export function ActivityPerson({ name, caption, details, alternate }: {
  name: string; caption?: string; details?: ReactNode; alternate?: boolean;
}) {
  const initials = (name.match(/\p{L}+/gu) ?? []).slice(0, 2).map(part => Array.from(part)[0]).join("").toLocaleUpperCase();
  return <div className={styles.person} data-alternate={alternate || undefined}>
    <span className={styles.avatar} aria-hidden="true">{initials || "?"}</span>
    <div><strong>{name}</strong>{caption && <small>{caption}</small>}{details}</div>
  </div>;
}

export function ActivityParticipants({ from, to, label }: { from: string; to: string; label?: string }) {
  return <div className={styles.participants} role={label ? "group" : undefined} aria-label={label}>
    <ActivityPerson name={from} caption={t("Gives shift")} alternate />
    <ArrowRightIcon size={28} />
    <ActivityPerson name={to} caption={t("Receives shift")} />
  </div>;
}

export function ActivityDateLocation({ date, location, outline = false }: { date: string; location?: string | null; outline?: boolean }) {
  return <div className={styles.dateLocation}>
    <span>{outline ? <ActivityCalendarIcon size={24} /> : <ScheduleIcon size={20} />}{date}</span>
    {location && <span><ShopIcon size={20} />{location}</span>}
  </div>;
}

export function ActivityPeriod({ from, to, minutes }: { from?: string | null; to?: string | null; minutes?: number | null }) {
  return <div className={styles.period}>
    <strong>{from && to ? `${from.slice(0, 5)} – ${to.slice(0, 5)}` : t("Not available")}</strong>
    {minutes != null && Number.isFinite(minutes) && <span>{minutes % 60 === 0 ? t("{0}h", minutes / 60) : formatHoursMinutes(minutes)}</span>}
  </div>;
}

export function ActivitySurface({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={className ? `${styles.surface} ${className}` : styles.surface}>{children}</div>;
}

function HistoryPeriod({ shift }: { shift: SwapHistoryShift }) {
  const location = [...new Set([shift.shopName, shift.scheduleName].filter(Boolean))].join(" · ");
  return <>
    <ActivityDateLocation date={formatHistoryDate(shift)} location={location} />
    <ActivityPeriod from={shift.from} to={shift.to} minutes={shift.hours != null ? Math.round(shift.hours * 60) : null} />
  </>;
}

export function ActivitySwapShifts({ swap, recipient, paired = false }: { swap: ShiftSwap; recipient?: string; paired?: boolean }) {
  const { source, returned } = getSwapHistoryShifts(swap);
  const from = source.employeeName || t("Unknown employee");
  const to = recipient || returned.employeeName || t("Unknown employee");
  return swap.requestKind === "exchange" ? <ActivitySurface className={paired ? styles.pairedExchange : undefined}>
      <div className={styles.exchangeLeg} role="group" aria-label={from}>
        <ActivityPerson name={from} caption={t("Gives to {0}", to)} alternate />
        <HistoryPeriod shift={source} />
      </div>
      <div className={styles.exchangeDivider} aria-hidden="true"><SwapOffersIcon size={24} /></div>
      <div className={styles.exchangeLeg} role="group" aria-label={to}>
        <ActivityPerson name={to} caption={t("Gives to {0}", from)} />
        <HistoryPeriod shift={returned} />
      </div>
    </ActivitySurface> : <>
      {swap.status === "accepted" || swap.visibility === "private"
        ? <div className={styles.transfer}><ActivityParticipants from={from} to={to} /></div>
        : <ActivityPerson name={from} caption={t("Giveaway to {0}", to)} alternate />}
      <ActivitySurface className={paired ? styles.swapPeriodCard : undefined}><HistoryPeriod shift={source} /></ActivitySurface>
    </>;
}

export function ScheduleActivitySwapDetail({ swap, timestamp, onCompare }: {
  swap: ShiftSwap; timestamp: number | null; onCompare: (swap: ShiftSwap) => void;
}) {
  const from = swap.fromEmployeeName || t("Unknown employee");
  return <article className={styles.detailContent}>
    <ActivityDetailHeading title={swapTypeLabel(swap)} status="accepted" timestamp={timestamp} />
    <ActivitySwapShifts swap={swap} />
    <button className={styles.detailLink} type="button" aria-label={t("View swap comparison for {0}", from)} onClick={() => onCompare(swap)}>
      <EyeIcon size={23} />{t("View swap details")}
    </button>
  </article>;
}
