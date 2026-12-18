import { useLanguageRevision } from "@shared/i18n/useLanguageRevision";
import { usePublicHolidayVisibility } from "@app/providers/PublicHolidayVisibilityProvider";
import { getPolishPublicHoliday, type PolishPublicHoliday } from "@shared/lib/polishPublicHolidays";
import { t } from "@shared/i18n";
import { memo, useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { ShiftSwap } from "@entities/shift-swaps";
import type { ShiftCorrectionRequest } from "@entities/shift-corrections";
import { ContainerGraphCellSwapPopover } from "./ContainerGraphCellSwapPopover";
import { getManualShiftCellPreview } from "../model/manualShiftIntervals";
import type { CSSProperties, ClipboardEvent, DragEvent, FocusEvent, KeyboardEvent, MouseEvent, ReactNode } from "react";
import {
  GRAPH_EMPTY_MARK,
  buildGraphDayShiftStaffingCounts,
  formatGraphCellValueForDisplay,
  getGraphCellKey,
  getGraphDaysInMonth,
  getGraphWeekdayLabel,
  isGraphWeekend,
  normalizeGraphSwapCellValue,
  parseGraphCellContent,
  type GraphMatrixCellMap,
  type GraphMatrixColumn,
  type GraphRelatedScheduleHintDetail,
  type GraphRelatedScheduleHintDetailMap,
  type GraphMatrixStyleMap,
} from "@entities/containers/model/graphWorkspace";
import {
  formatBindKeyFromKeyboardEvent,
  isBindNavigationKey,
  isCommonEditorShortcut,
} from "@entities/availability-binds";
import type { Graph } from "@entities/containers/model/types";
import {
  buildMatrixAutoColumnWidths,
  MATRIX_COLUMN_MIN_WIDTH_PX,
} from "@entities/containers/model/matrixLayout";
import { DoubleCheckIcon, PlusIcon, ScheduleIcon, TrashIcon } from "@shared/ui/icons";
import { CardSection } from "@shared/ui/sections/CardSection";
import styles from "./ContainerGraphMatrix.module.css";

export type GraphMatrixSelectionMode = "replace" | "toggle" | "range";
export type ContainerGraphMatrixEditMode = "deferred" | "inline";
export type ContainerGraphMatrixEmptyCellVariant = "neutral" | "danger";

type ReadOnlyCellAdornment = { content: ReactNode; tone: string; count: number };

type ContainerGraphMatrixProps = {
  urlopCellKeys?: ReadonlySet<string>;
  urlopInfoLabels?: ReadonlyMap<string, string>;
  graph: Pick<Graph, "year" | "month"> & Partial<Pick<Graph, "shift1Time" | "shift2Time">>;
  columns: GraphMatrixColumn[];
  cellMap: GraphMatrixCellMap;
  visualHintMap?: GraphMatrixCellMap;
  mutedSuffixMap?: GraphMatrixCellMap;
  readOnlyCellAdornments?: ReadonlyMap<string, ReadOnlyCellAdornment>;
  visualHintDetailMap?: GraphRelatedScheduleHintDetailMap;
  lockVisualHintCells?: boolean;
  styleMap?: GraphMatrixStyleMap;
  dayConflictMap?: Record<number, boolean>;
  title?: ReactNode;
  helperText?: string;
  readOnly?: boolean;
  readOnlyCellKeys?: ReadonlySet<string>;
  lockedCellKeys?: ReadonlySet<string>;
  protectedCorrectionValues?: ReadonlyMap<string, string>;
  pendingCorrectionIds?: ReadonlyMap<string, number | null>;
  approvedCorrectionsByCell?: ReadonlyMap<string, ShiftCorrectionRequest>;
  onCorrectionDetails?: (id: number) => void;
  swapEventsByCell?: ReadonlyMap<string, readonly ShiftSwap[]>;
  swapHighlightColor?: string;
  manualSwapHighlightColor?: string;
  swapGraphId?: number | null;
  onSwapDetails?: (id: number) => void;
  onPendingCorrectionClick?: (requestId: number, trigger: HTMLButtonElement) => void;
  highlightReadOnlyEmpty?: boolean;
  emptyMessage?: string;
  className?: string;
  style?: CSSProperties;
  icon?: ReactNode;
  compactSize?: boolean;
  mobileReadOnlyViewport?: boolean;
  maxAutoColumnWidth?: number;
  neutralStyle?: boolean;
  regularCellText?: boolean;
  showColumnTotals?: boolean;
  showShiftStaffingCounts?: boolean;
  allowColumnResize?: boolean;
  stretchColumns?: boolean;
  compactHeader?: boolean;
  preserveShellHeightOnCompact?: boolean;
  editMode?: ContainerGraphMatrixEditMode;
  emptyCellVariant?: ContainerGraphMatrixEmptyCellVariant;
  cellErrors?: Record<string, string>;
  validationSignal?: number;
  toolbar?: ReactNode;
  headerClassName?: string;
  titleClassName?: string;
  headerRightClassName?: string;
  headerCenterSlot?: ReactNode;
  headerRightSlot?: ReactNode;
  bindValueByKey?: ReadonlyMap<string, string>;
  fillColorByKey?: ReadonlyMap<string, string>;
  textColorByKey?: ReadonlyMap<string, string>;
  selectedCellKeys?: string[];
  enableSelectionWhenReadOnly?: boolean;
  normalizeCellValue?: (employeeId: number, value: string) => string;
  onSelectedCellKeysChange?: (keys: string[]) => void;
  onColumnHeaderClick?: (column: GraphMatrixColumn) => void;
  onColumnHeaderAction?: (column: GraphMatrixColumn, anchor: HTMLElement) => void;
  openColumnMenuId?: number;
  onAddManualColumn?: (position: "start" | "end") => void;
  columnActionsDisabled?: boolean;
  onColumnMove?: (employeeId: number, targetEmployeeId: number) => void;
  pinnedColumnIds?: ReadonlySet<number>;
  correctionOnlyColumnIds?: ReadonlySet<number>;
  onColumnLabelChange?: (columnId: number, value: string) => void;
  onCellChange?: (employeeId: number, dayOfMonth: number, value: string) => void;
  onFillColorShortcut?: (fillColor: string, cellKeys: string[]) => void;
  onTextColorShortcut?: (textColor: string, cellKeys: string[]) => void;
  onVisualHintClick?: (detail: GraphRelatedScheduleHintDetail) => void;
  onVisualHintCellClick?: (employeeId: number, dayOfMonth: number) => void;
};

type MatrixDay = {
  holiday: PolishPublicHoliday | null;
  dayOfMonth: number;
  label: string;
  isWeekend: boolean;
  hasConflict: boolean;
};

type MatrixSelectionTarget =
  | {
    type: "cell";
    employeeId: number;
    dayOfMonth: number;
    cellKey: string;
    selectionKey: string;
  }
  | {
    type: "day";
    dayOfMonth: number;
    selectionKey: string;
  };

type MatrixDayStyleMeta = {
  inlineStyle: CSSProperties;
};

type MatrixColumnResizeSession = {
  employeeId: number;
  startClientX: number;
  startWidth: number;
};

type MatrixEditorSelectionBehavior = "select-all" | "caret-end";

type MatrixValueCellProps = {
  statusReadOnly: boolean;
  isLocked?: boolean;
  pendingCorrectionId?: number | null;
  approvedCorrectionId?: number;
  correctionOpen?: boolean;
  onApprovedClick: (cellKey: string, anchor: HTMLButtonElement, id: number) => void;
  swapColor?: string;
  swapOpen?: boolean;
  onSwapClick: (cellKey: string, anchor: HTMLButtonElement) => void;
  onPendingCorrectionClick?: (requestId: number, trigger: HTMLButtonElement) => void;
  activeManualPreviewCellKey: string | null;
  onManualPreviewActivate: (cellKey: string) => void;
  onManualPreviewDeactivate: (cellKey: string) => void;
  isManualColumn: boolean;
  cellKey: string;
  employeeId: number;
  dayOfMonth: number;
  columnLabel: string;
  value: string;
  visualHint?: string;
  urlopLabel?: string;
  mutedSuffix?: string;
  readOnlyAdornment?: ReadOnlyCellAdornment;
  lockVisualHint?: boolean;
  error?: string;
  isEmpty: boolean;
  isSelected: boolean;
  hasRowGuide: boolean;
  isEditing: boolean;
  readOnly: boolean;
  isWeekend: boolean;
  editMode: ContainerGraphMatrixEditMode;
  emptyCellVariant: ContainerGraphMatrixEmptyCellVariant;
  highlightReadOnlyEmpty: boolean;
  interactionEnabled: boolean;
  selectionEnabled: boolean;
  backgroundColor?: string | null;
  textColor?: string | null;
  editorValue?: string;
  editorSelectionBehavior?: MatrixEditorSelectionBehavior;
  onFocusTargetRef?: (element: HTMLButtonElement | HTMLInputElement | null) => void;
  onEditorValueChange: (value: string) => void;
  onEditorBlur: () => void;
  onInlineValueChange?: (value: string) => void;
  onInlineValueCommit?: (value: string) => void;
  onVisualHintClick?: () => void;
};

type MatrixDayCellProps = {
  day: MatrixDay;
  shiftStaffingCounts?: number[];
  selectionEnabled: boolean;
  isSelected: boolean;
  hasRowGuide: boolean;
  inlineStyle: CSSProperties;
};

const EMPTY_STYLE = {} as CSSProperties;
const NOOP = () => {};
function joinClassNames(...values: Array<string | undefined | false>) {
  return values.filter(Boolean).join(" ");
}

function arraysEqual(left: string[], right: string[]) {
  return left.length === right.length && left.every((value, index) => value === right[index]);
}

function parseSelectedCellKey(cellKey: string) {
  const [employeeIdValue, dayValue] = cellKey.split(":");

  return {
    employeeId: Number(employeeIdValue),
    dayOfMonth: Number(dayValue),
  };
}

function buildRangeCellKeys(anchorKey: string, targetKey: string, employeeIds: number[]) {
  const anchor = parseSelectedCellKey(anchorKey);
  const target = parseSelectedCellKey(targetKey);
  const anchorEmployeeIndex = employeeIds.indexOf(anchor.employeeId);
  const targetEmployeeIndex = employeeIds.indexOf(target.employeeId);

  if (anchorEmployeeIndex < 0 || targetEmployeeIndex < 0) {
    return [targetKey];
  }

  const startEmployeeIndex = Math.min(anchorEmployeeIndex, targetEmployeeIndex);
  const endEmployeeIndex = Math.max(anchorEmployeeIndex, targetEmployeeIndex);
  const startDay = Math.min(anchor.dayOfMonth, target.dayOfMonth);
  const endDay = Math.max(anchor.dayOfMonth, target.dayOfMonth);
  const cellKeys: string[] = [];

  for (let dayOfMonth = startDay; dayOfMonth <= endDay; dayOfMonth += 1) {
    for (let employeeIndex = startEmployeeIndex; employeeIndex <= endEmployeeIndex; employeeIndex += 1) {
      cellKeys.push(getGraphCellKey(employeeIds[employeeIndex], dayOfMonth));
    }
  }

  return cellKeys;
}

function buildRowSelectionKeys(dayOfMonth: number, employeeIds: number[]) {
  return employeeIds.map(employeeId => getGraphCellKey(employeeId, dayOfMonth));
}

function buildDayRangeSelectionKeys(anchorKey: string, targetDayOfMonth: number, employeeIds: number[]) {
  const anchor = parseSelectedCellKey(anchorKey);
  const startDay = Math.min(anchor.dayOfMonth, targetDayOfMonth);
  const endDay = Math.max(anchor.dayOfMonth, targetDayOfMonth);
  const cellKeys: string[] = [];

  for (let dayOfMonth = startDay; dayOfMonth <= endDay; dayOfMonth += 1) {
    cellKeys.push(...buildRowSelectionKeys(dayOfMonth, employeeIds));
  }

  return cellKeys;
}

function getNextColumnCellKey(employeeId: number, dayOfMonth: number, lastDayOfMonth: number) {
  const nextDayOfMonth = dayOfMonth < lastDayOfMonth ? dayOfMonth + 1 : dayOfMonth;
  return getGraphCellKey(employeeId, nextDayOfMonth);
}

function isDirectCellInputKey(event: KeyboardEvent<HTMLTableElement>) {
  return !event.ctrlKey && !event.metaKey && !event.altKey && event.key.length === 1 && event.key !== " ";
}

function normalizePastedCellValue(value: string) {
  return value.replace(/\r\n|\r|\n/g, " ");
}

function resolveCellNavigationDirection(key: string) {
  if (key === "ArrowUp") {
    return "up" as const;
  }

  if (key === "ArrowDown") {
    return "down" as const;
  }

  if (key === "ArrowLeft") {
    return "left" as const;
  }

  if (key === "ArrowRight") {
    return "right" as const;
  }

  return null;
}

function toggleSelection(currentSelection: string[], keys: string[]) {
  const nextSelection = new Set(currentSelection);
  const shouldRemove = keys.every(key => nextSelection.has(key));

  keys.forEach(key => {
    if (shouldRemove) {
      nextSelection.delete(key);
      return;
    }

    nextSelection.add(key);
  });

  return [...nextSelection];
}

function getUniformStyleValue(values: Array<string | null | undefined>) {
  const firstDefinedValue = values.find(value => value !== undefined);
  if (firstDefinedValue === undefined || firstDefinedValue === null) {
    return null;
  }

  return values.every(value => (value ?? null) === firstDefinedValue) ? firstDefinedValue : null;
}

function getSelectionTarget(target: EventTarget | null) {
  if (!(target instanceof HTMLElement) || target.closest("[data-matrix-status-control]")) {
    return null;
  }

  const targetElement = target.closest<HTMLElement>("[data-matrix-target]");
  if (!targetElement) {
    return null;
  }

  const selectionType = targetElement.dataset.matrixTarget;

  if (selectionType === "cell") {
    const employeeId = Number(targetElement.dataset.employeeId);
    const dayOfMonth = Number(targetElement.dataset.dayOfMonth);
    const cellKey = targetElement.dataset.cellKey;

    if (!Number.isFinite(employeeId) || !Number.isFinite(dayOfMonth) || !cellKey) {
      return null;
    }

    return {
      type: "cell",
      employeeId,
      dayOfMonth,
      cellKey,
      selectionKey: cellKey,
    } satisfies MatrixSelectionTarget;
  }

  if (selectionType === "day") {
    const dayOfMonth = Number(targetElement.dataset.dayOfMonth);

    if (!Number.isFinite(dayOfMonth)) {
      return null;
    }

    return {
      type: "day",
      dayOfMonth,
      selectionKey: `day:${dayOfMonth}`,
    } satisfies MatrixSelectionTarget;
  }

  return null;
}

const MatrixDayCell = memo(function MatrixDayCell({
  day,
  shiftStaffingCounts,
  selectionEnabled,
  isSelected,
  hasRowGuide,
  inlineStyle,
}: MatrixDayCellProps) {
  useLanguageRevision();
  const staffingLabel = shiftStaffingCounts?.join(",") ?? "";
  const staffingDescription = shiftStaffingCounts
    ?.map((count, index) => t("Shift {0}: {1} {2}", index + 1, count, count === 1 ? t("employee") : t("employees")))
    .join("; ");

  return (
    <th
      className={joinClassNames(
        styles.dayCell,
        day.hasConflict && styles.dayCellConflict,
        hasRowGuide && styles.dayCellRowGuide,
        isSelected && styles.dayCellSelected,
      )}
      style={inlineStyle}
      title={day.holiday ? t(day.holiday.name) : undefined}
      aria-label={day.holiday ? `${day.label}: ${t("Holiday")}, ${t(day.holiday.name)}` : undefined}
      data-matrix-target={selectionEnabled ? "day" : undefined}
      data-day-of-month={selectionEnabled ? day.dayOfMonth : undefined}
    >
      <span
        className={joinClassNames(
          styles.dayButton,
          Boolean(day.holiday) && styles.dayButtonHoliday,
          shiftStaffingCounts && styles.dayButtonWithStaffing,
          isSelected && styles.dayButtonSelected,
        )}
      >
        {shiftStaffingCounts ? (
          <span className={styles.shiftStaffingBadge} aria-label={staffingDescription} title={staffingDescription}>
            {staffingLabel}
          </span>
        ) : null}
        <span className={styles.dayLabel}>{day.label}</span>
        {day.holiday ? <small className={styles.holidayCompactLabel}>{t("Holiday short")}</small> : null}
      </span>
    </th>
  );
});

function getManualPreviewPosition(rect: DOMRect, count: number, viewportWidth: number, viewportHeight: number) {
  const VIEWPORT_GUTTER = 8;
  const TRIGGER_GAP = 8;
  const PREFERRED_WIDTH = 220;
  const MAX_HEIGHT = 320;
  const width = Math.min(PREFERRED_WIDTH, Math.max(1, viewportWidth - 2 * VIEWPORT_GUTTER));
  const viewportCap = Math.max(1, viewportHeight - 2 * VIEWPORT_GUTTER);
  const estimatedHeight = Math.min(MAX_HEIGHT, count * 28 + 18);
  const rightRoom = viewportWidth - rect.right - TRIGGER_GAP - VIEWPORT_GUTTER;
  const leftRoom = rect.left - TRIGGER_GAP - VIEWPORT_GUTTER;
  const clamp = (value: number, size: number, viewport: number) =>
    Math.max(Math.min(VIEWPORT_GUTTER, Math.max(0, viewport - size)), Math.min(value, viewport - VIEWPORT_GUTTER - size));
  let left: number;
  let top: number;
  let maxHeight = Math.min(MAX_HEIGHT, viewportCap);
  if (rightRoom >= width || leftRoom >= width) {
    left = rightRoom >= width ? rect.right + TRIGGER_GAP : rect.left - TRIGGER_GAP - width;
    top = rect.top + rect.height / 2 - Math.min(estimatedHeight, maxHeight) / 2;
  } else {
    const below = viewportHeight - rect.bottom - TRIGGER_GAP - VIEWPORT_GUTTER;
    const above = rect.top - TRIGGER_GAP - VIEWPORT_GUTTER;
    const preferBelow = below >= estimatedHeight || below >= above;
    maxHeight = Math.max(1, Math.min(MAX_HEIGHT, viewportCap, preferBelow ? below : above));
    left = rect.left;
    top = preferBelow ? rect.bottom + TRIGGER_GAP : rect.top - TRIGGER_GAP - Math.min(estimatedHeight, maxHeight);
  }
  return { left: clamp(left, width, viewportWidth), top: clamp(top, Math.min(estimatedHeight, maxHeight), viewportHeight), width, maxHeight };
}

const MatrixValueCell = memo(function MatrixValueCell({
  statusReadOnly,
  isLocked,
  pendingCorrectionId,
  approvedCorrectionId,
  correctionOpen,
  onApprovedClick,
  swapColor,
  swapOpen,
  onSwapClick,
  onPendingCorrectionClick,
  activeManualPreviewCellKey,
  onManualPreviewActivate,
  onManualPreviewDeactivate,
  isManualColumn,
  cellKey,
  employeeId,
  dayOfMonth,
  columnLabel,
  value,
  visualHint,
  urlopLabel,
  mutedSuffix,
  readOnlyAdornment,
  lockVisualHint,
  error,
  isEmpty,
  isSelected,
  hasRowGuide,
  isEditing,
  readOnly,
  isWeekend,
  editMode,
  emptyCellVariant,
  highlightReadOnlyEmpty,
  interactionEnabled,
  selectionEnabled,
  backgroundColor,
  textColor,
  editorValue,
  editorSelectionBehavior = "select-all",
  onFocusTargetRef,
  onEditorValueChange,
  onEditorBlur,
  onInlineValueChange,
  onInlineValueCommit,
  onVisualHintClick,
}: MatrixValueCellProps) {
  useLanguageRevision();
  const visualHintClickTimeoutRef = useRef<number | null>(null);
  const correctionPress = useRef<{ x: number; y: number; moved: boolean } | null>(null);
  const trimmedVisualHint = visualHint?.trim() ?? "";
  const hasVisualHint = Boolean(trimmedVisualHint);
  const isLockedVisualHint = Boolean(lockVisualHint && isEmpty && hasVisualHint);
  const trimmedMutedSuffix = mutedSuffix?.trim() ?? "";
  const renderedValue = isEmpty && hasVisualHint ? trimmedVisualHint : value;
  const rawRenderedPrefix = trimmedMutedSuffix && renderedValue.endsWith(trimmedMutedSuffix)
    ? renderedValue.slice(0, -trimmedMutedSuffix.length).replace(/,\s*$/, "")
    : renderedValue;
  const isTextValue = parseGraphCellContent(rawRenderedPrefix).kind === "text";
  const renderedPrefix = formatGraphCellValueForDisplay(rawRenderedPrefix);
  const renderedContent = urlopLabel ? <span className={styles.urlopBadge} title={urlopLabel}>UR</span> : trimmedMutedSuffix ? (
    <>
      {renderedPrefix ? renderedPrefix + ",\u00a0" : null}
      <span className={styles.mutedSuffix}>{trimmedMutedSuffix}</span>
    </>
  ) : renderedPrefix;
  const cellTitle = error ?? urlopLabel ?? (hasVisualHint
    ? joinClassNames(!isEmpty && value, t("Also works in: {0}", trimmedVisualHint))
    : value);
  const interactiveCellTitle =
    hasVisualHint && onVisualHintClick
      ? t("{0}. Click for details.", cellTitle)
      : cellTitle;
  const isInlineEditing = !readOnly && editMode === "inline";
  const preview = isManualColumn && !isEmpty && !isEditing && !isInlineEditing && !hasVisualHint && !trimmedMutedSuffix
    ? getManualShiftCellPreview(value) : null;
  const moreRef = useRef<HTMLButtonElement>(null);
  const tooltipRef = useRef<HTMLDivElement>(null);
  const closeTimer = useRef<number | null>(null);
  const hoverOpenTimer = useRef<number | null>(null);
  const tooltipId = useId();
  const [popup, setPopup] = useState<{ value: string; mode: "hover" | "click"; left: number; top: number; width: number; maxHeight: number } | null>(null);
  const popupOpen = Boolean(popup && popup.value === value && preview && activeManualPreviewCellKey === cellKey);
  const cancelClose = useCallback(() => {
    if (closeTimer.current !== null) window.clearTimeout(closeTimer.current);
    closeTimer.current = null;
  }, []);
  const cancelPendingHoverOpen = useCallback(() => {
    if (hoverOpenTimer.current !== null) window.clearTimeout(hoverOpenTimer.current);
    hoverOpenTimer.current = null;
  }, []);
  const closePopup = useCallback(() => {
    cancelPendingHoverOpen();
    cancelClose();
    setPopup(null);
    onManualPreviewDeactivate(cellKey);
  }, [cancelPendingHoverOpen, cancelClose, onManualPreviewDeactivate, cellKey]);
  const scheduleClose = () => {
    cancelClose();
    closeTimer.current = window.setTimeout(closePopup, 150);
  };
  const openPopup = (mode: "hover" | "click" = "hover") => {
    cancelClose();
    const trigger = moreRef.current;
    if (!trigger?.isConnected || !preview) return closePopup();
    const rect = trigger.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0 ||
      ![rect.left, rect.top, rect.right, rect.bottom, rect.width, rect.height, window.innerWidth, window.innerHeight].every(Number.isFinite)) return closePopup();
    setPopup({ value, mode, ...getManualPreviewPosition(rect, preview.remaining.length, window.innerWidth, window.innerHeight) });
    onManualPreviewActivate(cellKey);
  };
  useEffect(() => {
    if (!popupOpen) return;
    const close = closePopup;
    const outside = (event: globalThis.PointerEvent) => {
      if (!moreRef.current?.contains(event.target as Node) && !tooltipRef.current?.contains(event.target as Node)) close();
    };
    const scroll = (event: Event) => {
      if (!(event.target instanceof Node) || !tooltipRef.current?.contains(event.target)) close();
    };
    const escape = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") { event.stopPropagation(); close(); }
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    window.addEventListener("scroll", scroll, true);
    window.addEventListener("resize", close);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
      window.removeEventListener("scroll", scroll, true);
      window.removeEventListener("resize", close);
    };
  }, [popupOpen, closePopup]);
  useEffect(() => {
    if (activeManualPreviewCellKey !== null && activeManualPreviewCellKey !== cellKey) cancelPendingHoverOpen();
  }, [activeManualPreviewCellKey, cellKey, cancelPendingHoverOpen]);
  const previewEligible = Boolean(preview);
  useEffect(() => {
    closePopup();
  }, [value, isEditing, previewEligible, closePopup]);
  useEffect(() => () => {
    cancelPendingHoverOpen();
    cancelClose();
  }, [cancelPendingHoverOpen, cancelClose]);
  const pendingLabel = pendingCorrectionId === null ? t("The schedule or request changed. Refresh and try again.")
    : t("Review request");
  const hasPendingCorrection = pendingCorrectionId !== undefined;
  const unchanged = editorValue === undefined || normalizeGraphSwapCellValue(editorValue) === normalizeGraphSwapCellValue(value);
  const visibleSwap = unchanged ? swapColor : null;
  const visibleApproval = unchanged && approvedCorrectionId != null;
  const hasStatuses = Boolean(visibleSwap || visibleApproval || hasPendingCorrection || isLocked);
  const cellFill = backgroundColor ?? (hasPendingCorrection ? "#ffe3c2" : visibleSwap ?? (isLocked ? "#e5e7eb" : null));
  const inlineStyle = {
    ...(cellFill ? { backgroundColor: cellFill, "--matrix-cell-fill": cellFill } :
      visibleApproval ? { "--matrix-cell-fill": "#dbeafe" } : {}),
    ...(textColor ? { color: textColor } : {}),
  } as CSSProperties;
  const hasReviewAction = !statusReadOnly && !isLocked && hasPendingCorrection;
  const cellStatusLabel = joinClassNames(
    isLocked && t("Locked cell"),
    hasPendingCorrection && (statusReadOnly || isLocked) && t("Pending correction"),
    hasReviewAction && pendingLabel,
  );
  const isSelectionOnlyReadOnlyCell = readOnly && selectionEnabled;
  const isDangerEmpty = !cellFill && (isEmpty || Boolean(urlopLabel)) && emptyCellVariant === "danger";
  const isInteractiveVisualHint = hasVisualHint && Boolean(onVisualHintClick);
  const clearVisualHintClickTimeout = () => {
    if (visualHintClickTimeoutRef.current !== null) {
      window.clearTimeout(visualHintClickTimeoutRef.current);
      visualHintClickTimeoutRef.current = null;
    }
  };

  useEffect(() => () => {
    clearVisualHintClickTimeout();
  }, []);

  const handleVisualHintButtonClick = (event: MouseEvent<HTMLButtonElement>) => {
    if (!onVisualHintClick) {
      return;
    }

    if (event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) {
      return;
    }

    event.preventDefault();
    event.stopPropagation();
    clearVisualHintClickTimeout();

    if (event.detail > 1) {
      return;
    }

    visualHintClickTimeoutRef.current = window.setTimeout(() => {
      visualHintClickTimeoutRef.current = null;
      onVisualHintClick();
    }, 180);
  };

  const handleVisualHintButtonDoubleClick = () => {
    clearVisualHintClickTimeout();
  };

  const renderRelatedValue = (interactive=false, primary=renderedContent) => {
    const hintClasses=joinClassNames(styles.relatedShopValue,!isEmpty&&styles.visualHintValue,
      interactive&&styles.visualHintButton);
    const hintText=isEmpty?renderedContent:trimmedVisualHint;
    return (
      <span className={styles.relatedCellValues}>
        {!isEmpty&&<span className={joinClassNames(styles.visualHintCurrentValue,isTextValue&&styles.textValue)}
          data-matrix-shift-label>{primary},{"\u00a0"}</span>}
        {interactive ? <button type="button" ref={onFocusTargetRef} className={hintClasses}
          data-matrix-related-schedules aria-label={t("{0} day {1}",columnLabel,dayOfMonth)}
          aria-invalid={Boolean(error)} title={interactiveCellTitle}
          onClick={handleVisualHintButtonClick} onDoubleClick={handleVisualHintButtonDoubleClick}>
          {hintText}
        </button> : <span className={hintClasses} data-matrix-related-schedules>{hintText}</span>}
      </span>
    );
  };

  const handleEditorFocus = (event: FocusEvent<HTMLInputElement>) => {
    if (editorSelectionBehavior === "caret-end") {
      const { value: currentValue } = event.currentTarget;
      event.currentTarget.setSelectionRange(currentValue.length, currentValue.length);
      return;
    }

    event.currentTarget.select();
  };

  const editor = !isLockedVisualHint && (isInlineEditing || isEditing) ? (
    <input
      autoFocus={!isInlineEditing}
      ref={onFocusTargetRef}
      className={joinClassNames(styles.cellEditor, isTextValue && styles.textValue,
        isEmpty && styles.cellValueEmpty, isDangerEmpty && styles.dangerEmptyValue)}
      value={isInlineEditing ? value : editorValue ?? value}
      onChange={event => {
        if (isInlineEditing) onInlineValueChange?.(event.target.value);
        else onEditorValueChange(event.target.value);
      }}
      onBlur={event => {
        if (isInlineEditing) onInlineValueCommit?.(event.target.value);
        else onEditorBlur?.();
      }}
      onFocus={handleEditorFocus}
      aria-label={t("{0} day {1}", columnLabel, dayOfMonth)}
      aria-invalid={Boolean(error)}
      title={interactiveCellTitle}
      data-matrix-editor="true"
    />
  ) : null;
  const showRelatedStatus = hasStatuses && hasVisualHint && !editor;
  const statusContent = statusReadOnly || (!isLocked && !hasPendingCorrection)
    ? renderedContent
    : isLocked && !hasPendingCorrection && urlopLabel
      ? "UR"
      : formatGraphCellValueForDisplay(value);

  return (
    <td
      className={joinClassNames(
        styles.matrixCell,
        urlopLabel && isInlineEditing && styles.urlopInfoCell,
        isEmpty && styles.emptyCell,
        isDangerEmpty && styles.emptyCellDanger,
        isDangerEmpty && isWeekend && styles.emptyCellDangerWeekend,
        readOnly && isEmpty && !cellFill && highlightReadOnlyEmpty && styles.readonlyEmptyCell,
        readOnly && isDangerEmpty && styles.readonlyEmptyCellDanger,
        readOnly && isDangerEmpty && isWeekend && styles.readonlyEmptyCellDangerWeekend,
        error && styles.errorCell,
        hasRowGuide && styles.rowGuideCell,
        isSelected && styles.selectedCell,
        isEditing && styles.editingCell,
      )}
      style={inlineStyle}
      data-cell-fill={Boolean(cellFill) || undefined}
      data-cell-adornment-tone={readOnlyAdornment?.tone}
      data-cell-adornment-count={readOnlyAdornment?.count}
      data-matrix-target={interactionEnabled ? "cell" : undefined}
      data-employee-id={interactionEnabled ? employeeId : undefined}
      data-day-of-month={interactionEnabled ? dayOfMonth : undefined}
      data-cell-key={interactionEnabled ? cellKey : undefined}
    >
      <div className={styles.cellSurface}>
        {urlopLabel && isInlineEditing ? <span className={styles.urlopBadge} title={urlopLabel}>UR</span> : null}
        {hasStatuses || editor ? (
          <div className={hasStatuses ? styles.cellStatuses : undefined}
            data-swap={Boolean(visibleSwap) || undefined} data-correction={hasPendingCorrection || undefined} data-locked={isLocked || undefined}>
            {hasStatuses && (
              <div className={styles.cellStatusBadge}>
                {visibleSwap && (
                  <button type="button" className={joinClassNames(styles.cellStatusIcon, styles.swapStatusIcon)}
                    data-matrix-status-control
                    aria-label={t("Swap")} aria-haspopup="dialog" aria-expanded={Boolean(swapOpen)}
                    onMouseDown={event => event.stopPropagation()} onDoubleClick={event => event.stopPropagation()}
                    onKeyDown={event => event.stopPropagation()} onClick={event => {
                      event.stopPropagation();
                      onSwapClick(cellKey, event.currentTarget);
                    }} />
                )}
                {visibleApproval && (
                  <button type="button" className={joinClassNames(styles.cellStatusIcon, styles.approvedStatusIcon)}
                    data-matrix-status-control aria-label={t("Correction approved")} title={t("Correction approved")}
                    aria-haspopup="dialog" aria-expanded={Boolean(correctionOpen)}
                    onMouseDown={event => event.stopPropagation()} onDoubleClick={event => event.stopPropagation()}
                    onKeyDown={event => event.stopPropagation()} onClick={event => {
                      event.stopPropagation();
                      onApprovedClick(cellKey, event.currentTarget, approvedCorrectionId);
                    }}><DoubleCheckIcon size={15} aria-hidden="true" /></button>
                )}
                {hasPendingCorrection && (hasReviewAction && pendingCorrectionId != null ? (
                  <button type="button" className={joinClassNames(styles.cellStatusIcon, styles.correctionStatusIcon)}
                    data-matrix-status-control
                    aria-label={pendingLabel} onMouseDown={event => event.stopPropagation()}
                    onDoubleClick={event => event.stopPropagation()} onKeyDown={event => event.stopPropagation()}
                    onClick={event => {
                      event.stopPropagation();
                      onPendingCorrectionClick?.(pendingCorrectionId, event.currentTarget);
                    }} />
                ) : <span className={joinClassNames(styles.cellStatusIcon, styles.correctionStatusIcon)}
                  aria-hidden="true" data-matrix-status-control />)}
                {isLocked && <span className={joinClassNames(styles.cellStatusIcon, styles.lockStatusIcon)}
                  title={t("Locked cell")} aria-hidden="true" data-matrix-status-control
                  onMouseDown={event => event.stopPropagation()} onClick={event => event.stopPropagation()}
                  onDoubleClick={event => event.stopPropagation()} />}
              </div>
            )}
          {editor ?? <button type="button" ref={onFocusTargetRef} className={joinClassNames(styles.cellButton,styles.statusValue,statusReadOnly&&styles.readonlyValue,
            !showRelatedStatus&&isTextValue&&styles.textValue,
            showRelatedStatus&&isEmpty&&styles.visualHintValue,hasReviewAction&&styles.correctionReviewValue)}
            aria-label={joinClassNames(cellStatusLabel, t("{0} day {1}", columnLabel, dayOfMonth),
              (cellStatusLabel || (showRelatedStatus && !isEmpty)) && value,
              showRelatedStatus && t("Also works in: {0}", trimmedVisualHint))}
            title={hasReviewAction && !isLocked ? joinClassNames(pendingLabel, showRelatedStatus && cellTitle) :
              joinClassNames(cellStatusLabel, isLocked && !statusReadOnly ? cellTitle : interactiveCellTitle)}
            aria-invalid={Boolean(error)} aria-disabled={hasReviewAction && pendingCorrectionId === null}
            onKeyDown={event => {
              if ((hasReviewAction || isInteractiveVisualHint) && (event.key === "Enter" || event.key === " ")) {
                if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) event.preventDefault();
                event.stopPropagation();
              }
            }}
            onPointerDown={event => { correctionPress.current = { x: event.clientX, y: event.clientY, moved: false }; }}
            onPointerMove={event => {
              const press = correctionPress.current;
              if (press && (Math.abs(event.clientX - press.x) > 5 || Math.abs(event.clientY - press.y) > 5)) press.moved = true;
            }}
            onClick={event => {
              if (event.detail > 0 && correctionPress.current?.moved) return;
              if (hasReviewAction && pendingCorrectionId != null && !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
                onPendingCorrectionClick?.(pendingCorrectionId, event.currentTarget);
              } else if (!hasReviewAction && isInteractiveVisualHint) {
                handleVisualHintButtonClick(event);
              }
            }}>
            {showRelatedStatus ? renderRelatedValue(false,statusContent) : <span className={joinClassNames(styles.plainCellValue,isTextValue&&styles.textValue)}>{statusContent}</span>}
          </button>}
          </div>
        ) : preview && !readOnlyAdornment ? (
          <div className={styles.manualShiftValue}>
            {readOnly && !isSelectionOnlyReadOnlyCell ? (
              <span className={joinClassNames(styles.manualShiftPrimary, styles.manualShiftPrimaryTarget)} title={value}>{preview.first}</span>
            ) : (
              <button type="button" ref={onFocusTargetRef}
                className={joinClassNames(styles.cellButton, styles.manualShiftPrimary, styles.manualShiftPrimaryTarget)}
                aria-label={t("{0} day {1}", columnLabel, dayOfMonth)} aria-invalid={Boolean(error)} title={value}>
                {preview.first}
              </button>
            )}
            <span>, </span>
            <button type="button" ref={moreRef} className={styles.manualShiftMoreButton}
              aria-label={`${t("More")}: ${t("Shifts")}`} aria-expanded={popupOpen}
              aria-controls={popupOpen ? tooltipId : undefined}
              onPointerEnter={event => {
                if (event.pointerType !== "mouse") return;
                cancelClose();
                if (popupOpen) return;
                cancelPendingHoverOpen();
                hoverOpenTimer.current = window.setTimeout(() => {
                  hoverOpenTimer.current = null;
                  openPopup("hover");
                }, 160);
              }}
              onPointerLeave={event => {
                if (event.pointerType === "mouse") { cancelPendingHoverOpen(); scheduleClose(); }
              }}
              onPointerDown={event => event.stopPropagation()} onMouseDown={event => event.stopPropagation()}
              onDoubleClick={event => event.stopPropagation()}
              onClick={event => {
                event.stopPropagation(); cancelPendingHoverOpen(); cancelClose();
                if (popupOpen && popup?.mode === "click") closePopup(); else openPopup("click");
              }}
              onKeyDown={event => { event.stopPropagation(); if (event.key === "Escape") closePopup(); }}
              onKeyUp={event => event.stopPropagation()}>
              {t("More")}
            </button>
            {popupOpen && popup && createPortal(
              <div ref={tooltipRef} id={tooltipId} role="tooltip" className={styles.manualShiftTooltip}
                style={{ left: popup.left, top: popup.top, width: popup.width, maxHeight: popup.maxHeight }}
                onPointerEnter={cancelClose} onPointerLeave={event => { if (event.pointerType === "mouse") scheduleClose(); }}
                onPointerDown={event => event.stopPropagation()} onMouseDown={event => event.stopPropagation()}
                onClick={event => event.stopPropagation()} onDoubleClick={event => event.stopPropagation()}
                onKeyDown={event => { event.stopPropagation(); if (event.key === "Escape") closePopup(); }}>
                {preview.remaining.map((interval, index) => <div key={index} className={styles.manualShiftTooltipItem}>{interval}</div>)}
              </div>, document.body,
            )}
          </div>
        ) : readOnly && !isSelectionOnlyReadOnlyCell ? (
          isInteractiveVisualHint ? (
            <div
              className={joinClassNames(
                styles.visualHintShell,
                styles.readonlyValue,
                isEmpty && styles.cellValueEmpty,
                isDangerEmpty && styles.dangerEmptyValue,
                isEmpty && hasVisualHint && styles.visualHintValue,
              )}
              title={interactiveCellTitle}
            >
              {renderRelatedValue(true)}
            </div>
          ) : (
            <span
              className={joinClassNames(
                styles.readonlyValue,
                isTextValue && styles.textValue,
                isEmpty && styles.cellValueEmpty,
                isDangerEmpty && styles.dangerEmptyValue,
                isEmpty && hasVisualHint && styles.visualHintValue,
              )}
              title={interactiveCellTitle}
            >
              {hasVisualHint?renderRelatedValue():<span className={joinClassNames(styles.plainCellValue,isTextValue&&styles.textValue)}>{renderedContent}</span>}
            </span>
          )
        ) : isInteractiveVisualHint ? (
          <div
            className={joinClassNames(
              styles.visualHintShell,
              isEmpty && styles.cellValueEmpty,
              isDangerEmpty && styles.dangerEmptyValue,
              isEmpty && hasVisualHint && styles.visualHintValue,
            )}
            title={interactiveCellTitle}
          >
            {renderRelatedValue(true)}
          </div>
        ) : (
          <button
            type="button"
            ref={onFocusTargetRef}
            className={joinClassNames(
              styles.cellButton,
              readOnly && styles.readonlyValue,
              isTextValue && styles.textValue,
              isEmpty && styles.cellValueEmpty,
              isDangerEmpty && styles.dangerEmptyValue,
              isEmpty && hasVisualHint && styles.visualHintValue,
            )}
            aria-label={t("{0} day {1}", columnLabel, dayOfMonth)}
            aria-invalid={Boolean(error)}
            title={interactiveCellTitle}
          >
            {hasVisualHint?renderRelatedValue():<span className={joinClassNames(styles.plainCellValue,isTextValue&&styles.textValue)}>{renderedContent}</span>}
          </button>
        )}
        {readOnlyAdornment && <span className={styles.readOnlyAdornment}>{readOnlyAdornment.content}</span>}
      </div>
    </td>
  );
});

export function ContainerGraphMatrix({
  graph,
  columns,
  cellMap,
  visualHintMap = {},
  mutedSuffixMap = {},
  readOnlyCellAdornments,
  visualHintDetailMap = {},
  lockVisualHintCells = false,
  styleMap = {},
  dayConflictMap = {},
  title = t("Schedule Matrix"),
  helperText,
  readOnly = false,
  readOnlyCellKeys,
  lockedCellKeys,
  protectedCorrectionValues,
  pendingCorrectionIds,
  approvedCorrectionsByCell,
  onCorrectionDetails,
  swapEventsByCell,
  swapHighlightColor,
  manualSwapHighlightColor,
  swapGraphId,
  onSwapDetails,
  onPendingCorrectionClick,
  urlopCellKeys,
  urlopInfoLabels,
  highlightReadOnlyEmpty = false,
  emptyMessage,
  className,
  style,
  icon = <ScheduleIcon size={18} />,
  compactSize = false,
  mobileReadOnlyViewport = false,
  maxAutoColumnWidth,
  neutralStyle = false,
  regularCellText = false,
  showColumnTotals = true,
  showShiftStaffingCounts = false,
  allowColumnResize = true,
  stretchColumns = true,
  compactHeader = false,
  preserveShellHeightOnCompact = false,
  editMode = "deferred",
  emptyCellVariant = "neutral",
  cellErrors = {},
  validationSignal = 0,
  toolbar,
  headerClassName,
  titleClassName,
  headerRightClassName,
  headerCenterSlot,
  headerRightSlot,
  bindValueByKey,
  fillColorByKey,
  textColorByKey,
  selectedCellKeys = [],
  enableSelectionWhenReadOnly = false,
  normalizeCellValue,
  onSelectedCellKeysChange,
  onColumnHeaderClick,
  onColumnHeaderAction,
  openColumnMenuId,
  onAddManualColumn,
  columnActionsDisabled = false,
  onColumnMove,
  pinnedColumnIds,
  correctionOnlyColumnIds,
  onColumnLabelChange,
  onCellChange,
  onFillColorShortcut,
  onTextColorShortcut,
  onVisualHintClick,
  onVisualHintCellClick,
}: ContainerGraphMatrixProps) {
  const language = useLanguageRevision();
  const showPublicHolidays = usePublicHolidayVisibility();
  const [editingCellKey, setEditingCellKey] = useState<string | null>(null);
  const [activeManualPreviewCellKey, setActiveManualPreviewCellKey] = useState<string | null>(null);
  const activateManualPreview = useCallback((cellKey: string) => setActiveManualPreviewCellKey(cellKey), []);
  const [activeStatus, setActiveStatus] = useState<{ key: string; anchor: HTMLButtonElement; correctionId?: number } | null>(null);
  const activeSwapEvents = activeStatus && activeStatus.correctionId == null && swapEventsByCell?.get(activeStatus.key);
  const approval = activeStatus && approvedCorrectionsByCell?.get(activeStatus.key);
  const activeApproval = approval && approval.id === activeStatus?.correctionId ? approval : null;
  const closeStatus = useCallback(() => setActiveStatus(null), []);
  const toggleStatus = useCallback((key: string, anchor: HTMLButtonElement, correctionId?: number) => {
    setActiveStatus(current => current?.anchor === anchor ? null : { key, anchor, correctionId });
  }, []);
  useEffect(closeStatus, [swapGraphId, graph.year, graph.month, closeStatus]);
  useEffect(() => {
    if (activeStatus && ((!activeSwapEvents && !activeApproval) || !activeStatus.anchor.isConnected)) closeStatus();
  });
  const deactivateManualPreview = useCallback((cellKey: string) => {
    setActiveManualPreviewCellKey(current => current === cellKey ? null : current);
  }, []);
  const [editingValue, setEditingValue] = useState(GRAPH_EMPTY_MARK);
  const [editingSelectionBehavior, setEditingSelectionBehavior] = useState<MatrixEditorSelectionBehavior>("select-all");
  const [draftSelectedCellKeys, setDraftSelectedCellKeys] = useState<string[] | null>(null);
  const [draggedEmployeeId, setDraggedEmployeeId] = useState<number | null>(null);
  const headerPointerDraggedRef = useRef(false);
  const headerControlPointerRef = useRef(false);
  const [dropTargetEmployeeId, setDropTargetEmployeeId] = useState<number | null>(null);
  const [columnWidthOverrides, setColumnWidthOverrides] = useState<Record<number, number>>({});
  const [resizingEmployeeId, setResizingEmployeeId] = useState<number | null>(null);
  const isPointerSelectingRef = useRef(false);
  const lastDraggedSelectionKeyRef = useRef<string | null>(null);
  const selectionAnchorKeyRef = useRef<string | null>(selectedCellKeys[0] ?? null);
  const draftSelectedCellKeysRef = useRef<string[] | null>(null);
  const dragSelectionTypeRef = useRef<"cell" | "day" | null>(null);
  const selectedCellKeysRef = useRef(selectedCellKeys);
  const onSelectedCellKeysChangeRef = useRef(onSelectedCellKeysChange);
  const cellMapRef = useRef(cellMap);
  const onCellChangeRef = useRef(onCellChange);
  const normalizeCellValueRef = useRef(normalizeCellValue);
  const cellFocusTargetRefs = useRef<Record<string, HTMLButtonElement | HTMLInputElement | null>>({});
  const editingCellKeyRef = useRef<string | null>(null);
  const editingValueRef = useRef(editingValue);
  const activeResizeSessionRef = useRef<MatrixColumnResizeSession | null>(null);

  const days = useMemo<MatrixDay[]>(
    () =>
      Array.from({ length: getGraphDaysInMonth(graph.year, graph.month) }, (_, index) => {
        const dayOfMonth = index + 1;
        return {
          dayOfMonth,
          holiday: showPublicHolidays ? getPolishPublicHoliday(graph.year, graph.month, dayOfMonth) : null,
          label: `${getGraphWeekdayLabel(graph.year, graph.month, dayOfMonth)}/${String(dayOfMonth).padStart(2, "0")}.${String(graph.month).padStart(2, "0")}`,
          isWeekend: isGraphWeekend(graph.year, graph.month, dayOfMonth),
          hasConflict: Boolean(dayConflictMap[dayOfMonth]),
        };
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- Translation helpers read the current language internally.
    [dayConflictMap, graph.month, graph.year, language, showPublicHolidays],
  );
  const shiftStaffingCountsByDay = useMemo(
    () => showShiftStaffingCounts
      ? buildGraphDayShiftStaffingCounts({ graph, columns, cellMap })
      : {},
    [cellMap, columns, graph, showShiftStaffingCounts],
  );
  const useCompactShell = compactSize && !preserveShellHeightOnCompact;
  const effectiveEditMode: ContainerGraphMatrixEditMode = readOnly ? "deferred" : editMode;
  const selectionEnabled = Boolean(onSelectedCellKeysChange) && (!readOnly || enableSelectionWhenReadOnly);
  const cellInteractionEnabled = !readOnly || selectionEnabled;
  const cardClassName = [
    styles.card,
    mobileReadOnlyViewport ? styles.cardPhoneViewport : "",
    showShiftStaffingCounts ? styles.cardWithStaffing : "",
    useCompactShell ? styles.cardCompact : "",
    className ?? "",
  ].filter(Boolean).join(" ");
  const cardStyle = useMemo(
    () =>
      ({
        ...(style ?? {}),
      }) as CSSProperties,
    [style],
  );
  const hasToolbar = Boolean(toolbar);
  const isEmpty = columns.length === 0;
  const layoutClassName = joinClassNames(
    styles.layout,
    mobileReadOnlyViewport && styles.layoutPhoneViewport,
    hasToolbar && styles.layoutWithToolbar,
    isEmpty && styles.layoutEmpty,
    useCompactShell && styles.layoutCompact,
  );
  const orderedEmployeeIds = useMemo(() => columns.map(column => column.employeeId), [columns]);
  const reorderableColumnIds = useMemo(
    () => new Set(columns.filter(column => !pinnedColumnIds?.has(column.employeeId)).map(column => column.employeeId)),
    [columns, pinnedColumnIds],
  );
  const moreLabel = t("More");
  const automaticColumnWidths = useMemo(
    () => {
      const manualIds = new Set(columns.filter(column => column.kind === "manual").map(column => column.employeeId));
      const previewCells: GraphMatrixCellMap = {};
      const displayCellMap = Object.fromEntries(Object.entries(cellMap).map(([key, raw]) => {
        const preview = manualIds.has(Number(key.split(":", 1)[0])) ? getManualShiftCellPreview(raw) : null;
        const label = preview ? `${preview.first}, ${moreLabel}` : raw;
        if (preview) previewCells[key] = label;
        return [key, label];
      }));
      const widths = buildMatrixAutoColumnWidths({ columns, cellMap: displayCellMap, visualHintMap });
      const previewWidths = buildMatrixAutoColumnWidths({ columns: columns.filter(column => manualIds.has(column.employeeId)), cellMap: previewCells });
      const compactColumnIds = new Set(Object.keys(previewCells).map(key => Number(key.split(":", 1)[0])));
      if (maxAutoColumnWidth === undefined) return widths;
      return Object.fromEntries(Object.entries(widths).map(([id, width]) => [
        id,
        Math.max(compactColumnIds.has(Number(id)) ? previewWidths[Number(id)] : MATRIX_COLUMN_MIN_WIDTH_PX,
          Math.min(width, Math.max(MATRIX_COLUMN_MIN_WIDTH_PX, maxAutoColumnWidth))),
      ]));
    },
    [cellMap, columns, maxAutoColumnWidth, visualHintMap, moreLabel],
  );
  const fixedWidthSum = useMemo(
    () => columns.reduce((totalWidth, column) => totalWidth + (columnWidthOverrides[column.employeeId] ?? 0), 0),
    [columnWidthOverrides, columns],
  );
  const automaticWidthSum = useMemo(
    () => columns.reduce((totalWidth, column) => (
      columnWidthOverrides[column.employeeId] === undefined
        ? totalWidth + (automaticColumnWidths[column.employeeId] ?? MATRIX_COLUMN_MIN_WIDTH_PX)
        : totalWidth
    ), 0),
    [automaticColumnWidths, columnWidthOverrides, columns],
  );
  const autoWidthColumnCount = useMemo(
    () => columns.reduce((count, column) => count + (columnWidthOverrides[column.employeeId] === undefined ? 1 : 0), 0),
    [columnWidthOverrides, columns],
  );
  const tableStyle = useMemo(
    () =>
      ({
        "--matrix-column-count": String(columns.length),
        "--matrix-auto-extra-width":
          stretchColumns && autoWidthColumnCount > 0
            ? `max(0px, calc((100% - var(--matrix-day-column-width) - ${fixedWidthSum}px - ${automaticWidthSum}px) / ${autoWidthColumnCount}))`
            : "0px",
        "--matrix-table-min-width": `calc(var(--matrix-day-column-width) + ${fixedWidthSum + automaticWidthSum}px)`,
      }) as CSSProperties,
    [autoWidthColumnCount, automaticWidthSum, columns.length, fixedWidthSum, stretchColumns],
  );
  const effectiveSelectedCellKeys = draftSelectedCellKeys ?? selectedCellKeys;
  const selectedCellKeySet = useMemo(() => new Set(effectiveSelectedCellKeys), [effectiveSelectedCellKeys]);
  const dayStyleMetaByDay = useMemo(() => {
    return days.reduce<Record<number, MatrixDayStyleMeta>>((accumulator, day) => {
      const explicitDayStyle = styleMap[getGraphCellKey(0, day.dayOfMonth)];
      const rowCellKeys = columns.map(column => getGraphCellKey(column.employeeId, day.dayOfMonth));
      const rowStyles = rowCellKeys.map(cellKey => styleMap[cellKey]);
      const backgroundColor =
        explicitDayStyle?.backgroundColor ?? getUniformStyleValue(rowStyles.map(styleRecord => styleRecord?.backgroundColor));
      const textColor =
        explicitDayStyle?.textColor ?? getUniformStyleValue(rowStyles.map(styleRecord => styleRecord?.textColor));

      accumulator[day.dayOfMonth] = {
        inlineStyle: {
          ...(backgroundColor ? { backgroundColor } : {}),
          ...(textColor ? { color: textColor } : {}),
        },
      };

      return accumulator;
    }, {});
  }, [columns, days, styleMap]);
  const selectedDaySet = useMemo(() => {
    const nextSet = new Set<number>();

    days.forEach(day => {
      const rowCellKeys = columns.map(column => getGraphCellKey(column.employeeId, day.dayOfMonth));
      if (rowCellKeys.length > 0 && rowCellKeys.every(cellKey => selectedCellKeySet.has(cellKey))) {
        nextSet.add(day.dayOfMonth);
      }
    });

    return nextSet;
  }, [columns, days, selectedCellKeySet]);
  const partiallySelectedDaySet = useMemo(() => {
    const nextSet = new Set<number>();

    days.forEach(day => {
      const selectedCellCount = columns.reduce(
        (count, column) => count + Number(selectedCellKeySet.has(getGraphCellKey(column.employeeId, day.dayOfMonth))),
        0,
      );

      if (selectedCellCount > 0 && selectedCellCount < columns.length) {
        nextSet.add(day.dayOfMonth);
      }
    });

    return nextSet;
  }, [columns, days, selectedCellKeySet]);
  const resolvedEmptyMessage =
    emptyMessage ??
    (readOnly
      ? t("No employees are assigned to this schedule yet.")
      : t("Add employees to the schedule to start filling the matrix."));
  const canReorderColumns = !readOnly && typeof onColumnMove === "function";

  useEffect(() => {
    selectedCellKeysRef.current = selectedCellKeys;
  }, [selectedCellKeys]);

  useEffect(() => {
    onSelectedCellKeysChangeRef.current = onSelectedCellKeysChange;
  }, [onSelectedCellKeysChange]);

  useEffect(() => {
    cellMapRef.current = cellMap;
  }, [cellMap]);

  useEffect(() => {
    onCellChangeRef.current = onCellChange;
  }, [onCellChange]);

  useEffect(() => {
    normalizeCellValueRef.current = normalizeCellValue;
  }, [normalizeCellValue]);

  useEffect(() => {
    editingCellKeyRef.current = editingCellKey;
  }, [editingCellKey]);

  useEffect(() => {
    editingValueRef.current = editingValue;
  }, [editingValue]);

  useEffect(() => {
    if (selectedCellKeys.length === 0) {
      selectionAnchorKeyRef.current = null;
      return;
    }

    if (selectionAnchorKeyRef.current && selectedCellKeys.includes(selectionAnchorKeyRef.current)) {
      return;
    }

    selectionAnchorKeyRef.current = selectedCellKeys[0];
  }, [selectedCellKeys]);

  useEffect(() => {
    if (draggedEmployeeId === null && dropTargetEmployeeId === null) {
      return;
    }

    if (
      (draggedEmployeeId !== null && !reorderableColumnIds.has(draggedEmployeeId)) ||
      (dropTargetEmployeeId !== null && !reorderableColumnIds.has(dropTargetEmployeeId))
    ) {
      setDraggedEmployeeId(null);
      setDropTargetEmployeeId(null);
    }
  }, [draggedEmployeeId, dropTargetEmployeeId, reorderableColumnIds]);

  useEffect(() => {
    const activeEmployeeIdSet = new Set(columns.map(column => column.employeeId));

    setColumnWidthOverrides(currentOverrides => {
      let changed = false;
      const nextOverrides = Object.entries(currentOverrides).reduce<Record<number, number>>((accumulator, [employeeIdKey, width]) => {
        const employeeId = Number(employeeIdKey);
        if (!activeEmployeeIdSet.has(employeeId)) {
          changed = true;
          return accumulator;
        }

        accumulator[employeeId] = width;
        return accumulator;
      }, {});

      return changed ? nextOverrides : currentOverrides;
    });

    if (resizingEmployeeId !== null && !activeEmployeeIdSet.has(resizingEmployeeId)) {
      activeResizeSessionRef.current = null;
      setResizingEmployeeId(null);
    }
  }, [columns, resizingEmployeeId]);

  useEffect(() => {
    if (!allowColumnResize || resizingEmployeeId === null) {
      return;
    }

    const handleResizeMove = (event: globalThis.MouseEvent) => {
      const activeResizeSession = activeResizeSessionRef.current;
      if (!activeResizeSession) {
        return;
      }

      const nextWidth = Math.max(
        MATRIX_COLUMN_MIN_WIDTH_PX,
        Math.round(activeResizeSession.startWidth + (event.clientX - activeResizeSession.startClientX)),
      );

      setColumnWidthOverrides(currentOverrides => (
        currentOverrides[activeResizeSession.employeeId] === nextWidth
          ? currentOverrides
          : {
            ...currentOverrides,
            [activeResizeSession.employeeId]: nextWidth,
          }
      ));
    };

    const stopResize = () => {
      activeResizeSessionRef.current = null;
      setResizingEmployeeId(null);
    };

    const previousCursor = document.body.style.cursor;
    const previousUserSelect = document.body.style.userSelect;

    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";

    window.addEventListener("mousemove", handleResizeMove);
    window.addEventListener("mouseup", stopResize);
    window.addEventListener("blur", stopResize);

    return () => {
      document.body.style.cursor = previousCursor;
      document.body.style.userSelect = previousUserSelect;
      window.removeEventListener("mousemove", handleResizeMove);
      window.removeEventListener("mouseup", stopResize);
      window.removeEventListener("blur", stopResize);
    };
  }, [allowColumnResize, resizingEmployeeId]);

  const resolveSelectionMode = (event: { shiftKey: boolean; ctrlKey: boolean; metaKey: boolean }): GraphMatrixSelectionMode => {
    if (event.shiftKey) {
      return "range";
    }

    if (event.ctrlKey || event.metaKey) {
      return "toggle";
    }

    return "replace";
  };

  const previewSelection = (nextSelection: string[]) => {
    draftSelectedCellKeysRef.current = nextSelection;
    setDraftSelectedCellKeys(currentSelection => (
      currentSelection !== null && arraysEqual(currentSelection, nextSelection)
        ? currentSelection
        : nextSelection
    ));
  };

  const commitSelection = (nextSelection: string[], nextAnchorKey: string | null) => {
    draftSelectedCellKeysRef.current = null;
    setDraftSelectedCellKeys(null);
    selectionAnchorKeyRef.current = nextAnchorKey;

    if (!arraysEqual(selectedCellKeysRef.current, nextSelection)) {
      onSelectedCellKeysChangeRef.current?.(nextSelection);
    }
  };

  const focusCell = (cellKey: string | null) => {
    if (!cellKey) {
      return;
    }

    requestAnimationFrame(() => {
      const nextFocusTarget = cellFocusTargetRefs.current[cellKey];
      if (!nextFocusTarget) {
        return;
      }

      nextFocusTarget.focus();
      if (nextFocusTarget instanceof HTMLInputElement) {
        nextFocusTarget.select();
      }
    });
  };

  const moveFocusToCellBelow = (employeeId: number, dayOfMonth: number) => {
    const nextCellKey = getNextColumnCellKey(employeeId, dayOfMonth, days.length);
    commitSelection([nextCellKey], nextCellKey);
    focusCell(nextCellKey);
  };

  const moveFocusToCell = (employeeId: number, dayOfMonth: number) => {
    const nextCellKey = getGraphCellKey(employeeId, dayOfMonth);
    commitSelection([nextCellKey], nextCellKey);
    focusCell(nextCellKey);
  };

  const moveFocusByDirection = (
    employeeId: number,
    dayOfMonth: number,
    direction: "up" | "down" | "left" | "right",
  ) => {
    if (orderedEmployeeIds.length === 0) {
      return;
    }

    const employeeIndex = orderedEmployeeIds.indexOf(employeeId);
    if (employeeIndex < 0) {
      return;
    }

    if (direction === "up") {
      moveFocusToCell(employeeId, Math.max(1, dayOfMonth - 1));
      return;
    }

    if (direction === "down") {
      moveFocusToCell(employeeId, Math.min(days.length, dayOfMonth + 1));
      return;
    }

    if (direction === "left") {
      moveFocusToCell(orderedEmployeeIds[Math.max(0, employeeIndex - 1)], dayOfMonth);
      return;
    }

    moveFocusToCell(orderedEmployeeIds[Math.min(orderedEmployeeIds.length - 1, employeeIndex + 1)], dayOfMonth);
  };

  const startDirectCellEditing = (cellKey: string, initialValue: string) => {
    commitSelection([cellKey], cellKey);
    beginEditingCell(cellKey, {
      initialValue,
      selectionBehavior: "caret-end",
    });
  };

  const isProtectedCell = (cellKey: string) => Boolean(lockedCellKeys?.has(cellKey) || pendingCorrectionIds?.has(cellKey) ||
    readOnlyCellKeys?.has(cellKey) || protectedCorrectionValues?.has(cellKey));
  const isEffectiveCellReadOnly = (cellKey: string) => readOnly || isProtectedCell(cellKey) || Boolean(urlopCellKeys?.has(cellKey));

  const commitCellValue = (employeeId: number, dayOfMonth: number, value: string) => {
    const cellKey = getGraphCellKey(employeeId, dayOfMonth);
    if (isEffectiveCellReadOnly(cellKey)) return;
    const nextValue = normalizeCellValueRef.current?.(employeeId, value) ?? value;
    const currentValue = cellMapRef.current[cellKey] ?? GRAPH_EMPTY_MARK;

    if (nextValue !== currentValue) {
      onCellChangeRef.current?.(employeeId, dayOfMonth, nextValue);
    }
  };

  const clearCellValues = (cellKeys: string[]) => {
    const uniqueCellKeys = [...new Set(cellKeys)];
    uniqueCellKeys.forEach(cellKey => {
      const { employeeId, dayOfMonth } = parseSelectedCellKey(cellKey);
      commitCellValue(employeeId, dayOfMonth, "");
    });
  };

  const flushEditingCell = () => {
    const currentEditingCellKey = editingCellKeyRef.current;
    if (!currentEditingCellKey) {
      return;
    }

    const { employeeId, dayOfMonth } = parseSelectedCellKey(currentEditingCellKey);

    editingCellKeyRef.current = null;
    setEditingCellKey(null);
    setEditingSelectionBehavior("select-all");
    commitCellValue(employeeId, dayOfMonth, editingValueRef.current);
  };

  const cancelEditingCell = () => {
    editingCellKeyRef.current = null;
    setEditingCellKey(null);
    setEditingSelectionBehavior("select-all");
    setEditingValue(GRAPH_EMPTY_MARK);
  };

  const beginEditingCell = (
    cellKey: string,
    options?: {
      initialValue?: string;
      selectionBehavior?: MatrixEditorSelectionBehavior;
    },
  ) => {
    if (isEffectiveCellReadOnly(cellKey)) return;
    flushEditingCell();
    editingCellKeyRef.current = cellKey;
    const currentValue = cellMapRef.current[cellKey] ?? GRAPH_EMPTY_MARK;
    setEditingCellKey(cellKey);
    setEditingSelectionBehavior(options?.selectionBehavior ?? "select-all");
    setEditingValue(options?.initialValue ?? currentValue);
  };

  const applyBindShortcut = (
    event: KeyboardEvent<HTMLTableElement>,
    target: Extract<MatrixSelectionTarget, { type: "cell" }>,
    isEditorTarget: boolean,
  ) => {
    if (isEffectiveCellReadOnly(target.cellKey) || !onCellChangeRef.current || !bindValueByKey || bindValueByKey.size === 0) {
      return false;
    }

    if (isBindNavigationKey(event.key) || isCommonEditorShortcut(event)) {
      return false;
    }

    const bindToken = formatBindKeyFromKeyboardEvent(event);
    if (!bindToken) {
      return false;
    }

    const bindValue = bindValueByKey.get(bindToken);
    if (bindValue === undefined) {
      return false;
    }

    event.preventDefault();

    if (isEditorTarget) {
      editingCellKeyRef.current = null;
      setEditingCellKey(null);
      setEditingValue(GRAPH_EMPTY_MARK);
    }

    commitCellValue(target.employeeId, target.dayOfMonth, bindValue);

    moveFocusToCellBelow(target.employeeId, target.dayOfMonth);
    return true;
  };

  const applyColorShortcut = (
    event: KeyboardEvent<HTMLTableElement>,
    target: Extract<MatrixSelectionTarget, { type: "cell" }>,
  ) => {
    if (readOnly) {
      return false;
    }

    if (isBindNavigationKey(event.key) || isCommonEditorShortcut(event)) {
      return false;
    }

    const bindToken = formatBindKeyFromKeyboardEvent(event);
    const boundFillColor = bindToken && onFillColorShortcut ? fillColorByKey?.get(bindToken) : undefined;
    const boundTextColor = bindToken && onTextColorShortcut ? textColorByKey?.get(bindToken) : undefined;
    const boundColor = boundFillColor ?? boundTextColor;
    const applyBoundColor = boundFillColor ? onFillColorShortcut : onTextColorShortcut;
    if (!boundColor || !applyBoundColor) {
      return false;
    }

    event.preventDefault();
    const activeCellKeys = selectedCellKeysRef.current.includes(target.cellKey)
      ? selectedCellKeysRef.current
      : [target.cellKey];
    const editableKeys = activeCellKeys.filter(key => !isProtectedCell(key));
    if (editableKeys.length) applyBoundColor(boundColor, editableKeys);
    return true;
  };

  useEffect(() => {
    const handlePointerRelease = () => {
      if (isPointerSelectingRef.current && draftSelectedCellKeysRef.current) {
        commitSelection(draftSelectedCellKeysRef.current, selectionAnchorKeyRef.current);
      }

      isPointerSelectingRef.current = false;
      lastDraggedSelectionKeyRef.current = null;
      dragSelectionTypeRef.current = null;
    };

    window.addEventListener("mouseup", handlePointerRelease);
    return () => {
      window.removeEventListener("mouseup", handlePointerRelease);
    };
  }, []);

  const startSelection = (
    target: MatrixSelectionTarget,
    mode: GraphMatrixSelectionMode,
  ) => {
    if (orderedEmployeeIds.length === 0) {
      return;
    }

    flushEditingCell();
    isPointerSelectingRef.current = true;
    dragSelectionTypeRef.current = target.type;
    lastDraggedSelectionKeyRef.current = target.selectionKey;

    if (target.type === "cell") {
      const cellKey = target.cellKey;
      const anchorKey = selectionAnchorKeyRef.current;
      let nextSelection: string[];

      if (mode === "toggle") {
        nextSelection = toggleSelection(selectedCellKeysRef.current, [cellKey]);
        selectionAnchorKeyRef.current = nextSelection.length > 0 ? cellKey : null;
      } else if (mode === "range" && anchorKey) {
        nextSelection = buildRangeCellKeys(anchorKey, cellKey, orderedEmployeeIds);
      } else {
        nextSelection = [cellKey];
        selectionAnchorKeyRef.current = cellKey;
      }

      previewSelection(nextSelection);
      return;
    }

    const rowKeys = buildRowSelectionKeys(target.dayOfMonth, orderedEmployeeIds);
    const rowAnchorKey = rowKeys[0] ?? null;
    const anchorKey = selectionAnchorKeyRef.current;
    let nextSelection: string[];

    if (mode === "toggle") {
      nextSelection = toggleSelection(selectedCellKeysRef.current, rowKeys);
      selectionAnchorKeyRef.current = nextSelection.length > 0 ? rowAnchorKey : null;
    } else if (mode === "range" && anchorKey) {
      nextSelection = buildDayRangeSelectionKeys(anchorKey, target.dayOfMonth, orderedEmployeeIds);
    } else {
      nextSelection = rowKeys;
      selectionAnchorKeyRef.current = rowAnchorKey;
    }

    previewSelection(nextSelection);
  };

  const extendSelection = (target: MatrixSelectionTarget) => {
    if (!isPointerSelectingRef.current || orderedEmployeeIds.length === 0) {
      return;
    }

    if (lastDraggedSelectionKeyRef.current === target.selectionKey) {
      return;
    }

    lastDraggedSelectionKeyRef.current = target.selectionKey;

    if (dragSelectionTypeRef.current === "cell" && target.type === "cell") {
      const anchorKey = selectionAnchorKeyRef.current ?? target.cellKey;
      previewSelection(buildRangeCellKeys(anchorKey, target.cellKey, orderedEmployeeIds));
      return;
    }

    if (dragSelectionTypeRef.current === "day" && target.type === "day") {
      const anchorKey = selectionAnchorKeyRef.current ?? getGraphCellKey(orderedEmployeeIds[0], target.dayOfMonth);
      previewSelection(buildDayRangeSelectionKeys(anchorKey, target.dayOfMonth, orderedEmployeeIds));
    }
  };

  const handleTableMouseDown = (event: MouseEvent<HTMLTableElement>) => {
    if (!selectionEnabled || event.button !== 0) {
      return;
    }

    const isInlineEditorTarget =
      event.target instanceof HTMLElement &&
      Boolean(event.target.closest("[data-matrix-editor='true']"));

    if (isInlineEditorTarget && effectiveEditMode !== "inline") {
      return;
    }

    const target = getSelectionTarget(event.target);
    if (!target) {
      return;
    }

    if (!isInlineEditorTarget) {
      event.preventDefault();
    }

    startSelection(target, resolveSelectionMode(event));

    if (!isInlineEditorTarget && target.type === "cell") {
      focusCell(target.cellKey);
    }
  };

  const handleTableMouseMove = (event: MouseEvent<HTMLTableElement>) => {
    if (!selectionEnabled || !isPointerSelectingRef.current) {
      return;
    }

    const target = getSelectionTarget(event.target);
    if (!target) {
      return;
    }

    extendSelection(target);
  };

  const handleTableDoubleClick = (event: MouseEvent<HTMLTableElement>) => {
    if (readOnly || effectiveEditMode === "inline") {
      return;
    }

    if (event.target instanceof HTMLInputElement && event.target.dataset.matrixEditor === "true") {
      return;
    }

    const target = getSelectionTarget(event.target);
    if (!target || target.type !== "cell" || isEffectiveCellReadOnly(target.cellKey)) {
      return;
    }

    event.preventDefault();
    beginEditingCell(target.cellKey);
  };

  const handleTableKeyDown = (event: KeyboardEvent<HTMLTableElement>) => {
    if (!cellInteractionEnabled) {
      return;
    }

    const target = getSelectionTarget(event.target);
    if (!target || target.type !== "cell") {
      return;
    }

    const isEditorTarget = event.target instanceof HTMLInputElement && event.target.dataset.matrixEditor === "true";

    if (applyColorShortcut(event, target) || applyBindShortcut(event, target, isEditorTarget)) {
      return;
    }

    if (isEditorTarget) {
      const navigationDirection = resolveCellNavigationDirection(event.key);
      if (effectiveEditMode === "inline" && navigationDirection) {
        event.preventDefault();
        moveFocusByDirection(target.employeeId, target.dayOfMonth, navigationDirection);
        return;
      }

      if (event.key === "Escape") {
        if (effectiveEditMode === "inline") {
          return;
        }

        event.preventDefault();
        cancelEditingCell();
        return;
      }

      if (event.key === "Enter") {
        event.preventDefault();
        if (effectiveEditMode !== "inline") {
          flushEditingCell();
        }

        moveFocusToCellBelow(target.employeeId, target.dayOfMonth);
      }

      return;
    }

    const navigationDirection = resolveCellNavigationDirection(event.key);
    if (navigationDirection) {
      event.preventDefault();
      moveFocusByDirection(target.employeeId, target.dayOfMonth, navigationDirection);
      return;
    }

    if (!readOnly && (event.key === "Delete" || event.key === "Backspace")) {
      event.preventDefault();
      const cellKeysToClear =
        selectedCellKeysRef.current.length > 0 && selectedCellKeysRef.current.includes(target.cellKey)
          ? selectedCellKeysRef.current
          : [target.cellKey];
      clearCellValues(cellKeysToClear);
      return;
    }

    if (event.key === "Enter") {
      event.preventDefault();
      moveFocusToCellBelow(target.employeeId, target.dayOfMonth);
      return;
    }

    if (!readOnly && event.key === "F2") {
      event.preventDefault();
      beginEditingCell(target.cellKey);
      return;
    }

    if (!readOnly && effectiveEditMode !== "inline" && isDirectCellInputKey(event)) {
      event.preventDefault();
      startDirectCellEditing(target.cellKey, event.key);
      return;
    }

    if (event.key === " " || event.key === "Spacebar") {
      event.preventDefault();

      const selectionMode = resolveSelectionMode(event);
      const anchorKey = selectionAnchorKeyRef.current;

      if (selectionMode === "toggle") {
        const nextSelection = toggleSelection(selectedCellKeysRef.current, [target.cellKey]);
        commitSelection(nextSelection, nextSelection.length > 0 ? target.cellKey : null);
        return;
      }

      if (selectionMode === "range" && anchorKey) {
        commitSelection(buildRangeCellKeys(anchorKey, target.cellKey, orderedEmployeeIds), anchorKey);
        return;
      }

      commitSelection([target.cellKey], target.cellKey);
    }
  };

  const handleTablePaste = (event: ClipboardEvent<HTMLTableElement>) => {
    if (readOnly || effectiveEditMode === "inline") {
      return;
    }

    if (event.target instanceof HTMLInputElement && event.target.dataset.matrixEditor === "true") {
      return;
    }

    const target = getSelectionTarget(event.target);
    if (!target || target.type !== "cell") {
      return;
    }

    const pastedValue = normalizePastedCellValue(event.clipboardData.getData("text"));
    if (!pastedValue) {
      return;
    }

    event.preventDefault();
    startDirectCellEditing(target.cellKey, pastedValue);
  };

  const handleHeaderDragStart = (event: DragEvent<HTMLTableCellElement>, employeeId: number) => {
    if (headerControlPointerRef.current || activeResizeSessionRef.current !== null) {
      event.preventDefault();
      return;
    }
    if (!canReorderColumns || !reorderableColumnIds.has(employeeId)) {
      return;
    }

    headerPointerDraggedRef.current = true;
    setDraggedEmployeeId(employeeId);
    setDropTargetEmployeeId(employeeId);
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", String(employeeId));
  };

  const handleHeaderDragEnter = (employeeId: number) => {
    if (
      !canReorderColumns ||
      draggedEmployeeId === null ||
      draggedEmployeeId === employeeId ||
      !reorderableColumnIds.has(employeeId)
    ) {
      return;
    }

    setDropTargetEmployeeId(employeeId);
  };

  const handleHeaderDragOver = (event: DragEvent<HTMLTableCellElement>, employeeId: number) => {
    if (
      !canReorderColumns ||
      draggedEmployeeId === null ||
      draggedEmployeeId === employeeId ||
      !reorderableColumnIds.has(employeeId)
    ) {
      return;
    }

    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    setDropTargetEmployeeId(employeeId);
  };

  const handleHeaderDrop = (event: DragEvent<HTMLTableCellElement>, targetEmployeeId: number) => {
    if (!canReorderColumns || draggedEmployeeId === null || !reorderableColumnIds.has(targetEmployeeId)) {
      return;
    }

    event.preventDefault();

    const sourceEmployeeId = draggedEmployeeId;
    setDraggedEmployeeId(null);
    setDropTargetEmployeeId(null);

    if (sourceEmployeeId === targetEmployeeId) {
      return;
    }

    onColumnMove?.(sourceEmployeeId, targetEmployeeId);
  };

  const handleHeaderDragEnd = () => {
    setDraggedEmployeeId(null);
    setDropTargetEmployeeId(null);
  };

  const handleColumnHeaderAction = (event: MouseEvent<HTMLButtonElement>, column: GraphMatrixColumn) => {
    if (columnActionsDisabled || (event.detail > 0 && headerPointerDraggedRef.current)) return;
    onColumnHeaderAction?.(column, event.currentTarget);
  };

  const handleColumnResizeStart = (event: MouseEvent<HTMLSpanElement>, employeeId: number) => {
    if (!allowColumnResize) {
      return;
    }

    event.preventDefault();
    event.stopPropagation();
    headerPointerDraggedRef.current = true;

    const currentWidth = columnWidthOverrides[employeeId];
    const fallbackWidth = Math.max(
      MATRIX_COLUMN_MIN_WIDTH_PX,
      Math.round((event.currentTarget.closest("th")?.getBoundingClientRect().width ?? MATRIX_COLUMN_MIN_WIDTH_PX)),
    );

    activeResizeSessionRef.current = {
      employeeId,
      startClientX: event.clientX,
      startWidth: currentWidth ?? fallbackWidth,
    };
    setResizingEmployeeId(employeeId);
  };

  const getColumnStyle = (employeeId: number) => {
    const manualWidth = columnWidthOverrides[employeeId];
    const automaticWidth = automaticColumnWidths[employeeId] ?? MATRIX_COLUMN_MIN_WIDTH_PX;

    return ({
      "--matrix-column-width": manualWidth !== undefined
        ? `${manualWidth}px`
        : `calc(${automaticWidth}px + var(--matrix-auto-extra-width))`,
    }) as CSSProperties;
  };

  const canAddManualColumns = !readOnly && Boolean(onAddManualColumn);
  const firstUnpinnedColumn = canAddManualColumns ? columns.findIndex(column => !pinnedColumnIds?.has(column.employeeId) || correctionOnlyColumnIds?.has(column.employeeId)) : 0;
  const leftAddHeaderIndex = (firstUnpinnedColumn === -1 ? columns.length : firstUnpinnedColumn) - 1;
  const addColumnButton = (position: "start" | "end") => {
    const label = t(position === "start" ? "Add manual column on the left" : "Add manual column on the right");
    return <button type="button" className={styles.addColumnButton} data-side={position} data-matrix-header-control=""
      aria-label={label} title={label} disabled={columnActionsDisabled}
      onClick={() => onAddManualColumn?.(position)}><PlusIcon size={16} /></button>;
  };

  return (
    <CardSection
      className={cardClassName}
      style={cardStyle}
      title={title}
      icon={icon}
      headerClassName={[compactHeader ? styles.compactHeader : "", headerClassName].filter(Boolean).join(" ")}
      titleClassName={[compactHeader ? styles.compactTitle : "", titleClassName].filter(Boolean).join(" ")}
      headerRightClassName={[compactHeader ? styles.compactHeaderRight : "", headerRightClassName].filter(Boolean).join(" ")}
      headerCenterSlot={headerCenterSlot}
      headerRightSlot={headerRightSlot}
    >
      <div className={layoutClassName}>
        {helperText ? <p className={styles.helperText}>{helperText}</p> : null}

        {hasToolbar ? <div className={styles.toolbar}>{toolbar}</div> : null}

        {isEmpty ? (
          <div className={joinClassNames(styles.emptyState, canAddManualColumns && styles.emptyEditableState)}>
            {canAddManualColumns && <div className={styles.emptyHeader}><span>{t("Day")}</span>{addColumnButton("start")}{addColumnButton("end")}</div>}
            <span>{resolvedEmptyMessage}</span>
          </div>
        ) : (
          <div className={joinClassNames(styles.tableShell, useCompactShell && styles.tableShellCompact, mobileReadOnlyViewport && styles.tableShellPhoneViewport)}>
            <div className={joinClassNames(styles.tableScroll, useCompactShell && styles.tableScrollCompact, mobileReadOnlyViewport && styles.tableScrollPhoneViewport)}
              data-phone-matrix-scroll={mobileReadOnlyViewport ? "" : undefined}
              role={mobileReadOnlyViewport ? "region" : undefined}
              tabIndex={mobileReadOnlyViewport ? 0 : undefined}
              aria-label={mobileReadOnlyViewport ? (typeof title === "string" ? title : t("Schedule Matrix")) : undefined}>
              <div className={canAddManualColumns ? styles.tableFrameWithActions : styles.tableFrame} style={tableStyle}>
              <table
                className={joinClassNames(
                  styles.table,
                  mobileReadOnlyViewport && styles.tablePhoneViewport,
                  neutralStyle && styles.tableNeutral,
                  regularCellText && styles.regularCellText,
                  !stretchColumns && styles.tableFixedColumns,
                )}
                onMouseDown={handleTableMouseDown}
                onMouseMove={handleTableMouseMove}
                onDoubleClick={handleTableDoubleClick}
                onKeyDown={handleTableKeyDown}
                onPaste={handleTablePaste}
              >
                <colgroup>
                  <col className={styles.dayColumn} />
                  {columns.map(column => (
                    <col
                      key={`col-${column.employeeId}`}
                      className={styles.valueColumn}
                      style={getColumnStyle(column.employeeId)}
                    />
                  ))}
                </colgroup>
                <thead>
                  <tr>
                    <th className={joinClassNames(styles.dayHeader, canAddManualColumns && leftAddHeaderIndex === -1 && styles.cornerActionHeader)}>
                      {t("Day")}
                      {canAddManualColumns && leftAddHeaderIndex === -1 && addColumnButton("start")}
                    </th>
                    {columns.map((column, columnIndex) => {
                      const hasManagerAction = !readOnly && !correctionOnlyColumnIds?.has(column.employeeId) && Boolean(onColumnHeaderAction);
                      const hasLeftAdd = canAddManualColumns && columnIndex === leftAddHeaderIndex;
                      const hasRightAdd = canAddManualColumns && columnIndex === columns.length - 1;
                      const isEditableManualColumn =
                        !readOnly &&
                        column.kind === "manual" &&
                        column.manualColumnId !== null &&
                        typeof onColumnLabelChange === "function";
                      const isOrdinaryManual = hasManagerAction && isEditableManualColumn && !pinnedColumnIds?.has(column.employeeId);
                      const isMenuOpen = hasManagerAction && openColumnMenuId === column.employeeId;
                      const headerLabel = column.kind === "manual"
                        ? column.label.trim() || (isOrdinaryManual ? t("Manual column") : t("Manual column {0}", column.manualColumnId))
                        : column.label;
                      const manualAction = hasManagerAction && column.kind === "manual" && (
                        <button type="button" className={isOrdinaryManual ? styles.manualDeleteButton : styles.manualHeaderAction}
                          data-matrix-header-control="" aria-haspopup={isOrdinaryManual ? "dialog" : "menu"}
                          aria-expanded={isOrdinaryManual ? undefined : isMenuOpen}
                          aria-label={isOrdinaryManual ? t("Delete manual column") : t("Actions for manual column {0}", headerLabel)}
                          title={isOrdinaryManual ? t("Delete manual column") : undefined} disabled={columnActionsDisabled}
                          onClick={event => handleColumnHeaderAction(event, column)}>
                          {isOrdinaryManual ? <TrashIcon size={15} /> : <span aria-hidden="true">⋯</span>}
                        </button>
                      );
                      const isReorderableColumn = canReorderColumns && reorderableColumnIds.has(column.employeeId);
                      const isDragSource = draggedEmployeeId === column.employeeId;
                      const isDropTarget =
                        dropTargetEmployeeId === column.employeeId &&
                        draggedEmployeeId !== null &&
                        draggedEmployeeId !== column.employeeId;

                      return (
                        <th
                          key={column.employeeId}
                          className={joinClassNames(
                            styles.valueHeader,
                            (hasLeftAdd || hasRightAdd) && styles.cornerActionHeader,
                            isOrdinaryManual && styles.ordinaryManualHeader,
                            isMenuOpen && column.kind === "employee" && styles.openActionHeader,
                            isReorderableColumn && styles.draggableHeader,
                            isDragSource && styles.draggingHeader,
                            isDropTarget && styles.dropTargetHeader,
                            resizingEmployeeId === column.employeeId && styles.resizingHeader,
                          )}
                          style={getColumnStyle(column.employeeId)}
                          aria-label={hasManagerAction ? headerLabel : undefined}
                          onPointerDown={hasManagerAction || canAddManualColumns ? event => {
                            headerPointerDraggedRef.current = false;
                            headerControlPointerRef.current = event.target instanceof Element &&
                              Boolean(event.target.closest("[data-matrix-header-control]"));
                          } : undefined}
                          draggable={isReorderableColumn}
                          onDragStart={isReorderableColumn ? event => handleHeaderDragStart(event, column.employeeId) : undefined}
                          onDragEnter={isReorderableColumn ? () => handleHeaderDragEnter(column.employeeId) : undefined}
                          onDragOver={isReorderableColumn ? event => handleHeaderDragOver(event, column.employeeId) : undefined}
                          onDrop={isReorderableColumn ? event => handleHeaderDrop(event, column.employeeId) : undefined}
                          onDragEnd={isReorderableColumn ? handleHeaderDragEnd : undefined}
                          title={isReorderableColumn ? column.label : undefined}
                        >
                          {isEditableManualColumn ? (
                            <div className={joinClassNames(styles.headerCell, styles.manualHeaderCell, hasManagerAction && styles.managerManualHeaderCell,
                              isOrdinaryManual && styles.ordinaryManualHeaderCell)}>
                              <div className={styles.manualHeaderName} data-matrix-header-control="">
                                <input
                                  className={styles.manualHeaderInput}
                                  value={column.label}
                                  placeholder={t("Manual column")}
                                  aria-label={t("Manual column {0} header", column.manualColumnId)}
                                  draggable={false}
                                  onChange={event => onColumnLabelChange(column.manualColumnId as number, event.target.value)}
                                />
                              </div>
                              {manualAction}
                            </div>
                          ) : (
                            <div className={styles.headerCell}>
                              {hasManagerAction && column.kind === "employee" ? (
                                <button type="button" className={styles.headerLabelButton} aria-haspopup="menu"
                                  aria-label={t("Actions for {0}", column.label)} aria-expanded={isMenuOpen} disabled={columnActionsDisabled}
                                  onClick={event => handleColumnHeaderAction(event, column)}>
                                  {column.label}
                                </button>
                              ) : onColumnHeaderClick && column.kind === "employee" ? (
                                <button
                                  type="button"
                                  className={styles.headerLabelButton}
                                  aria-label={t("Customize columns from {0}", column.label)}
                                  onClick={() => onColumnHeaderClick(column)}
                                >
                                  {column.label}
                                </button>
                              ) : (
                                <span className={styles.headerLabel}>{column.label}</span>
                              )}
                              {manualAction}
                              {showColumnTotals && column.totalText ? <span className={styles.headerMeta}>{column.totalText}</span> : null}
                            </div>
                          )}

                          {hasLeftAdd && !hasRightAdd && addColumnButton("start")}
                          {hasRightAdd && addColumnButton("end")}
                          {allowColumnResize ? (
                            <span
                              className={joinClassNames(
                                styles.columnResizeHandle,
                                resizingEmployeeId === column.employeeId && styles.columnResizeHandleActive,
                              )}
                              role="presentation"
                              draggable={false}
                              onMouseDown={event => handleColumnResizeStart(event, column.employeeId)}
                            />
                          ) : null}
                        </th>
                      );
                    })}
                  </tr>
                </thead>

                <tbody>
                  {days.map(day => (
                    <tr
                      key={day.dayOfMonth}
                      className={joinClassNames(
                        day.isWeekend && styles.weekendRow,
                        day.hasConflict && styles.conflictRow,
                      )}
                    >
                      <MatrixDayCell
                        day={day}
                        shiftStaffingCounts={shiftStaffingCountsByDay[day.dayOfMonth]}
                        selectionEnabled={selectionEnabled}
                        isSelected={selectedDaySet.has(day.dayOfMonth)}
                        hasRowGuide={partiallySelectedDaySet.has(day.dayOfMonth)}
                        inlineStyle={dayStyleMetaByDay[day.dayOfMonth]?.inlineStyle ?? EMPTY_STYLE}
                      />

                      {columns.map(column => {
                        const cellKey = getGraphCellKey(column.employeeId, day.dayOfMonth);
                        const correctionId = pendingCorrectionIds?.get(cellKey);
                        const cellValue = protectedCorrectionValues?.get(cellKey) ?? cellMap[cellKey] ?? GRAPH_EMPTY_MARK;
                        const visualHint = visualHintMap[cellKey];
                        const visualHintDetail = visualHintDetailMap[cellKey];
                        const vacation = column.kind !== "manual" && Boolean(urlopCellKeys?.has(cellKey));
                        const error = cellErrors[cellKey] ?? (vacation && parseGraphCellContent(cellValue).kind === "intervals" ? t("Conflict with scheduled shift.") : undefined);
                        const isEmpty = cellValue.trim() === GRAPH_EMPTY_MARK;
                        const isSelected = selectedCellKeySet.has(cellKey);
                        const isEditing = editingCellKey === cellKey;
                        const cellStyle = styleMap[cellKey];
                        const swaps = column.kind !== "manual" ? swapEventsByCell?.get(cellKey) : undefined;

                        return (
                          <MatrixValueCell
                            activeManualPreviewCellKey={activeManualPreviewCellKey}
                            onManualPreviewActivate={activateManualPreview}
                            onManualPreviewDeactivate={deactivateManualPreview}
                            isManualColumn={column.kind === "manual"}
                            key={`${cellKey}:${error && !isEditing ? validationSignal : 0}`}
                            cellKey={cellKey}
                            employeeId={column.employeeId}
                            dayOfMonth={day.dayOfMonth}
                            columnLabel={column.label}
                            value={cellValue}
                            urlopLabel={urlopInfoLabels?.get(cellKey) ?? (vacation && isEmpty ? t("Urlop") : undefined)}
                            visualHint={visualHint}
                            mutedSuffix={mutedSuffixMap[cellKey]}
                            readOnlyAdornment={readOnly ? readOnlyCellAdornments?.get(cellKey) : undefined}
                            lockVisualHint={lockVisualHintCells}
                            error={error}
                            isEmpty={isEmpty}
                            isSelected={isSelected}
                            hasRowGuide={partiallySelectedDaySet.has(day.dayOfMonth)}
                            isEditing={isEditing && !isEffectiveCellReadOnly(cellKey)}
                            statusReadOnly={readOnly}
                            isLocked={lockedCellKeys?.has(cellKey)}
                            pendingCorrectionId={correctionId}
                            swapColor={swaps?.length ? swaps[0].isManagerCreated ? manualSwapHighlightColor : swapHighlightColor : undefined}
                            approvedCorrectionId={column.kind !== "manual" ? approvedCorrectionsByCell?.get(cellKey)?.id : undefined}
                            correctionOpen={activeStatus?.key === cellKey && Boolean(activeApproval)}
                            onApprovedClick={toggleStatus}
                            swapOpen={activeStatus?.key === cellKey && Boolean(activeSwapEvents)}
                            onSwapClick={toggleStatus}
                            onPendingCorrectionClick={onPendingCorrectionClick}
                            readOnly={isEffectiveCellReadOnly(cellKey)}
                            isWeekend={day.isWeekend}
                            editMode={effectiveEditMode}
                            emptyCellVariant={emptyCellVariant}
                            highlightReadOnlyEmpty={highlightReadOnlyEmpty}
                            interactionEnabled={cellInteractionEnabled}
                            selectionEnabled={selectionEnabled}
                            backgroundColor={cellStyle?.backgroundColor}
                            textColor={cellStyle?.textColor}
                            editorValue={isEditing ? editingValue : undefined}
                            editorSelectionBehavior={isEditing ? editingSelectionBehavior : undefined}
                            onFocusTargetRef={element => {
                              cellFocusTargetRefs.current[cellKey] = element;
                            }}
                            onEditorValueChange={setEditingValue}
                            onEditorBlur={isEditing ? flushEditingCell : NOOP}
                            onInlineValueChange={nextValue => { if (!isEffectiveCellReadOnly(cellKey)) onCellChange?.(column.employeeId, day.dayOfMonth, nextValue); }}
                            onInlineValueCommit={nextValue => commitCellValue(column.employeeId, day.dayOfMonth, nextValue)}
                            onVisualHintClick={onVisualHintCellClick
                              ? () => onVisualHintCellClick(column.employeeId, day.dayOfMonth)
                              : visualHintDetail && onVisualHintClick
                                ? () => onVisualHintClick(visualHintDetail)
                                : undefined}
                          />
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            </div>
          </div>
        )}
      </div>
      {activeStatus && activeSwapEvents && onSwapDetails && (
        <ContainerGraphCellSwapPopover anchor={activeStatus.anchor} swaps={activeSwapEvents}
          onClose={closeStatus} onDetails={onSwapDetails} />
      )}
      {activeStatus && activeApproval && onCorrectionDetails && (
        <ContainerGraphCellSwapPopover anchor={activeStatus.anchor} correction={activeApproval}
          onClose={closeStatus} onDetails={onCorrectionDetails} />
      )}
    </CardSection>
  );
}
