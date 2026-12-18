import { createPortal } from "react-dom";
import { useDropdownPosition } from "@shared/lib/useDropdownPosition";
import { dateTimeFormat, t } from "@shared/i18n";
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import type { AvailabilityPublicationStatus } from "@entities/availability-groups/model/types";
import { ErrorPill } from "@shared/ui/forms/Field";
import { PublicationSection } from "@shared/ui/sections/PublicationSection";
import styles from "./AvailabilityPublicationCard.module.css";

export type AvailabilityPublicationErrors = {
  visibleFrom?: string;
  visibleTo?: string;
};

type AvailabilityPublicationCardProps = {
  publicationStatus: AvailabilityPublicationStatus;
  savedPublicationStatus?: AvailabilityPublicationStatus;
  hasUnsavedChanges: boolean;
  employeeIds: readonly number[];
  visibleFrom: string;
  visibleTo: string;
  errors?: AvailabilityPublicationErrors;
  headerRightSlot?: ReactNode;
  onPublicationStatusChange: (value: AvailabilityPublicationStatus) => void;
  onVisibleFromChange: (value: string) => void;
  onVisibleToChange: (value: string) => void;
};

const monthYearFormatter = dateTimeFormat("en-US", { month: "long", year: "numeric" });
const weekdayLabels = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"] as const;
const quickTimes = ["09:00", "12:00", "18:00", "23:59"] as const;
const datePickerOpenEvent = "gf-date-picker-open";

function joinClassNames(...values: Array<string | false | undefined>) {
  return values.filter(Boolean).join(" ");
}

function padDatePart(value: number) {
  return String(value).padStart(2, "0");
}

function toLocalDatePart(date: Date) {
  return `${date.getFullYear()}-${padDatePart(date.getMonth() + 1)}-${padDatePart(date.getDate())}`;
}

function toLocalDateTimeValue(date: string, hour: number, minute: number) {
  return `${date}T${padDatePart(hour)}:${padDatePart(minute)}`;
}

function splitLocalDateTime(value: string) {
  const [date = "", time = ""] = (value ?? "").split("T");

  return {
    date,
    time: time.slice(0, 5),
  };
}

function parseTime(value: string, fallback: string) {
  const [rawHour, rawMinute] = (value || fallback).split(":");
  const hour = Number(rawHour);
  const minute = Number(rawMinute);

  return {
    hour: Number.isInteger(hour) ? Math.min(23, Math.max(0, hour)) : 9,
    minute: Number.isInteger(minute) ? Math.min(59, Math.max(0, minute)) : 0,
  };
}

function getPickerParts(value: string, defaultTime: string) {
  const parts = splitLocalDateTime(value);
  const fallbackDate = toLocalDatePart(new Date());
  const time = parseTime(parts.time, defaultTime);

  return {
    date: parts.date || fallbackDate,
    ...time,
  };
}

function getPickerBaseDate(value: string) {
  const parts = splitLocalDateTime(value);
  const date = parts.date ? new Date(`${parts.date}T00:00`) : new Date();

  return Number.isNaN(date.getTime()) ? new Date() : date;
}

function buildCalendarCells(year: number, monthIndex: number) {
  const firstDay = new Date(year, monthIndex, 1);
  const startOffset = (firstDay.getDay() + 6) % 7;
  const daysInCurrentMonth = new Date(year, monthIndex + 1, 0).getDate();
  const daysInPreviousMonth = new Date(year, monthIndex, 0).getDate();

  return Array.from({ length: 42 }, (_, index) => {
    const currentDay = index - startOffset + 1;
    const date =
      currentDay < 1
        ? new Date(year, monthIndex - 1, daysInPreviousMonth + currentDay)
        : currentDay > daysInCurrentMonth
          ? new Date(year, monthIndex + 1, currentDay - daysInCurrentMonth)
          : new Date(year, monthIndex, currentDay);

    return {
      key: toLocalDatePart(date),
      day: date.getDate(),
      value: toLocalDatePart(date),
      isCurrentMonth: date.getMonth() === monthIndex,
      isToday: toLocalDatePart(date) === toLocalDatePart(new Date()),
    };
  });
}

function wrapTimePart(value: number, maxExclusive: number) {
  return (value + maxExclusive) % maxExclusive;
}

function formatLocalDateTime(value: string) {
  if (!value) {
    return t("Select date and time");
  }

  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return t("Select date and time");
  }

  return dateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(date);
}

function formatLocalDate(value: string) {
  if (!value) {
    return t("Select date");
  }

  const date = new Date(value + "T00:00");
  if (Number.isNaN(date.getTime())) {
    return t("Select date");
  }

  return dateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(date);
}

export function AvailabilityDateTimeField({
  id,
  label,
  value,
  error,
  defaultTime,
  dateOnly = false,
  inlineDatePicker = false,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  error?: string;
  defaultTime: string;
  dateOnly?: boolean;
  inlineDatePicker?: boolean;
  onChange: (value: string) => void;
}) {
  const [isOpen, setIsOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const dropdownRef = useRef<HTMLDivElement>(null);
  const dropdownStyle = useDropdownPosition(isOpen && dateOnly && !inlineDatePicker, triggerRef, dropdownRef, "down", 320);
  const [viewDate, setViewDate] = useState(() => getPickerBaseDate(value));
  const pickerParts = useMemo(() => getPickerParts(value, defaultTime), [defaultTime, value]);
  const calendarCells = useMemo(
    () => buildCalendarCells(viewDate.getFullYear(), viewDate.getMonth()),
    [viewDate],
  );
  const selectedTime = `${padDatePart(pickerParts.hour)}:${padDatePart(pickerParts.minute)}`;
  const errorId = error ? `${id}-error` : undefined;

  useEffect(() => {
    const closeWhenAnotherPickerOpens = (event: Event) => {
      if ((event as CustomEvent<string>).detail !== id) {
        setIsOpen(false);
      }
    };

    window.addEventListener(datePickerOpenEvent, closeWhenAnotherPickerOpens);
    return () => window.removeEventListener(datePickerOpenEvent, closeWhenAnotherPickerOpens);
  }, [id]);

  const openPicker = () => {
    setIsOpen(current => {
      if (!current) {
        setViewDate(getPickerBaseDate(value));
        window.dispatchEvent(new CustomEvent<string>(datePickerOpenEvent, { detail: id }));
      }

      return !current;
    });
  };

  const closePicker = () => {
    setIsOpen(false);
    if(inlineDatePicker) triggerRef.current?.focus();
  };
  useEffect(() => {
    if(isOpen && inlineDatePicker) {
      // Move into the calendar when it opens inside a modal; otherwise preserve the existing field behavior.
      const current=dropdownRef.current?.querySelector<HTMLButtonElement>('button[aria-pressed="true"]');
      (current??dropdownRef.current?.querySelector<HTMLButtonElement>('button'))?.focus({preventScroll:true});
    }
  },[inlineDatePicker,isOpen]);

  const commitDateTime = (date: string, hour = pickerParts.hour, minute = pickerParts.minute) => {
    onChange(dateOnly ? date : toLocalDateTimeValue(date, hour, minute));
  };

  const commitQuickTime = (time: string) => {
    const nextTime = parseTime(time, defaultTime);
    commitDateTime(pickerParts.date, nextTime.hour, nextTime.minute);
  };

  const stepHour = (delta: number) => {
    commitDateTime(pickerParts.date, wrapTimePart(pickerParts.hour + delta, 24), pickerParts.minute);
  };

  const stepMinute = (delta: number) => {
    commitDateTime(pickerParts.date, pickerParts.hour, wrapTimePart(pickerParts.minute + delta, 60));
  };

  const picker = isOpen ? (
    <div
      ref={inlineDatePicker ? dropdownRef : undefined}
      className={joinClassNames(styles.dateDialog, dateOnly && styles.dateDialogDateOnly, inlineDatePicker && styles.dateDialogInline)}
      role="dialog"
      onKeyDown={inlineDatePicker ? event=>{
        if(event.key!=="Escape")return;
        event.preventDefault();
        event.stopPropagation();
        closePicker();
      } : undefined}
      aria-label={t("{0} picker", label)}
    >
      <div className={styles.calendarHeader}>
        <button
          type="button"
          className={styles.calendarNavButton}
          aria-label={t("Previous month")}
          onClick={() => setViewDate(current => new Date(current.getFullYear(), current.getMonth() - 1, 1))}
        >
          {"<"}
        </button>
        <strong>{monthYearFormatter.format(viewDate)}</strong>
        <button
          type="button"
          className={styles.calendarNavButton}
          aria-label={t("Next month")}
          onClick={() => setViewDate(current => new Date(current.getFullYear(), current.getMonth() + 1, 1))}
        >
          {">"}
        </button>
      </div>

      <div className={styles.weekdayGrid} aria-hidden="true">
        {weekdayLabels.map(value => t(value)).map(day => (
          <span key={day}>{day}</span>
        ))}
      </div>

      <div className={styles.calendarGrid}>
        {calendarCells.map(cell => (
          <button
            key={cell.key}
            type="button"
            className={joinClassNames(
              styles.calendarDay,
              !cell.isCurrentMonth && styles.calendarDayMuted,
              cell.isToday && styles.calendarDayToday,
              cell.value === pickerParts.date && styles.calendarDaySelected,
            )}
            aria-pressed={cell.value === pickerParts.date}
            aria-label={inlineDatePicker ? dateTimeFormat("en-GB",{dateStyle:"full"}).format(getPickerBaseDate(cell.value)) : undefined}
            onClick={() => commitDateTime(cell.value)}
          >
            {cell.day}
          </button>
        ))}
      </div>

      <div className={styles.timePanel}>
        <div className={styles.timeStepper}>
          <button type="button" aria-label={t("Decrease hour")} onClick={() => stepHour(-1)}>
            -
          </button>
          <span>
            <strong>{padDatePart(pickerParts.hour)}</strong>
            <small>{t("Hour")}</small>
          </span>
          <button type="button" aria-label={t("Increase hour")} onClick={() => stepHour(1)}>
            +
          </button>
        </div>

        <span className={styles.timeColon}>:</span>

        <div className={styles.timeStepper}>
          <button type="button" aria-label={t("Decrease minute")} onClick={() => stepMinute(-5)}>
            -
          </button>
          <span>
            <strong>{padDatePart(pickerParts.minute)}</strong>
            <small>{t("Min")}</small>
          </span>
          <button type="button" aria-label={t("Increase minute")} onClick={() => stepMinute(5)}>
            +
          </button>
        </div>
      </div>

      <div className={styles.quickTimeGrid}>
        {quickTimes.map(time => (
          <button
            key={time}
            type="button"
            className={joinClassNames(styles.quickTimeButton, selectedTime === time && styles.quickTimeButtonActive)}
            onClick={() => commitQuickTime(time)}
          >
            {time}
          </button>
        ))}
      </div>

      <div className={styles.dateDialogActions}>
        <button
          type="button"
          className={styles.dateDialogAction}
          onClick={() => {
            onChange("");
            closePicker();
          }}
        >
          {t("Clear")}</button>
        <button type="button" className={styles.dateDialogActionPrimary} onClick={closePicker}>
          {t("Done")}</button>
      </div>
    </div>
  ) : null;

  return (
    <div className={styles.field}>
      <span className={styles.label}>{label}</span>
      <button
        type="button"
        ref={triggerRef}
        className={joinClassNames(styles.dateButton, isOpen && styles.dateButtonOpen, Boolean(error) && styles.dateButtonInvalid)}
        aria-expanded={isOpen}
        aria-label={inlineDatePicker ? label : undefined}
        aria-invalid={Boolean(error)}
        aria-describedby={errorId}
        onClick={openPicker}
      >
        <span className={styles.dateButtonValue}>{dateOnly ? formatLocalDate(value) : formatLocalDateTime(value)}</span>
        <span className={styles.dateButtonHint}>{t("Edit")}</span>
      </button>

      {isOpen && dateOnly && !inlineDatePicker ? createPortal(
        <div ref={dropdownRef} className={styles.datePortal} style={dropdownStyle}>{picker}</div>,
        document.body,
      ) : picker}

      {error ? <ErrorPill id={errorId}>{error}</ErrorPill> : null}
    </div>
  );
}

export function AvailabilityPublicationCard({
  publicationStatus,
  savedPublicationStatus,
  hasUnsavedChanges,
  employeeIds,
  visibleFrom,
  visibleTo,
  errors = {},
  headerRightSlot,
  onPublicationStatusChange,
  onVisibleFromChange,
  onVisibleToChange,
}: AvailabilityPublicationCardProps) {
  const fieldId = useId();

  return (
    <PublicationSection
      status={publicationStatus}
      savedStatus={savedPublicationStatus}
      hasUnsavedChanges={hasUnsavedChanges}
      employeeIds={employeeIds}
      publicAudienceHint={t("Public availability is visible only to assigned employees after saving.")}
      statusLabel={t("Publication status")}
      headerRightSlot={headerRightSlot}
      onStatusChange={onPublicationStatusChange}
    >
      <div className={styles.visibilityWindow}>
        <AvailabilityDateTimeField
          id={`${fieldId}-visible-from`}
          label={t("Visible From")}
          value={visibleFrom}
          error={errors.visibleFrom}
          defaultTime="09:00"
          onChange={onVisibleFromChange}
        />

        <AvailabilityDateTimeField
          id={`${fieldId}-visible-to`}
          label={t("Visible To")}
          value={visibleTo}
          error={errors.visibleTo}
          defaultTime="23:59"
          onChange={onVisibleToChange}
        />
      </div>
    </PublicationSection>
  );
}
