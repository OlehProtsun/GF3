import { dateTimeFormat, t } from "@shared/i18n";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import type { Employee } from "@entities/employees/model/types";
import { getEmployeeFullName } from "@entities/employees/model/presentation";
import type { AvailabilityGroup } from "@entities/availability-groups/model/types";
import type { AvailabilityMatrixCellMap, AvailabilityMatrixColumn } from "@entities/availability-groups/model/editor";
import { AvailabilityBindCard } from "@entities/availability-groups/ui/AvailabilityBindCard";
import { AvailabilitySidebarCollapseButton, AvailabilitySidebarSection } from "@entities/availability-groups/ui/AvailabilitySidebarSection";
import { AvailabilityWorkspaceLayout } from "@entities/availability-groups/ui/AvailabilityWorkspaceLayout";
import type {
  ContainerGraphFormErrors,
  ContainerGraphFormState,
} from "@entities/containers/model/graphForm";
import type {
  GraphMatrixCellMap,
  GraphMatrixColumn,
  GraphRelatedScheduleHintDetailMap,
  GraphMatrixStyleMap,
  GraphTotals,
} from "@entities/containers/model/graphWorkspace";
import { getGraphCellKey, normalizeGraphCellValue, normalizeGraphSwapCellValue } from "@entities/containers/model/graphWorkspace";
import type {
  ManagerGraphFillColorBindDto,
  ManagerGraphTextColorBindDto,
  SaveSchedulePresetDto,
} from "@entities/containers/api/dto";
import type { Graph, SchedulePreset } from "@entities/containers/model/types";
import type { Shop } from "@entities/shops/model/types";
import {
  useGraphShiftSwapHighlightSettingQuery,
  useGraphManualShiftHighlightSettingQuery,
  useSaveGraphManualShiftHighlightSettingMutation,
  useSaveGraphShiftSwapHighlightSettingMutation,
  type ShiftSwap,
} from "@entities/shift-swaps";
import type { ShiftCorrectionRequest } from "@entities/shift-corrections/model/types";
import { useGraphContractApprovalsQuery } from "@entities/shift-swap-approvals";
import { useQueryClient } from "@tanstack/react-query";
import { queryKeys } from "@shared/api/queryKeys";
import { useSaveShiftCorrectionSettingMutation, useShiftCorrectionSettingQuery } from "@entities/shift-corrections";
import { ErrorBanner } from "@shared/ui/components/ErrorBanner";
import { ActionMenu } from "@shared/ui/components/ActionMenu";
import { ConfirmDialog } from "@shared/ui/ConfirmDialog";
import { IosButton } from "@shared/ui/components/IosButton";
import { SearchableSelect, type SearchableSelectOption } from "@shared/ui/components/SearchableSelect";
import {
  BackIcon,
  BindIcon,
  ClearFormatAllIcon,
  ClearFormatIcon,
  ChevronRightIcon,
  CloseIcon,
  EmployeeIcon,
  EyeIcon,
  PlusIcon,
  SaveIcon,
  ScheduleDetailsIcon,
  SwapHistoryIcon,
  LockIcon,
  UnlockIcon,
  TrashIcon,
} from "@shared/ui/icons";
import { CardSection } from "@shared/ui/sections/CardSection";
import { PublicationSection } from "@shared/ui/sections/PublicationSection";
import { ContainerGraphColorDialog } from "./ContainerGraphColorDialog";
import { ContainerGraphDetailsFields } from "./ContainerGraphDetailsFields";
import {
  type ManualColumnShiftPublicationInput,
  type PendingManualColumnShiftPublication,
} from "./ContainerGraphManualColumnsCard";
import { ContainerGraphMatrix } from "./ContainerGraphMatrix";
import { ContainerGraphPresetDialog } from "./ContainerGraphPresetDialog";
import { ContainerGraphRelatedHintDialog } from "./ContainerGraphRelatedHintDialog";
import { ContainerGraphScheduleActivityDialog } from "./ContainerGraphScheduleActivityDialog";
import { ContainerGraphVersionsDialog } from "./ContainerGraphVersionsDialog";
import { ContainerGraphPresetSelect } from "./ContainerGraphPresetSelect";
import { ShiftSwapHistoryDialog } from "./ShiftSwapHistoryDialog";
import { DEFAULT_MANUAL_SWAP_HIGHLIGHT_COLOR, DEFAULT_SWAP_HIGHLIGHT_COLOR, getActiveGraphSwapEventsByCell } from "./shiftSwapHistoryPresentation";
import styles from "./ContainerGraphEditor.module.css";

const DESKTOP_MEDIA_QUERY = "(min-width: 961px)";

export type EditableGraphEmployeeRow = {
  id: number | null;
  employeeId: number;
  minHoursMonth: string;
  isPriority: boolean;
};

export type EditableGraphBindRow = {
  clientId: string;
  id: number | null;
  key: string;
  value: string;
  isActive: boolean;
};

export type EditableGraphManualColumn = {
  source?: "generated-unfilled";
  columnId: number;
  label: string;
  cells: Record<string, string>;
};

type SidebarSectionKey = "details" | "employees" | "publication" | "bind";
type ColorDialogMode = "fill" | "text";
type PreviewLayoutMode = "side" | "stacked";
type ToolbarActionButtonProps = {
  title?: string;
  label: string;
  icon?: ReactNode;
  disabled?: boolean;
  onClick: () => void;
};

type ContainerGraphEditorProps = {
  urlopCellKeys?: ReadonlySet<string>;
  graph?: Graph | null;
  isHeaderCollapsed?: boolean;
  compactSize?: boolean;
  form: ContainerGraphFormState;
  formErrors: ContainerGraphFormErrors;
  shops: Shop[];
  availabilityGroups: AvailabilityGroup[];
  employees: Employee[];
  schedulePresets: SchedulePreset[];
  shiftSwapLog?: ShiftSwap[];
  isShiftSwapLogLoading?: boolean;
  shiftSwapLogError?: unknown;
  isCorrectionsLoading?: boolean;
  correctionsError?: unknown;
  selectedSchedulePresetId: number | null;
  graphEmployeeRows: EditableGraphEmployeeRow[];
  binds: EditableGraphBindRow[];
  manualColumns: EditableGraphManualColumn[];
  pendingManualShiftPublishes?: PendingManualColumnShiftPublication[];
  selectedEmployeeId: number | null;
  selectedBindClientId: string | null;
  scheduleColumns: GraphMatrixColumn[];
  cellMap: GraphMatrixCellMap;
  visualHintMap?: GraphMatrixCellMap;
  visualHintDetailMap?: GraphRelatedScheduleHintDetailMap;
  cellErrors: Record<string, string>;
  validationSignal?: number;
  styleMap: GraphMatrixStyleMap;
  dayConflictMap: Record<number, boolean>;
  totals: GraphTotals;
  previewColumns: AvailabilityMatrixColumn[];
  previewCellMap: AvailabilityMatrixCellMap;
  previewYear: number;
  previewMonth: number;
  previewAvailabilitySelection: string;
  previewAvailabilityOptions: SearchableSelectOption[];
  bindValueByKey: ReadonlyMap<string, string>;
  valueBindKeys: ReadonlySet<string>;
  fillColorBinds: ManagerGraphFillColorBindDto[];
  fillColorByKey: ReadonlyMap<string, string>;
  textColorBinds: ManagerGraphTextColorBindDto[];
  textColorByKey: ReadonlyMap<string, string>;
  selectedCellKeys: string[];
  previewSelectedCellKeys: string[];
  fillColor: string;
  textColor: string;
  isLoading: boolean;
  hasLoadError: boolean;
  isSaving: boolean;
  isSubmittingSave?: boolean;
  isGenerating: boolean;
  isSaveBlocked?: boolean;
  isGenerationBlocked?: boolean;
  isStylingBusy: boolean;
  hasUnsavedChanges?: boolean;
  hasUnsavedCorrectionChanges?: boolean;
  showMatrixSaveAction?: boolean;
  isBindsLoading: boolean;
  isBindBusy: boolean;
  isFillColorBindBusy: boolean;
  isTextColorBindBusy: boolean;
  isSchedulePresetsLoading: boolean;
  isPublishingManualShift?: boolean;
  isCancellingManualShift?: boolean;
  refreshingManualShiftId?: number | null;
  refreshedManualShiftId?: number | null;
  submitError?: string;
  bindErrorMessage?: string;
  manualShiftPublishError?: string | null;
  onFieldChange: <K extends keyof ContainerGraphFormState>(field: K) => (value: ContainerGraphFormState[K]) => void;
  onSelectedEmployeeIdChange: (value: number | null) => void;
  onPreviewAvailabilitySelectionChange: (value: string) => void;
  onSelectedBindChange: (clientId: string | null) => void;
  onApplySchedulePreset: (presetId: number) => void;
  onCreateSchedulePreset: (payload: SaveSchedulePresetDto) => Promise<void>;
  onBindFieldChange: (clientId: string, patch: Partial<Pick<EditableGraphBindRow, "key" | "value" | "isActive">>) => void;
  onBindCommit: (clientId: string) => void;
  onAddEmployee: () => void;
  onRemoveEmployee: (employeeId: number) => void;
  onAddBind: () => void;
  onDeleteBind: () => void;
  onManualColumnLabelChange: (columnId: number, value: string) => void;
  onAddManualColumn: (position?: "start" | "end") => void;
  onDeleteManualColumn: (columnId: number) => void;
  onPublishManualShift: (input: ManualColumnShiftPublicationInput) => void;
  onCancelManualShift: (shiftId: number) => void;
  onRefreshManualShift: (shift: ShiftSwap) => void;
  onCancelPendingManualShift: (clientId: string) => void;
  onEmployeePriorityChange: (employeeId: number, checked: boolean) => void;
  onEmployeeMinHoursChange: (employeeId: number, value: string) => void;
  onColumnMove: (employeeId: number, targetEmployeeId: number) => void;
  corrections?: readonly ShiftCorrectionRequest[];
  lockedCellKeys?: ReadonlySet<string>;
  cellLockAction?: { count: number; unlock: boolean; disabled: boolean; onToggle: () => void };
  protectedCorrectionValues?: ReadonlyMap<string, string>;
  pendingCorrectionIds?: ReadonlyMap<string, number | null>;
  onPendingCorrectionClick?: (requestId: number, trigger: HTMLButtonElement) => void;
  onCellChange: (employeeId: number, dayOfMonth: number, value: string) => void;
  onSelectedCellKeysChange: (keys: string[]) => void;
  onPreviewSelectedCellKeysChange: (keys: string[]) => void;
  onFillColorChange: (value: string) => void;
  onTextColorChange: (value: string) => void;
  onApplyFillColor: () => void;
  onApplyFillColorShortcut: (fillColor: string, cellKeys: string[]) => void;
  onBindFillColor: (key: string, fillColor: string) => Promise<void>;
  onDeleteFillColorBind: (id: number) => Promise<void>;
  onApplyTextColor: () => void;
  onApplyTextColorShortcut: (textColor: string, cellKeys: string[]) => void;
  onBindTextColor: (key: string, textColor: string) => Promise<void>;
  onDeleteTextColorBind: (id: number) => Promise<void>;
  onClearCellStyle: () => void;
  onClearAllCellStyles: () => void;
  canUndo: boolean;
  onUndo: () => void;
  onVersionCheckoutComplete: () => void;
  onSave: () => void;
  onGenerate: () => void;
};

function joinClassNames(...values: Array<string | undefined | false>) {
  return values.filter(Boolean).join(" ");
}

function formatGraphHintDateLabel(year: number, month: number, dayOfMonth: number) {
  return dateTimeFormat("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(year, month - 1, dayOfMonth)));
}

type SplitColorButtonProps = {
  label: string;
  color: string;
  disabled?: boolean;
  pickerDisabled?: boolean;
  onApply: () => void;
  onOpenDialog: () => void;
};

function SplitColorButton({
  label,
  color,
  disabled = false,
  pickerDisabled = false,
  onApply,
  onOpenDialog,
}: SplitColorButtonProps) {
  return (
    <div className={styles.splitColorButton}>
      <button
        type="button"
        className={styles.splitColorApply}
        disabled={disabled}
        onClick={onApply}
      >
        <span className={styles.splitColorSwatch} style={{ backgroundColor: color }} />
        <span className={styles.splitColorText}>
          <span className={styles.splitColorLabel}>{label}</span>
          <span className={styles.splitColorValue}>{color.toUpperCase()}</span>
        </span>
      </button>

      <button
        type="button"
        className={styles.splitColorPicker}
        disabled={pickerDisabled}
        aria-label={t("Open {0} color palette", label.toLowerCase())}
        onClick={onOpenDialog}
      >
        <span className={styles.splitColorDots} aria-hidden="true" />
      </button>
    </div>
  );
}

function ToolbarActionButton({
  label,
  title,
  icon,
  disabled = false,
  onClick,
}: ToolbarActionButtonProps) {
  return (
    <button
      type="button"
      className={styles.toolbarActionButton}
      title={title}
      disabled={disabled}
      onClick={onClick}
    >
      {icon ? <span className={styles.toolbarActionIcon}>{icon}</span> : null}
      <span>{label}</span>
    </button>
  );
}

type PreviewLayoutButtonProps = {
  mode: PreviewLayoutMode;
  active: boolean;
  onClick: () => void;
};

function PreviewLayoutButton({ mode, active, onClick }: PreviewLayoutButtonProps) {
  return (
    <button
      type="button"
      className={joinClassNames(styles.previewLayoutButton, active && styles.previewLayoutButtonActive)}
      aria-pressed={active}
      aria-label={mode === "side" ? t("Show Availability Preview on the right") : t("Show Availability Preview below")}
      onClick={onClick}
    >
      <span
        className={joinClassNames(
          styles.previewLayoutGlyph,
          mode === "side" ? styles.previewLayoutGlyphSide : styles.previewLayoutGlyphStacked,
        )}
        aria-hidden="true"
      >
        <span />
        <span />
      </span>
    </button>
  );
}

export function ContainerGraphEditor({
  urlopCellKeys,
  graph,
  isHeaderCollapsed = false,
  compactSize = false,
  form,
  formErrors,
  shops,
  availabilityGroups,
  employees,
  schedulePresets,
  shiftSwapLog = [],
  isShiftSwapLogLoading = false,
  shiftSwapLogError,
  isCorrectionsLoading = false,
  correctionsError,
  selectedSchedulePresetId,
  graphEmployeeRows,
  binds,
  manualColumns,
  pendingManualShiftPublishes = [],
  selectedEmployeeId,
  selectedBindClientId,
  scheduleColumns,
  cellMap,
  visualHintMap,
  visualHintDetailMap = {},
  cellErrors,
  validationSignal = 0,
  styleMap,
  dayConflictMap,
  totals,
  previewColumns,
  previewCellMap,
  previewYear,
  previewMonth,
  previewAvailabilitySelection,
  previewAvailabilityOptions,
  bindValueByKey,
  valueBindKeys,
  fillColorBinds,
  fillColorByKey,
  textColorBinds,
  textColorByKey,
  selectedCellKeys,
  previewSelectedCellKeys,
  fillColor,
  textColor,
  isLoading,
  hasLoadError,
  isSaving,
  isSubmittingSave = isSaving,
  isGenerating,
  isSaveBlocked,
  isGenerationBlocked,
  isStylingBusy,
  hasUnsavedChanges = false,
  hasUnsavedCorrectionChanges = hasUnsavedChanges,
  showMatrixSaveAction = true,
  isBindsLoading,
  isBindBusy,
  isFillColorBindBusy,
  isTextColorBindBusy,
  isSchedulePresetsLoading,
  isPublishingManualShift = false,
  isCancellingManualShift = false,
  refreshingManualShiftId = null,
  refreshedManualShiftId = null,
  submitError,
  bindErrorMessage,
  manualShiftPublishError = null,
  onFieldChange,
  onSelectedEmployeeIdChange,
  onPreviewAvailabilitySelectionChange,
  onSelectedBindChange,
  onApplySchedulePreset,
  onCreateSchedulePreset,
  onBindFieldChange,
  onBindCommit,
  onAddEmployee,
  onRemoveEmployee,
  onAddBind,
  onDeleteBind,
  onManualColumnLabelChange,
  onAddManualColumn,
  onDeleteManualColumn,
  onPublishManualShift,
  onCancelManualShift,
  onRefreshManualShift,
  onCancelPendingManualShift,
  onEmployeeMinHoursChange,
  onEmployeePriorityChange,
  onColumnMove,
  corrections = [],
  lockedCellKeys,
  cellLockAction,
  protectedCorrectionValues,
  pendingCorrectionIds,
  onPendingCorrectionClick,
  onCellChange,
  onSelectedCellKeysChange,
  onPreviewSelectedCellKeysChange,
  onFillColorChange,
  onTextColorChange,
  onApplyFillColor,
  onApplyFillColorShortcut,
  onBindFillColor,
  onDeleteFillColorBind,
  onApplyTextColor,
  onApplyTextColorShortcut,
  onBindTextColor,
  onDeleteTextColorBind,
  onClearCellStyle,
  onClearAllCellStyles,
  canUndo,
  onUndo,
  onVersionCheckoutComplete,
  onSave,
  onGenerate,
}: ContainerGraphEditorProps) {
  const [collapsedSections, setCollapsedSections] = useState<Record<SidebarSectionKey, boolean>>({
    details: true,
    publication: true,
    employees: true,
    bind: true,
  });
  const [isScheduleActivityOpen, setIsScheduleActivityOpen] = useState(false);
  const [activityTarget, setActivityTarget] = useState<{ kind: "swap" | "correction"; id: number } | null>(null);
  const openCorrectionDetails = (id: number) => {
    setActivityTarget({ kind: "correction", id });
    setIsScheduleActivityOpen(true);
  };
  const openSwapDetails = (id: number) => {
    setActivityTarget({ kind: "swap", id });
    setIsScheduleActivityOpen(true);
  };
  const [colorDialogMode, setColorDialogMode] = useState<ColorDialogMode | null>(null);
  const [isPresetDialogOpen, setIsPresetDialogOpen] = useState(false);
  const [isVersionsDialogOpen, setIsVersionsDialogOpen] = useState(false);
  const [previewLayoutMode, setPreviewLayoutMode] = useState<PreviewLayoutMode>("stacked");
  const [isGenerationOverlayArmed, setIsGenerationOverlayArmed] = useState(false);
  const [activeRelatedHintCellKey, setActiveRelatedHintCellKey] = useState<string | null>(null);
  const [selectedShiftSwapHistory, setSelectedShiftSwapHistory] = useState<ShiftSwap | null>(null);
  const [viewportHeight, setViewportHeight] = useState(() => {
    if (typeof window === "undefined") {
      return 0;
    }

    return window.innerHeight;
  });
  const [isDesktopLayout, setIsDesktopLayout] = useState(() => {
    if (typeof window === "undefined") {
      return true;
    }

    return window.matchMedia(DESKTOP_MEDIA_QUERY).matches;
  });
  const graphContainerId = graph?.containerId ?? null;
  const [columnMenu, setColumnMenu] = useState<{ columnId: number; anchor: HTMLElement; graphKey: string } | null>(null);
  const columnMenuGraphKey = `${graphContainerId}:${graph?.id ?? "draft"}`;
  const [manualDeleteTarget, setManualDeleteTarget] = useState<{ id: number; graphKey: string } | null>(null);
  const menuColumn = columnMenu && columnMenu.graphKey === columnMenuGraphKey && !isSaving && !isGenerating
    ? scheduleColumns.find(column => column.employeeId === columnMenu.columnId) : undefined;
  if (columnMenu && !menuColumn) setColumnMenu(null);
  const correctionOnlyColumns = useMemo(() => {
    const scheduled = new Set(scheduleColumns.map(column => column.employeeId));
    const extra = new Map<number, GraphMatrixColumn>();
    for (const request of corrections) {
      if (request.status !== "pending" || request.scheduleId !== graph?.id || request.containerId !== graphContainerId ||
          scheduled.has(request.employeeId)) continue;
      extra.set(request.employeeId, {
        employeeId: request.employeeId, label: request.employeeName, kind: "employee", graphEmployeeId: null,
        manualColumnId: null, minHoursMonth: null, totalText: "", totalMinutes: 0,
      });
    }
    return extra;
  }, [corrections, graph?.id, graphContainerId, scheduleColumns]);
  const displayedScheduleColumns = useMemo(() => [...scheduleColumns, ...correctionOnlyColumns.values()], [correctionOnlyColumns, scheduleColumns]);
  const correctionOnlyCellKeys = useMemo(() => new Set([...correctionOnlyColumns.keys()].flatMap(id =>
    Array.from({ length: 31 }, (_, index) => getGraphCellKey(id, index + 1)),
  )), [correctionOnlyColumns]);
  const pinnedColumnIds = new Set([
    ...manualColumns.filter(column => column.source === "generated-unfilled").map(column => -column.columnId),
    ...correctionOnlyColumns.keys(),
  ]);
  const employeeMenu = menuColumn?.kind === "employee";
  const detailedColumnMenu = employeeMenu;
  const menuColumnLabel = menuColumn?.label.trim() || (detailedColumnMenu ? t("Manual column") : t("Manual column {0}", menuColumn?.manualColumnId));
  const menuHeading = detailedColumnMenu ? {
    title: menuColumnLabel,
    description: t("Employee actions"),
    avatar: (menuColumnLabel.match(/\p{L}+/gu) ?? []).slice(0, 2)
      .map(part => Array.from(part)[0]).join("").toLocaleUpperCase() || "?",
  } : undefined;
  const pendingManualDelete = manualDeleteTarget?.graphKey === columnMenuGraphKey && scheduleColumns.some(column =>
    column.manualColumnId === manualDeleteTarget.id && !pinnedColumnIds.has(column.employeeId)) ? manualDeleteTarget : null;
  if (manualDeleteTarget && !pendingManualDelete) setManualDeleteTarget(null);
  const persistedGraphId = graph && Number.isInteger(graph.id) && graph.id > 0 ? graph.id : null;
  const contractQuery = useGraphContractApprovalsQuery(graphContainerId, persistedGraphId);
  const swapHighlightSettingQuery = useGraphShiftSwapHighlightSettingQuery(graphContainerId, persistedGraphId);
  const saveSwapHighlightSettingMutation = useSaveGraphShiftSwapHighlightSettingMutation();
  const manualHighlightSettingQuery = useGraphManualShiftHighlightSettingQuery(graphContainerId, persistedGraphId);
  const saveManualHighlightSettingMutation = useSaveGraphManualShiftHighlightSettingMutation();
  const swapHighlightColor = swapHighlightSettingQuery.data?.highlightColor ?? DEFAULT_SWAP_HIGHLIGHT_COLOR;
  const manualHighlightColor = manualHighlightSettingQuery.data?.highlightColor ?? DEFAULT_MANUAL_SWAP_HIGHLIGHT_COLOR;
  const correctionHighlightSettingQuery = useShiftCorrectionSettingQuery(isScheduleActivityOpen && persistedGraphId !== null);
  const saveCorrectionSetting = useSaveShiftCorrectionSettingMutation();
  const client = useQueryClient();
  const allSectionsCollapsed = Object.values(collapsedSections).every(Boolean);

  useEffect(() => {
    if (typeof window === "undefined") {
      return;
    }

    const mediaQuery = window.matchMedia(DESKTOP_MEDIA_QUERY);
    const handleChange = () => {
      setIsDesktopLayout(mediaQuery.matches);
      setViewportHeight(window.innerHeight);
    };

    handleChange();

    window.addEventListener("resize", handleChange);

    if (typeof mediaQuery.addEventListener === "function") {
      mediaQuery.addEventListener("change", handleChange);
      return () => {
        window.removeEventListener("resize", handleChange);
        mediaQuery.removeEventListener("change", handleChange);
      };
    }

    mediaQuery.addListener(handleChange);
    return () => {
      window.removeEventListener("resize", handleChange);
      mediaQuery.removeListener(handleChange);
    };
  }, []);

  useEffect(() => {
    if (!isGenerating) {
      return;
    }

    const timeoutId = window.setTimeout(() => {
      setIsGenerationOverlayArmed(true);
    }, 550);

    return () => {
      window.clearTimeout(timeoutId);
      setIsGenerationOverlayArmed(false);
    };
  }, [isGenerating]);

  const employeeById = useMemo(
    () => new Map(employees.map(employee => [employee.id, employee])),
    [employees],
  );
  const availableEmployees = useMemo(() => {
    const assignedEmployeeIdSet = new Set(graphEmployeeRows.map(row => row.employeeId));

    return employees
      .filter(employee => !assignedEmployeeIdSet.has(employee.id) || employee.id === selectedEmployeeId)
      .sort((left, right) => getEmployeeFullName(left).localeCompare(getEmployeeFullName(right)));
  }, [employees, graphEmployeeRows, selectedEmployeeId]);
  const hasScrollableEmployeeList = graphEmployeeRows.length > 5;
  const employeeOptions = useMemo<SearchableSelectOption[]>(
    () =>
      availableEmployees.map(employee => ({
        value: String(employee.id),
        label: getEmployeeFullName(employee),
        keywords: [
          String(employee.id),
          employee.firstName,
          employee.lastName,
          employee.email ?? "",
          employee.phone ?? "",
          getEmployeeFullName(employee),
        ].join(" "),
      })),
    [availableEmployees],
  );
  const previewGraphColumns = useMemo<GraphMatrixColumn[]>(
    () =>
      previewColumns.map(column => ({
        employeeId: column.employeeId,
        kind: "employee",
        manualColumnId: null,
        graphEmployeeId: column.memberId ?? null,
        label: column.label,
        minHoursMonth: null,
        totalMinutes: 0,
        totalText: "",
    })),
    [previewColumns],
  );
  const scheduleColumnKindByEmployeeId = useMemo(
    () => new Map(scheduleColumns.map(column => [column.employeeId, column.kind])),
    [scheduleColumns],
  );
  const acceptedShiftSwapLog = useMemo(
    () => shiftSwapLog.filter(item => item.status === "accepted"),
    [shiftSwapLog],
  );
  const swapEventsByCell = useMemo(
    () => getActiveGraphSwapEventsByCell(
      acceptedShiftSwapLog, persistedGraphId, Number(form.year), Number(form.month), cellMap, protectedCorrectionValues,
    ),
    [acceptedShiftSwapLog, cellMap, protectedCorrectionValues, persistedGraphId, form.year, form.month],
  );
  const approvedCorrectionsByCell = useMemo(() => {
    const active = new Map<string, ShiftCorrectionRequest>();
    for (const request of corrections) {
      if (request.status !== "approved" || request.activeGraphCellValue == null ||
          request.scheduleId !== persistedGraphId || request.containerId !== graphContainerId ||
          request.year !== Number(form.year) || request.month !== Number(form.month)) continue;
      const key = getGraphCellKey(request.employeeId, request.dayOfMonth);
      if (normalizeGraphSwapCellValue(protectedCorrectionValues?.get(key) ?? cellMap[key] ?? "") ===
          normalizeGraphSwapCellValue(request.activeGraphCellValue)) active.set(key, request);
    }
    return active;
  }, [corrections, cellMap, protectedCorrectionValues, persistedGraphId, graphContainerId, form.year, form.month]);
  const activityCorrections = useMemo(() => corrections.map(request =>
    request.status === "pending" && lockedCellKeys?.has(getGraphCellKey(request.employeeId, request.dayOfMonth))
      ? { ...request, isCellLocked: true } : request), [corrections, lockedCellKeys]);
  const openManagerManualShifts = useMemo(
    () => shiftSwapLog.filter(item => item.status === "open" && item.isManagerCreated && item.manualColumnId != null),
    [shiftSwapLog],
  );
  const contractApprovals = contractQuery.data ?? [];
  const requests = [...corrections, ...contractApprovals];
  const pendingApprovals = requests.filter(item => item.status === "pending").length;
  if (isLoading) {
    return <div className={styles.state}>{t("Loading schedule editor...")}</div>;
  }

  if (hasLoadError) {
    return <ErrorBanner className={styles.banner}>{t("Could not load this schedule editor.")}</ErrorBanner>;
  }

  const scheduleMatrixBaseMinHeight = Math.max(
    isHeaderCollapsed ? 680 : 660,
    viewportHeight - (isHeaderCollapsed ? 188 : 228),
  );
  const previewMatrixBaseMinHeight =
    isDesktopLayout
      ? Math.max(660, viewportHeight - 228)
      : null;
  const scheduleMatrixCardHeight = Math.min(
    isHeaderCollapsed ? 1000 : 980,
    Math.round(scheduleMatrixBaseMinHeight * 1.15),
  );
  const previewMatrixCardHeight =
    previewMatrixBaseMinHeight !== null
      ? Math.min(980, Math.round(previewMatrixBaseMinHeight * 1.15))
      : null;
  const scheduleMatrixCardShellStyle =
    !compactSize
      ? {
        minHeight: `${scheduleMatrixCardHeight}px`,
        height: `${scheduleMatrixCardHeight}px`,
        maxHeight: `${scheduleMatrixCardHeight}px`,
      }
      : undefined;
  const previewMatrixCardShellStyle =
    isDesktopLayout && previewMatrixCardHeight !== null && !compactSize
      ? {
        minHeight: `${previewMatrixCardHeight}px`,
        height: `${previewMatrixCardHeight}px`,
        maxHeight: `${previewMatrixCardHeight}px`,
      }
      : undefined;
  const scheduleMatrixCardStyle =
    !compactSize
      ? { height: "100%", maxHeight: "100%" }
      : undefined;
  const previewMatrixCardStyle =
    isDesktopLayout && !compactSize
      ? { height: "100%", maxHeight: "100%" }
      : undefined;
  const hasSelection = selectedCellKeys.length > 0;
  const canApplySelectedStyles = hasSelection && !isStylingBusy;
  const hasStyledCells = Object.keys(styleMap).length > 0;
  const activeColorValue = colorDialogMode === "text" ? textColor : fillColor;
  const isSplitPreviewLayout = isDesktopLayout && previewLayoutMode === "side";
  const showGenerationOverlay = isGenerating && isGenerationOverlayArmed;
  const displayGraphYear = Number(form.year) || graph?.year || new Date().getFullYear();
  const displayGraphMonth = Number(form.month) || graph?.month || 1;
  const displayGraphName = form.name.trim() || graph?.name?.trim() || t("Current schedule");
  const activeRelatedHint =
    activeRelatedHintCellKey
      ? visualHintDetailMap[activeRelatedHintCellKey] ?? null
      : null;
  const activeHintEmployeeName =
    activeRelatedHint
      ? getEmployeeFullName(employeeById.get(activeRelatedHint.employeeId), t("Employee {0}", activeRelatedHint.employeeId))
      : "";
  const activeHintDayLabel =
    activeRelatedHint
      ? formatGraphHintDateLabel(displayGraphYear, displayGraphMonth, activeRelatedHint.dayOfMonth)
      : "";
  const setSectionCollapsed = (section: SidebarSectionKey, collapsed: boolean) => {
    setCollapsedSections(current => (
      current[section] === collapsed ? current : { ...current, [section]: collapsed }
    ));
  };

  const handleColorDialogSave = (nextColor: string) => {
    if (colorDialogMode === "text") {
      onTextColorChange(nextColor);
    } else {
      onFillColorChange(nextColor);
    }

    setColorDialogMode(null);
  };
  const handleGenerate = () => {
    setIsGenerationOverlayArmed(false);
    onGenerate();
  };

  const renderCollapseButton = (label: string, section: SidebarSectionKey) => (
    <AvailabilitySidebarCollapseButton
      label={label}
      onCollapse={() => setSectionCollapsed(section, true)}
    />
  );


  return (
    <>
      <AvailabilityWorkspaceLayout
        preserveSideLayoutOnMobile
        className={joinClassNames(styles.workspaceLayout, allSectionsCollapsed && styles.layoutCollapsed)}
        sidebarColumnClassName={joinClassNames(styles.sidebarColumn, allSectionsCollapsed && styles.sidebarColumnCollapsed)}
        sidebarContentClassName={joinClassNames(styles.sidebar, allSectionsCollapsed && styles.sidebarCollapsed)}
        mainColumnClassName={joinClassNames(styles.mainColumn, allSectionsCollapsed && styles.mainColumnCollapsed)}
        mainBlockClassName={styles.mainBlock}
        sidebar={
          <>
            <AvailabilitySidebarSection
              label={t("Schedule Details")}
              preserveCollapsedOnMobile
              collapsed={collapsedSections.details}
              collapsedIcon={<ScheduleDetailsIcon size={18} />}
              collapsedOffset={allSectionsCollapsed ? "flush" : "default"}
              onExpand={() => setSectionCollapsed("details", false)}
            >
              <CardSection
                className={styles.sidebarCard}
                title={t("Schedule Details")}
                icon={<ScheduleDetailsIcon size={18} />}
                headerRightSlot={renderCollapseButton(t("Schedule Details"), "details")}
              >
                <ContainerGraphDetailsFields
                  form={form}
                  formErrors={formErrors}
                  shops={shops}
                  availabilityGroups={availabilityGroups}
                  employees={employees}
                  graphEmployeeRows={graphEmployeeRows}
                  topSlot={(
                    <ContainerGraphPresetSelect
                      presets={schedulePresets}
                      selectedPresetId={selectedSchedulePresetId}
                      shops={shops}
                      isLoading={isSchedulePresetsLoading}
                      onSelect={onApplySchedulePreset}
                      onAddPreset={() => setIsPresetDialogOpen(true)}
                    />
                  )}
                  onFieldChange={onFieldChange}
                  onEmployeeMinHoursChange={onEmployeeMinHoursChange}
                  onEmployeePriorityChange={onEmployeePriorityChange}
                />

                <div className={styles.detailsActions}>
                  <IosButton
                    className={styles.generateButton}
                    label={isGenerating ? t("Generating...") : t("Generate")}
                    disabled={isGenerating || isSaving || isGenerationBlocked}
                    onClick={handleGenerate}
                  />
                </div>
              </CardSection>
            </AvailabilitySidebarSection>

          <AvailabilitySidebarSection
            label={t("Employees")}
            preserveCollapsedOnMobile
            collapsed={collapsedSections.employees}
            collapsedIcon={<EmployeeIcon size={18} />}
            collapsedOffset={allSectionsCollapsed ? "flush" : "default"}
            onExpand={() => setSectionCollapsed("employees", false)}
          >
            <CardSection
              className={styles.sidebarCard}
              title={t("Employees")}
              icon={<EmployeeIcon size={18} />}
              headerRightSlot={renderCollapseButton(t("Employees"), "employees")}
            >
              <div className={styles.employeeSection}>
                <div className={styles.employeeControls}>
                  <div className={styles.employeeActionRow}>
                    <SearchableSelect
                      id="graph-employee-select"
                      className={styles.controlFull}
                      size="compact"
                      value={selectedEmployeeId !== null ? String(selectedEmployeeId) : ""}
                      options={employeeOptions}
                      placeholder={availableEmployees.length > 0 ? t("Select employee...") : t("No employees available")}
                      dropdownTitle={t("Employees")}
                      searchPlaceholder={t("Search employee...")}
                      emptyMessage={t("No employees match your search.")}
                      fallbackHint=""
                      ariaLabel={t("employee list")}
                      onChange={value => onSelectedEmployeeIdChange(value ? Number(value) : null)}
                    />

                    <IosButton
                      label={t("Add")}
                      icon={<PlusIcon size={16} />}
                      disabled={selectedEmployeeId === null}
                      onClick={onAddEmployee}
                    />
                  </div>
                </div>

                {graphEmployeeRows.length === 0 ? (
                  <div className={joinClassNames(styles.detailsMinHoursBlock, styles.employeeRosterBlock)}>
                    <div className={styles.detailsMinHoursHeader}>
                      <span className={styles.detailsMinHoursTitle}>{t("Employees in schedule")}</span>
                      <span className={styles.detailsMinHoursMeta}>{t("{0} assigned", graphEmployeeRows.length)}</span>
                    </div>
                    <div className={joinClassNames(styles.detailsMinHoursEmpty, styles.employeeEmpty)}>
                      {t("No employees added yet.")}</div>
                  </div>
                ) : (
                  <div className={joinClassNames(styles.detailsMinHoursBlock, styles.employeeRosterBlock)}>
                    <div className={styles.detailsMinHoursHeader}>
                      <span className={styles.detailsMinHoursTitle}>{t("Employees in schedule")}</span>
                      <span className={styles.detailsMinHoursMeta}>{t("{0} assigned", graphEmployeeRows.length)}</span>
                    </div>
                    <div
                      className={joinClassNames(
                        styles.employeeList,
                        hasScrollableEmployeeList && styles.employeeListScrollable,
                      )}
                    >
                      {graphEmployeeRows.map(row => {
                        const employee = employeeById.get(row.employeeId);
                        const employeeLabel = getEmployeeFullName(employee, t("Employee {0}", row.employeeId));

                        return (
                          <div key={row.employeeId} className={styles.employeeRow}>
                            <span className={styles.employeeName}>{employeeLabel}</span>

                            <div className={styles.employeeRowActions}>
                              <button
                                type="button"
                                className={styles.removeEmployeeButton}
                                aria-label={t("Remove {0} from schedule", employeeLabel)}
                                title={t("Remove employee")}
                                onClick={() => onRemoveEmployee(row.employeeId)}
                              >
                                <CloseIcon size={15} />
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            </CardSection>
          </AvailabilitySidebarSection>

            <AvailabilitySidebarSection
              label={t("Publication")}
              preserveCollapsedOnMobile
              attention={pendingApprovals > 0}
              collapsed={collapsedSections.publication}
              collapsedIcon={<EyeIcon size={18} />}
              collapsedOffset={allSectionsCollapsed ? "flush" : "default"}
              onExpand={() => setSectionCollapsed("publication", false)}
            >
              <PublicationSection
                title={`${t("Publication")}${pendingApprovals > 0 ? ` (${pendingApprovals})` : ""}`}
                status={form.publicationStatus}
                savedStatus={graph?.publicationStatus}
                hasUnsavedChanges={hasUnsavedChanges}
                employeeIds={graphEmployeeRows.map(row => row.employeeId)}
                publicAudienceHint={t("Assigned employees can access this schedule after saving.")}
                statusLabel={t("Schedule publication status")}
                headerRightSlot={renderCollapseButton(t("Publication"), "publication")}
                onStatusChange={onFieldChange("publicationStatus")}
              >
                <div className={styles.swapPermission}>
                  <div className={styles.swapPermissionCopy}>
                    <strong>{t("Allow swap")}</strong>
                    <span>{t("Controls employee offers and manager Manual-column swaps.")}</span>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    className={styles.swapPermissionSwitch}
                    aria-label={t("Allow swap")}
                    aria-checked={form.allowSwap}
                    onClick={() => onFieldChange("allowSwap")(!form.allowSwap)}
                  />
                </div>

                <button type="button" className={styles.openActivityButton} aria-haspopup="dialog" tabIndex={collapsedSections.publication ? -1 : undefined} onClick={event => {
                  event.currentTarget.focus();
                  setActivityTarget(null);
                  setIsScheduleActivityOpen(true);
                }}>
                  {t("Open details")}
                  <ChevronRightIcon size={16} />
                </button>
              </PublicationSection>
            </AvailabilitySidebarSection>

          <AvailabilitySidebarSection
            label={t("Bind Information")}
            preserveCollapsedOnMobile
            collapsed={collapsedSections.bind}
            collapsedIcon={<BindIcon size={18} />}
            collapsedOffset={allSectionsCollapsed ? "flush" : "default"}
            onExpand={() => setSectionCollapsed("bind", false)}
          >
            <AvailabilityBindCard
              binds={binds}
              selectedBindClientId={selectedBindClientId}
              isLoading={isBindsLoading}
              isBusy={isBindBusy}
              errorMessage={bindErrorMessage}
              headerRightSlot={renderCollapseButton(t("Bind Information"), "bind")}
              onSelectedBindChange={onSelectedBindChange}
              onBindFieldChange={onBindFieldChange}
              onBindCommit={onBindCommit}
              onAddBind={onAddBind}
              onDeleteBind={onDeleteBind}
            />
          </AvailabilitySidebarSection>
          </>
        }
        main={
          <div className={styles.mainStack}>
            {submitError ? <ErrorBanner key={validationSignal}>{submitError}</ErrorBanner> : null}

            <div className={joinClassNames(styles.matrixWorkspace, isSplitPreviewLayout && styles.matrixWorkspaceSplit)}>
              <div
                className={joinClassNames(
                  styles.matrixCardShell,
                  styles.scheduleMatrixCardShell,
                  Boolean(manualShiftPublishError) && styles.matrixActionErrorShell,
                  compactSize && styles.matrixCardShellCompact,
                )}
                style={scheduleMatrixCardShellStyle}
                data-testid="schedule-editor-matrix"
              >
                {manualShiftPublishError && <ErrorBanner className={styles.matrixActionError}>{manualShiftPublishError}</ErrorBanner>}
                <ContainerGraphMatrix
                  className={joinClassNames(
                    styles.matrixCard,
                    styles.trimmedMatrixCard,
                    compactSize && styles.matrixCardCompact,
                  )}
                  style={scheduleMatrixCardStyle}
                    urlopCellKeys={urlopCellKeys}
                  compactSize={compactSize}
                  helperText=""
                  graph={{
                    year: Number(form.year) || graph?.year || new Date().getFullYear(),
                    month: Number(form.month) || graph?.month || 1,
                    shift1Time: form.shift1Time,
                    shift2Time: form.shift2Time,
                  }}
                  showShiftStaffingCounts
                  columns={displayedScheduleColumns}
                  readOnlyCellKeys={correctionOnlyCellKeys}
                  cellMap={cellMap}
                  visualHintMap={visualHintMap}
                  visualHintDetailMap={visualHintDetailMap}
                  cellErrors={cellErrors}
                  validationSignal={validationSignal}
                  styleMap={styleMap}
                  dayConflictMap={dayConflictMap}
                  onColumnMove={onColumnMove}
                  onColumnHeaderAction={(column, anchor) => {
                    if (correctionOnlyColumns.has(column.employeeId)) return;
                    if (column.kind === "manual" && column.manualColumnId !== null && !pinnedColumnIds.has(column.employeeId)) {
                      setColumnMenu(null);
                      setManualDeleteTarget({ id: column.manualColumnId, graphKey: columnMenuGraphKey });
                      return;
                    }
                    setColumnMenu(current => current?.anchor === anchor
                      ? null : { columnId: column.employeeId, anchor, graphKey: columnMenuGraphKey });
                  }}
                  openColumnMenuId={menuColumn?.employeeId}
                  onAddManualColumn={onAddManualColumn}
                  columnActionsDisabled={isSaving || isGenerating}
                  pinnedColumnIds={pinnedColumnIds}
                  correctionOnlyColumnIds={new Set(correctionOnlyColumns.keys())}
                  onColumnLabelChange={onManualColumnLabelChange}
                  selectedCellKeys={selectedCellKeys}
                  bindValueByKey={bindValueByKey}
                  fillColorByKey={fillColorByKey}
                  textColorByKey={textColorByKey}
                  normalizeCellValue={(employeeId, value) => (
                    scheduleColumnKindByEmployeeId.get(employeeId) === "employee"
                      ? normalizeGraphCellValue(value)
                      : value
                  )}
                  onSelectedCellKeysChange={onSelectedCellKeysChange}
                  lockedCellKeys={lockedCellKeys}
                  protectedCorrectionValues={protectedCorrectionValues}
                  pendingCorrectionIds={pendingCorrectionIds}
                  approvedCorrectionsByCell={approvedCorrectionsByCell}
                  onCorrectionDetails={openCorrectionDetails}
                  swapEventsByCell={swapEventsByCell}
                  swapHighlightColor={swapHighlightColor}
                  manualSwapHighlightColor={manualHighlightColor}
                  swapGraphId={persistedGraphId}
                  onSwapDetails={openSwapDetails}
                  onPendingCorrectionClick={onPendingCorrectionClick}
                  onCellChange={onCellChange}
                  onFillColorShortcut={onApplyFillColorShortcut}
                  onTextColorShortcut={onApplyTextColorShortcut}
                  onVisualHintClick={detail => setActiveRelatedHintCellKey(`${detail.employeeId}:${detail.dayOfMonth}`)}
                  toolbar={
                    <div className={styles.matrixToolbar}>
                      <ToolbarActionButton
                        label={t("Undo")}
                        icon={<BackIcon size={15} />}
                        disabled={!canUndo || isSaving || isGenerating || isStylingBusy}
                        onClick={onUndo}
                      />
                      <SplitColorButton
                        label={isStylingBusy ? t("Applying Fill...") : t("Fill")}
                        color={fillColor}
                        disabled={!canApplySelectedStyles}
                        pickerDisabled={isStylingBusy}
                        onApply={onApplyFillColor}
                        onOpenDialog={() => setColorDialogMode("fill")}
                      />
                      <SplitColorButton
                        label={isStylingBusy ? t("Applying Text...") : t("Text")}
                        color={textColor}
                        disabled={!canApplySelectedStyles}
                        pickerDisabled={isStylingBusy}
                        onApply={onApplyTextColor}
                        onOpenDialog={() => setColorDialogMode("text")}
                      />
                      <ToolbarActionButton
                        label={t("C. Selected")}
                        icon={<ClearFormatIcon size={15} />}
                        disabled={!hasSelection || isStylingBusy}
                        onClick={onClearCellStyle}
                      />
                      <ToolbarActionButton
                        label={t("C. All")}
                        icon={<ClearFormatAllIcon size={15} />}
                        disabled={!hasStyledCells || isStylingBusy}
                        onClick={onClearAllCellStyles}
                      />
                      <ToolbarActionButton
                        label={t("Versions")}
                        icon={<SwapHistoryIcon size={15} />}
                        disabled={persistedGraphId === null || isSaving || isGenerating || isStylingBusy}
                        onClick={() => setIsVersionsDialogOpen(true)}
                      />
                      {cellLockAction ? (
                        <ToolbarActionButton
                          label={cellLockAction.unlock ? t("Unlock") : t("Lock")}
                          title={cellLockAction.unlock ? t("Unlock selected cells ({0})", cellLockAction.count) :
                            t("Lock selected cells ({0})", cellLockAction.count)}
                          icon={cellLockAction.unlock ? <UnlockIcon size={15} /> : <LockIcon size={15} />}
                          disabled={!cellLockAction.count || cellLockAction.disabled || isSaving || isGenerating || isStylingBusy}
                          onClick={cellLockAction.onToggle}
                        />
                      ) : null}

                    </div>
                  }
                  headerRightSlot={
                    <div className={styles.matrixHeaderActions}>
                      <span className={styles.headerBadge}>{t("Employees: {0}", totals.totalEmployees)}</span>
                      <span className={styles.headerBadge}>{t("Hours: {0}", totals.totalHoursText)}</span>
                      {showMatrixSaveAction ? (
                        <IosButton
                          label={t("Save")}
                          busy={isSubmittingSave}
                          busyLabel={t("Saving...")}
                          icon={<SaveIcon size={18} />}
                          disabled={isSaving || isGenerating || isSaveBlocked}
                          onClick={onSave}
                        />
                      ) : null}
                    </div>
                  }
                />
              </div>

              <div
                className={joinClassNames(styles.matrixCardShell, compactSize && styles.matrixCardShellCompact)}
                style={previewMatrixCardShellStyle}
              >
                <ContainerGraphMatrix
                  className={joinClassNames(
                    styles.matrixCard,
                    styles.trimmedMatrixCard,
                    compactSize && styles.matrixCardCompact,
                  )}
                  style={previewMatrixCardStyle}
                  compactSize={compactSize}
                  title={t("Availability Preview")}
                  helperText=""
                  graph={{
                    year: previewYear,
                    month: previewMonth,
                  }}
                  columns={previewGraphColumns}
                  cellMap={previewCellMap}
                  readOnly
                  enableSelectionWhenReadOnly
                  highlightReadOnlyEmpty
                  emptyMessage={t("No availability preview is available for the selected group yet.")}
                  selectedCellKeys={previewSelectedCellKeys}
                  onSelectedCellKeysChange={onPreviewSelectedCellKeysChange}
                  headerRightSlot={
                    <div className={styles.previewHeaderActions}>
                      <SearchableSelect
                        id="graph-preview-availability"
                        className={styles.previewAvailabilitySelect}
                        size="compact"
                        value={previewAvailabilitySelection}
                        options={previewAvailabilityOptions}
                        placeholder={t("Select preview availability...")}
                        dropdownTitle={t("Availability Preview")}
                        searchPlaceholder={t("Search availability...")}
                        emptyMessage={t("No availability groups match your search.")}
                        showSelectedHint={false}
                        ariaLabel={t("availability preview groups")}
                        onChange={onPreviewAvailabilitySelectionChange}
                      />

                      <div className={styles.previewLayoutActions}>
                        <PreviewLayoutButton
                          mode="side"
                          active={previewLayoutMode === "side"}
                          onClick={() => setPreviewLayoutMode("side")}
                        />
                        <PreviewLayoutButton
                          mode="stacked"
                          active={previewLayoutMode === "stacked"}
                          onClick={() => setPreviewLayoutMode("stacked")}
                        />
                      </div>
                    </div>
                  }
                />
              </div>
            </div>
          </div>
        }
      />
      {menuColumn && <ActionMenu open anchor={columnMenu?.anchor ?? null}
        label={t("Actions for {0}", menuColumnLabel)} heading={menuHeading}
        width={employeeMenu ? 335 : undefined}
        onClose={() => setColumnMenu(null)} items={[menuColumn.kind === "employee" ? {
          id: "remove-employee", label: t("Remove from schedule"), description: t("Only from this schedule"), destructive: true,
          icon: <TrashIcon size={18} />, trailingIcon: <ChevronRightIcon size={15} />,
          onSelect: () => onRemoveEmployee(menuColumn.employeeId),
        } : {
          id: "delete-column", label: t("Delete manual column"), destructive: true,
          onSelect: () => { if (menuColumn.manualColumnId !== null) onDeleteManualColumn(menuColumn.manualColumnId); },
        }]} />}
      {pendingManualDelete && <ConfirmDialog open
        title={t("Delete manual column?")}
        message={t("Are you sure you want to remove this manual column from the schedule?")}
        confirmText={t("Delete column")} icon={<TrashIcon size={20} />}
        confirmDisabled={isSaving || isGenerating}
        onCancel={() => setManualDeleteTarget(null)}
        onConfirm={() => {
          if (isSaving || isGenerating) return;
          setManualDeleteTarget(null);
          onDeleteManualColumn(pendingManualDelete.id);
        }} />}
      <ContainerGraphScheduleActivityDialog key={columnMenuGraphKey} open={isScheduleActivityOpen}
        targetSwapId={activityTarget?.kind === "swap" ? activityTarget.id : null}
        targetCorrectionId={activityTarget?.kind === "correction" ? activityTarget.id : null}
        onClose={() => { setIsScheduleActivityOpen(false); setActivityTarget(null); }}
        containerId={graphContainerId} graphId={persistedGraphId}
        corrections={activityCorrections} contracts={contractApprovals} swaps={acceptedShiftSwapLog}
        correctionSource={{ loading: isCorrectionsLoading, error: correctionsError,
          retry: () => client.invalidateQueries({ queryKey: queryKeys.shiftSwaps.graphCorrections(graphContainerId ?? 0, persistedGraphId ?? 0) }) }}
        contractSource={{ loading: contractQuery.isLoading, error: contractQuery.error,
          retry: () => client.invalidateQueries({ queryKey: queryKeys.shiftSwaps.graphApprovals(graphContainerId ?? 0, persistedGraphId ?? 0) }) }}
        swapSource={{ loading: isShiftSwapLogLoading, error: shiftSwapLogError,
          retry: () => client.invalidateQueries({ queryKey: queryKeys.shiftSwaps.graphLog(graphContainerId ?? 0, persistedGraphId ?? 0) }) }}
        manual={{
          columns: manualColumns, allowSwap: form.allowSwap, isSchedulePublished: form.publicationStatus === "public",
          year: displayGraphYear, month: displayGraphMonth, employees,
          isPublishingShift: isPublishingManualShift || isGenerating || isSaving,
          isCancellingPublishedShift: isCancellingManualShift,
          refreshingPublishedShiftId: refreshingManualShiftId, refreshedPublishedShiftId: refreshedManualShiftId,
          publishError: manualShiftPublishError, publishedShifts: openManagerManualShifts, pendingPublishedShifts: pendingManualShiftPublishes,
          onPublishShift: onPublishManualShift, onCancelPublishedShift: onCancelManualShift,
          onRefreshPublishedShift: onRefreshManualShift, onCancelPendingPublishedShift: onCancelPendingManualShift,
        }}
        schedule={displayGraphName} shop={shops.find(shop => shop.id === Number(form.shopId))?.name ?? ""}
        disabled={isSaving || isGenerating} hasUnsavedChanges={hasUnsavedChanges} hasUnsavedCorrectionChanges={hasUnsavedCorrectionChanges}
        onApproved={onVersionCheckoutComplete} onCompare={setSelectedShiftSwapHistory}
        colors={{
          correction: { value: correctionHighlightSettingQuery.data?.highlightColor, loading: correctionHighlightSettingQuery.isLoading,
            error: correctionHighlightSettingQuery.error, save: (color, callbacks) => saveCorrectionSetting.mutate(color, callbacks) },
          manual: { value: manualHighlightSettingQuery.data?.highlightColor, loading: manualHighlightSettingQuery.isLoading,
            error: manualHighlightSettingQuery.error, save: (highlightColor, callbacks) => {
              if (graphContainerId !== null && persistedGraphId !== null)
                saveManualHighlightSettingMutation.mutate({ containerId: graphContainerId, graphId: persistedGraphId, highlightColor }, callbacks);
            } },
          swap: { value: swapHighlightSettingQuery.data?.highlightColor, loading: swapHighlightSettingQuery.isLoading,
            error: swapHighlightSettingQuery.error, save: (highlightColor, callbacks) => {
              if (graphContainerId !== null && persistedGraphId !== null)
                saveSwapHighlightSettingMutation.mutate({ containerId: graphContainerId, graphId: persistedGraphId, highlightColor }, callbacks);
            } },
        }} />

      <ContainerGraphColorDialog
        open={colorDialogMode !== null}
        mode={colorDialogMode}
        value={activeColorValue}
        fillColorBinds={fillColorBinds}
        textColorBinds={textColorBinds}
        reservedValueBindKeys={valueBindKeys}
        isFillColorBindBusy={isFillColorBindBusy}
        isTextColorBindBusy={isTextColorBindBusy}
        onCancel={() => setColorDialogMode(null)}
        onSave={handleColorDialogSave}
        onBindFillColor={onBindFillColor}
        onDeleteFillColorBind={onDeleteFillColorBind}
        onBindTextColor={onBindTextColor}
        onDeleteTextColorBind={onDeleteTextColorBind}
      />
      <ContainerGraphVersionsDialog
        open={isVersionsDialogOpen}
        containerId={graph?.containerId ?? null}
        graphId={persistedGraphId}
        hasUnsavedChanges={hasUnsavedChanges}
        onCancel={() => setIsVersionsDialogOpen(false)}
        onCheckoutComplete={onVersionCheckoutComplete}
      />
      <ContainerGraphPresetDialog
        open={isPresetDialogOpen}
        initialForm={form}
        shops={shops}
        onCancel={() => setIsPresetDialogOpen(false)}
        onSave={onCreateSchedulePreset}
      />
      <ContainerGraphRelatedHintDialog
        open={activeRelatedHint !== null}
        graphName={displayGraphName}
        employeeName={activeHintEmployeeName}
        year={displayGraphYear}
        month={displayGraphMonth}
        dayLabel={activeHintDayLabel}
        currentCellMap={cellMap}
        detail={activeRelatedHint}
        onCancel={() => setActiveRelatedHintCellKey(null)}
      />
      <ShiftSwapHistoryDialog
        open={selectedShiftSwapHistory !== null}
        swap={selectedShiftSwapHistory}
        onCancel={() => setSelectedShiftSwapHistory(null)}
      />
      {showGenerationOverlay ? (
        <div className={styles.generationOverlay} role="status" aria-live="polite" aria-label={t("Generating schedule")}>
          <div className={styles.generationOverlayCard}>
            <div className={styles.generationOverlaySpinner} aria-hidden="true">
              <span />
              <span />
              <span />
            </div>
            <div className={styles.generationOverlayEyebrow}>{t("Schedule Generator")}</div>
            <div className={styles.generationOverlayTitle}>{t("Generating schedule...")}</div>
            <div className={styles.generationOverlayText}>
              {t("We are filling the grid using availability and workload limits. The matrix will refresh automatically when it is ready.")}</div>
          </div>
        </div>
      ) : null}
    </>
  );
}
