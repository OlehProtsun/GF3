import { buildEffectiveManagerAvailabilityCellMap, getAutomaticManagerEmployeeIds } from "@entities/availability-groups/model/automaticAvailability";
import { useEmploymentContractSettingsQuery } from "@entities/employment-contracts";
import { canReserveManualShift } from "@entities/containers/model/manualShiftIntervals";
import { useLanguageRevision } from "@shared/i18n/useLanguageRevision";
import { dateTimeFormat, t, translateServerMessage } from "@shared/i18n";
import { useGraphApprovedUrlopQuery, approvedKeys } from "@entities/urlop";
import { useGraphShiftCorrectionsQuery, type ShiftCorrectionRequest } from "@entities/shift-corrections";
import { EditorCorrectionApprovalDialog } from "@pages/home/ui/HomeApprovalDialog";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { deriveGeneratedVacancies, reconcileGeneratedManualColumns } from "@entities/containers/model/generatedManualShifts";
import { pinGeneratedColumnsFirst } from "@entities/containers/model/graphColumnOrder";
import {
  buildGraphWorkspaceSaveSlots, buildStyleOnlyUpdatedNote, classifyGraphDraftChange, diffGraphColors,
  fingerprintPersistedGraph, graphSaveFields, graphSaveMismatch, hasPersistedWorkspaceChanges,
  matchGraphColors, mergeGraphColorStyles, normalizeGraphCellLocks, normalizeGraphEmployees, normalizeGraphSlots, normalizeGraphStyles,
  type GraphColorChange, type GraphSaveComparisonInput, type PersistedGraphState,
} from "@entities/containers/model/graphSaveIntegrity";
import type { GraphCellStyleFieldPatchDto, GraphVersionTreeDto } from "@entities/containers/api/dto";
import { useAuth } from "@app/providers/AuthProvider";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import {
  buildManagerEditLockMessage,
  managerEditResourceTypes,
  useManagerEditLocks,
} from "@app/providers/PresenceProvider";
import { useQueryClient } from "@tanstack/react-query";
import {
  buildActiveAvailabilityBindMap,
  normalizeBindKey,
  type AvailabilityBind,
  type SaveAvailabilityBindInput,
  useAvailabilityBindsListQuery,
  useCreateAvailabilityBindMutation,
  useDeleteAvailabilityBindMutation,
  useUpdateAvailabilityBindMutation,
} from "@entities/availability-binds";
import {
  buildAvailabilityCellMap,
  buildAvailabilityColumns,
  type AvailabilityMatrixCellMap,
  type AvailabilityMatrixColumn,
  useAvailabilityGroupMembersQuery,
  useAvailabilityGroupSlotsQuery,
  useAvailabilityGroupsListQuery,
} from "@entities/availability-groups";
import { AVAILABILITY_NONE_MARK } from "@entities/availability-groups/model/matrix";
import {
  ContainerGraphSessionTabs,
  ContainerGraphEditor,
  GRAPH_EMPTY_MARK,
  normalizeGraphCellValue,
  normalizeGraphSwapCellValue,
  applyGraphApiErrors,
  buildGraphSessionSearch,
  buildGraphNoteContent,
  buildGraphCellMap,
  buildGraphConflictDayMap,
  buildGraphDraftSlots,
  buildGraphFormErrors,
  buildGraphMatrixColumns,
  buildGraphRelatedScheduleHintData,
  buildGraphStyleMap,
  buildGraphTotals,
  containersApi,
  createGraphFormFromGraph,
  createInitialGraphForm,
  getGraphSessionIds,
  GRAPH_DAY_STYLE_EMPLOYEE_ID,
  getGraphCellKey,
  getGraphDaysInMonth,
  parseGraphNoteContent,
  parseGraphCellContent,
  parseIntegerField,
  rehydrateGraphNoteCellStyles,
  rehydrateGraphNoteTextCells,
  rgbHexToArgb,
  resolveGraphSession,
  sanitizeGraphCellMap,
  validateGraphCellMap,
  serializeGraphNoteCellStyles,
  serializeGraphNoteTextCells,
  sortGraphItemsByDisplayOrder,
  useContainerByIdQuery,
  useContainerGraphsQuery,
  useCreateSchedulePresetMutation,
  useGenerateGraphPreviewMutation,
  useGraphByIdQuery,
  useGraphCellStylesQuery,
  useManagerGraphFillColorBindsQuery,
  useUpsertManagerGraphFillColorBindMutation,
  useDeleteManagerGraphFillColorBindMutation,
  useManagerGraphTextColorBindsQuery,
  useUpsertManagerGraphTextColorBindMutation,
  useDeleteManagerGraphTextColorBindMutation,
  useGraphEmployeesQuery,
  useGraphSlotsBatchQuery,
  useGraphSlotsQuery,
  useSaveGraphWorkspaceMutation,
  useSchedulePresetsQuery,
  type ContainerGraphFormErrors,
  type ContainerGraphFormState,
  type EditableGraphManualColumn,
  type GraphAutoAvailabilityStyleSuppressionMap,
  type GraphCellLock,
  type GraphCellStyle,
  type GraphMatrixColumn,
  type ManualColumnShiftPublicationInput,
  type PendingManualColumnShiftPublication,
  type SaveSchedulePresetDto,
} from "@entities/containers";
import { useEmployeesListQuery } from "@entities/employees/api/queries";
import { getEmployeeFullName } from "@entities/employees/model/presentation";
import {
  shiftSwapsApi,
  useCancelManagerManualShiftSwapMutation,
  useCreateManagerManualShiftSwapMutation,
  useRefreshManagerManualShiftSwapMutation,
  useGraphShiftSwapLogQuery,
  type ShiftSwap,
} from "@entities/shift-swaps";
import { useShopsListQuery } from "@entities/shops/api/queries";
import { queryKeys } from "@shared/api/queryKeys";
import { createGraphSavePacer, type RunGraphSaveRequest } from "@shared/api/graphSavePacer";
import { retry429Read } from "@shared/api/retry429Read";
import { beginGraphSaveTraffic, finishGraphSaveTraffic, isGraphSaveTrafficActive } from "@shared/api/graphSaveTraffic";
import { ApiError, isRequestCanceledError } from "@shared/api/httpClient";
import { usePageScrollbarHidden } from "@shared/lib/usePageScrollbarHidden";
import { stableSerialize } from "@shared/lib/stableSerialize";
import { useUnsavedChangesPrompt } from "@shared/lib/useUnsavedChangesPrompt";
import { ConfirmDialog } from "@shared/ui/ConfirmDialog";
import { ManagerEditLockDialog } from "@shared/ui/ManagerEditLockDialog";
import { IosButton } from "@shared/ui/components/IosButton";
import { SaveIcon } from "@shared/ui/icons";
import { PageHeader } from "@shared/ui/PageHeader";
import styles from "./ContainerGraphEditPage.module.css";

type EditableAvailabilityBind = {
  clientId: string;
  id: number | null;
  key: string;
  value: string;
  isActive: boolean;
  persistedKey: string;
  persistedValue: string;
  persistedIsActive: boolean;
};

type EditableScheduleManualColumn = EditableGraphManualColumn;
type GraphEditIntent = {
  removedEmployees: ReadonlySet<number>;
  editedCells: ReadonlySet<string>;
  generated: boolean;
  // Ephemeral: follows this graph's accepted preview, including its undo snapshots, never its note or cache.
  generationReceipt?: string | null;
};
const initialGraphEditIntent: GraphEditIntent = { removedEmployees: new Set(), editedCells: new Set(), generated: false };

type GraphEditorSessionDraft = {
  graphId: number;
  editIntent: GraphEditIntent;
  form: ContainerGraphFormState;
  graphEmployeeRows: Array<{ id: number | null; employeeId: number; minHoursMonth: string; isPriority: boolean }>;
  selectedSchedulePresetId: number | null;
  selectedEmployeeId: number | null;
  cellMap: Record<string, string>;
  manualColumns: EditableScheduleManualColumn[];
  pendingManualShiftPublishes: PendingManualColumnShiftPublication[];
  scheduleColumnOrder: number[];
  selectedCellKeys: string[];
  lockedCells: GraphCellLock[];
  styleRecords: GraphCellStyle[];
  autoAvailabilityStyleSuppressions: GraphAutoAvailabilityStyleSuppressionMap;
  fillColor: string;
  textColor: string;
  syncedAvailabilityGroupId: number | null;
  previewAvailabilitySelection: string;
};

type GraphSaveOutcome = {
  status: "unchanged" | "pending" | "saving" | "saved" | "conflict" | "partial" | "unknown";
  message?: string;
  conflicts?: Omit<GraphColorChange, "value">[];
  contentPersisted?: boolean;
  versionCommitted?: boolean;
};

type SavePhase = "idle" | "confirming" | "checking" | "saving" | "verifying" | "stopRequested" | "failed";
type SaveProgress = { stage: "checking" | "saving" | "verifying"; dirtyTotal: number; checkedCount: number; verifiedCount: number; currentGraphName?: string };

type GraphSaveGuard = {
  blockedBy?: "workspace-write" | "version-commit";
  needsStyleVersion?: true;
  manualPublicationAttempted?: true;
  checkpoint?: {
    kind: "style-only" | "workspace";
    draft: GraphEditorSessionDraft;
    before: PersistedGraphState;
    expected: PersistedGraphState;
    versionBaseline?: GraphVersionTreeDto;
    versionCommitted: boolean;
    versionAttempted: boolean;
    safeToResume: boolean;
    rateLimited?: boolean;
    resumeManual?: (state: PersistedGraphState, signal: AbortSignal, readRequest: RunGraphSaveRequest, writeRequest: RunGraphSaveRequest) => Promise<void>;
    verify: (state: PersistedGraphState, signal: AbortSignal, runSaveRequest: RunGraphSaveRequest) => Promise<{ complete: boolean; partial: boolean }>;
  };
};

type PreflightedGraph = {
  draft: GraphEditorSessionDraft;
  remote: PersistedGraphState;
  change:
    | { kind: "style-only"; merged: GraphCellStyle[]; colors: GraphColorChange[] }
    | { kind: "workspace" };
};

type GraphEditorUndoSnapshot = {
  lockedCells: GraphCellLock[];
  editIntent: GraphEditIntent;
  form: ContainerGraphFormState;
  graphEmployeeRows: Array<{ id: number | null; employeeId: number; minHoursMonth: string; isPriority: boolean }>;
  selectedSchedulePresetId: number | null;
  selectedEmployeeId: number | null;
  cellMap: Record<string, string>;
  manualColumns: EditableScheduleManualColumn[];
  pendingManualShiftPublishes: PendingManualColumnShiftPublication[];
  scheduleColumnOrder: number[];
  styleRecords: GraphCellStyle[];
  autoAvailabilityStyleSuppressions: GraphAutoAvailabilityStyleSuppressionMap;
  syncedAvailabilityGroupId: number | null;
};

type GraphEditorUndoEntry = {
  snapshot: GraphEditorUndoSnapshot;
  coalesceKey: string | null;
  capturedAt: number;
};

const FOLLOW_SCHEDULE_DETAILS_PREVIEW = "__schedule-details__";
const AUTO_UNAVAILABLE_AVAILABILITY_BACKGROUND_ARGB = rgbHexToArgb("#f8b4b4") ?? -478600;
const GRAPH_UNDO_HISTORY_LIMIT = 50;
const GRAPH_UNDO_COALESCE_MS = 800;

function runMutation<TData, TVariables>(
  mutate: (
    variables: TVariables,
    callbacks?: { onSuccess?: (data: TData) => void; onError?: (error: unknown) => void },
  ) => void,
  variables: TVariables,
) {
  return new Promise<TData>((resolve, reject) => {
    mutate(variables, {
      onSuccess: resolve,
      onError: reject,
    });
  });
}

function toErrorMessage(error: unknown) {
  if (error instanceof Error) {
    return error.message;
  }

  return t("Something went wrong while saving bind information.");
}

function toManualShiftPublishError(error: unknown) {
  if (error instanceof ApiError || error instanceof Error) {
    return translateServerMessage(error.message);
  }

  return t("Could not publish this manual shift.");
}

function toEditableAvailabilityBind(bind: AvailabilityBind): EditableAvailabilityBind {
  return {
    clientId: `bind-${bind.id}`,
    id: bind.id,
    key: bind.key,
    value: bind.value,
    isActive: bind.isActive,
    persistedKey: bind.key,
    persistedValue: bind.value,
    persistedIsActive: bind.isActive,
  };
}

function createDraftAvailabilityBind(): EditableAvailabilityBind {
  return {
    clientId: `draft-${crypto.randomUUID()}`,
    id: null,
    key: "",
    value: "",
    isActive: true,
    persistedKey: "",
    persistedValue: "",
    persistedIsActive: true,
  };
}

function toEditableScheduleManualColumn(column: {
  source?: "generated-unfilled";
  id: number;
  label: string;
  cells: Record<string, string>;
}): EditableScheduleManualColumn {
  return {
    columnId: column.id,
    ...(column.source === "generated-unfilled" ? { source: column.source } : {}),
    label: column.label,
    cells: column.cells,
  };
}

function getNextManualColumnId(columns: EditableScheduleManualColumn[]) {
  return columns.reduce((maxColumnId, column) => Math.max(maxColumnId, column.columnId), 0) + 1;
}

function createDraftScheduleManualColumn(columns: EditableScheduleManualColumn[]): EditableScheduleManualColumn {
  return {
    columnId: getNextManualColumnId(columns),
    label: "",
    cells: {},
  };
}

function buildManualColumnEmployeeId(columnId: number) {
  return -Math.abs(columnId);
}

function getManualColumnIdFromEmployeeId(employeeId: number) {
  return employeeId < 0 ? Math.abs(employeeId) : null;
}

function normalizeManualColumnCellValue(value: string) {
  const trimmedValue = value.trim();
  if (!trimmedValue || trimmedValue === GRAPH_EMPTY_MARK) {
    return null;
  }

  return value;
}

function sanitizeManualColumnsForNote(
  manualColumns: EditableScheduleManualColumn[],
  year: number,
  month: number,
) {
  const daysInMonth = getGraphDaysInMonth(year, month);

  return manualColumns.map(column => ({
    id: column.columnId,
    ...(column.source === "generated-unfilled" ? { source: column.source } : {}),
    label: column.label,
    cells: Object.entries(column.cells).reduce<Record<string, string>>((accumulator, [dayKey, value]) => {
      const dayOfMonth = Number(dayKey);
      const normalizedValue = normalizeManualColumnCellValue(value);
      if (!Number.isInteger(dayOfMonth) || dayOfMonth < 1 || dayOfMonth > daysInMonth || normalizedValue === null) {
        return accumulator;
      }

      accumulator[String(dayOfMonth)] = normalizedValue;
      return accumulator;
    }, {}),
  }));
}

function buildDefaultScheduleColumnOrder(
  employeeRows: Array<{ employeeId: number }>,
  manualColumns: EditableScheduleManualColumn[],
) {
  return [
    ...employeeRows.map(row => row.employeeId),
    ...manualColumns.map(column => buildManualColumnEmployeeId(column.columnId)),
  ];
}

function sanitizeScheduleColumnOrder(
  columnOrder: number[],
  employeeRows: Array<{ employeeId: number }>,
  manualColumns: EditableScheduleManualColumn[],
) {
  const fallbackOrder = buildDefaultScheduleColumnOrder(employeeRows, manualColumns);
  const validIds = new Set(fallbackOrder);
  const nextOrder: number[] = [];

  columnOrder.forEach(columnId => {
    if (!validIds.has(columnId) || nextOrder.includes(columnId)) {
      return;
    }

    nextOrder.push(columnId);
  });

  fallbackOrder.forEach(columnId => {
    if (!nextOrder.includes(columnId)) {
      nextOrder.push(columnId);
    }
  });

  return pinGeneratedColumnsFirst(nextOrder, manualColumns.filter(column => column.source === "generated-unfilled").map(column => -column.columnId));
}

function moveScheduleColumnOrder(columnOrder: number[], sourceColumnId: number, targetColumnId: number) {
  const sourceIndex = columnOrder.indexOf(sourceColumnId);
  const targetIndex = columnOrder.indexOf(targetColumnId);

  if (sourceIndex < 0 || targetIndex < 0 || sourceIndex === targetIndex) {
    return columnOrder;
  }

  const nextOrder = [...columnOrder];
  const [movedColumnId] = nextOrder.splice(sourceIndex, 1);

  if (movedColumnId === undefined) {
    return columnOrder;
  }

  nextOrder.splice(targetIndex, 0, movedColumnId);
  return nextOrder;
}

function sortGraphEmployeeRowsByColumnOrder(
  rows: Array<{ id: number | null; employeeId: number; minHoursMonth: string; isPriority: boolean }>,
  columnOrder: number[],
) {
  const indexByEmployeeId = new Map(
    columnOrder
      .filter(columnId => columnId > 0)
      .map((employeeId, index) => [employeeId, index] as const),
  );

  return [...rows].sort((left, right) => {
    const leftIndex = indexByEmployeeId.get(left.employeeId) ?? Number.MAX_SAFE_INTEGER;
    const rightIndex = indexByEmployeeId.get(right.employeeId) ?? Number.MAX_SAFE_INTEGER;

    if (leftIndex !== rightIndex) {
      return leftIndex - rightIndex;
    }

    return left.employeeId - right.employeeId;
  });
}

function sortManualColumnsByColumnOrder(
  columns: EditableScheduleManualColumn[],
  columnOrder: number[],
) {
  const indexByManualEmployeeId = new Map(
    columnOrder
      .filter(columnId => columnId < 0)
      .map((manualEmployeeId, index) => [manualEmployeeId, index] as const),
  );

  return [...columns].sort((left, right) => {
    const leftIndex = indexByManualEmployeeId.get(buildManualColumnEmployeeId(left.columnId)) ?? Number.MAX_SAFE_INTEGER;
    const rightIndex = indexByManualEmployeeId.get(buildManualColumnEmployeeId(right.columnId)) ?? Number.MAX_SAFE_INTEGER;

    if (leftIndex !== rightIndex) {
      return leftIndex - rightIndex;
    }

    return left.columnId - right.columnId;
  });
}

function getPersistedScheduleColumnOrder(
  employeeRows: Array<{ employeeId: number }>,
  manualColumns: EditableScheduleManualColumn[],
  columnOrder: number[],
) {
  const sanitizedColumnOrder = sanitizeScheduleColumnOrder(columnOrder, employeeRows, manualColumns);
  const defaultColumnOrder = buildDefaultScheduleColumnOrder(employeeRows, manualColumns);

  return arraysEqual(sanitizedColumnOrder, defaultColumnOrder) ? [] : sanitizedColumnOrder;
}

function cloneGraphEditorSessionDraft(draft: GraphEditorSessionDraft): GraphEditorSessionDraft {
  return {
    ...draft,
    form: { ...draft.form },
    graphEmployeeRows: draft.graphEmployeeRows.map(row => ({ ...row, isPriority: row.isPriority ?? false })),
    cellMap: { ...draft.cellMap },
    autoAvailabilityStyleSuppressions: cloneAutoAvailabilityStyleSuppressions(draft.autoAvailabilityStyleSuppressions ?? {}),
    manualColumns: draft.manualColumns.map(column => ({
      ...column,
      cells: { ...column.cells },
    })),
    pendingManualShiftPublishes: draft.pendingManualShiftPublishes.map(shift => ({ ...shift })),
    scheduleColumnOrder: [...draft.scheduleColumnOrder],
    selectedCellKeys: [...draft.selectedCellKeys],
    lockedCells: [...draft.lockedCells],
    styleRecords: draft.styleRecords.map(style => ({ ...style })),
  };
}

function cloneGraphEditorUndoSnapshot(snapshot: GraphEditorUndoSnapshot): GraphEditorUndoSnapshot {
  return {
    ...snapshot,
    form: { ...snapshot.form },
    graphEmployeeRows: snapshot.graphEmployeeRows.map(row => ({ ...row, isPriority: row.isPriority ?? false })),
    cellMap: { ...snapshot.cellMap },
    manualColumns: snapshot.manualColumns.map(column => ({
      ...column,
      cells: { ...column.cells },
    })),
    pendingManualShiftPublishes: snapshot.pendingManualShiftPublishes.map(shift => ({ ...shift })),
    scheduleColumnOrder: [...snapshot.scheduleColumnOrder],
    styleRecords: snapshot.styleRecords.map(style => ({ ...style })),
    autoAvailabilityStyleSuppressions: cloneAutoAvailabilityStyleSuppressions(
      snapshot.autoAvailabilityStyleSuppressions,
    ),
  };
}

function toPayload(
  form: ContainerGraphFormState,
  employeeRows: Array<{ employeeId: number }>,
  manualColumns: EditableScheduleManualColumn[],
  columnOrder: number[],
  styleRecords: GraphCellStyle[],
  cellMap: Record<string, string>,
  autoAvailabilityStyleSuppressions: GraphAutoAvailabilityStyleSuppressionMap,
) {
  const year = Number(form.year) || new Date().getFullYear();
  const month = Number(form.month) || 1;
  const persistedColumnOrder = getPersistedScheduleColumnOrder(employeeRows, manualColumns, columnOrder);
  const employeeIds = employeeRows.map(row => row.employeeId);

  return {
    shopId: Number(form.shopId),
    name: form.name.trim(),
    year,
    month,
    publicationStatus: form.publicationStatus,
    allowSwap: form.allowSwap,
    peoplePerShift: Number(form.peoplePerShift),
    shift1Time: form.shift1Time.trim(),
    shift2Time: form.shift2Time.trim(),
    maxHoursPerEmpMonth: Number(form.maxHoursPerEmpMonth),
    maxConsecutiveDays: Number(form.maxConsecutiveDays),
    maxConsecutiveFull: Number(form.maxConsecutiveFull),
    maxFullPerMonth: Number(form.maxFullPerMonth),
    note: buildGraphNoteContent(
      form.note,
      sanitizeManualColumnsForNote(manualColumns, year, month),
      persistedColumnOrder,
      serializeGraphNoteCellStyles(styleRecords),
      serializeGraphNoteTextCells(cellMap, employeeIds, year, month),
      autoAvailabilityStyleSuppressions,
    ) || undefined,
    availabilityGroupId: form.availabilityGroupId ? Number(form.availabilityGroupId) : null,
  };
}

function buildGraphWorkspaceSnapshot(params: {
  lockedCells?: GraphCellLock[];
  form: ContainerGraphFormState;
  graphEmployeeRows: Array<{ id: number | null; employeeId: number; minHoursMonth: string; isPriority: boolean }>;
  manualColumns: EditableScheduleManualColumn[];
  pendingManualShiftPublishes?: PendingManualColumnShiftPublication[];
  scheduleColumnOrder: number[];
  styleRecords: GraphCellStyle[];
  cellMap: Record<string, string>;
  autoAvailabilityStyleSuppressions: GraphAutoAvailabilityStyleSuppressionMap;
}) {
  const orderedEmployeeRows = sortGraphEmployeeRowsByColumnOrder(params.graphEmployeeRows, params.scheduleColumnOrder);
  const year = Number(params.form.year) || new Date().getFullYear();
  const month = Number(params.form.month) || 1;
  const employeeIds = orderedEmployeeRows.map(row => row.employeeId);
  const sanitizedCellMap = sanitizeGraphCellMap(params.cellMap, employeeIds, year, month);

  return stableSerialize({
    lockedCells: [...(params.lockedCells ?? [])].sort((a, b) => a.employeeId - b.employeeId || a.dayOfMonth - b.dayOfMonth),
    payload: toPayload(
      params.form,
      orderedEmployeeRows,
      params.manualColumns,
      params.scheduleColumnOrder,
      params.styleRecords,
      params.cellMap,
      params.autoAvailabilityStyleSuppressions,
    ),
    employeeAssignments: orderedEmployeeRows.map(row => ({
      employeeId: row.employeeId,
      minHoursMonth: row.minHoursMonth.trim(),
      isPriority: row.isPriority,
    })),
    apiStyles: normalizeGraphStyles(params.styleRecords.filter(style => style.employeeId > 0)),
    pendingManualShiftPublishes: (params.pendingManualShiftPublishes ?? [])
      .map(shift => ({
        manualColumnId: shift.manualColumnId,
        dayOfMonth: shift.dayOfMonth,
        fromTime: shift.fromTime,
        toTime: shift.toTime,
        targetEmployeeId: shift.targetEmployeeId ?? null,
        allowPartialAcceptance: shift.allowPartialAcceptance,
      }))
      .sort((left, right) =>
        left.manualColumnId - right.manualColumnId ||
        left.dayOfMonth - right.dayOfMonth ||
        left.fromTime.localeCompare(right.fromTime) ||
        left.toTime.localeCompare(right.toTime) ||
        (left.targetEmployeeId ?? 0) - (right.targetEmployeeId ?? 0)),
    cellMap: Object.entries(sanitizedCellMap).sort(([leftKey], [rightKey]) => leftKey.localeCompare(rightKey)),
  });
}

function buildGraphDraftSnapshot(draft: GraphEditorSessionDraft) {
  return buildGraphWorkspaceSnapshot({
    form: draft.form,
    lockedCells: draft.lockedCells,
    graphEmployeeRows: draft.graphEmployeeRows,
    manualColumns: draft.manualColumns,
    pendingManualShiftPublishes: draft.pendingManualShiftPublishes,
    scheduleColumnOrder: draft.scheduleColumnOrder,
    styleRecords: draft.styleRecords,
    cellMap: draft.cellMap,
    autoAvailabilityStyleSuppressions: draft.autoAvailabilityStyleSuppressions,
  });
}

function compareGraphDraft(draft: GraphEditorSessionDraft): GraphSaveComparisonInput {
  return {
    nonStyleFingerprint: buildGraphWorkspaceSnapshot({ ...draft, styleRecords: [] }),
    styles: draft.styleRecords,
  };
}

function graphDraftPayload(draft: GraphEditorSessionDraft) {
  return toPayload(draft.form, draft.graphEmployeeRows, draft.manualColumns, draft.scheduleColumnOrder,
    draft.styleRecords, draft.cellMap, draft.autoAvailabilityStyleSuppressions);
}

function persistedGraphStyles(state: PersistedGraphState) {
  return mergeNormalizedStyleRecords(state.styles, rehydrateGraphNoteCellStyles(
    parseGraphNoteContent(state.graph.note).cellStyles, state.graph.id,
  ));
}

function filterGraphEditorStyles(
  styles: GraphCellStyle[], employeeRows: GraphEditorSessionDraft["graphEmployeeRows"],
  manualColumns: EditableScheduleManualColumn[], year: number, month: number,
) {
  const daysInMonth = getGraphDaysInMonth(year, month);
  const visibleIds = new Set([
    GRAPH_DAY_STYLE_EMPLOYEE_ID,
    ...employeeRows.map(row => row.employeeId),
    ...manualColumns.map(column => buildManualColumnEmployeeId(column.columnId)),
  ]);
  return styles.filter(style => visibleIds.has(style.employeeId) && style.dayOfMonth >= 1 && style.dayOfMonth <= daysInMonth);
}

function createPersistedGraphDraft(state: PersistedGraphState, employeesById: Map<number, { firstName: string; lastName: string }>): GraphEditorSessionDraft {
  const { graph, employees, slots } = state;
  const note = parseGraphNoteContent(graph.note);
  const graphEmployeeRows = createEditableEmployeeRows(employees, employeesById);
  const manualColumns = note.manualColumns.map(toEditableScheduleManualColumn);
  const scheduleColumnOrder = sanitizeScheduleColumnOrder(note.columnOrder, graphEmployeeRows, manualColumns);
  return {
    graphId: graph.id,
    editIntent: initialGraphEditIntent,
    form: { ...createGraphFormFromGraph(graph), note: note.note },
    graphEmployeeRows,
    selectedSchedulePresetId: null,
    selectedEmployeeId: graphEmployeeRows[0]?.employeeId ?? null,
    cellMap: { ...buildGraphCellMap(slots), ...rehydrateGraphNoteTextCells(note.textCells) },
    manualColumns: sortManualColumnsByColumnOrder(manualColumns, scheduleColumnOrder),
    pendingManualShiftPublishes: [],
    scheduleColumnOrder,
    selectedCellKeys: [],
    lockedCells: graph.lockedCells ?? [],
    styleRecords: filterGraphEditorStyles(persistedGraphStyles(state), graphEmployeeRows, manualColumns, graph.year, graph.month),
    autoAvailabilityStyleSuppressions: note.autoAvailabilityStyleSuppressions,
    fillColor: "#dbeafe",
    textColor: "#0f172a",
    syncedAvailabilityGroupId: graph.availabilityGroupId ?? null,
    previewAvailabilitySelection: FOLLOW_SCHEDULE_DETAILS_PREVIEW,
  };
}

function hasUnintendedGraphChanges(draft: GraphEditorSessionDraft, baseline: PersistedGraphState) {
  const { removedEmployees, editedCells, generated } = draft.editIntent;
  const currentEmployees = new Set(draft.graphEmployeeRows.map(row => row.employeeId));
  const unexpectedEmployeeRemoval = baseline.employees.some(row => !currentEmployees.has(row.employeeId) && !removedEmployees.has(row.employeeId));
  if (unexpectedEmployeeRemoval || generated) return unexpectedEmployeeRemoval;

  const days = getGraphDaysInMonth(Number(draft.form.year), Number(draft.form.month));
  const periodChanged = baseline.graph.year !== Number(draft.form.year) || baseline.graph.month !== Number(draft.form.month);
  return Object.entries(buildGraphCellMap(baseline.slots)).some(([key, value]) => {
    const { employeeId, dayOfMonth } = parseSelectedCellKey(key);
    if (editedCells.has(key) || (!currentEmployees.has(employeeId) && removedEmployees.has(employeeId)) ||
      (periodChanged && dayOfMonth > days)) return false;

    const next = parseGraphCellContent(draft.cellMap[key] ?? "");
    const before = parseGraphCellContent(value);
    return next.kind !== "intervals" || before.kind !== "intervals" || stableSerialize(next.value) !== stableSerialize(before.value);
  });
}

function createEditableEmployeeRows(
  graphEmployees: Array<{ id: number; employeeId: number; minHoursMonth?: number | null; displayOrder?: number | null; isPriority?: boolean }>,
  employeesById: Map<number, { firstName: string; lastName: string }>,
) {
  return sortGraphItemsByDisplayOrder(
    [...graphEmployees].map(graphEmployee => ({
      id: graphEmployee.id,
      employeeId: graphEmployee.employeeId,
      displayOrder: graphEmployee.displayOrder,
      minHoursMonth: graphEmployee.minHoursMonth != null ? String(graphEmployee.minHoursMonth) : "",
      isPriority: graphEmployee.isPriority ?? false,
      label: getEmployeeFullName(employeesById.get(graphEmployee.employeeId), t("Employee {0}", graphEmployee.employeeId)),
    })),
  ).map(item => ({
      id: item.id,
      employeeId: item.employeeId,
      minHoursMonth: item.minHoursMonth,
      isPriority: item.isPriority,
    }));
}

function sortAvailabilityMembersByDisplayOrder(
  members: Array<{ id: number; employeeId: number; displayOrder: number }>,
) {
  return [...members].sort((left, right) => {
    if (left.displayOrder !== right.displayOrder) {
      return left.displayOrder - right.displayOrder;
    }

    return left.employeeId - right.employeeId;
  });
}

function buildEmployeeRowsFromAvailabilityMembers(
  currentRows: Array<{ id: number | null; employeeId: number; minHoursMonth: string; isPriority: boolean }>,
  members: Array<{ id: number; employeeId: number; displayOrder: number }>,
) {
  const currentRowByEmployeeId = new Map(currentRows.map(row => [row.employeeId, row] as const));

  return sortAvailabilityMembersByDisplayOrder(members).map(member => {
    const currentRow = currentRowByEmployeeId.get(member.employeeId);

    return {
      id: currentRow?.id ?? null,
      employeeId: member.employeeId,
      minHoursMonth: currentRow?.minHoursMonth ?? "",
      isPriority: currentRow?.isPriority ?? false,
    };
  });
}

function arraysEqual(left: number[], right: number[]) {
  return left.length === right.length && left.every((value, index) => value === right[index]);
}

function hasPendingBindDraftChanges(bindRows: EditableAvailabilityBind[]) {
  return bindRows.some(bind => {
    if (bind.id === null) {
      return bind.key.trim().length > 0 || bind.value.trim().length > 0 || bind.isActive !== true;
    }

    return (
      bind.key !== bind.persistedKey ||
      bind.value !== bind.persistedValue ||
      bind.isActive !== bind.persistedIsActive
    );
  });
}

function graphEmployeeRowsEqual(
  left: Array<{ id: number | null; employeeId: number; minHoursMonth: string; isPriority: boolean }>,
  right: Array<{ id: number | null; employeeId: number; minHoursMonth: string; isPriority: boolean }>,
) {
  return left.length === right.length && left.every((row, index) => {
    const otherRow = right[index];

    return Boolean(
      otherRow &&
      row.id === otherRow.id &&
      row.employeeId === otherRow.employeeId &&
      row.minHoursMonth === otherRow.minHoursMonth && row.isPriority === otherRow.isPriority,
    );
  });
}

type StyleProperty = "fill" | "text";
type CompactSizeHeaderToggleProps = {
  checked: boolean;
  onToggle: () => void;
};

function joinClassNames(...values: Array<string | false | undefined>) {
  return values.filter(Boolean).join(" ");
}

function formatAvailabilityGroupPeriod(year: number, month: number) {
  return dateTimeFormat("en-GB", {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(year, month - 1, 1)));
}

function CompactSizeHeaderToggle({ checked, onToggle }: CompactSizeHeaderToggleProps) {
  return (
    <button
      type="button"
      className={joinClassNames(styles.compactToggle, checked && styles.compactToggleActive)}
      aria-pressed={checked}
      onClick={onToggle}
    >
      <span className={styles.compactToggleTitle}>{t("Compact Size")}</span>

      <span className={styles.compactToggleTrack} aria-hidden="true">
        <span className={styles.compactToggleThumb} />
      </span>
    </button>
  );
}

function parseSelectedCellKey(cellKey: string) {
  const [employeeIdValue, dayValue] = cellKey.split(":");

  return {
    employeeId: Number(employeeIdValue),
    dayOfMonth: Number(dayValue),
  };
}

function filterStyleRecordsByKeys(styles: GraphCellStyle[], keysToRemove: Set<string>) {
  return styles.filter(style => !keysToRemove.has(getGraphCellKey(style.employeeId, style.dayOfMonth)));
}

function cloneAutoAvailabilityStyleSuppressions(
  suppressions: GraphAutoAvailabilityStyleSuppressionMap,
): GraphAutoAvailabilityStyleSuppressionMap {
  return Object.fromEntries(
    Object.entries(suppressions).map(([groupId, cellKeys]) => [groupId, [...cellKeys]]),
  );
}

function buildStyleRecordByKey(styles: GraphCellStyle[]) {
  return new Map(styles.map(style => [getGraphCellKey(style.employeeId, style.dayOfMonth), style]));
}

function getAutoAvailabilitySuppressionCellKeys(
  suppressions: GraphAutoAvailabilityStyleSuppressionMap,
  availabilityGroupId: number | null,
) {
  if (!availabilityGroupId) {
    return [] as string[];
  }

  return suppressions[String(availabilityGroupId)] ?? [];
}

function addAutoAvailabilityStyleSuppressions(
  current: GraphAutoAvailabilityStyleSuppressionMap,
  availabilityGroupId: number | null,
  cellKeys: Iterable<string>,
) {
  if (!availabilityGroupId) {
    return current;
  }

  const groupKey = String(availabilityGroupId);
  const currentCellKeys = current[groupKey] ?? [];
  const seenCellKeys = new Set(currentCellKeys);
  const nextCellKeys = [...currentCellKeys];
  let hasChanges = false;

  for (const cellKey of cellKeys) {
    if (seenCellKeys.has(cellKey)) {
      continue;
    }

    seenCellKeys.add(cellKey);
    nextCellKeys.push(cellKey);
    hasChanges = true;
  }

  if (!hasChanges) {
    return current;
  }

  return {
    ...current,
    [groupKey]: nextCellKeys,
  };
}

function buildAutoAvailabilityUnavailableStyles(params: {
  scheduleId: number;
  autoCellKeys: string[];
  suppressedCellKeys: Set<string>;
  existingStyles: GraphCellStyle[];
  getNextStyleId: () => number;
}) {
  const { scheduleId, autoCellKeys, suppressedCellKeys, existingStyles, getNextStyleId } = params;
  const nextStyleByKey = buildStyleRecordByKey(existingStyles);
  let hasChanges = false;

  autoCellKeys.forEach(cellKey => {
    if (suppressedCellKeys.has(cellKey) || nextStyleByKey.has(cellKey)) {
      return;
    }

    const { employeeId, dayOfMonth } = parseSelectedCellKey(cellKey);
    nextStyleByKey.set(cellKey, {
      id: getNextStyleId(),
      scheduleId,
      employeeId,
      dayOfMonth,
      backgroundColorArgb: AUTO_UNAVAILABLE_AVAILABILITY_BACKGROUND_ARGB,
      textColorArgb: null,
    });
    hasChanges = true;
  });

  return hasChanges ? [...nextStyleByKey.values()] : null;
}

function normalizeApiStyleRecords(styles: GraphCellStyle[], scheduleId: number) {
  const styleByKey = new Map<string, GraphCellStyle>();

  styles.forEach(style => {
    if (!Number.isInteger(style.employeeId) || style.employeeId <= 0) {
      return;
    }

    const cellKey = getGraphCellKey(style.employeeId, style.dayOfMonth);
    const backgroundColorArgb = style.backgroundColorArgb ?? null;
    const textColorArgb = style.textColorArgb ?? null;

    if (backgroundColorArgb === null && textColorArgb === null) {
      styleByKey.delete(cellKey);
      return;
    }

    styleByKey.set(cellKey, {
      ...style,
      scheduleId,
      backgroundColorArgb,
      textColorArgb,
    });
  });

  return [...styleByKey.values()];
}

function mergeNormalizedStyleRecords(apiStyles: GraphCellStyle[], localStyles: GraphCellStyle[]) {
  return [...apiStyles, ...localStyles];
}

async function persistGraphStyleDraft(params: {
  containerId: number;
  graphId: number;
  styleRecords: GraphCellStyle[];
  existingStyles: GraphCellStyle[];
  runSaveRequest?: RunGraphSaveRequest;
}) {
  const { containerId, graphId, styleRecords, existingStyles } = params;
  const before = normalizeApiStyleRecords(existingStyles, graphId);
  const after = normalizeApiStyleRecords(styleRecords, graphId);
  const beforeByKey = buildStyleRecordByKey(before);
  const patches = new Map<string, GraphCellStyleFieldPatchDto>();

  for (const { employeeId, dayOfMonth, field, value } of diffGraphColors(before, after)) {
    const key = getGraphCellKey(employeeId, dayOfMonth);
    const patch = patches.get(key) ?? { employeeId, dayOfMonth, changeBackgroundColor: false, changeTextColor: false };
    const expected = beforeByKey.get(key)?.[field] ?? null;
    if (field === "backgroundColorArgb") {
      patch.changeBackgroundColor = true;
      patch.expectedBackgroundColorArgb = expected;
      patch.backgroundColorArgb = value;
    } else {
      patch.changeTextColor = true;
      patch.expectedTextColorArgb = expected;
      patch.textColorArgb = value;
    }
    patches.set(key, patch);
  }

  if (patches.size) {
    const send = () => containersApi.applyGraphCellStyleBatch(containerId, graphId, { changes: [...patches.values()] });
    await (params.runSaveRequest ? params.runSaveRequest(send) : send());
  }
}

async function readGraphPair<A, B>(first: Promise<A>, second: Promise<B>): Promise<[A, B]> {
  const [left, right] = await Promise.allSettled([first, second]);
  if (left.status === "rejected") throw left.reason;
  if (right.status === "rejected") throw right.reason;
  return [left.value, right.value];
}

async function readSaveRequest<T>(send: (signal?: AbortSignal) => Promise<T>, signal?: AbortSignal, runSaveRequest?: RunGraphSaveRequest) {
  if (!runSaveRequest) return retry429Read(() => send(signal), { signal });
  const budget = new AbortController();
  const timer = setTimeout(() => budget.abort(), 180000);
  const readSignal = signal ? AbortSignal.any([signal, budget.signal]) : budget.signal;
  try {
    return await retry429Read(() => runSaveRequest(() => send(readSignal), readSignal), {
      signal: readSignal, maxRetries: 6, maxElapsedMs: 180000,
    });
  } catch (error) {
    if (budget.signal.aborted && !signal?.aborted) throw new Error(t("The current schedule could not be read. Your edits are still here."));
    throw error;
  } finally { clearTimeout(timer); }
}

async function readPersistedGraph(containerId: number, graphId: number, signal?: AbortSignal, runSaveRequest?: RunGraphSaveRequest): Promise<PersistedGraphState> {
  const [graph, employees] = await readGraphPair(
    readSaveRequest(readSignal => containersApi.graphById(containerId, graphId, readSignal), signal, runSaveRequest),
    readSaveRequest(readSignal => containersApi.listGraphEmployees(containerId, graphId, readSignal), signal, runSaveRequest),
  );
  const [slots, styles] = await readGraphPair(
    readSaveRequest(readSignal => containersApi.listGraphSlots(containerId, graphId, readSignal), signal, runSaveRequest),
    readSaveRequest(readSignal => containersApi.listGraphCellStyles(containerId, graphId, readSignal), signal, runSaveRequest),
  );
  const state = { graph, employees, slots, styles };
  if (!isPersistedGraphFor(state, containerId, graphId)) {
    throw new Error(t("The current schedule could not be read. Your edits are still here."));
  }
  return state;
}

function isPersistedGraphFor(state: PersistedGraphState, containerId: number, graphId: number) {
  return state.graph?.containerId === containerId && state.graph.id === graphId &&
    [state.employees, state.slots, state.styles].every(rows =>
      Array.isArray(rows) && rows.every(row => row.scheduleId === graphId));
}

const readGraphVersions = (containerId: number, graphId: number, signal: AbortSignal, runSaveRequest?: RunGraphSaveRequest) =>
  readSaveRequest(readSignal => containersApi.listGraphVersions(containerId, graphId, readSignal), signal, runSaveRequest);

const readGraphOffers = (containerId: number, graphId: number, signal: AbortSignal, runSaveRequest?: RunGraphSaveRequest) =>
  readSaveRequest(readSignal => shiftSwapsApi.listGraphLog(containerId, graphId, readSignal), signal, runSaveRequest);

function canResumeWorkspace(before: PersistedGraphState, intended: PersistedGraphState, actual: PersistedGraphState) {
  const same = (a: unknown, b: unknown) => stableSerialize(a) === stableSerialize(b);
  if (!same(graphSaveFields(actual.graph), graphSaveFields(before.graph)) &&
      !same(graphSaveFields(actual.graph), graphSaveFields(intended.graph))) return false;
  if (!same(normalizeGraphCellLocks(actual.graph.lockedCells), normalizeGraphCellLocks(before.graph.lockedCells)) &&
      !same(normalizeGraphCellLocks(actual.graph.lockedCells), normalizeGraphCellLocks(intended.graph.lockedCells))) return false;
  if (!same(normalizeGraphSlots(actual.slots), normalizeGraphSlots(before.slots)) &&
      !same(normalizeGraphSlots(actual.slots), normalizeGraphSlots(intended.slots))) return false;
  const index = (state: PersistedGraphState) => new Map(normalizeGraphEmployees(state.employees).map(row => [row.employeeId, row]));
  const oldRows = index(before), desiredRows = index(intended), actualRows = index(actual);
  for (const id of new Set([...oldRows.keys(), ...desiredRows.keys(), ...actualRows.keys()])) {
    if (!same(actualRows.get(id), oldRows.get(id)) && !same(actualRows.get(id), desiredRows.get(id))) return false;
  }
  return mergeGraphColorStyles(before.styles, intended.styles, actual.styles).conflicts.length === 0;
}

function sameGraphVersionTree(left: GraphVersionTreeDto, right: GraphVersionTreeDto) {
  const versionIds = (tree: GraphVersionTreeDto) => tree.versions.map(version => version.id).sort((a, b) => a - b);
  return left.currentVersionId === right.currentVersionId && stableSerialize(versionIds(left)) === stableSerialize(versionIds(right));
}

function diagnoseGraphSave(graphId: number, phase: string, detail: object = {}) {
  if (import.meta.env.DEV) console.debug("graph-save", { graphId, phase, ...detail });
}

function matchPublishedShifts(
  state: PersistedGraphState,
  pending: PendingManualColumnShiftPublication[],
  offers: ShiftSwap[],
  previousIds: Set<number>,
  responseIds: number[],
) {
  const matchedSlots = new Set<number>();
  pending.forEach((shift, index) => {
    const matches = offers.filter(offer => !previousIds.has(offer.id) &&
      (responseIds[index] === undefined || offer.id === responseIds[index]) &&
      offer.status === "open" && matchesManualPublication(offer, shift, state.graph.id));
    if (matches.length !== 1) return;
    const slot = state.slots.find(row => row.id === matches[0].scheduleSlotId);
    if (slot && slot.dayOfMonth === shift.dayOfMonth && !slot.employeeId &&
      slot.fromTime.slice(0, 5) === shift.fromTime && slot.toTime.slice(0, 5) === shift.toTime &&
      normalizeGraphSlots([slot])[0].status === 0) {
      matchedSlots.add(slot.id);
    }
  });
  return matchedSlots;
}

function matchesManualPublication(offer: ShiftSwap, shift: PendingManualColumnShiftPublication, graphId: number) {
  return offer.isManagerCreated && offer.scheduleId === graphId &&
    offer.manualColumnId === shift.manualColumnId && offer.dayOfMonth === shift.dayOfMonth &&
    offer.fromTime.slice(0, 5) === shift.fromTime && offer.toTime.slice(0, 5) === shift.toTime &&
    (offer.targetEmployeeId ?? null) === (shift.targetEmployeeId ?? null) &&
    offer.allowPartialAcceptance === shift.allowPartialAcceptance;
}

function getFullySelectedDayOfMonths(selectedCellKeys: string[], employeeIds: number[]) {
  if (selectedCellKeys.length === 0 || employeeIds.length === 0) {
    return [] as number[];
  }

  const validEmployeeIdSet = new Set(employeeIds);
  const selectedEmployeeIdsByDay = new Map<number, Set<number>>();

  selectedCellKeys.forEach(cellKey => {
    const { employeeId, dayOfMonth } = parseSelectedCellKey(cellKey);
    if (!validEmployeeIdSet.has(employeeId)) {
      return;
    }

    const employeeIdsForDay = selectedEmployeeIdsByDay.get(dayOfMonth) ?? new Set<number>();
    employeeIdsForDay.add(employeeId);
    selectedEmployeeIdsByDay.set(dayOfMonth, employeeIdsForDay);
  });

  return [...selectedEmployeeIdsByDay.entries()]
    .filter(([, selectedEmployeeIds]) => selectedEmployeeIds.size === employeeIds.length)
    .map(([dayOfMonth]) => dayOfMonth);
}


const PRESET_MANAGED_FIELDS = new Set<keyof ContainerGraphFormState>([
  "name",
  "shopId",
  "year",
  "month",
  "peoplePerShift",
  "shift1Time",
  "shift2Time",
  "maxHoursPerEmpMonth",
  "maxConsecutiveDays",
  "maxConsecutiveFull",
  "maxFullPerMonth",
  "availabilityGroupId",
]);

const GENERATE_AVAILABILITY_GROUP_REQUIRED_MESSAGE = "Select an availability group before generating a schedule.";

export function ContainerGraphEditPage() {
  const { containerId } = useParams<{ containerId: string }>();
  return <ContainerGraphEditSession key={containerId} />;
}

function ContainerGraphEditSession() {
  const language = useLanguageRevision();
  usePageScrollbarHidden();

  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { session } = useAuth();
  const managerId = session?.role === "manager" ? session.managerId ?? null : null;
  const { containerId: containerIdParam, graphId: graphIdParam } = useParams<{ containerId: string; graphId?: string }>();
  const parsedContainerId = containerIdParam ? Number(containerIdParam) : null;
  const parsedGraphId = graphIdParam ? Number(graphIdParam) : null;
  const containerId = Number.isFinite(parsedContainerId) ? parsedContainerId : null;
  const graphId = Number.isFinite(parsedGraphId) ? parsedGraphId : null;
  const isCreate = graphId === null;

  const containerQuery = useContainerByIdQuery(containerId);
  const containerGraphsQuery = useContainerGraphsQuery(containerId, containerId !== null);
  const graphQuery = useGraphByIdQuery(containerId, graphId);
  const graphEmployeesQuery = useGraphEmployeesQuery(containerId, graphId);
  const slotsQuery = useGraphSlotsQuery(containerId, graphId);
  const cellStylesQuery = useGraphCellStylesQuery(containerId, graphId);
  const schedulePresetsQuery = useSchedulePresetsQuery(containerId);
  const shiftSwapLogQuery = useGraphShiftSwapLogQuery(containerId, graphId, !isCreate);
  const availabilityGroupsQuery = useAvailabilityGroupsListQuery();
  const bindsQuery = useAvailabilityBindsListQuery();
  const fillColorBindsQuery = useManagerGraphFillColorBindsQuery();
  const textColorBindsQuery = useManagerGraphTextColorBindsQuery();
  const contractSettingsQuery = useEmploymentContractSettingsQuery();
  const employeesQuery = useEmployeesListQuery();
  const shopsQuery = useShopsListQuery();
  const saveWorkspaceMutation = useSaveGraphWorkspaceMutation();
  const createSchedulePresetMutation = useCreateSchedulePresetMutation();
  const generateMutation = useGenerateGraphPreviewMutation();
  const createBindMutation = useCreateAvailabilityBindMutation();
  const updateBindMutation = useUpdateAvailabilityBindMutation();
  const deleteBindMutation = useDeleteAvailabilityBindMutation();
  const upsertFillColorBindMutation = useUpsertManagerGraphFillColorBindMutation();
  const deleteFillColorBindMutation = useDeleteManagerGraphFillColorBindMutation();
  const upsertTextColorBindMutation = useUpsertManagerGraphTextColorBindMutation();
  const deleteTextColorBindMutation = useDeleteManagerGraphTextColorBindMutation();
  const createManualShiftSwapMutation = useCreateManagerManualShiftSwapMutation();
  const cancelManualShiftSwapMutation = useCancelManagerManualShiftSwapMutation();
  const refreshManualShiftSwapMutation = useRefreshManagerManualShiftSwapMutation();

  const [hydratedKey, setHydratedKey] = useState<string | null>(null);
  const editorKey = graphId === null ? `create:${containerId}` : `${containerId}:${graphId}`;
  const hasActiveDraft = containerId !== null && hydratedKey === editorKey;
  const routedGraph = graphQuery.data ?? containerGraphsQuery.data?.find(item => item.id === graphId);
  const [form, setForm] = useState<ContainerGraphFormState>(() => createInitialGraphForm());
  const urlop = useGraphApprovedUrlopQuery(hasActiveDraft
    ? { shopId: Number(form.shopId), year: Number(form.year) || 2000, month: Number(form.month) || 1 }
    : routedGraph);
  const urlopCellKeys = approvedKeys(urlop.data ?? [], Number(form.shopId), Number(form.year), Number(form.month));
  const [formErrors, setFormErrors] = useState<ContainerGraphFormErrors>({});
  const [graphEmployeeRows, setGraphEmployeeRows] = useState<Array<{ id: number | null; employeeId: number; minHoursMonth: string; isPriority: boolean }>>([]);
  const [selectedSchedulePresetId, setSelectedSchedulePresetId] = useState<number | null>(null);
  const [selectedEmployeeId, setSelectedEmployeeId] = useState<number | null>(null);
  const [isCompactMatrix, setIsCompactMatrix] = useState(false);
  const [cellMap, setCellMap] = useState<Record<string, string>>({});
  const [cellErrors, setCellErrors] = useState<Record<string, string>>({});
  const [validationSignal, setValidationSignal] = useState(0);
  const [submitError, setSubmitError] = useState<string | undefined>();
  const [manualShiftPublishError, setManualShiftPublishError] = useState<string | null>(null);
  const [refreshingManualShiftId, setRefreshingManualShiftId] = useState<number | null>(null);
  const [refreshedManualShiftId, setRefreshedManualShiftId] = useState<number | null>(null);
  const refreshSuccessTimeoutRef = useRef<number | null>(null);
  useEffect(() => () => {
    if (refreshSuccessTimeoutRef.current !== null) window.clearTimeout(refreshSuccessTimeoutRef.current);
  }, []);
  const [isHeaderCollapsed, setIsHeaderCollapsed] = useState(false);
  const [lockedCells, setLockedCells] = useState<GraphCellLock[]>([]);
  const lockedCellKeys = useMemo(() => new Set(lockedCells.map(cell =>
    getGraphCellKey(cell.employeeId, cell.dayOfMonth))), [lockedCells]);
  const [selectedCellKeys, setSelectedCellKeys] = useState<string[]>([]);
  const [previewSelectedCellKeys, setPreviewSelectedCellKeys] = useState<string[]>([]);
  const [styleRecords, setStyleRecords] = useState<GraphCellStyle[]>([]);
  const [autoAvailabilityStyleSuppressions, setAutoAvailabilityStyleSuppressions] =
    useState<GraphAutoAvailabilityStyleSuppressionMap>({});
  const [fillColor, setFillColor] = useState("#dbeafe");
  const [textColor, setTextColor] = useState("#0f172a");
  const [previewAvailabilitySelection, setPreviewAvailabilitySelection] = useState(FOLLOW_SCHEDULE_DETAILS_PREVIEW);
  const [bindError, setBindError] = useState<string | undefined>();
  const [bindRows, setBindRows] = useState<EditableAvailabilityBind[]>([]);
  const [manualColumns, setManualColumns] = useState<EditableScheduleManualColumn[]>([]);
  const [pendingManualShiftPublishes, setPendingManualShiftPublishes] = useState<PendingManualColumnShiftPublication[]>([]);
  const [scheduleColumnOrder, setScheduleColumnOrder] = useState<number[]>([]);
  const [selectedBindClientId, setSelectedBindClientId] = useState<string | null>(null);
  const [hasLocalBindChanges, setHasLocalBindChanges] = useState(false);
  const [bindDeleteTarget, setBindDeleteTarget] = useState<EditableAvailabilityBind | null>(null);
  const [employeeRemoveTargetId, setEmployeeRemoveTargetId] = useState<number | null>(null);
  const [savePhase, setSavePhase] = useState<SavePhase>("idle");
  const [saveProgress, setSaveProgress] = useState<SaveProgress>({ stage: "checking", dirtyTotal: 0, checkedCount: 0, verifiedCount: 0 });
  const stopRequestedRef = useRef(false);
  const activeWriteGraphRef = useRef<number | null>(null);
  const [saveIssue, setSaveIssue] = useState<string>();
  const saveIssueRef = useRef<string | undefined>(undefined);
  const correctionsQuery = useGraphShiftCorrectionsQuery(containerId, graphId);
  const [correctionReview, setCorrectionReview] = useState<{ request: ShiftCorrectionRequest; trigger: HTMLButtonElement } | null>(null);
  const [approvalReadback, setApprovalReadback] = useState<ShiftCorrectionRequest | null>(null);
  const editorSurfaceRef = useRef<HTMLDivElement>(null);
  const reviewOperationRef = useRef<AbortController | null>(null);
  const correctionDraftConflictsRef = useRef(new Map<number, Set<string>>());
  const observedPendingCorrectionIds = useRef(new Map<number, Set<number>>());
  const [sessionOperation, setSessionOperation] = useState<"save" | "review" | null>(null);
  const [undoDepth, setUndoDepth] = useState(0);
  const optimisticStyleIdRef = useRef(-1);
  const generatedAvailabilityStyleIds = useRef(new Set<number>());
  const styleRecordsRef = useRef<GraphCellStyle[]>([]);
  const editIntentRef = useRef(initialGraphEditIntent);
  const [syncedAvailabilityGroupId, setSyncedAvailabilityGroupId] = useState<number | null>(null);
  const sessionDraftsRef = useRef<Record<number, GraphEditorSessionDraft>>({});
  const savedGraphSnapshotByIdRef = useRef<Record<number, string>>({});
  const baselinePersistedByIdRef = useRef<Record<number, PersistedGraphState>>({});
  const baselineComparisonByIdRef = useRef<Record<number, GraphSaveComparisonInput>>({});
  const saveInFlightRef = useRef(false);
  const finishSaveTrafficRef = useRef<(() => Promise<void>) | null>(null);
  const editorReadAbortRef = useRef<AbortController | null>(null);
  const saveGuardByIdRef = useRef<Record<number, GraphSaveGuard>>({});
  const pendingReadbackByIdRef = useRef<Record<number, {
    snapshot: string;
    verify: (state: PersistedGraphState, signal: AbortSignal, runSaveRequest: RunGraphSaveRequest) => Promise<{ complete: boolean; partial: boolean }>;
  }>>({});
  const pendingVersionRejectionByIdRef = useRef<Record<number, {
    baseline: GraphVersionTreeDto;
    workspace: boolean;
  }>>({});
  useEffect(() => {
    setSessionOperation(null);
    return () => {
      editorReadAbortRef.current?.abort();
      editorReadAbortRef.current = null;
      saveInFlightRef.current = false;
      void finishSaveTrafficRef.current?.();
    };
  }, [containerId, graphId, managerId, queryClient]);

  const undoHistoryRef = useRef<GraphEditorUndoEntry[]>([]);
  const generationInputRef = useRef({ cellMap, lockedCells, graph: graphQuery.data, slots: slotsQuery.data });
  useLayoutEffect(() => {
    generationInputRef.current = { cellMap, lockedCells, graph: graphQuery.data, slots: slotsQuery.data };
  }, [cellMap, lockedCells, graphQuery.data, slotsQuery.data]);
  const generationSessionRef = useRef({ containerId, graphId, token: 0 });
  const generationEditorRef = useRef({ manualColumns, scheduleColumnOrder, pendingManualShiftPublishes, offers: shiftSwapLogQuery.data });
  useLayoutEffect(() => {
    generationSessionRef.current = { containerId, graphId, token: generationSessionRef.current.token + 1 };
  }, [containerId, graphId, form.availabilityGroupId, form.year, form.month, form.shopId]);
  useLayoutEffect(() => {
    generationEditorRef.current = { manualColumns, scheduleColumnOrder, pendingManualShiftPublishes, offers: shiftSwapLogQuery.data };
  }, [manualColumns, scheduleColumnOrder, pendingManualShiftPublishes, shiftSwapLogQuery.data]);

  const resetUndoHistory = useCallback(() => {
    undoHistoryRef.current = [];
    setUndoDepth(0);
  }, []);

  const employeesById = useMemo(
    () => new Map((employeesQuery.data ?? []).map(employee => [employee.id, employee])),
    [employeesQuery.data],
  );
  const employeeNameById = useMemo(
    () => new Map((employeesQuery.data ?? []).map(employee => [employee.id, getEmployeeFullName(employee)])),
    [employeesQuery.data],
  );
  const applyGraphDraft = useCallback((draft: GraphEditorSessionDraft) => {
    const restored = cloneGraphEditorSessionDraft(draft);
    editIntentRef.current = restored.editIntent;
    setForm(restored.form);
    setGraphEmployeeRows(restored.graphEmployeeRows);
    setSelectedSchedulePresetId(restored.selectedSchedulePresetId);
    setSelectedEmployeeId(restored.selectedEmployeeId);
    setCellMap(restored.cellMap);
    setLockedCells(restored.lockedCells);
    setManualColumns(restored.manualColumns);
    setPendingManualShiftPublishes(restored.pendingManualShiftPublishes);
    setScheduleColumnOrder(restored.scheduleColumnOrder);
    setSelectedCellKeys(restored.selectedCellKeys);
    setStyleRecords(restored.styleRecords);
    styleRecordsRef.current = restored.styleRecords;
    setAutoAvailabilityStyleSuppressions(restored.autoAvailabilityStyleSuppressions);
    setSyncedAvailabilityGroupId(restored.syncedAvailabilityGroupId);
    setFillColor(restored.fillColor);
    setTextColor(restored.textColor);
    setPreviewAvailabilitySelection(restored.previewAvailabilitySelection);
    setFormErrors({});
    setCellErrors({});
    setSubmitError(undefined);
    setManualShiftPublishError(null);
    resetUndoHistory();
    setHydratedKey(`${containerId}:${restored.graphId}`);
  }, [containerId, resetUndoHistory]);
  const captureGraphBaseline = useCallback((state: PersistedGraphState, draft: GraphEditorSessionDraft) => {
    baselinePersistedByIdRef.current[draft.graphId] = structuredClone(state);
    baselineComparisonByIdRef.current[draft.graphId] = compareGraphDraft(cloneGraphEditorSessionDraft(draft));
    savedGraphSnapshotByIdRef.current[draft.graphId] = buildGraphDraftSnapshot(draft);
  }, []);

  useEffect(() => {
    if (!managerId || isCreate) return;
    try {
      const prefix = `gf3:graph-drafts:${managerId}:`;
      for (let index = sessionStorage.length - 1; index >= 0; index--) {
        const key = sessionStorage.key(index);
        if (key?.startsWith(prefix)) sessionStorage.removeItem(key);
      }
    } catch { /* Storage may be disabled. Legacy drafts are never restored. */ }
  }, [isCreate, managerId]);

  const graphReadInProgress = [graphQuery, graphEmployeesQuery, slotsQuery, cellStylesQuery].some(query => query.isFetching);
  const graphReadFailed = [graphQuery, graphEmployeesQuery, slotsQuery, cellStylesQuery].some(query => query.isError);
  const persistedState = useMemo<PersistedGraphState | null>(() => {
    if (containerId === null || graphId === null || !graphQuery.data || !graphEmployeesQuery.data ||
      !slotsQuery.data || !cellStylesQuery.data) return null;
    const state = { graph: graphQuery.data, employees: graphEmployeesQuery.data, slots: slotsQuery.data, styles: cellStylesQuery.data };
    return isPersistedGraphFor(state, containerId, graphId) ? state : null;
  }, [cellStylesQuery.data, containerId, graphEmployeesQuery.data, graphId, graphQuery.data, slotsQuery.data]);

  useEffect(() => {
    if (isCreate) {
      if (hasActiveDraft || !shopsQuery.data) return;

      setForm(createInitialGraphForm(shopsQuery.data?.[0]?.id ?? null));
      setFormErrors({});
      setGraphEmployeeRows([]);
      setSelectedSchedulePresetId(null);
      setSelectedEmployeeId(null);
      setCellMap({});
      setLockedCells([]);
      setCellErrors({});
      setSubmitError(undefined);
      setManualShiftPublishError(null);
      setSelectedCellKeys([]);
      setManualColumns([]);
      setPendingManualShiftPublishes([]);
      setScheduleColumnOrder([]);
      setStyleRecords([]);
      setAutoAvailabilityStyleSuppressions({});
      styleRecordsRef.current = [];
      editIntentRef.current = initialGraphEditIntent;
      setSyncedAvailabilityGroupId(null);
      setFillColor("#dbeafe");
      setTextColor("#0f172a");
      setPreviewAvailabilitySelection(FOLLOW_SCHEDULE_DETAILS_PREVIEW);
      resetUndoHistory();
      setHydratedKey(editorKey);
      return;
    }

    if (graphId === null || hasActiveDraft) return;
    const sessionDraft = sessionDraftsRef.current[graphId];
    if (sessionDraft) {
      applyGraphDraft(sessionDraft);
      return;
    }
    if (persistedState && !graphReadInProgress && !graphReadFailed) {
      const draft = createPersistedGraphDraft(persistedState, employeesById);
      captureGraphBaseline(persistedState, draft);
      applyGraphDraft(draft);
    }
  }, [
    applyGraphDraft, captureGraphBaseline, editorKey, employeesById, graphId, graphReadFailed, graphReadInProgress, hasActiveDraft,
    isCreate, persistedState, resetUndoHistory, shopsQuery.data,
  ]);

  const monthValue = parseIntegerField(form.month);
  const yearValue = parseIntegerField(form.year);
  const matchingAvailabilityGroups = useMemo(() => {
    if (monthValue === null || yearValue === null) {
      return [];
    }

    return (availabilityGroupsQuery.data ?? []).filter(group => group.month === monthValue && group.year === yearValue);
  }, [availabilityGroupsQuery.data, monthValue, yearValue]);

  const availabilityGroupIdSet = useMemo(
    () => new Set(matchingAvailabilityGroups.map(group => group.id)),
    [matchingAvailabilityGroups],
  );
  const shopIdSet = useMemo(
    () => new Set((shopsQuery.data ?? []).map(shop => shop.id)),
    [shopsQuery.data],
  );

  useEffect(() => {
    if (!hasActiveDraft || !form.availabilityGroupId || !availabilityGroupsQuery.data) {
      return;
    }

    const availabilityGroupId = Number(form.availabilityGroupId);
    const baseline = graphId === null ? undefined : baselinePersistedByIdRef.current[graphId]?.graph;
    if (availabilityGroupIdSet.has(availabilityGroupId) || (baseline?.availabilityGroupId === availabilityGroupId &&
        baseline.year === Number(form.year) && baseline.month === Number(form.month))) {
      return;
    }

    setForm(current => ({ ...current, availabilityGroupId: "" }));
  }, [availabilityGroupIdSet, availabilityGroupsQuery.data, form.availabilityGroupId, form.month, form.year, graphId, hasActiveDraft]);

  useEffect(() => {
    if (!bindsQuery.data || hasLocalBindChanges) {
      return;
    }

    const nextBindRows = bindsQuery.data.map(toEditableAvailabilityBind);
    setBindRows(nextBindRows);
    setSelectedBindClientId(currentSelection => {
      if (currentSelection && nextBindRows.some(bind => bind.clientId === currentSelection)) {
        return currentSelection;
      }

      return nextBindRows[0]?.clientId ?? null;
    });
  }, [bindsQuery.data, hasLocalBindChanges]);

  useEffect(() => {
    if (!hasActiveDraft) return;
    const employeeIds = graphEmployeeRows.map(row => row.employeeId);
    const sanitizedCellMap = sanitizeGraphCellMap(
      cellMap,
      employeeIds,
      Number(form.year) || new Date().getFullYear(),
      Number(form.month) || 1,
    );

    if (JSON.stringify(sanitizedCellMap) !== JSON.stringify(cellMap)) {
      setCellMap(sanitizedCellMap);
    }
  }, [cellMap, form.month, form.year, graphEmployeeRows, hasActiveDraft]);

  useEffect(() => {
    if (!hasActiveDraft) return;

    const nextStyleRecords = filterGraphEditorStyles(
      styleRecords, graphEmployeeRows, manualColumns,
      Number(form.year) || new Date().getFullYear(), Number(form.month) || 1,
    );

    if (nextStyleRecords.length === styleRecords.length) {
      return;
    }

    syncStyleRecords(nextStyleRecords);
  }, [form.month, form.year, graphEmployeeRows, hasActiveDraft, manualColumns, styleRecords]);

  useEffect(() => {
    if (!hasActiveDraft) return;
    const nextColumnOrder = sanitizeScheduleColumnOrder(scheduleColumnOrder, graphEmployeeRows, manualColumns);
    if (!arraysEqual(nextColumnOrder, scheduleColumnOrder)) {
      setScheduleColumnOrder(nextColumnOrder);
    }
  }, [graphEmployeeRows, hasActiveDraft, manualColumns, scheduleColumnOrder]);

  const orderedGraphEmployeeRows = useMemo(
    () => sortGraphEmployeeRowsByColumnOrder(graphEmployeeRows, scheduleColumnOrder),
    [graphEmployeeRows, scheduleColumnOrder],
  );
  const draftGraphEmployees = useMemo(
    () =>
      orderedGraphEmployeeRows.map((row, index) => ({
        id: row.id ?? 0,
        scheduleId: graphId ?? 0,
        employeeId: row.employeeId,
        minHoursMonth: row.minHoursMonth ? Number(row.minHoursMonth) : null,
        isPriority: row.isPriority,
        displayOrder: index,
      })),
    [graphId, orderedGraphEmployeeRows],
  );

  const draftSlots = useMemo(() => {
    if (monthValue === null || yearValue === null) {
      return { slots: slotsQuery.data ?? [], errors: {} };
    }

    return buildGraphDraftSlots({
      scheduleId: graphId ?? 0,
      existingSlots: slotsQuery.data ?? [],
      employeeIds: orderedGraphEmployeeRows.map(row => row.employeeId),
      year: yearValue,
      month: monthValue,
      cellMap,
    });
  }, [cellMap, graphId, monthValue, orderedGraphEmployeeRows, slotsQuery.data, yearValue]);

  const effectiveSlots = useMemo(
    () => (Object.keys(draftSlots.errors).length === 0 ? draftSlots.slots : slotsQuery.data ?? []),
    [draftSlots.errors, draftSlots.slots, slotsQuery.data],
  );
  const baseScheduleColumns = useMemo(
    () => buildGraphMatrixColumns(draftGraphEmployees, employeesById, effectiveSlots),
    [draftGraphEmployees, effectiveSlots, employeesById],
  );
  const manualScheduleColumns = useMemo<GraphMatrixColumn[]>(
    () =>
      manualColumns.map(column => ({
        employeeId: buildManualColumnEmployeeId(column.columnId),
        kind: "manual",
        manualColumnId: column.columnId,
        graphEmployeeId: null,
        label: column.label,
        minHoursMonth: null,
        totalMinutes: 0,
        totalText: "",
      })),
    [manualColumns],
  );
  const daysInDisplayedMonth = useMemo(
    () => getGraphDaysInMonth(Number(form.year) || new Date().getFullYear(), Number(form.month) || 1),
    [form.month, form.year],
  );
  const manualCellMap = useMemo(() => {
    return manualColumns.reduce<Record<string, string>>((accumulator, column) => {
      const manualEmployeeId = buildManualColumnEmployeeId(column.columnId);

      for (let dayOfMonth = 1; dayOfMonth <= daysInDisplayedMonth; dayOfMonth += 1) {
        const value = normalizeManualColumnCellValue(column.cells[String(dayOfMonth)] ?? "");
        if (value === null) {
          continue;
        }

        accumulator[getGraphCellKey(manualEmployeeId, dayOfMonth)] = value;
      }

      return accumulator;
    }, {});
  }, [daysInDisplayedMonth, manualColumns]);
  const scheduleColumns = useMemo(
    () => {
      const columnByEmployeeId = new Map(
        [...baseScheduleColumns, ...manualScheduleColumns].map(column => [column.employeeId, column] as const),
      );

      return sanitizeScheduleColumnOrder(scheduleColumnOrder, graphEmployeeRows, manualColumns)
        .map(columnId => columnByEmployeeId.get(columnId))
        .filter((column): column is GraphMatrixColumn => Boolean(column));
    },
    [baseScheduleColumns, graphEmployeeRows, manualColumns, manualScheduleColumns, scheduleColumnOrder],
  );
  const matrixCellMap = useMemo(
    () => ({ ...cellMap, ...manualCellMap }),
    [cellMap, manualCellMap],
  );
  const orderedEmployeeIds = useMemo(
    () => scheduleColumns.map(column => column.employeeId),
    [scheduleColumns],
  );
  const styleMap = useMemo(
    () => buildGraphStyleMap(styleRecords),
    [styleRecords],
  );
  const selectedBindRow = useMemo(
    () => bindRows.find(bind => bind.clientId === selectedBindClientId) ?? null,
    [bindRows, selectedBindClientId],
  );
  const activeBindValueByKey = useMemo(() => buildActiveAvailabilityBindMap(bindRows), [bindRows]);
  const valueBindKeys = useMemo(() => new Set(
    bindRows
      .map(bind => normalizeBindKey(bind.key))
      .filter((key): key is string => Boolean(key)),
  ), [bindRows]);
  const fillColorByKey = useMemo(() => {
    const result = new Map<string, string>();
    (fillColorBindsQuery.data ?? []).forEach(bind => {
      const normalizedKey = normalizeBindKey(bind.key);
      if (normalizedKey) {
        result.set(normalizedKey, bind.fillColor);
      }
    });
    return result;
  }, [fillColorBindsQuery.data]);
  const textColorByKey = useMemo(() => {
    const result = new Map<string, string>();
    (textColorBindsQuery.data ?? []).forEach(bind => {
      const normalizedKey = normalizeBindKey(bind.key);
      if (normalizedKey) {
        result.set(normalizedKey, bind.textColor);
      }
    });
    return result;
  }, [textColorBindsQuery.data]);
  const bindDeleteLabel = bindDeleteTarget?.key.trim() || t("this bind");
  const employeeRemoveTargetLabel = employeeRemoveTargetId !== null
    ? employeeNameById.get(employeeRemoveTargetId) ?? t("Employee #{0}", employeeRemoveTargetId)
    : t("this employee");

  const effectiveGraph = useMemo(
    () => ({
      ...(graphQuery.data ?? {
        id: graphId ?? 0,
        containerId: containerId ?? 0,
        shopId: Number(form.shopId) || 0,
        name: form.name,
        year: Number(form.year) || new Date().getFullYear(),
        month: Number(form.month) || 1,
        publicationStatus: form.publicationStatus,
        allowSwap: form.allowSwap,
        peoplePerShift: Number(form.peoplePerShift) || 1,
        shift1Time: form.shift1Time,
        shift2Time: form.shift2Time,
        maxHoursPerEmpMonth: Number(form.maxHoursPerEmpMonth) || 0,
        maxConsecutiveDays: Number(form.maxConsecutiveDays) || 0,
        maxConsecutiveFull: Number(form.maxConsecutiveFull) || 0,
        maxFullPerMonth: Number(form.maxFullPerMonth) || 0,
        note: form.note,
        availabilityGroupId: form.availabilityGroupId ? Number(form.availabilityGroupId) : null,
      }),
      shopId: Number(form.shopId) || 0,
      name: form.name,
      year: Number(form.year) || new Date().getFullYear(),
      month: Number(form.month) || 1,
      publicationStatus: form.publicationStatus,
      allowSwap: form.allowSwap,
      peoplePerShift: Number(form.peoplePerShift) || 1,
      shift1Time: form.shift1Time,
      shift2Time: form.shift2Time,
      maxHoursPerEmpMonth: Number(form.maxHoursPerEmpMonth) || 0,
      maxConsecutiveDays: Number(form.maxConsecutiveDays) || 0,
      maxConsecutiveFull: Number(form.maxConsecutiveFull) || 0,
      maxFullPerMonth: Number(form.maxFullPerMonth) || 0,
      note: form.note,
      availabilityGroupId: form.availabilityGroupId ? Number(form.availabilityGroupId) : null,
    }),
    [containerId, form, graphId, graphQuery.data],
  );
  const createModeSnapshot = useMemo(
    () =>
      buildGraphWorkspaceSnapshot({
        form: createInitialGraphForm(shopsQuery.data?.[0]?.id ?? null),
        graphEmployeeRows: [],
        manualColumns: [],
        pendingManualShiftPublishes: [],
        scheduleColumnOrder: [],
        styleRecords: [],
        cellMap: {},
        autoAvailabilityStyleSuppressions: {},
      }),
    [shopsQuery.data],
  );
  const currentWorkspace = useMemo(
    () => ({
        form,
        graphEmployeeRows,
        manualColumns,
        pendingManualShiftPublishes,
        scheduleColumnOrder,
        styleRecords,
        lockedCells,
        cellMap,
        autoAvailabilityStyleSuppressions,
      }),
    [
      autoAvailabilityStyleSuppressions,
      cellMap,
      form,
      graphEmployeeRows,
      lockedCells,
      manualColumns,
      pendingManualShiftPublishes,
      scheduleColumnOrder,
      styleRecords,
    ],
  );
  const currentGraphSnapshot = useMemo(() => buildGraphWorkspaceSnapshot(currentWorkspace), [currentWorkspace]);
  const currentGraphBaselineSnapshot = isCreate
    ? createModeSnapshot
    : (graphId !== null ? savedGraphSnapshotByIdRef.current[graphId] : null);
  const hasDirtySessionDrafts =
    Object.values(sessionDraftsRef.current).some(draft => {
      if (draft.graphId === graphId) {
        return false;
      }

      const savedSnapshot = savedGraphSnapshotByIdRef.current[draft.graphId];
      return savedSnapshot ? buildGraphDraftSnapshot(draft) !== savedSnapshot : false;
    });
  const hasActiveBaseline = hasActiveDraft && Boolean(currentGraphBaselineSnapshot);
  const hasOtherUnsavedChanges = hasDirtySessionDrafts ||
    Object.values(saveGuardByIdRef.current).some(guard => guard.blockedBy) ||
    (hasActiveBaseline && hasPendingBindDraftChanges(bindRows));
  const hasCurrentGraphChanges = hasActiveBaseline && currentGraphSnapshot !== currentGraphBaselineSnapshot;
  const hasUnsavedChanges = hasOtherUnsavedChanges || hasCurrentGraphChanges;
  // Approval rereads the schedule. Availability defaults can be regenerated after that
  // read, while explicit edits still need to be saved before accepting a request.
  const hasCurrentCorrectionChanges = hasCurrentGraphChanges &&
    buildGraphWorkspaceSnapshot({
      ...currentWorkspace,
      styleRecords: styleRecords.filter(style => !(
        generatedAvailabilityStyleIds.current.has(style.id) &&
        style.backgroundColorArgb === AUTO_UNAVAILABLE_AVAILABILITY_BACKGROUND_ARGB && style.textColorArgb == null
      )),
    }) !== currentGraphBaselineSnapshot;
  const hasUnsavedCorrectionChanges = hasOtherUnsavedChanges || hasCurrentCorrectionChanges;

  useEffect(() => {
    if (graphId === null || !hasActiveDraft || !persistedState || graphReadInProgress || graphReadFailed || saveInFlightRef.current ||
      saveGuardByIdRef.current[graphId]?.blockedBy ||
      currentGraphSnapshot !== currentGraphBaselineSnapshot) return;
    const baseline = baselinePersistedByIdRef.current[graphId];
    if (baseline && fingerprintPersistedGraph(baseline) === fingerprintPersistedGraph(persistedState)) return;
    const draft = createPersistedGraphDraft(persistedState, employeesById);
    captureGraphBaseline(persistedState, draft);
    delete sessionDraftsRef.current[graphId];
    applyGraphDraft(draft);
  }, [
    applyGraphDraft, captureGraphBaseline, currentGraphBaselineSnapshot, currentGraphSnapshot,
    employeesById, graphId, graphReadFailed, graphReadInProgress, hasActiveDraft, persistedState,
  ]);

  const pendingCorrections = useMemo(() => {
    const pending = new Map<string, ShiftCorrectionRequest | null>();
    for (const request of correctionsQuery.data ?? []) {
      if (request.status !== "pending" || request.containerId !== containerId || request.scheduleId !== graphId) continue;
      const key = getGraphCellKey(request.employeeId, request.dayOfMonth);
      pending.set(key, pending.has(key) ? null : request);
    }
    return pending;
  }, [containerId, correctionsQuery.data, graphId]);
  const pendingCorrectionIds = useMemo(() => new Map(
    [...pendingCorrections].map(([key, request]) => [key, request?.id ?? null]),
  ), [pendingCorrections]);
  const activeApprovalReadback = approvalReadback?.containerId === containerId && approvalReadback?.scheduleId === graphId
    ? approvalReadback : null;
  const awaitingApprovedCorrections = useMemo(() => {
    const unresolved = new Map<number, ShiftCorrectionRequest>();
    if (graphId === null) return unresolved;
    const observed = observedPendingCorrectionIds.current.get(graphId);
    if (!observed?.size) return unresolved;
    const baseline = baselinePersistedByIdRef.current[graphId];
    for (const request of correctionsQuery.data ?? []) {
      if (!observed.has(request.id) || request.status !== "approved" || request.containerId !== containerId ||
        request.scheduleId !== graphId) continue;
      const matchesCell = (slot: PersistedGraphState["slots"][number]) => slot.employeeId === request.employeeId && slot.dayOfMonth === request.dayOfMonth;
      const knownSlots = baseline?.slots ?? [];
      const installed = request.requestType === "removeShift" ? !knownSlots.some(matchesCell) :
        knownSlots.some(slot => matchesCell(slot) && slot.fromTime === request.requestedFromTime && slot.toTime === request.requestedToTime);
      if (!baseline || !installed) unresolved.set(request.id, request);
    }
    return unresolved;
  }, [containerId, correctionsQuery.data, currentGraphBaselineSnapshot, graphId]);

  useLayoutEffect(() => {
    if (graphId === null) return;
    const observed = observedPendingCorrectionIds.current.get(graphId) ?? new Set<number>();
    for (const request of correctionsQuery.data ?? []) {
      if (request.containerId !== containerId || request.scheduleId !== graphId) continue;
      if (request.status === "pending") observed.add(request.id);
      else if (!awaitingApprovedCorrections.has(request.id)) observed.delete(request.id);
    }
    if (observed.size) observedPendingCorrectionIds.current.set(graphId, observed);
    else observedPendingCorrectionIds.current.delete(graphId);
  }, [awaitingApprovedCorrections, containerId, correctionsQuery.data, graphId]);

  const protectedCorrectionValues = useMemo(() => {
    const baseline = graphId === null ? undefined : baselinePersistedByIdRef.current[graphId];
    const persistedValues = buildGraphCellMap(baseline?.slots ?? []);
    const values = new Map<string, string>();
    for (const key of pendingCorrections.keys()) values.set(key, persistedValues[key] ?? GRAPH_EMPTY_MARK);
    for (const request of awaitingApprovedCorrections.values()) {
      const key = getGraphCellKey(request.employeeId, request.dayOfMonth);
      values.set(key, persistedValues[key] ?? GRAPH_EMPTY_MARK);
    }
    if (activeApprovalReadback) {
      const key = getGraphCellKey(activeApprovalReadback.employeeId, activeApprovalReadback.dayOfMonth);
      values.set(key, persistedValues[key] ?? GRAPH_EMPTY_MARK);
    }
    return values;
  }, [activeApprovalReadback, awaitingApprovedCorrections, currentGraphBaselineSnapshot, graphId, pendingCorrections]);
  const protectedEmployees = useMemo(() => new Set(
    [...protectedCorrectionValues.keys()].map(key => parseSelectedCellKey(key).employeeId),
  ), [protectedCorrectionValues]);
  const protectedDays = useMemo(() => new Set(
    [...protectedCorrectionValues.keys()].map(key => parseSelectedCellKey(key).dayOfMonth),
  ), [protectedCorrectionValues]);
  const rosterIds = useMemo(() => new Set(graphEmployeeRows.map(row => row.employeeId)), [graphEmployeeRows]);
  const isStyleLocked = (key: string) => {
    const { employeeId, dayOfMonth } = parseSelectedCellKey(key);
    return lockedCellKeys.has(key) || (employeeId === GRAPH_DAY_STYLE_EMPLOYEE_ID && lockedCells.some(cell => cell.dayOfMonth === dayOfMonth));
  };
  const isCellStyleProtected = (key: string) => {
    const { employeeId, dayOfMonth } = parseSelectedCellKey(key);
    return isStyleLocked(key) || protectedCorrectionValues.has(key) ||
      (employeeId === GRAPH_DAY_STYLE_EMPLOYEE_ID && protectedDays.has(dayOfMonth)) ||
      (protectedEmployees.has(employeeId) && !rosterIds.has(employeeId));
  };
  useLayoutEffect(() => {
    if (graphId === null || !hasActiveDraft || !pendingCorrections.size) return;
    const baseline = baselineComparisonByIdRef.current[graphId];
    if (!baseline) return;
    const previousStyles = buildStyleRecordByKey(baseline.styles);
    const currentStyles = buildStyleRecordByKey(styleRecordsRef.current);
    const conflicts = correctionDraftConflictsRef.current.get(graphId) ?? new Set<string>();
    for (const key of pendingCorrections.keys()) {
      if (normalizeGraphCellValue(cellMap[key] ?? GRAPH_EMPTY_MARK) !==
          normalizeGraphCellValue(protectedCorrectionValues.get(key) ?? GRAPH_EMPTY_MARK) ||
        stableSerialize(previousStyles.get(key)) !== stableSerialize(currentStyles.get(key))) conflicts.add(key);
    }
    if (conflicts.size) correctionDraftConflictsRef.current.set(graphId, conflicts);
  }, [cellMap, graphId, hasActiveDraft, pendingCorrections, protectedCorrectionValues, styleRecords]);

  useLayoutEffect(() => {
    if (protectedCorrectionValues.size) generationSessionRef.current.token++;
  }, [protectedCorrectionValues]);
  const pendingCorrectionMessage = () => setSubmitError(t("Resolve the pending correction first."));

  useEffect(() => {
    setCorrectionReview(null);
  }, [containerId, graphId]);

  const openCorrectionReview = useCallback((requestId: number, trigger: HTMLButtonElement) => {
    for (const request of pendingCorrections.values()) {
      if (request?.id === requestId) {
        const key = getGraphCellKey(request.employeeId, request.dayOfMonth);
        if (lockedCellKeys.has(key)) return;
        if (request.isCellLocked || baselinePersistedByIdRef.current[request.scheduleId]?.graph.lockedCells?.some(
          cell => cell.employeeId === request.employeeId && cell.dayOfMonth === request.dayOfMonth)) {
          setSubmitError(t("Save the unlocked cells before reviewing this correction."));
          return;
        }
        setCorrectionReview({ request, trigger });
        break;
      }
    }
  }, [pendingCorrections, lockedCellKeys]);

  const displayedPeriod = hasActiveDraft || graphId === null ? effectiveGraph : routedGraph;
  const periodGraphs = (containerGraphsQuery.data ?? []).filter(item =>
    item.year === displayedPeriod?.year && item.month === displayedPeriod?.month);
  const relatedGraphSlotsQuery = useGraphSlotsBatchQuery(
    containerId,
    periodGraphs.map(item => item.id),
    containerId !== null,
  );
  const relatedGraphs = useMemo(
    () => (containerGraphsQuery.data ?? []).filter(item =>
      item.id !== graphId && item.year === effectiveGraph.year && item.month === effectiveGraph.month),
    [containerGraphsQuery.data, effectiveGraph.month, effectiveGraph.year, graphId],
  );
  const relatedScheduleHintData = useMemo(
    () => buildGraphRelatedScheduleHintData({
      currentGraph: effectiveGraph,
      columns: scheduleColumns,
      cellMap: matrixCellMap,
      relatedGraphs: relatedGraphs.map(relatedGraph => ({
        graph: relatedGraph,
        slots: relatedGraphSlotsQuery.data?.[relatedGraph.id] ?? [],
      })),
    }),
    [effectiveGraph, matrixCellMap, relatedGraphSlotsQuery.data, relatedGraphs, scheduleColumns],
  );
  const visualHintMap = relatedScheduleHintData.visualHintMap;
  const visualHintDetailMap = relatedScheduleHintData.detailMap;
  const hasExplicitSession = useMemo(
    () => new URLSearchParams(location.search).has("openGraphIds"),
    [location.search],
  );
  const openGraphIds = useMemo(() => {
    if (isCreate) {
      return [];
    }

    const requestedGraphIds = [...new Set(getGraphSessionIds(location.search, graphId))];
    const availableGraphIdSet = new Set((containerGraphsQuery.data ?? []).map(item => item.id));

    if (availableGraphIdSet.size === 0) {
      return requestedGraphIds;
    }

    const filteredGraphIds = requestedGraphIds.filter(item => availableGraphIdSet.has(item));
    if (graphId !== null && availableGraphIdSet.has(graphId) && !filteredGraphIds.includes(graphId)) {
      filteredGraphIds.unshift(graphId);
    }

    return filteredGraphIds.length > 0 ? filteredGraphIds : (graphId !== null ? [graphId] : []);
  }, [containerGraphsQuery.data, graphId, isCreate, location.search]);
  const sessionGraphs = useMemo(
    () => resolveGraphSession(openGraphIds, containerGraphsQuery.data ?? [], graphQuery.data ?? null),
    [containerGraphsQuery.data, graphQuery.data, openGraphIds],
  );
  const sessionSearch = useMemo(
    () => (!isCreate && (openGraphIds.length > 1 || hasExplicitSession) ? buildGraphSessionSearch(openGraphIds) : ""),
    [hasExplicitSession, isCreate, openGraphIds],
  );
  const sessionGraphNames = useMemo(() => {
    const names = sessionGraphs.map(item => item.name.trim()).filter(Boolean);
    if (names.length > 0) {
      return names;
    }

    const fallbackName = effectiveGraph.name.trim();
    return fallbackName ? [fallbackName] : [t("New schedule")];
  // eslint-disable-next-line react-hooks/exhaustive-deps -- Translation helpers read the current language internally.
  }, [effectiveGraph.name, sessionGraphs, language]);
  const showSessionTabs = !isCreate && (openGraphIds.length > 1 || hasExplicitSession);
  const visibleSessionTabCount = Math.min(Math.max(sessionGraphs.length, 1), 3);
  const pageHeaderMaxWidth = showSessionTabs
    ? `${860 + (visibleSessionTabCount * 122)}px`
    : "980px";
  const editLockTargets = useMemo(
    () => (
      !isCreate && containerId
        ? openGraphIds.map(openGraphId => ({
          resourceType: managerEditResourceTypes.schedule,
          resourceId: `${containerId}:${openGraphId}`,
          containerId,
          graphId: openGraphId,
        }))
        : []
    ),
    [containerId, isCreate, openGraphIds],
  );
  const editorLock = useManagerEditLocks(editLockTargets, true);
  const { lockedByOtherState, isCheckingLocks, hasAcknowledgedLocks } = editorLock;
  const editLockMessage = lockedByOtherState
    ? buildManagerEditLockMessage(lockedByOtherState, t("This schedule"))
    : null;
  const canEdit = hasAcknowledgedLocks && !editLockMessage;

  const dayConflictMap = useMemo(
    () => buildGraphConflictDayMap(effectiveGraph, effectiveSlots),
    [effectiveGraph, effectiveSlots],
  );
  const totals = useMemo(
    () => buildGraphTotals(draftGraphEmployees, effectiveSlots, employeesById),
  // eslint-disable-next-line react-hooks/exhaustive-deps -- Translation helpers read the current language internally.
    [draftGraphEmployees, effectiveSlots, employeesById, language],
  );

  const scheduleAvailabilityGroupId = hasActiveDraft
    ? (form.availabilityGroupId ? Number(form.availabilityGroupId) : null)
    : routedGraph?.availabilityGroupId ?? null;
  const scheduleAvailabilityMembersQuery = useAvailabilityGroupMembersQuery(scheduleAvailabilityGroupId);
  const scheduleAvailabilitySlotsQuery = useAvailabilityGroupSlotsQuery(scheduleAvailabilityGroupId);
  const previewAvailabilityGroupId =
    !hasActiveDraft || previewAvailabilitySelection === FOLLOW_SCHEDULE_DETAILS_PREVIEW
      ? scheduleAvailabilityGroupId
      : Number(previewAvailabilitySelection);
  const previewMembersQuery = useAvailabilityGroupMembersQuery(previewAvailabilityGroupId);
  const previewSlotsQuery = useAvailabilityGroupSlotsQuery(previewAvailabilityGroupId);
  const selectedScheduleAvailabilityGroup = useMemo(
    () => matchingAvailabilityGroups.find(group => group.id === scheduleAvailabilityGroupId) ?? null,
    [matchingAvailabilityGroups, scheduleAvailabilityGroupId],
  );
  const previewAvailabilityOptions = useMemo(() => {
    const linkedHint =
      selectedScheduleAvailabilityGroup
        ? t("{0} - synced from Schedule Details", formatAvailabilityGroupPeriod(selectedScheduleAvailabilityGroup.year, selectedScheduleAvailabilityGroup.month))
        : t("Use the availability selected in Schedule Details.");

    return [
      {
        value: FOLLOW_SCHEDULE_DETAILS_PREVIEW,
        label: selectedScheduleAvailabilityGroup ? t("Auto: {0}", selectedScheduleAvailabilityGroup.name) : t("Auto: Schedule Details"),
        hint: linkedHint,
        keywords: [
          "auto",
          t("schedule details"),
          "linked",
          "synced",
          selectedScheduleAvailabilityGroup?.name ?? "",
          selectedScheduleAvailabilityGroup ? formatAvailabilityGroupPeriod(selectedScheduleAvailabilityGroup.year, selectedScheduleAvailabilityGroup.month) : "",
        ].join(" "),
      },
      ...matchingAvailabilityGroups.map(group => ({
        value: String(group.id),
        label: group.name,
        hint: group.id === scheduleAvailabilityGroupId
          ? t("{0} - selected in Schedule Details", formatAvailabilityGroupPeriod(group.year, group.month))
          : formatAvailabilityGroupPeriod(group.year, group.month),
        keywords: `${group.id} ${group.name} ${group.month} ${group.year} ${formatAvailabilityGroupPeriod(group.year, group.month)}`,
      })),
    ];
  // eslint-disable-next-line react-hooks/exhaustive-deps -- Translation helpers read the current language internally.
  }, [matchingAvailabilityGroups, scheduleAvailabilityGroupId, selectedScheduleAvailabilityGroup, language]);
  const previewColumns = useMemo<AvailabilityMatrixColumn[]>(
    () => buildAvailabilityColumns(previewMembersQuery.data ?? [], employeeNameById),
    [employeeNameById, previewMembersQuery.data],
  );
  const policyEmployeeIds = useMemo(() => [...new Set([
    ...(previewMembersQuery.data ?? []).map(member => member.employeeId),
    ...(scheduleAvailabilityMembersQuery.data ?? []).map(member => member.employeeId),
  ])], [previewMembersQuery.data, scheduleAvailabilityMembersQuery.data]);
  const hasUnresolvedPolicyEmployees = Boolean(employeesQuery.data) && policyEmployeeIds.some(id => !employeesQuery.data?.some(employee => employee.id === id));
  const hasAvailabilityPolicyError = (contractSettingsQuery.isError && !contractSettingsQuery.data) || hasUnresolvedPolicyEmployees;
  const isAvailabilityPolicyLoading = !hasAvailabilityPolicyError && (!contractSettingsQuery.data || !employeesQuery.data);
  const autoAvailabilityUnavailableCellKeys = useMemo(() => {
    if (!yearValue || !monthValue || isAvailabilityPolicyLoading || hasAvailabilityPolicyError || !scheduleAvailabilityGroupId || !scheduleAvailabilityMembersQuery.data || !scheduleAvailabilitySlotsQuery.data) {
      return [] as string[];
    }

    const eligibleEmployeeIds = new Set(graphEmployeeRows.map(row => row.employeeId));
    if (eligibleEmployeeIds.size === 0) {
      return [] as string[];
    }

    return Object.entries(
      buildEffectiveManagerAvailabilityCellMap(
        buildAvailabilityCellMap(scheduleAvailabilityMembersQuery.data, scheduleAvailabilitySlotsQuery.data),
        getAutomaticManagerEmployeeIds(scheduleAvailabilityMembersQuery.data.map(member => member.employeeId), employeesQuery.data ?? [], contractSettingsQuery.data?.automaticWeekdayAvailability === true),
        yearValue, monthValue,
      ),
    )
      .filter(([cellKey, value]) => {
        if (value !== AVAILABILITY_NONE_MARK) {
          return false;
        }

        const { employeeId } = parseSelectedCellKey(cellKey);
        return eligibleEmployeeIds.has(employeeId);
      })
      .map(([cellKey]) => cellKey)
      .sort((left, right) => {
        const leftCell = parseSelectedCellKey(left);
        const rightCell = parseSelectedCellKey(right);

        if (leftCell.employeeId !== rightCell.employeeId) {
          return leftCell.employeeId - rightCell.employeeId;
        }

        return leftCell.dayOfMonth - rightCell.dayOfMonth;
      });
  }, [
    isAvailabilityPolicyLoading, hasAvailabilityPolicyError, employeesQuery.data, contractSettingsQuery.data, yearValue, monthValue,
    graphEmployeeRows,
    scheduleAvailabilityGroupId,
    scheduleAvailabilityMembersQuery.data,
    scheduleAvailabilitySlotsQuery.data,
  ]);
  const currentAutoAvailabilitySuppressionCellKeys = useMemo(
    () => getAutoAvailabilitySuppressionCellKeys(autoAvailabilityStyleSuppressions, scheduleAvailabilityGroupId),
    [autoAvailabilityStyleSuppressions, scheduleAvailabilityGroupId],
  );
  const currentAutoAvailabilitySuppressionCellKeySet = useMemo(
    () => new Set(currentAutoAvailabilitySuppressionCellKeys),
    [currentAutoAvailabilitySuppressionCellKeys],
  );
  const autoAvailabilityUnavailableCellKeySet = useMemo(
    () => new Set(autoAvailabilityUnavailableCellKeys),
    [autoAvailabilityUnavailableCellKeys],
  );
  const selectedPreviewAvailabilityGroup = useMemo(
    () => matchingAvailabilityGroups.find(group => group.id === previewAvailabilityGroupId) ?? null,
    [matchingAvailabilityGroups, previewAvailabilityGroupId],
  );
  const previewYear = selectedPreviewAvailabilityGroup?.year ?? yearValue ?? new Date().getFullYear();
  const previewMonth = selectedPreviewAvailabilityGroup?.month ?? monthValue ?? 1;
  const previewCellMap = useMemo<AvailabilityMatrixCellMap>(
    () => buildEffectiveManagerAvailabilityCellMap(
      buildAvailabilityCellMap(previewMembersQuery.data ?? [], previewSlotsQuery.data ?? []),
      getAutomaticManagerEmployeeIds(previewColumns.map(column => column.employeeId), employeesQuery.data ?? [], contractSettingsQuery.data?.automaticWeekdayAvailability === true),
      previewYear, previewMonth,
    ),
    [previewMembersQuery.data, previewSlotsQuery.data, previewColumns, employeesQuery.data, contractSettingsQuery.data, previewYear, previewMonth],
  );
  const isSaving = saveWorkspaceMutation.isPending || sessionOperation !== null;
  const {
    dialog: unsavedChangesDialog,
    runWithoutPrompt,
  } = useUnsavedChangesPrompt({
    when: hasUnsavedChanges,
  });

  const handleEditLockDialogClose = () => {
    if (containerId && graphId !== null) {
      navigate(`/container/${containerId}/graphs/${graphId}${sessionSearch}`);
      return;
    }

    navigate(containerId ? `/container?openContainerId=${containerId}` : "/container");
  };

  useEffect(() => {
    if (!hasActiveDraft || !availabilityGroupsQuery.data || previewAvailabilitySelection === FOLLOW_SCHEDULE_DETAILS_PREVIEW) {
      return;
    }

    const manualPreviewAvailabilityGroupId = Number(previewAvailabilitySelection);
    if (availabilityGroupIdSet.has(manualPreviewAvailabilityGroupId)) {
      return;
    }

    setPreviewAvailabilitySelection(FOLLOW_SCHEDULE_DETAILS_PREVIEW);
  }, [availabilityGroupIdSet, availabilityGroupsQuery.data, hasActiveDraft, previewAvailabilitySelection]);

  const hasPendingAvailabilitySync = hasActiveDraft && scheduleAvailabilityGroupId !== null &&
    scheduleAvailabilityGroupId !== syncedAvailabilityGroupId;
  useEffect(() => {
    if (!hasPendingAvailabilitySync || !scheduleAvailabilityMembersQuery.data || !scheduleAvailabilitySlotsQuery.data ||
      scheduleAvailabilityMembersQuery.isFetching || scheduleAvailabilityMembersQuery.isError ||
      scheduleAvailabilitySlotsQuery.isFetching || scheduleAvailabilitySlotsQuery.isError) return;
    const members = scheduleAvailabilityMembersQuery.data;
    const selectedIds = new Set(members.map(member => member.employeeId));
    if ([...protectedEmployees].some(id => !selectedIds.has(id))) {
      setSubmitError(t("Resolve the pending correction first."));
      return;
    }
    editIntentRef.current = { ...editIntentRef.current, removedEmployees: new Set([
      ...editIntentRef.current.removedEmployees,
      ...graphEmployeeRows.filter(row => !selectedIds.has(row.employeeId)).map(row => row.employeeId),
    ]) };
    setGraphEmployeeRows(currentRows => {
      const nextRows = buildEmployeeRowsFromAvailabilityMembers(currentRows, members);
      return graphEmployeeRowsEqual(currentRows, nextRows) ? currentRows : nextRows;
    });
    setSelectedSchedulePresetId(null);
    setSubmitError(undefined);
    setSyncedAvailabilityGroupId(scheduleAvailabilityGroupId);
  }, [
    graphEmployeeRows, hasPendingAvailabilitySync, protectedEmployees, scheduleAvailabilityGroupId, scheduleAvailabilityMembersQuery.data,
    scheduleAvailabilityMembersQuery.isError, scheduleAvailabilityMembersQuery.isFetching, scheduleAvailabilitySlotsQuery.data,
    scheduleAvailabilitySlotsQuery.isError, scheduleAvailabilitySlotsQuery.isFetching,
  ]);

  useEffect(() => {
    if (!hasActiveDraft || hasPendingAvailabilitySync || autoAvailabilityUnavailableCellKeys.length === 0) {
      return;
    }

    const nextStyles = buildAutoAvailabilityUnavailableStyles({
      scheduleId: graphId ?? 0,
      autoCellKeys: autoAvailabilityUnavailableCellKeys.filter(key => !protectedCorrectionValues.has(key) && !lockedCellKeys.has(key)),
      suppressedCellKeys: currentAutoAvailabilitySuppressionCellKeySet,
      existingStyles: styleRecordsRef.current,
      getNextStyleId: () => {
        const id = optimisticStyleIdRef.current--;
        generatedAvailabilityStyleIds.current.add(id);
        return id;
      },
    });

    if (!nextStyles) {
      return;
    }

    syncStyleRecords(nextStyles);
  }, [
    autoAvailabilityUnavailableCellKeys,
    protectedCorrectionValues,
    lockedCellKeys,
    currentAutoAvailabilitySuppressionCellKeySet,
    graphId,
    hasActiveDraft,
    hasPendingAvailabilitySync,
  ]);

  const essentialLoadQueries = [containerQuery, shopsQuery, employeesQuery, availabilityGroupsQuery, contractSettingsQuery, urlop];
  const essentialQueries = [
    ...essentialLoadQueries,
    ...(!isCreate ? [graphQuery, graphEmployeesQuery, slotsQuery, cellStylesQuery] : []),
    ...(scheduleAvailabilityGroupId ? [scheduleAvailabilityMembersQuery, scheduleAvailabilitySlotsQuery] : []),
    ...(previewAvailabilityGroupId && previewAvailabilityGroupId !== scheduleAvailabilityGroupId ? [previewMembersQuery, previewSlotsQuery] : []),
  ];
  const failedLoadQueries = essentialQueries.filter(query => query.isError);
  const hasLoadedEditor = hasActiveDraft &&
    (!isCreate || essentialLoadQueries.every(query => query.data !== undefined || query === urlop));
  const isReadingEditor = isAvailabilityPolicyLoading || graphReadInProgress || essentialQueries.some(query => query.isLoading);
  const hasLoadError = containerId === null || (!hasLoadedEditor && (
    hasAvailabilityPolicyError || failedLoadQueries.length > 0 || (!isCreate && !isReadingEditor && !persistedState)
  ));
  const isLoading = !hasLoadedEditor && !hasLoadError;
  const isPolicyUnavailable = hasPendingAvailabilitySync || isAvailabilityPolicyLoading || hasAvailabilityPolicyError ||
    (Number(form.shopId) > 0 && urlop.data === undefined) ||
    (Boolean(scheduleAvailabilityGroupId) && (!availabilityGroupsQuery.data || !scheduleAvailabilityMembersQuery.data || !scheduleAvailabilitySlotsQuery.data));

  useEffect(() => {
    if (!hasActiveDraft) return;
    const employeeIdSet = new Set(orderedEmployeeIds);
    const daysInMonth = getGraphDaysInMonth(Number(form.year) || new Date().getFullYear(), Number(form.month) || 1);

    setSelectedCellKeys(currentSelection => {
      const nextSelection = currentSelection.filter(cellKey => {
        const { employeeId, dayOfMonth } = parseSelectedCellKey(cellKey);
        return employeeIdSet.has(employeeId) && dayOfMonth >= 1 && dayOfMonth <= daysInMonth;
      });

      return currentSelection.length === nextSelection.length &&
        currentSelection.every((cellKey, index) => cellKey === nextSelection[index])
        ? currentSelection
        : nextSelection;
    });
  }, [form.month, form.year, hasActiveDraft, orderedEmployeeIds]);

  useEffect(() => {
    setPreviewSelectedCellKeys([]);
  }, [previewAvailabilityGroupId]);

  useEffect(() => {
    const previewEmployeeIdSet = new Set(previewColumns.map(column => column.employeeId));
    const daysInMonth = getGraphDaysInMonth(previewYear, previewMonth);

    setPreviewSelectedCellKeys(currentSelection => {
      const nextSelection = currentSelection.filter(cellKey => {
        const { employeeId, dayOfMonth } = parseSelectedCellKey(cellKey);
        return previewEmployeeIdSet.has(employeeId) && dayOfMonth >= 1 && dayOfMonth <= daysInMonth;
      });

      return currentSelection.length === nextSelection.length &&
        currentSelection.every((cellKey, index) => cellKey === nextSelection[index])
        ? currentSelection
        : nextSelection;
    });
  }, [previewColumns, previewMonth, previewYear]);

  const syncStyleRecords = (nextStyles: GraphCellStyle[]) => {
    styleRecordsRef.current = nextStyles;
    setStyleRecords(nextStyles);
  };
  const createCurrentUndoSnapshot = (): GraphEditorUndoSnapshot => cloneGraphEditorUndoSnapshot({
    lockedCells,
    editIntent: editIntentRef.current,
    form,
    graphEmployeeRows,
    selectedSchedulePresetId,
    selectedEmployeeId,
    cellMap,
    manualColumns,
    pendingManualShiftPublishes,
    scheduleColumnOrder,
    styleRecords: styleRecordsRef.current,
    autoAvailabilityStyleSuppressions,
    syncedAvailabilityGroupId,
  });
  const captureUndoSnapshot = (coalesceKey: string | null = null) => {
    const capturedAt = Date.now();
    const lastEntry = undoHistoryRef.current.at(-1);

    if (
      coalesceKey !== null &&
      lastEntry?.coalesceKey === coalesceKey &&
      capturedAt - lastEntry.capturedAt <= GRAPH_UNDO_COALESCE_MS
    ) {
      lastEntry.capturedAt = capturedAt;
      return;
    }

    const nextHistory = [
      ...undoHistoryRef.current,
      { snapshot: createCurrentUndoSnapshot(), coalesceKey, capturedAt },
    ].slice(-GRAPH_UNDO_HISTORY_LIMIT);

    undoHistoryRef.current = nextHistory;
    setUndoDepth(nextHistory.length);
  };
  const selectedLockCells = [...new Set(selectedCellKeys)].filter(key => /^[1-9]\d*:[1-9]\d?$/.test(key))
    .map(parseSelectedCellKey).filter(({ employeeId, dayOfMonth }) =>
    rosterIds.has(employeeId) && Number.isInteger(dayOfMonth) && dayOfMonth >= 1 &&
    dayOfMonth <= getGraphDaysInMonth(Number(form.year), Number(form.month)));
  const unlockSelection = selectedLockCells.length > 0 && selectedLockCells.every(cell =>
    lockedCellKeys.has(getGraphCellKey(cell.employeeId, cell.dayOfMonth)));
  const handleToggleCellLocks = () => {
    if (!canEdit || isSaving || generateMutation.isPending || activeApprovalReadback || !selectedLockCells.length) return;
    // The slot/lock batch is written before cell colors. Never strand a color write behind a new lock.
    const baseline = graphId === null ? null : baselineComparisonByIdRef.current[graphId];
    if (!unlockSelection) {
      const selected = new Set(selectedLockCells.map(cell => getGraphCellKey(cell.employeeId, cell.dayOfMonth)));
      if (diffGraphColors(baseline?.styles ?? [], styleRecordsRef.current).some(change =>
          selected.has(getGraphCellKey(change.employeeId, change.dayOfMonth)))) {
        setSubmitError(t("Save color changes before locking these cells."));
        return;
      }
    }
    captureUndoSnapshot();
    const keys = new Map(lockedCells.map(cell => [getGraphCellKey(cell.employeeId, cell.dayOfMonth), cell]));
    selectedLockCells.forEach(cell => {
      const key = getGraphCellKey(cell.employeeId, cell.dayOfMonth);
      if (unlockSelection) keys.delete(key);
      else keys.set(key, cell);
    });
    setLockedCells([...keys.values()]);
    setSubmitError(undefined);
  };
  const handleUndo = () => {
    const nextHistory = [...undoHistoryRef.current];
    const entry = nextHistory.pop();
    if (!entry) {
      return;
    }

    const snapshot = cloneGraphEditorUndoSnapshot(entry.snapshot);
    const previousStyles = buildStyleRecordByKey(styleRecordsRef.current);
    const restoredStyles = buildStyleRecordByKey(snapshot.styleRecords);
    const conflictingStyles = [...new Set([...previousStyles.keys(), ...restoredStyles.keys()])].filter(key =>
      isCellStyleProtected(key) && stableSerialize(previousStyles.get(key)) !== stableSerialize(restoredStyles.get(key)));
    if (conflictingStyles.some(isStyleLocked)) {
      setSubmitError(t("Unlock the affected schedule cells first."));
      return;
    }
    if (protectedCorrectionValues.size > 0 && (
      snapshot.form.year !== form.year || snapshot.form.month !== form.month || snapshot.form.shopId !== form.shopId ||
      [...protectedEmployees].some(id => !snapshot.graphEmployeeRows.some(row => row.employeeId === id)) ||
      [...protectedCorrectionValues.keys()].some(key => snapshot.cellMap[key] !== cellMap[key]) || conflictingStyles.length > 0
    )) {
      pendingCorrectionMessage();
      return;
    }
    if ([...lockedCellKeys].some(key =>
      normalizeGraphCellValue(snapshot.cellMap[key] ?? GRAPH_EMPTY_MARK) !==
        normalizeGraphCellValue(cellMap[key] ?? GRAPH_EMPTY_MARK))) {
      setSubmitError(t("Unlock the affected schedule cells first."));
      return;
    }
    setLockedCells(snapshot.lockedCells);
    editIntentRef.current = snapshot.editIntent;
    undoHistoryRef.current = nextHistory;
    setUndoDepth(nextHistory.length);
    setForm(snapshot.form);
    setGraphEmployeeRows(snapshot.graphEmployeeRows);
    setSelectedSchedulePresetId(snapshot.selectedSchedulePresetId);
    setSelectedEmployeeId(snapshot.selectedEmployeeId);
    setCellMap(snapshot.cellMap);
    setManualColumns(snapshot.manualColumns);
    setPendingManualShiftPublishes(snapshot.pendingManualShiftPublishes);
    setScheduleColumnOrder(snapshot.scheduleColumnOrder);
    syncStyleRecords(snapshot.styleRecords);
    setAutoAvailabilityStyleSuppressions(snapshot.autoAvailabilityStyleSuppressions);
    setSyncedAvailabilityGroupId(snapshot.syncedAvailabilityGroupId);
    setFormErrors({});
    setCellErrors({});
    setSubmitError(undefined);
    setManualShiftPublishError(null);
  };
  const createCurrentGraphDraft = () => {
    if (graphId === null || !hasActiveDraft) {
      return null;
    }

    return cloneGraphEditorSessionDraft({
      graphId,
      editIntent: editIntentRef.current,
      form,
      graphEmployeeRows,
      selectedSchedulePresetId,
      selectedEmployeeId,
      cellMap,
      manualColumns,
      pendingManualShiftPublishes,
      scheduleColumnOrder,
      selectedCellKeys,
      lockedCells,
      styleRecords: styleRecordsRef.current,
      autoAvailabilityStyleSuppressions,
      fillColor,
      textColor,
      syncedAvailabilityGroupId,
      previewAvailabilitySelection,
    });
  };
  const storeCurrentGraphDraft = () => {
    const nextDraft = createCurrentGraphDraft();
    if (!nextDraft) {
      return null;
    }

    sessionDraftsRef.current[nextDraft.graphId] = nextDraft;
    return nextDraft;
  };
  const updateBindRows = (nextRows: EditableAvailabilityBind[]) => {
    setHasLocalBindChanges(true);
    setBindRows(nextRows);
  };

  const replaceBindRow = (clientId: string, updater: (row: EditableAvailabilityBind) => EditableAvailabilityBind) => {
    setHasLocalBindChanges(true);
    setBindRows(currentRows => currentRows.map(row => (row.clientId === clientId ? updater(row) : row)));
  };

  const removeBindRowLocally = (clientId: string) => {
    const currentIndex = bindRows.findIndex(bind => bind.clientId === clientId);
    const nextRows = bindRows.filter(bind => bind.clientId !== clientId);

    updateBindRows(nextRows);

    if (selectedBindClientId !== clientId) {
      return;
    }

    const nextSelectedBind = nextRows[currentIndex] ?? nextRows[currentIndex - 1] ?? nextRows[0] ?? null;
    setSelectedBindClientId(nextSelectedBind?.clientId ?? null);
  };

  const setFieldValue = <K extends keyof ContainerGraphFormState>(field: K) => (value: ContainerGraphFormState[K]) => {
    if (!Object.is(form[field], value)) {
      if ((lockedCells.length || graphQuery.data?.lockedCells?.length) &&
          (field === "year" || field === "month" || field === "shopId")) {
        setSubmitError(t("Unlock the affected schedule cells first."));
        return;
      }
      if (protectedCorrectionValues.size && (field === "year" || field === "month" || field === "shopId")) {
        pendingCorrectionMessage();
        return;
      }
      captureUndoSnapshot(`field:${String(field)}`);
    }

    setForm(current => ({ ...current, [field]: value }));
    setSubmitError(undefined);

    if (PRESET_MANAGED_FIELDS.has(field)) {
      setSelectedSchedulePresetId(null);
    }

    if (field === "availabilityGroupId" && !Object.is(form[field], value)) {
      setSyncedAvailabilityGroupId(null);
      setPreviewAvailabilitySelection(FOLLOW_SCHEDULE_DETAILS_PREVIEW);
    }

    setFormErrors(currentErrors => {
      if (!currentErrors[field]) {
        return currentErrors;
      }

      const nextErrors = { ...currentErrors };
      delete nextErrors[field];
      return nextErrors;
    });
  };

  const handleApplySchedulePreset = (presetId: number) => {
    const preset = schedulePresetsQuery.data?.find(item => item.id === presetId);
    if (!preset) {
      setSubmitError(t("Could not find the selected preset."));
      return;
    }

    if ((lockedCells.length || graphQuery.data?.lockedCells?.length) &&
        (String(preset.year) !== form.year || String(preset.month) !== form.month || String(preset.shopId) !== form.shopId)) {
      setSubmitError(t("Unlock the affected schedule cells first."));
      return;
    }
    if (protectedCorrectionValues.size && (String(preset.year) !== form.year ||
      String(preset.month) !== form.month || String(preset.shopId) !== form.shopId)) {
      pendingCorrectionMessage();
      return;
    }

    captureUndoSnapshot();
    setForm(current => ({
      ...current,
      name: preset.scheduleName,
      shopId: String(preset.shopId),
      year: String(preset.year),
      month: String(preset.month),
      peoplePerShift: String(preset.peoplePerShift),
      shift1Time: preset.shift1Time,
      shift2Time: preset.shift2Time,
      maxHoursPerEmpMonth: String(preset.maxHoursPerEmpMonth),
      maxConsecutiveDays: String(preset.maxConsecutiveDays),
      maxConsecutiveFull: String(preset.maxConsecutiveFull),
      maxFullPerMonth: String(preset.maxFullPerMonth),
    }));
    setFormErrors({});
    setCellErrors({});
    setSubmitError(undefined);
    setSelectedSchedulePresetId(preset.id);
  };

  const handleCreateSchedulePreset = async (payload: SaveSchedulePresetDto) => {
    if (!containerId) {
      throw new Error(t("Container is missing."));
    }

    const createdPreset = await runMutation(createSchedulePresetMutation.mutate, {
      containerId,
      payload,
    });

    setSelectedSchedulePresetId(createdPreset.id);
  };

  const handleAddEmployee = () => {
    setSubmitError(undefined);

    if (!selectedEmployeeId) {
      setSubmitError(t("Select an employee first."));
      return;
    }

    if (graphEmployeeRows.some(row => row.employeeId === selectedEmployeeId)) {
      setSubmitError(t("This employee is already added."));
      return;
    }

    captureUndoSnapshot();
    setGraphEmployeeRows(current => [...current, { id: null, employeeId: selectedEmployeeId, minHoursMonth: "", isPriority: false }]);
    setScheduleColumnOrder(current => [...current, selectedEmployeeId]);
    setSelectedEmployeeId(null);
  };

  const handleRemoveEmployeeConfirm = () => {
    if (employeeRemoveTargetId === null) {
      return;
    }

    const employeeId = employeeRemoveTargetId;
    if (lockedCells.some(cell => cell.employeeId === employeeId)) {
      setEmployeeRemoveTargetId(null);
      setSubmitError(t("Unlock the affected schedule cells first."));
      return;
    }
    if (protectedEmployees.has(employeeId)) {
      setEmployeeRemoveTargetId(null);
      pendingCorrectionMessage();
      return;
    }
    captureUndoSnapshot();
    editIntentRef.current = { ...editIntentRef.current, removedEmployees: new Set([...editIntentRef.current.removedEmployees, employeeId]) };
    setGraphEmployeeRows(current => current.filter(row => row.employeeId !== employeeId));
    setScheduleColumnOrder(current => current.filter(columnId => columnId !== employeeId));
    setCellMap(current => {
      const next = { ...current };
      Object.keys(next).forEach(key => {
        if (key.startsWith(`${employeeId}:`)) {
          delete next[key];
        }
      });
      return next;
    });
    setSelectedCellKeys(currentSelection => currentSelection.filter(cellKey => !cellKey.startsWith(`${employeeId}:`)));
    setEmployeeRemoveTargetId(null);
  };
  const handleColumnMove = (columnId: number, targetColumnId: number) => {
    if (manualColumns.some(column => column.source === "generated-unfilled" &&
      (-column.columnId === columnId || -column.columnId === targetColumnId))) return;
    const currentColumnOrder = sanitizeScheduleColumnOrder(scheduleColumnOrder, graphEmployeeRows, manualColumns);
    const nextColumnOrder = moveScheduleColumnOrder(currentColumnOrder, columnId, targetColumnId);

    if (arraysEqual(currentColumnOrder, nextColumnOrder)) {
      return;
    }

    captureUndoSnapshot();
    setScheduleColumnOrder(nextColumnOrder);
    setGraphEmployeeRows(currentRows => sortGraphEmployeeRowsByColumnOrder(currentRows, nextColumnOrder));
    setManualColumns(currentColumns => sortManualColumnsByColumnOrder(currentColumns, nextColumnOrder));
    setSubmitError(undefined);
  };

  const handleValidate = ({ requireAvailabilityGroup = false }: { requireAvailabilityGroup?: boolean } = {}) => {
    setValidationSignal(current => current + 1);
    const nextFormErrors = buildGraphFormErrors(form, shopIdSet, availabilityGroupIdSet);
    const nextCellErrors = draftSlots.errors;

    if (requireAvailabilityGroup && !form.availabilityGroupId) {
      nextFormErrors.availabilityGroupId = t(GENERATE_AVAILABILITY_GROUP_REQUIRED_MESSAGE);
    }

    setFormErrors(nextFormErrors);
    setCellErrors(nextCellErrors);

    if (graphEmployeeRows.length === 0) {
      setSubmitError(t("Add at least one employee to this schedule."));
      return false;
    }

    if (Object.keys(nextFormErrors).length > 0 || Object.keys(nextCellErrors).length > 0) {
      const shouldShowAvailabilityMessage =
        requireAvailabilityGroup &&
        nextFormErrors.availabilityGroupId === GENERATE_AVAILABILITY_GROUP_REQUIRED_MESSAGE &&
        Object.keys(nextFormErrors).length === 1 &&
        Object.keys(nextCellErrors).length === 0;

      setSubmitError(
        shouldShowAvailabilityMessage
          ? t(GENERATE_AVAILABILITY_GROUP_REQUIRED_MESSAGE)
          : t("Check highlighted fields before continuing."),
      );
      return false;
    }

    return true;
  };

  const setSaveOutcome = (_id: number, outcome: GraphSaveOutcome) => {
    if (outcome.status === "conflict" || outcome.status === "unknown") {
      saveIssueRef.current = outcome.message ?? t("Other saved changes were detected. Your edits are still here. Automatic merge is unavailable.");
      setSaveIssue(saveIssueRef.current);
    }
  };

  const selectGraphTab = (id: number) => {
    if (!containerId || id === graphId || saveInFlightRef.current) return;
    storeCurrentGraphDraft();

    runWithoutPrompt(() => navigate(`/container/${containerId}/graphs/${id}/edit${buildGraphSessionSearch(openGraphIds)}`));
  };

  const setConfirmedGraph = (state: PersistedGraphState) => {
    const id = state.graph.id;
    const confirmedDraft = createPersistedGraphDraft(state, employeesById);
    captureGraphBaseline(state, confirmedDraft);
    sessionDraftsRef.current[id] = confirmedDraft;
    if (id === graphId) applyGraphDraft(confirmedDraft);

    queryClient.setQueryData(queryKeys.containers.graphById(state.graph.containerId, id), state.graph);
    queryClient.setQueryData(queryKeys.containers.graphEmployees(state.graph.containerId, id), state.employees);
    queryClient.setQueryData(queryKeys.containers.graphSlots(state.graph.containerId, id), state.slots);
    queryClient.setQueryData(queryKeys.containers.graphCellStyles(state.graph.containerId, id), state.styles);
    const listKey = queryKeys.containers.graphs(state.graph.containerId);
    const graphList = queryClient.getQueryState<PersistedGraphState["graph"][]>(listKey).data;
    if (graphList) queryClient.setQueryData(listKey, graphList.map(item => item.id === id ? state.graph : item));
  };

  const confirmGraphSave = (state: PersistedGraphState, versionCommitted: boolean) => {
    const id = state.graph.id;
    delete saveGuardByIdRef.current[id];
    delete pendingReadbackByIdRef.current[id];
    delete pendingVersionRejectionByIdRef.current[id];
    setConfirmedGraph(state);
    if (versionCommitted) {
      const correctionsKey = queryKeys.shiftSwaps.graphCorrections(state.graph.containerId, id);
      const cachedCorrections = queryClient.getQueryState<ShiftCorrectionRequest[]>(correctionsKey)?.data;
      if (cachedCorrections?.length) {
        const savedLocks = new Set(state.graph.lockedCells?.map(cell => getGraphCellKey(cell.employeeId, cell.dayOfMonth)));
        const currentValues = { ...buildGraphCellMap(state.slots), ...rehydrateGraphNoteTextCells(parseGraphNoteContent(state.graph.note).textCells) };
        queryClient.setQueryData(correctionsKey, cachedCorrections.map(request => {
          const key = getGraphCellKey(request.employeeId, request.dayOfMonth);
          const retained = request.activeGraphCellValue != null && request.year === state.graph.year && request.month === state.graph.month &&
            normalizeGraphSwapCellValue(currentValues[key] ?? GRAPH_EMPTY_MARK) === normalizeGraphSwapCellValue(request.activeGraphCellValue);
          return { ...request, isCellLocked: savedLocks.has(key), activeGraphCellValue: retained ? request.activeGraphCellValue : undefined };
        }));
        void queryClient.invalidateQueries({ queryKey: correctionsKey });
      }
      const logKey = queryKeys.shiftSwaps.graphLog(state.graph.containerId, id);
      const currentLog = queryClient.getQueryState<ShiftSwap[]>(logKey).data;
      if (currentLog?.some(swap => swap.activeGraphCells?.length)) {
        const values = { ...buildGraphCellMap(state.slots), ...rehydrateGraphNoteTextCells(parseGraphNoteContent(state.graph.note).textCells) };
        const updatedLog = currentLog.map(swap => {
          const cells = swap.activeGraphCells;
          if (!cells?.length) return swap;
          const validCells = cells.filter(cell => cell.year === state.graph.year && cell.month === state.graph.month &&
            normalizeGraphSwapCellValue(values[getGraphCellKey(cell.employeeId, cell.dayOfMonth)] ?? GRAPH_EMPTY_MARK) ===
              normalizeGraphSwapCellValue(cell.value));
          return validCells.length === cells.length ? swap : { ...swap, activeGraphCells: validCells };
        });
        if (updatedLog.some((swap, index) => swap !== currentLog[index])) queryClient.setQueryData(logKey, updatedLog);
      }
    }
    diagnoseGraphSave(id, "content-verified", { versionCommitted });

    setSaveOutcome(id, { status: "saved", contentPersisted: true, versionCommitted });
  };

  const startEditorReads = (operation: "save" | "review" = "review") => {
    editorReadAbortRef.current?.abort();
    const controller = new AbortController();
    editorReadAbortRef.current = controller;
    saveInFlightRef.current = true;
    setSessionOperation(operation);
    return controller;
  };

  const finishEditorReads = (controller: AbortController) => {
    if (editorReadAbortRef.current !== controller) return;
    editorReadAbortRef.current = null;
    saveInFlightRef.current = false;
    setSessionOperation(null);
  };

  const correctionCellLocked = (request: ShiftCorrectionRequest) =>
    lockedCellKeys.has(getGraphCellKey(request.employeeId, request.dayOfMonth)) ||
    Boolean(baselinePersistedByIdRef.current[request.scheduleId]?.graph.lockedCells?.some(
      cell => cell.employeeId === request.employeeId && cell.dayOfMonth === request.dayOfMonth));

  const startCorrectionDecision = (decision: "approve" | "reject") => {
    if (!correctionReview || !canEdit || !editLockTargets.some(target =>
      target.containerId === correctionReview.request.containerId && target.graphId === correctionReview.request.scheduleId &&
      target.graphId === graphId) || saveInFlightRef.current || generateMutation.isPending || activeApprovalReadback ||
      correctionCellLocked(correctionReview.request) ||
      (decision === "approve" && hasUnsavedCorrectionChanges)) return false;

    reviewOperationRef.current = startEditorReads("review");
    if (decision === "approve") setApprovalReadback(correctionReview.request);
    return true;
  };

  const finishCorrectionDecision = () => {
    const controller = reviewOperationRef.current;
    if (!controller) return;
    reviewOperationRef.current = null;
    finishEditorReads(controller);
  };

  const refreshApprovedCorrection = async (request: ShiftCorrectionRequest) => {
    const signal = reviewOperationRef.current?.signal;
    const pacer = createGraphSavePacer();
    const state = await readPersistedGraph(request.containerId, request.scheduleId, signal,
      (send, requestSignal) => pacer.run(send, requestSignal));
    signal?.throwIfAborted();
    const local = hasCurrentCorrectionChanges ? createCurrentGraphDraft() : null;
    const baseline = baselinePersistedByIdRef.current[request.scheduleId];
    if (local && baseline) {
      const isAffected = (row: { dayOfMonth: number; employeeId?: number | null }) =>
        row.employeeId === request.employeeId && row.dayOfMonth === request.dayOfMonth;
      const expected = {
        ...baseline,
        slots: [...baseline.slots.filter(row => !isAffected(row)), ...state.slots.filter(isAffected)],
        styles: [...baseline.styles.filter(row => !isAffected(row)), ...state.styles.filter(isAffected)],
      };
      const withoutCorrectedText = (note: string | null | undefined) => {
        const parsed = parseGraphNoteContent(note);
        return { ...parsed, textCells: parsed.textCells.filter(row => !isAffected(row)) };
      };
      if (stableSerialize(withoutCorrectedText(expected.graph.note)) !== stableSerialize(withoutCorrectedText(state.graph.note)) ||
          graphSaveMismatch({ ...expected, graph: { ...expected.graph, note: state.graph.note } }, state)) {
        setApprovalReadback(null);
        setSubmitError(t("Other saved changes were detected. Your edits are still here. Automatic merge is unavailable."));
        return;
      }
      const updated = createPersistedGraphDraft(state, employeesById);
      const key = getGraphCellKey(request.employeeId, request.dayOfMonth);
      const cellMap = { ...local.cellMap };
      if (updated.cellMap[key] === undefined) delete cellMap[key];
      else cellMap[key] = updated.cellMap[key];
      const rebased = {
        ...local,
        cellMap,
        styleRecords: [...local.styleRecords.filter(row => !isAffected(row)), ...updated.styleRecords.filter(isAffected)],
      };
      correctionDraftConflictsRef.current.get(local.graphId)?.delete(key);
      setConfirmedGraph(state);
      sessionDraftsRef.current[local.graphId] = rebased;
      applyGraphDraft(rebased);
    } else {
      setConfirmedGraph(state);
    }
    setApprovalReadback(null);
  };

  const recoverCorrectionReadback = async () => {
    if (!activeApprovalReadback || !canEdit || saveInFlightRef.current || hasUnsavedCorrectionChanges) return;
    const controller = startEditorReads("review");
    reviewOperationRef.current = controller;
    try {
      await refreshApprovedCorrection(activeApprovalReadback);
    } catch {
      setSubmitError(t("The current schedule could not be read. Your edits are still here."));
    } finally {
      finishCorrectionDecision();
    }
  };

  useEffect(() => {
    if (!activeApprovalReadback || sessionOperation !== null || correctionsQuery.isFetching || correctionsQuery.isError) return;
    const status = correctionsQuery.data?.find(request => request.id === activeApprovalReadback.id)?.status;
    if (status === "pending" || status === "rejected" || status === "cancelled") setApprovalReadback(null);
  }, [activeApprovalReadback, correctionsQuery.data, correctionsQuery.isError, correctionsQuery.isFetching, sessionOperation]);

  const preflightGraph = async (draft: GraphEditorSessionDraft, signal: AbortSignal, runSaveRequest: RunGraphSaveRequest): Promise<PreflightedGraph | null> => {
    if (!containerId) return null;
    const id = draft.graphId;
    const baseline = baselinePersistedByIdRef.current[id];
    const comparison = baselineComparisonByIdRef.current[id];
    const current = compareGraphDraft(draft);
    const correctionConflicts = correctionDraftConflictsRef.current.get(id);
    if (correctionConflicts?.size) {
      const baselineValues = buildGraphCellMap(baseline.slots);
      const previousStyles = buildStyleRecordByKey(comparison.styles);
      const currentStyles = buildStyleRecordByKey(current.styles);
      if ([...correctionConflicts].some(key =>
        normalizeGraphCellValue(draft.cellMap[key] ?? GRAPH_EMPTY_MARK) !==
          normalizeGraphCellValue(baselineValues[key] ?? GRAPH_EMPTY_MARK) ||
        stableSerialize(previousStyles.get(key)) !== stableSerialize(currentStyles.get(key)))) {
        setSaveOutcome(id, { status: "conflict", message: t("Other saved changes were detected. Your edits are still here. Automatic merge is unavailable.") });
        return null;
      }
    }
    try {
      const remote = await readPersistedGraph(containerId, id, signal, runSaveRequest);
      const checkpoint = saveGuardByIdRef.current[id]?.checkpoint;
      const changedAfterPartialWrite = checkpoint?.kind === "workspace" &&
        classifyGraphDraftChange(compareGraphDraft(createPersistedGraphDraft(remote, employeesById)), current) === "workspace";
      if (classifyGraphDraftChange(comparison, current) === "workspace" || changedAfterPartialWrite) {
        if (fingerprintPersistedGraph(baseline) !== fingerprintPersistedGraph(remote) &&
            !(checkpoint?.safeToResume && !saveGuardByIdRef.current[id]?.manualPublicationAttempted &&
              canResumeWorkspace(checkpoint.before, checkpoint.expected, remote))) {
          diagnoseGraphSave(id, "preflight-conflict", { mismatch: graphSaveMismatch(baseline, remote) });
          setSaveOutcome(id, { status: "conflict", message: t("Other saved changes were detected. Your edits are still here. Automatic merge is unavailable.") });
          return null;
        }
        return { draft, remote, change: { kind: "workspace" } };
      }
      const remoteStyles = persistedGraphStyles(remote);
      const { merged, conflicts } = mergeGraphColorStyles(comparison.styles, current.styles, remoteStyles);
      if (conflicts.length) {
        setSaveOutcome(id, { status: "conflict", conflicts });
        return null;
      }
      return { draft, remote, change: { kind: "style-only", merged, colors: diffGraphColors(comparison.styles, current.styles) } };
    } catch (error) {
      if (isRequestCanceledError(error) || signal.aborted) throw error;
      setSaveOutcome(id, { status: "unknown", message: error instanceof ApiError && error.status === 429 ? error.message
        : t("The current schedule could not be read. Your edits are still here.") });
      return null;
    }
  };

  const reconcileGraphSave = async (draft: GraphEditorSessionDraft, signal: AbortSignal, runSaveRequest: RunGraphSaveRequest, markWrite: () => void) => {
    const writeRequest: RunGraphSaveRequest = (send, requestSignal) => runSaveRequest(() => { markWrite(); return send(); }, requestSignal);
    const id = draft.graphId;
    const guard = saveGuardByIdRef.current[id];
    if (!guard?.checkpoint || !containerId) return draft;
    const checkpoint = guard.checkpoint;
    let remote = await readPersistedGraph(containerId, id, signal, runSaveRequest);
    const versions = await readGraphVersions(containerId, id, signal, runSaveRequest);
    const pendingReadback = pendingReadbackByIdRef.current[id];
    let complete = pendingReadback ? (await pendingReadback.verify(remote, signal, runSaveRequest)).complete :
      (await checkpoint.verify(remote, signal, runSaveRequest)).complete;
    if (!complete && guard.manualPublicationAttempted && checkpoint.rateLimited &&
        !checkpoint.versionAttempted && checkpoint.resumeManual) {
      await checkpoint.resumeManual(remote, signal, runSaveRequest, writeRequest);
      remote = await readPersistedGraph(containerId, id, signal, runSaveRequest);
      complete = (await checkpoint.verify(remote, signal, runSaveRequest)).complete;
    }
    if (!checkpoint.versionCommitted && checkpoint.versionAttempted) {
      const rejection = pendingVersionRejectionByIdRef.current[id];
      if (!rejection || !sameGraphVersionTree(rejection.baseline, versions)) {
        throw new Error(t("The previous save could not be verified. Your edits are still here."));
      }
    } else if (!checkpoint.versionCommitted && checkpoint.versionBaseline &&
        !sameGraphVersionTree(checkpoint.versionBaseline, versions)) {
      throw new Error(t("Other saved changes were detected. Your edits are still here. Automatic merge is unavailable."));
    }
    if (complete) {
      if (!checkpoint.versionCommitted && buildGraphDraftSnapshot(draft) !== buildGraphDraftSnapshot(checkpoint.draft)) {
        if (guard.manualPublicationAttempted) throw new Error(t("The previous save could not be verified. Your edits are still here."));
        guard.blockedBy = undefined;
        checkpoint.safeToResume = true;
        return draft;
      }
      if (!checkpoint.versionCommitted) {
        signal.throwIfAborted();
        guard.blockedBy = "version-commit";
        checkpoint.versionAttempted = true;
        delete pendingVersionRejectionByIdRef.current[id];
        // Record a definite rejection before returning; an unknown POST response is never replayed.
        try {
          const tree = await writeRequest(() => containersApi.commitGraphVersion(containerId, id));
          queryClient.setQueryData(queryKeys.containers.graphVersions(containerId, id), tree);
          checkpoint.versionCommitted = true;
          delete pendingVersionRejectionByIdRef.current[id];
        } catch (error) {
          if (error instanceof ApiError && error.status === 429 && checkpoint.versionBaseline) {
            pendingVersionRejectionByIdRef.current[id] = { baseline: checkpoint.versionBaseline, workspace: true };
          } else delete pendingVersionRejectionByIdRef.current[id];
          throw error;
        }
      }
      const confirmed = await readPersistedGraph(containerId, id, signal, runSaveRequest);
      if (!(await checkpoint.verify(confirmed, signal, runSaveRequest)).complete) throw new Error(t("The previous save could not be verified. Your edits are still here."));
      confirmGraphSave(confirmed, true);
      if (buildGraphDraftSnapshot(draft) === buildGraphDraftSnapshot(checkpoint.draft)) return null;
      const completedPublishes = new Set(checkpoint.draft.pendingManualShiftPublishes.map(row => row.clientId));
      const remaining = { ...draft,
        editIntent: draft.editIntent.generationReceipt === checkpoint.draft.editIntent.generationReceipt
          ? { ...draft.editIntent, generationReceipt: undefined } : draft.editIntent,
        graphEmployeeRows: draft.graphEmployeeRows.map(row => ({ ...row, id: confirmed.employees.find(employee => employee.employeeId === row.employeeId)?.id ?? null })),
        pendingManualShiftPublishes: draft.pendingManualShiftPublishes.filter(row => !completedPublishes.has(row.clientId)),
      };
      sessionDraftsRef.current[id] = remaining;
      if (id === graphId) applyGraphDraft(remaining);
      return remaining;
    }
    if (guard.manualPublicationAttempted || !checkpoint.safeToResume ||
        !canResumeWorkspace(checkpoint.before, checkpoint.expected, remote)) {
      throw new Error(t("The previous save could not be verified. Your edits are still here."));
    }
    guard.blockedBy = undefined;
    return draft;
  };

  const saveGraphDraft = async (containerId: number, { draft, remote, change }: PreflightedGraph, signal: AbortSignal, runSaveRequest: RunGraphSaveRequest, markWrite: () => void) => {
    let writeIssued = false;
    const writeRequest: RunGraphSaveRequest = (send, requestSignal) => runSaveRequest(() => {
      writeIssued = true;
      markWrite();
      return send();
    }, requestSignal);
    const id = draft.graphId;
    const guard = saveGuardByIdRef.current[id] ??= {};
    const previousOfferIds = new Set<number>();
    const responseOfferIds: number[] = [];
    let versionBaseline: GraphVersionTreeDto | undefined;
    let versionCommitted = false;
    let versionRequired = false;
    let writeFailed = false;
    let writeError: unknown;
    let knownVersionRejection = false;
    let batchWithoutEarlierWrites = false;
    const priorStyleVersion = guard.needsStyleVersion;
    let expected = remote;
    let styleNote = remote.graph.note ?? null;

    const verifyReadback = async (readback: PersistedGraphState, readSignal: AbortSignal, readRequest: RunGraphSaveRequest) => {
      if (change.kind === "style-only") {
        const matches = matchGraphColors(change.colors, persistedGraphStyles(readback));
        return { complete: matches === change.colors.length, partial: matches > 0 };
      }
      const pending = draft.pendingManualShiftPublishes;
      const publicationSlots = pending.length && guard.manualPublicationAttempted
        ? matchPublishedShifts(readback, pending, await readGraphOffers(containerId, id, readSignal, readRequest), previousOfferIds, responseOfferIds)
        : new Set<number>();
      const readbackWorkspace = { ...readback, slots: readback.slots.filter(slot => !publicationSlots.has(slot.id)) };
      if (import.meta.env.DEV) {
        const mismatch = graphSaveMismatch(expected, readbackWorkspace);
        if (mismatch) diagnoseGraphSave(id, "semantic-mismatch", { versionCommitted: guard.checkpoint?.versionCommitted,
          mismatch, baseline: graphSaveMismatch(expected, remote) });
      }
      return {
        complete: publicationSlots.size === pending.length &&
          fingerprintPersistedGraph(readbackWorkspace) === fingerprintPersistedGraph(expected),
        partial: publicationSlots.size > 0 || hasPersistedWorkspaceChanges(remote, expected, readbackWorkspace),
      };
    };

    const prepareCheckpoint = () => {
      guard.checkpoint = {
        kind: change.kind,
        draft: cloneGraphEditorSessionDraft(draft), before: structuredClone(remote), expected,
        versionBaseline, versionCommitted: false, versionAttempted: false, safeToResume: false,
        verify: verifyReadback,
        resumeManual: async (state, readSignal, request, write) => {
          const pending = draft.pendingManualShiftPublishes;
          const offers = await readGraphOffers(containerId, id, readSignal, request);
          const appliedSlots = matchPublishedShifts(state, pending, offers, previousOfferIds, responseOfferIds);
          if (fingerprintPersistedGraph({ ...state, slots: state.slots.filter(slot => !appliedSlots.has(slot.id)) }) !==
              fingerprintPersistedGraph(expected)) throw new Error(t("The previous save could not be verified. Your edits are still here."));
          for (const [index, shift] of pending.entries()) {
            const matches = matchPublishedShifts(state, [shift], offers, previousOfferIds,
              responseOfferIds[index] === undefined ? [] : [responseOfferIds[index]]);
            if (matches.size === 1) continue;
            if (offers.some(offer => !previousOfferIds.has(offer.id) && matchesManualPublication(offer, shift, id))) {
              throw new Error(t("The previous save could not be verified. Your edits are still here."));
            }
            if (guard.checkpoint) guard.checkpoint.rateLimited = false;
            const { manualColumnId, dayOfMonth, fromTime, toTime, targetEmployeeId, allowPartialAcceptance } = shift;
            try {
              const published = await write(() => runMutation(createManualShiftSwapMutation.mutate, {
                containerId, graphId: id, manualColumnId, dayOfMonth, fromTime, toTime,
                targetEmployeeId: targetEmployeeId ?? null, allowPartialAcceptance,
              }));
              responseOfferIds[index] = published.id;
            } catch (error) {
              if (guard.checkpoint) guard.checkpoint.rateLimited = error instanceof ApiError && error.status === 429;
              throw error;
            }
          }
        },
      };
    };

    try {
      if (change.kind === "style-only") {
        styleNote = buildStyleOnlyUpdatedNote(styleNote, change.merged);
        const apiStyles = normalizeApiStyleRecords(change.merged, id);
        const stylesChanged = stableSerialize(normalizeGraphStyles(apiStyles)) !== stableSerialize(normalizeGraphStyles(remote.styles));
        const noteChanged = styleNote !== (remote.graph.note ?? null);
        versionRequired = stylesChanged || noteChanged || Boolean(guard.needsStyleVersion);
        expected = { ...remote, graph: { ...remote.graph, note: styleNote }, styles: apiStyles };
        guard.checkpoint = undefined;
        if (versionRequired) {
          versionBaseline = await readGraphVersions(containerId, id, signal, runSaveRequest);
          guard.needsStyleVersion = true;
          prepareCheckpoint();

        }
        if (noteChanged) {
          await writeRequest(() => containersApi.updateGraph(containerId, id, { ...graphSaveFields(remote.graph), note: styleNote ?? undefined }));
        }
        signal.throwIfAborted();
        if (stylesChanged) {
          batchWithoutEarlierWrites = !noteChanged;
          await persistGraphStyleDraft({ containerId, graphId: id, styleRecords: apiStyles, existingStyles: remote.styles, runSaveRequest: writeRequest });
          batchWithoutEarlierWrites = false;
        }
      } else {
        const remoteStyles = persistedGraphStyles(remote);
        const baselineStyles = baselineComparisonByIdRef.current[id].styles;
        const draftStyles = filterGraphEditorStyles(draft.styleRecords, draft.graphEmployeeRows, draft.manualColumns,
          Number(draft.form.year), Number(draft.form.month));
        const { merged: workspaceStyles } = mergeGraphColorStyles(baselineStyles, draftStyles, remoteStyles);
        const payload = graphDraftPayload({ ...draft, styleRecords: workspaceStyles });
        const persistedDraft = createPersistedGraphDraft(remote, employeesById);
        payload.note = payload.note === graphDraftPayload({ ...persistedDraft, styleRecords: remoteStyles }).note
          ? remote.graph.note ?? undefined : payload.note?.trim() || undefined;
        const employeeAssignments = sortGraphEmployeeRowsByColumnOrder(draft.graphEmployeeRows, draft.scheduleColumnOrder).map(row => ({
          id: row.id, employeeId: row.employeeId, minHoursMonth: row.minHoursMonth ? Number(row.minHoursMonth) : null,
          isPriority: row.isPriority,
        }));
        const slots = buildGraphWorkspaceSaveSlots({
          scheduleId: id, existingSlots: remote.slots, employeeIds: employeeAssignments.map(row => row.employeeId),
          year: payload.year, month: payload.month, cellMap: draft.cellMap,
        }, true, draft.lockedCells);
        if (Object.keys(slots.errors).length) throw new Error(Object.values(slots.errors)[0]);
        expected = {
          graph: { ...remote.graph, ...payload, lockedCells: draft.lockedCells },
          employees: employeeAssignments.map((row, displayOrder) => ({ ...row, id: row.id ?? 0, scheduleId: id, displayOrder })),
          slots: slots.slots,
          styles: normalizeApiStyleRecords(workspaceStyles, id),
        };
        const pending = draft.pendingManualShiftPublishes;
        versionRequired = Boolean(guard.needsStyleVersion) || pending.length > 0 || fingerprintPersistedGraph(expected) !== fingerprintPersistedGraph(remote);
        if (versionRequired) {
          versionBaseline = await readGraphVersions(containerId, id, signal, runSaveRequest);
          if (pending.length) {
            (await readGraphOffers(containerId, id, signal, runSaveRequest)).forEach(offer => previousOfferIds.add(offer.id));
          }
          guard.needsStyleVersion = true;
          prepareCheckpoint();
          guard.blockedBy = "workspace-write";

          await runMutation(saveWorkspaceMutation.mutate, {
            containerId, graphId: id, payload, employeeAssignments, cellMap: draft.cellMap, lockedCells: draft.lockedCells, signal, runSaveRequest: writeRequest,
            existingGraph: remote.graph, existingEmployees: remote.employees, existingSlots: remote.slots,
            verifySourceAssignments: true, generationReceipt: draft.editIntent.generationReceipt,
          });
          signal.throwIfAborted();
          batchWithoutEarlierWrites = fingerprintPersistedGraph({ ...expected, styles: remote.styles }) === fingerprintPersistedGraph(remote);
          await persistGraphStyleDraft({
            containerId, graphId: id, styleRecords: expected.styles, existingStyles: remote.styles, runSaveRequest: writeRequest,
          });
          batchWithoutEarlierWrites = false;
          signal.throwIfAborted();
          if (pending.length) {
            guard.manualPublicationAttempted = true;

          }
          for (const { manualColumnId, dayOfMonth, fromTime, toTime, targetEmployeeId, allowPartialAcceptance } of pending) {
            signal.throwIfAborted();
            const published = await writeRequest(() => runMutation(createManualShiftSwapMutation.mutate, {
              containerId, graphId: id, manualColumnId, dayOfMonth, fromTime, toTime,
              targetEmployeeId: targetEmployeeId ?? null, allowPartialAcceptance,
            }));
            responseOfferIds.push(published.id);
          }
        }
      }

      signal.throwIfAborted();
      if (versionRequired) {
        guard.blockedBy = "version-commit";
        if (guard.checkpoint) guard.checkpoint.versionAttempted = true;
        delete pendingVersionRejectionByIdRef.current[id];

        const version = await writeRequest(() => containersApi.commitGraphVersion(containerId, id));
        signal.throwIfAborted();
        versionCommitted = true;
        if (guard.checkpoint) guard.checkpoint.versionCommitted = true;
        queryClient.setQueryData(queryKeys.containers.graphVersions(containerId, id), version);
      }
    } catch (error) {
      diagnoseGraphSave(id, signal.aborted || isRequestCanceledError(error) ? "cancelled" :
        error instanceof ApiError && error.status === 429 ? "429" : "api-error");
      if (signal.aborted || isRequestCanceledError(error)) throw error;
      writeFailed = true;
      writeError = error;
      if (guard.checkpoint) {
        const employeeIds = (state: PersistedGraphState) => state.employees.map(row => row.employeeId).sort((a, b) => a - b);
        guard.checkpoint.safeToResume = change.kind === "style-only" ||
          (error instanceof ApiError && error.status >= 400 && error.status < 500) ||
          stableSerialize(employeeIds(remote)) === stableSerialize(employeeIds(expected));
        guard.checkpoint.rateLimited = writeIssued && error instanceof ApiError && error.status === 429;
      }
      if (guard.blockedBy === "version-commit" && versionBaseline) {
        if (error instanceof ApiError && error.status === 429) {
          pendingVersionRejectionByIdRef.current[id] = { baseline: versionBaseline, workspace: change.kind === "workspace" };
        }
        try {
          const currentVersions = await readGraphVersions(containerId, id, signal, runSaveRequest);
          queryClient.setQueryData(queryKeys.containers.graphVersions(containerId, id), currentVersions);
          // The tree alone does not prove that a lost commit response came from this request.
          knownVersionRejection = sameGraphVersionTree(currentVersions, versionBaseline) &&
            error instanceof ApiError && error.status >= 400 && error.status < 500;
        } catch (verificationError) {
          if (signal.aborted || isRequestCanceledError(verificationError)) throw verificationError;
        }
      }
    }

    if (!stopRequestedRef.current) setSavePhase("verifying");
    setSaveProgress(current => ({ ...current, stage: "verifying" }));
    let contentPersisted = false;
    let partialContent = false;
    let readback: PersistedGraphState | undefined;
    try {
      readback = await readPersistedGraph(containerId, id, signal, runSaveRequest);
      ({ complete: contentPersisted, partial: partialContent } = await verifyReadback(readback, signal, runSaveRequest));
      signal.throwIfAborted();
    } catch (error) {
      if (signal.aborted || isRequestCanceledError(error)) throw error;
      diagnoseGraphSave(id, "readback-failure");
      readback = undefined;
    }
    if (knownVersionRejection && readback) {
      guard.blockedBy = change.kind === "workspace" ? "workspace-write" : undefined;
    }

    if (readback && contentPersisted && (versionCommitted || (!versionRequired && !writeFailed))) {
      confirmGraphSave(readback, versionCommitted);
      return true;
    }
    if (versionCommitted) pendingReadbackByIdRef.current[id] = { snapshot: buildGraphDraftSnapshot(draft), verify: verifyReadback };

    const versionUncertain = guard.blockedBy === "version-commit" && !versionCommitted && !knownVersionRejection;
    const batchConflict = batchWithoutEarlierWrites && writeError instanceof ApiError && writeError.status === 409;
    if (batchConflict) {
      guard.blockedBy = undefined;
      guard.needsStyleVersion = priorStyleVersion;
    }
    const status = batchConflict ? "conflict" : !readback || versionUncertain || !(contentPersisted || partialContent) ? "unknown" : "partial";
    diagnoseGraphSave(id, status === "partial" ? "partial-write" : "unverified", { versionCommitted, contentPersisted });
    const message = writeError instanceof ApiError ? writeError.message
      : guard.blockedBy ? t("The previous save could not be verified. Your edits are still here.") : undefined;
    setSaveOutcome(id, { status, message, contentPersisted, versionCommitted });
    if (writeError instanceof ApiError) {
      if (writeError.status === 409 && !batchConflict) queryClient.invalidateQueries({ queryKey: queryKeys.urlop.all });
      if (id === graphId) setFormErrors(current => ({ ...current, ...applyGraphApiErrors(writeError.validationErrors) }));
    }

    reportSaveIssue(message ?? t("Could not save this schedule."));
    return false;
  };

  const handleGenerateValidate = (
    generationRows: Array<{ id: number | null; employeeId: number; minHoursMonth: string; isPriority: boolean }>,
  ) => {
    const nextFormErrors = buildGraphFormErrors(form, shopIdSet, availabilityGroupIdSet);

    if (!form.availabilityGroupId) {
      nextFormErrors.availabilityGroupId = t(GENERATE_AVAILABILITY_GROUP_REQUIRED_MESSAGE);
    }

    setFormErrors(nextFormErrors);

    if (generationRows.length === 0) {
      setSubmitError(t("No employees found for selected availability group."));
      return false;
    }

    if (Object.keys(nextFormErrors).length > 0) {
      const shouldShowAvailabilityMessage =
        nextFormErrors.availabilityGroupId === GENERATE_AVAILABILITY_GROUP_REQUIRED_MESSAGE &&
        Object.keys(nextFormErrors).length === 1;

      setSubmitError(
        shouldShowAvailabilityMessage
          ? t(GENERATE_AVAILABILITY_GROUP_REQUIRED_MESSAGE)
          : t("Check highlighted fields before continuing."),
      );
      return false;
    }

    return true;
  };

  const reportSaveIssue = (message: string) => {
    setSaveIssue(message);
    setSavePhase("failed");
  };

  const navigateAfterSave = () => {
    setSavePhase("idle");
    runWithoutPrompt(() => navigate(graphId !== null
      ? `/container/${containerId}/graphs/${graphId}${sessionSearch}`
      : `/container?openContainerId=${containerId}`));
  };

  const handleSave = async () => {
    if (!hasLoadedEditor || activeApprovalReadback || saveInFlightRef.current || generateMutation.isPending || hasLoadError || isLoading || isPolicyUnavailable) return;

    if (editLockMessage) {
      setSubmitError(editLockMessage);
      return;
    }

    if (!canEdit) {
      setSubmitError(t("Checking edit access. Please wait a moment."));
      return;
    }

    if (!containerId || isGraphSaveTrafficActive(queryClient, containerId) || (isCreate && !handleValidate())) {
      return;
    }

    setSubmitError(undefined);
    setSaveIssue(undefined);
    saveIssueRef.current = undefined;

    stopRequestedRef.current = false;
    const attemptedGraphIds: number[] = [];
    const markGraphWrite = (id: number) => { if (!attemptedGraphIds.includes(id)) attemptedGraphIds.push(id); };
    let finishTraffic: (() => Promise<void>) | undefined;
    const controller = startEditorReads("save");
    const { signal } = controller;
    const pacer = createGraphSavePacer();
    const runSaveRequest: RunGraphSaveRequest = (send, requestSignal = signal) => pacer.run(() => {
      signal.throwIfAborted();
      return send();
    }, requestSignal);
    try {

      if (isCreate) {
        setSavePhase("saving");
        setSaveProgress({ stage: "saving", dirtyTotal: 1, checkedCount: 1, verifiedCount: 0, currentGraphName: form.name });
        const result = await runMutation(saveWorkspaceMutation.mutate, {
          signal, runSaveRequest,
          containerId,
          graphId,
          generationReceipt: editIntentRef.current.generationReceipt,
          payload: toPayload(
            form,
            graphEmployeeRows,
            manualColumns,
            scheduleColumnOrder,
            styleRecordsRef.current,
            cellMap,
            autoAvailabilityStyleSuppressions,
          ),
          employeeAssignments: orderedGraphEmployeeRows.map(row => ({
            id: row.id,
            employeeId: row.employeeId,
            minHoursMonth: row.minHoursMonth ? Number(row.minHoursMonth) : null,
            isPriority: row.isPriority,
          })),
          cellMap,
          lockedCells,
          existingEmployees: graphEmployeesQuery.data ?? [],
          existingSlots: slotsQuery.data ?? [],
        });

        signal.throwIfAborted();
        await persistGraphStyleDraft({
          containerId,
          graphId: result.graphId,
          styleRecords: styleRecordsRef.current.filter(style => graphEmployeeRows.some(row => row.employeeId === style.employeeId)),
          existingStyles: [], runSaveRequest,
        });
        signal.throwIfAborted();
        await runSaveRequest(() => containersApi.commitGraphVersion(containerId, result.graphId));
        signal.throwIfAborted();
        await readPersistedGraph(containerId, result.graphId, signal, runSaveRequest);
        setSavePhase("idle");
        runWithoutPrompt(() => navigate(`/container/${containerId}/graphs/${result.graphId}`));
        return;
      }

      const currentDraft = createCurrentGraphDraft();
      const draftsToSave = new Map<number, GraphEditorSessionDraft>();

      Object.values(sessionDraftsRef.current).forEach(draft => {
        draftsToSave.set(draft.graphId, cloneGraphEditorSessionDraft(draft));
      });

      if (currentDraft) {
        draftsToSave.set(currentDraft.graphId, currentDraft);
      }

      if (graphId !== null && !draftsToSave.has(graphId)) {
        throw new Error(t("Current schedule draft is not ready yet."));
      }

      const dirty = [...new Set([...openGraphIds, ...draftsToSave.keys()])].flatMap(id => {
        const draft = draftsToSave.get(id);
        const baseline = baselineComparisonByIdRef.current[id];
        if (!draft) return [];
        const persisted = baselinePersistedByIdRef.current[id];
        const { availabilityGroupId, year, month } = draft.form;
        const employeeIds = draft.graphEmployeeRows.map(row => row.employeeId);
        const validatedCells = sanitizeGraphCellMap(draft.cellMap, employeeIds, Number(year), Number(month));
        const manualIds = new Set(draft.manualColumns.map(column => column.columnId));
        if (!baseline || !persisted || !isPersistedGraphFor(persisted, containerId, id) ||
          (availabilityGroupId && Number(availabilityGroupId) !== draft.syncedAvailabilityGroupId) ||
          employeeIds.length !== new Set(employeeIds).size ||
          Object.keys(validatedCells).length !== Object.keys(draft.cellMap).length ||
          draft.styleRecords.some(style => style.scheduleId !== id) ||
          draft.pendingManualShiftPublishes.some(publication => !manualIds.has(publication.manualColumnId))) {
          const message = t("Current schedule draft is not ready yet.");
          setSaveOutcome(id, { status: "pending", message });
          throw new Error(message);
        }
        const kind = classifyGraphDraftChange(baseline, compareGraphDraft(draft));
        if (kind === "workspace" && hasUnintendedGraphChanges(draft, persisted)) {
          const message = t("The current schedule could not be read. Your edits are still here.");
          setSaveOutcome(id, { status: "pending", message });
          throw new Error(message);
        }
        if (kind === "workspace" && Object.keys(validateGraphCellMap(draft.cellMap, employeeIds, Number(year), Number(month))).length) {
          if (id === graphId) handleValidate();
          throw new Error(t("Check highlighted fields before continuing."));
        }
        return kind === "unchanged" && !saveGuardByIdRef.current[id]?.needsStyleVersion && !saveGuardByIdRef.current[id]?.checkpoint ? [] : [{ draft, kind }];
      });
      if (!dirty.length) {
        navigateAfterSave();
        return;
      }

      const ready = dirty;
      setSavePhase("checking");
      setSaveProgress({ stage: "checking", dirtyTotal: dirty.length, checkedCount: 0, verifiedCount: 0 });
      beginGraphSaveTraffic(queryClient, containerId);
      let trafficFinished = false;
      finishTraffic = async () => {
        if (trafficFinished) return;
        trafficFinished = true;
        await finishGraphSaveTraffic(queryClient, containerId, attemptedGraphIds);
      };
      finishSaveTrafficRef.current = finishTraffic;
      const preflighted: Array<PreflightedGraph | null> = [];
      for (const { draft } of ready) {
        if (stopRequestedRef.current) { setSavePhase("idle"); return; }
        setSaveProgress(current => ({ ...current, currentGraphName: graphLabel(draft.graphId) }));
        if (saveGuardByIdRef.current[draft.graphId]?.checkpoint) activeWriteGraphRef.current = draft.graphId;
        const remaining = await reconcileGraphSave(draft, signal, runSaveRequest, () => markGraphWrite(draft.graphId));
        activeWriteGraphRef.current = null;
        if (remaining) preflighted.push(await preflightGraph(remaining, signal, runSaveRequest));
        setSaveProgress(current => ({ ...current, checkedCount: current.checkedCount + 1,
          verifiedCount: current.verifiedCount + (remaining ? 0 : 1) }));
        if (stopRequestedRef.current) { setSavePhase("idle"); return; }
      }
      if (preflighted.some(plan => !plan)) {
        reportSaveIssue(saveIssueRef.current ?? t("Could not save this schedule."));
        return;
      }
      for (const plan of preflighted) {
        if (!plan || plan.change.kind === "style-only") continue;
        if (plan.draft.graphId === graphId && !handleValidate()) { reportSaveIssue(t("Check highlighted fields before continuing.")); return; }
        const { draft } = plan;
        const matchingGroups = new Set((availabilityGroupsQuery.data ?? [])
          .filter(group => group.year === Number(draft.form.year) && group.month === Number(draft.form.month))
          .map(group => group.id));
        const errors = buildGraphFormErrors(draft.form, shopIdSet, matchingGroups);
        if (Object.keys(errors).length || !draft.graphEmployeeRows.length) {
          setSaveOutcome(draft.graphId, { status: "pending", message: t("Check highlighted fields before continuing.") });
          reportSaveIssue(t("Check highlighted fields before continuing."));
          return;
        }
      }
      for (const plan of preflighted) {
        if (!plan) continue;
        if (stopRequestedRef.current) { setSavePhase("idle"); return; }
        activeWriteGraphRef.current = plan.draft.graphId;
        setSavePhase("saving");
        setSaveProgress(current => ({ ...current, stage: "saving", currentGraphName: graphLabel(plan.draft.graphId) }));
        let saved = await saveGraphDraft(containerId, plan, signal, runSaveRequest, () => markGraphWrite(plan.draft.graphId));
        if (!saved && saveGuardByIdRef.current[plan.draft.graphId]?.checkpoint?.rateLimited) {
          setSavePhase(stopRequestedRef.current ? "stopRequested" : "checking");
          const remaining = await reconcileGraphSave(plan.draft, signal, runSaveRequest, () => markGraphWrite(plan.draft.graphId));
          if (!remaining) saved = true;
          else {
            const resumed = await preflightGraph(remaining, signal, runSaveRequest);
            if (resumed) saved = await saveGraphDraft(containerId, resumed, signal, runSaveRequest, () => markGraphWrite(plan.draft.graphId));
          }
        }
        if (!saved) return;
        setSaveIssue(undefined);
        setSaveProgress(current => ({ ...current, verifiedCount: current.verifiedCount + 1 }));
        activeWriteGraphRef.current = null;
        if (stopRequestedRef.current) { setSavePhase("idle"); return; }
      }

      navigateAfterSave();
    } catch (error) {
      if (signal.aborted || isRequestCanceledError(error)) {
        if (stopRequestedRef.current) setSavePhase("idle");
        return;
      }
      if (error instanceof ApiError) {
        if (error.status === 409) queryClient.invalidateQueries({ queryKey: queryKeys.urlop.all });
        setFormErrors(currentErrors => ({ ...currentErrors, ...applyGraphApiErrors(error.validationErrors) }));
        reportSaveIssue(error.message);
        return;
      }

      reportSaveIssue(error instanceof Error ? error.message : t("Could not save this schedule."));
    } finally {
      try { await finishTraffic?.(); }
      finally {
        activeWriteGraphRef.current = null;
        if (finishSaveTrafficRef.current === finishTraffic) finishSaveTrafficRef.current = null;
        finishEditorReads(controller);
        if (stopRequestedRef.current) setSavePhase(current => current === "failed" ? current : "idle");
      }
    }
  };

  const handleGenerate = async () => {
    if (!containerId || !hasLoadedEditor || isPolicyUnavailable || !canEdit || isSaving || activeApprovalReadback) {
      return;
    }

    if (protectedCorrectionValues.size) {
      pendingCorrectionMessage();
      return;
    }

    let generationRows = form.availabilityGroupId && scheduleAvailabilityMembersQuery.data
      ? buildEmployeeRowsFromAvailabilityMembers(graphEmployeeRows, scheduleAvailabilityMembersQuery.data ?? [])
      : [];

    const lockedEmployeeIds = new Set(lockedCells.map(cell => cell.employeeId));
    const candidateIds = new Set(generationRows.map(row => row.employeeId));
    generationRows = [...generationRows, ...graphEmployeeRows.filter(row =>
      lockedEmployeeIds.has(row.employeeId) && !candidateIds.has(row.employeeId))];
    if (!handleGenerateValidate(generationRows)) {
      return;
    }

    captureUndoSnapshot();

    setSubmitError(undefined);
    const requestedForm = { ...form };
    const source = generationInputRef.current;
    const baseline = graphId === null ? undefined : baselinePersistedByIdRef.current[graphId];
    const expectedLockedCells = baseline?.graph.lockedCells ?? [];
    const persistedKeys = new Set(expectedLockedCells.map(cell => getGraphCellKey(cell.employeeId, cell.dayOfMonth)));
    const tracksLocks = lockedCells.length > 0 || expectedLockedCells.length > 0;
    const fixedPayload = lockedCells.map(cell => {
      const key = getGraphCellKey(cell.employeeId, cell.dayOfMonth);
      const parsed = parseGraphCellContent(cellMap[key] ?? GRAPH_EMPTY_MARK);
      const persisted = baseline?.slots.filter(slot => getGraphCellKey(slot.employeeId ?? 0, slot.dayOfMonth) === key) ?? [];
      const persistedValue = buildGraphCellMap(persisted)[key] ?? GRAPH_EMPTY_MARK;
      const intervals = persistedKeys.has(key) && normalizeGraphCellValue(cellMap[key] ?? GRAPH_EMPTY_MARK) ===
        normalizeGraphCellValue(persistedValue)
        ? persisted.map(({ fromTime, toTime }) => ({ fromTime, toTime }))
        : (parsed.kind === "intervals" ? parsed.value.map(({ from, to }) => ({ fromTime: from, toTime: to })) : []);
      return { ...cell, intervals };
    });
    const requestToken = ++generationSessionRef.current.token;
    const isCurrentRequest = () => generationSessionRef.current.containerId === containerId &&
      generationSessionRef.current.graphId === graphId && generationSessionRef.current.token === requestToken;

    try {
      const generated = await runMutation(generateMutation.mutate, {
        containerId,
        payload: {
          graphId,
          ...(tracksLocks ? { expectedLockedCells, fixedCells: fixedPayload } : {}),
          graph: toPayload(
            form,
            graphEmployeeRows,
            manualColumns,
            scheduleColumnOrder,
            styleRecordsRef.current,
            cellMap,
            autoAvailabilityStyleSuppressions,
          ),
          employees: generationRows.map((row, index) => ({
            employeeId: row.employeeId,
            minHoursMonth: row.minHoursMonth ? Number(row.minHoursMonth) : null,
            isPriority: row.isPriority,
            displayOrder: index,
          })),
        },
      });

      if (!isCurrentRequest()) return;
      const latestInput = generationInputRef.current;
      const observedKeys = new Set([...lockedCellKeys, ...persistedKeys,
        ...(latestInput.graph?.lockedCells ?? []).map(cell => getGraphCellKey(cell.employeeId, cell.dayOfMonth))]);
      const lockedAssignments = (slots: typeof source.slots) => normalizeGraphSlots((slots ?? []).filter(slot =>
        observedKeys.has(getGraphCellKey(slot.employeeId ?? 0, slot.dayOfMonth))));
      if (latestInput.cellMap !== source.cellMap || latestInput.lockedCells !== source.lockedCells ||
          stableSerialize(normalizeGraphCellLocks(latestInput.graph?.lockedCells)) !== stableSerialize(normalizeGraphCellLocks(source.graph?.lockedCells)) ||
          stableSerialize(lockedAssignments(latestInput.slots)) !== stableSerialize(lockedAssignments(source.slots))) {
        setSubmitError(t("Cell locks or assignments changed. Refresh and generate again."));
        return;
      }
      if (!Array.isArray(generated.slots) || generated.slots.length === 0) {
        setSubmitError(t("The generated schedule returned no slots. Please try again."));
        return;
      }
      if (generated.slots) {
        const generatedValues = buildGraphCellMap(generated.slots);
        if (lockedCells.some(cell => {
          const key = getGraphCellKey(cell.employeeId, cell.dayOfMonth);
          const before = parseGraphCellContent(cellMap[key] ?? GRAPH_EMPTY_MARK);
          const after = parseGraphCellContent(generatedValues[key] ?? GRAPH_EMPTY_MARK);
          return before.kind === "text" ? after.kind !== "empty" : stableSerialize(before) !== stableSerialize(after);
        })) {
          setSubmitError(t("Cell locks or assignments changed. Refresh and generate again."));
          return;
        }
        const generatedIds = new Set(generationRows.map(row => row.employeeId));
        if (!graphEmployeeRowsEqual(graphEmployeeRows, generationRows)) setGraphEmployeeRows(generationRows);
        const latest = generationEditorRef.current;
        const reservations = (latest.offers ?? [])
          .filter(shift => shift.isManagerCreated && shift.status === "open" && shift.manualColumnId != null && shift.scheduleId === graphId)
          .map(shift => ({ manualColumnId: shift.manualColumnId!, dayOfMonth: shift.dayOfMonth, fromTime: shift.fromTime.slice(0, 5), toTime: shift.toTime.slice(0, 5) }));
        reservations.push(...latest.pendingManualShiftPublishes);
        const reconciled = reconcileGeneratedManualColumns({
          vacancies: deriveGeneratedVacancies({ slots: generated.slots, useResidualIntervals: lockedCells.length > 0, year: Number(requestedForm.year), month: Number(requestedForm.month),
            shift1Time: requestedForm.shift1Time, shift2Time: requestedForm.shift2Time, peoplePerShift: Number(requestedForm.peoplePerShift) }),
          columns: latest.manualColumns, columnOrder: latest.scheduleColumnOrder, reservations,
          retainedGeneratedColumnIds: new Set(styleRecordsRef.current.filter(style =>
            style.employeeId < 0 && Number.isInteger(style.dayOfMonth) && style.dayOfMonth >= 1 &&
            style.dayOfMonth <= getGraphDaysInMonth(Number(requestedForm.year), Number(requestedForm.month)) &&
            latest.manualColumns.some(column => column.columnId === -style.employeeId && column.source === "generated-unfilled"))
            .map(style => -style.employeeId)),
        });
        editIntentRef.current = {
          ...editIntentRef.current, generated: true, generationReceipt: generated.generationReceipt,
          removedEmployees: new Set([...editIntentRef.current.removedEmployees,
            ...graphEmployeeRows.filter(row => !generatedIds.has(row.employeeId)).map(row => row.employeeId)]),
        };
        setManualColumns(reconciled.columns);
        setScheduleColumnOrder(reconciled.columnOrder);
        const removedEmployeeIds = new Set(reconciled.removedColumnIds.map(id => -id));
        if (removedEmployeeIds.size) {
          setSelectedCellKeys(keys => keys.filter(key => !removedEmployeeIds.has(Number(key.split(":")[0]))));
          syncStyleRecords(styleRecordsRef.current.filter(style => !removedEmployeeIds.has(style.employeeId)));
        }
        setCellMap({
          ...generatedValues,
          ...rehydrateGraphNoteTextCells(
            serializeGraphNoteTextCells(
              cellMap,
              graphEmployeeRows.map(row => row.employeeId),
              Number(form.year) || new Date().getFullYear(),
              Number(form.month) || 1,
            ),
          ),
        });
        setCellErrors({});
      }
    } catch (error) {
      if (!isCurrentRequest()) return;
      if (error instanceof ApiError) {
        if (error.status === 409) queryClient.invalidateQueries({ queryKey: queryKeys.urlop.all });
        setFormErrors(currentErrors => ({ ...currentErrors, ...applyGraphApiErrors(error.validationErrors) }));
        setSubmitError(error.message);
        return;
      }

      setSubmitError(error instanceof Error && !(error instanceof TypeError) ? error.message : t("Could not generate this schedule."));
    }
  };

  const handleBindFieldChange = (
    clientId: string,
    patch: Partial<Pick<EditableAvailabilityBind, "key" | "value" | "isActive">>,
  ) => {
    setBindError(undefined);
    replaceBindRow(clientId, row => ({ ...row, ...patch }));
  };

  const handleBindCommit = (clientId: string) => {
    const bind = bindRows.find(item => item.clientId === clientId);
    if (!bind) {
      return;
    }

    const trimmedKey = bind.key.trim();
    const trimmedValue = bind.value.trim();

    if (!trimmedKey && !trimmedValue) {
      return;
    }

    if (!trimmedKey || !trimmedValue) {
      setBindError(t("Bind key and value are required before the bind can be saved."));
      return;
    }

    const normalizedKey = normalizeBindKey(trimmedKey);
    if (!normalizedKey) {
      setBindError(t("Invalid bind key format."));
      return;
    }

    const duplicateBindExists = bindRows.some(item => item.clientId !== clientId && normalizeBindKey(item.key) === normalizedKey);
    if (duplicateBindExists) {
      setBindError(t("Bind '{0}' already exists.", normalizedKey));
      return;
    }

    const payload: SaveAvailabilityBindInput = {
      key: normalizedKey,
      value: trimmedValue,
      isActive: bind.isActive,
    };

    const isUnchanged =
      bind.id !== null &&
      bind.persistedKey === payload.key &&
      bind.persistedValue === payload.value &&
      bind.persistedIsActive === payload.isActive;

    if (isUnchanged) {
      replaceBindRow(clientId, row => ({
        ...row,
        key: payload.key,
        value: payload.value,
      }));
      return;
    }

    setBindError(undefined);

    if (bind.id === null) {
      void runMutation(createBindMutation.mutate, payload)
        .then(createdBind => {
          setHasLocalBindChanges(true);
          const nextBind = toEditableAvailabilityBind(createdBind);
          setBindRows(currentRows => currentRows.map(row => (row.clientId === clientId ? nextBind : row)));
          setSelectedBindClientId(currentSelection => (currentSelection === clientId ? nextBind.clientId : currentSelection));
        })
        .catch(error => {
          setBindError(toErrorMessage(error));
        });
      return;
    }

    void runMutation(updateBindMutation.mutate, { id: bind.id, payload })
      .then(() => {
        replaceBindRow(clientId, row => ({
          ...row,
          key: payload.key,
          value: payload.value,
          isActive: payload.isActive,
          persistedKey: payload.key,
          persistedValue: payload.value,
          persistedIsActive: payload.isActive,
        }));
      })
      .catch(error => {
        setBindError(toErrorMessage(error));
      });
  };

  const handleAddBind = () => {
    const nextBind = createDraftAvailabilityBind();
    setBindError(undefined);
    updateBindRows([...bindRows, nextBind]);
    setSelectedBindClientId(nextBind.clientId);
  };

  const handleDeleteBind = () => {
    setBindError(undefined);

    if (!selectedBindRow) {
      setBindError(t("Select bind first."));
      return;
    }

    setBindDeleteTarget(selectedBindRow);
  };

  const handleDeleteBindConfirm = () => {
    if (!bindDeleteTarget) {
      return;
    }

    setBindError(undefined);

    if (bindDeleteTarget.id === null) {
      removeBindRowLocally(bindDeleteTarget.clientId);
      setBindDeleteTarget(null);
      return;
    }

    void runMutation(deleteBindMutation.mutate, bindDeleteTarget.id)
      .then(() => {
        removeBindRowLocally(bindDeleteTarget.clientId);
        setBindDeleteTarget(null);
      })
      .catch(error => {
        setBindError(toErrorMessage(error));
      });
  };

  const handleApplyStyleProperty = (
    property: StyleProperty,
    colorOverride?: string,
    cellKeysOverride?: string[],
  ) => {
    const targetCellKeys = (cellKeysOverride ?? selectedCellKeys).filter(key => !isCellStyleProtected(key));
    if (targetCellKeys.length === 0) {
      return;
    }

    const nextColorArgb = rgbHexToArgb(colorOverride ?? (property === "fill" ? fillColor : textColor));
    if (nextColorArgb === null) {
      return;
    }

    const previousStyles = [...styleRecordsRef.current];
    const nextStyleByKey = buildStyleRecordByKey(previousStyles);

    captureUndoSnapshot();
    targetCellKeys
      .map(cellKey => ({ cellKey, ...parseSelectedCellKey(cellKey) }))
      .forEach(({ cellKey, employeeId, dayOfMonth }) => {
        const currentStyle = nextStyleByKey.get(cellKey);

        nextStyleByKey.set(cellKey, {
          id: currentStyle?.id ?? optimisticStyleIdRef.current--,
          scheduleId: graphId ?? 0,
          employeeId,
          dayOfMonth,
          backgroundColorArgb: property === "fill" ? nextColorArgb : currentStyle?.backgroundColorArgb ?? null,
          textColorArgb: property === "text" ? nextColorArgb : currentStyle?.textColorArgb ?? null,
        });
      });

    getFullySelectedDayOfMonths(targetCellKeys, orderedEmployeeIds).forEach(dayOfMonth => {
      const dayCellKey = getGraphCellKey(GRAPH_DAY_STYLE_EMPLOYEE_ID, dayOfMonth);
      const currentStyle = nextStyleByKey.get(dayCellKey);

      nextStyleByKey.set(dayCellKey, {
        id: currentStyle?.id ?? optimisticStyleIdRef.current--,
        scheduleId: graphId ?? 0,
        employeeId: GRAPH_DAY_STYLE_EMPLOYEE_ID,
        dayOfMonth,
        backgroundColorArgb: property === "fill" ? nextColorArgb : currentStyle?.backgroundColorArgb ?? null,
        textColorArgb: property === "text" ? nextColorArgb : currentStyle?.textColorArgb ?? null,
      });
    });

    setSubmitError(undefined);
    syncStyleRecords([...nextStyleByKey.values()]);
  };

  const handleClearCellStyle = () => {
    if (selectedCellKeys.length === 0) {
      return;
    }

    const previousStyles = [...styleRecordsRef.current];
    const eligibleKeys = selectedCellKeys.filter(key => !isCellStyleProtected(key));
    const selectedKeySet = new Set(eligibleKeys);
    getFullySelectedDayOfMonths(eligibleKeys, orderedEmployeeIds).forEach(dayOfMonth => {
      selectedKeySet.add(getGraphCellKey(GRAPH_DAY_STYLE_EMPLOYEE_ID, dayOfMonth));
    });
    const stylesToDelete = previousStyles.filter(style => selectedKeySet.has(getGraphCellKey(style.employeeId, style.dayOfMonth)));
    const autoCellKeysToSuppress = [...selectedKeySet].filter(cellKey => autoAvailabilityUnavailableCellKeySet.has(cellKey));

    if (stylesToDelete.length === 0 && autoCellKeysToSuppress.length === 0) {
      return;
    }

    captureUndoSnapshot();
    setSubmitError(undefined);
    if (autoCellKeysToSuppress.length > 0) {
      setAutoAvailabilityStyleSuppressions(current =>
        addAutoAvailabilityStyleSuppressions(current, scheduleAvailabilityGroupId, autoCellKeysToSuppress),
      );
    }

    if (stylesToDelete.length > 0) {
      syncStyleRecords(filterStyleRecordsByKeys(previousStyles, selectedKeySet));
    }
  };

  const handleClearAllCellStyles = () => {
    const retained = styleRecordsRef.current.filter(style => isCellStyleProtected(getGraphCellKey(style.employeeId, style.dayOfMonth)));
    const suppressible = autoAvailabilityUnavailableCellKeys.filter(key => !isCellStyleProtected(key));
    if (styleRecordsRef.current.length === retained.length && suppressible.length === 0) {
      return;
    }

    captureUndoSnapshot();
    setSubmitError(undefined);
    if (suppressible.length > 0) {
      setAutoAvailabilityStyleSuppressions(current =>
        addAutoAvailabilityStyleSuppressions(current, scheduleAvailabilityGroupId, suppressible),
      );
    }

    if (styleRecordsRef.current.length > 0) {
      syncStyleRecords(retained);
    }
  };

  const handleManualColumnLabelChange = (columnId: number, value: string) => {
    if (manualColumns.find(column => column.columnId === columnId)?.label !== value) {
      captureUndoSnapshot(`manual-column-label:${columnId}`);
    }

    setManualColumns(currentColumns => currentColumns.map(column => (
      column.columnId === columnId ? { ...column, label: value } : column
    )));
    setSubmitError(undefined);
    setManualShiftPublishError(null);
  };

  const handleAddManualColumn = (position: "start" | "end" = "end") => {
    const nextManualColumn = createDraftScheduleManualColumn(manualColumns);
    const nextManualColumns = [...manualColumns, nextManualColumn];
    const manualEmployeeId = buildManualColumnEmployeeId(nextManualColumn.columnId);
    const currentOrder = sanitizeScheduleColumnOrder(scheduleColumnOrder, graphEmployeeRows, manualColumns);
    const candidateOrder = position === "start" ? [manualEmployeeId, ...currentOrder] : [...currentOrder, manualEmployeeId];
    const nextOrder = sanitizeScheduleColumnOrder(candidateOrder, graphEmployeeRows, nextManualColumns);

    captureUndoSnapshot();
    setManualColumns(sortManualColumnsByColumnOrder(nextManualColumns, nextOrder));
    setScheduleColumnOrder(nextOrder);
    setSubmitError(undefined);
    setManualShiftPublishError(null);
  };

  const handleDeleteManualColumn = (columnId: number) => {
    if ((shiftSwapLogQuery.data ?? []).some(shift => shift.status === "open" && shift.isManagerCreated && shift.manualColumnId === columnId)) {
      setManualShiftPublishError(t("Cancel open manual offers before changing their demand.")); return;
    }
    const manualEmployeeId = buildManualColumnEmployeeId(columnId);

    captureUndoSnapshot();
    setManualColumns(currentColumns => currentColumns.filter(column => column.columnId !== columnId));
    setPendingManualShiftPublishes(current => current.filter(shift => shift.manualColumnId !== columnId));
    setScheduleColumnOrder(current => current.filter(columnEmployeeId => columnEmployeeId !== manualEmployeeId));
    setSelectedCellKeys(currentSelection =>
      currentSelection.filter(cellKey => parseSelectedCellKey(cellKey).employeeId !== manualEmployeeId),
    );
    if (styleRecordsRef.current.some(style => style.employeeId === manualEmployeeId)) {
      syncStyleRecords(styleRecordsRef.current.filter(style => style.employeeId !== manualEmployeeId));
    }
    setSubmitError(undefined);
    setManualShiftPublishError(null);
  };

  const handlePublishManualShift = (input: ManualColumnShiftPublicationInput) => {
    setManualShiftPublishError(null);

    if (!form.allowSwap) {
      setManualShiftPublishError(t("Swaps are not allowed for this schedule. Enable Allow swap in Publication first."));
      return;
    }

    if (!containerId || !graphId) {
      setManualShiftPublishError(t("Save this schedule before adding manual shifts to swap."));
      return;
    }

    if (!handleValidate()) {
      setManualShiftPublishError(t("Check highlighted schedule fields before publishing this shift."));
      return;
    }

    const currentDraft = createCurrentGraphDraft();
    if (!currentDraft) {
      setManualShiftPublishError(t("Current schedule draft is not ready yet."));
      return;
    }

    const rawCell = manualColumns.find(column => column.columnId === input.manualColumnId)?.cells[String(input.dayOfMonth)] ?? "";
    const reservations = [...(shiftSwapLogQuery.data ?? []).filter(shift => shift.status === "open" && shift.isManagerCreated), ...pendingManualShiftPublishes]
      .filter(shift => shift.manualColumnId === input.manualColumnId && shift.dayOfMonth === input.dayOfMonth)
      .map(shift => ({ fromTime: shift.fromTime.slice(0, 5), toTime: shift.toTime.slice(0, 5) }));
    if (!canReserveManualShift(rawCell, reservations, input)) {
      setManualShiftPublishError(t("This manual shift already has an open or pending swap offer."));
      return;
    }

    captureUndoSnapshot();
    setPendingManualShiftPublishes(current => [
      ...current,
      {
        ...input,
        clientId: `pending-manual-shift-${crypto.randomUUID()}`,
      },
    ]);
    setSubmitError(undefined);
  };

  const handleCancelPendingManualShift = (clientId: string) => {
    captureUndoSnapshot();
    setPendingManualShiftPublishes(current => current.filter(shift => shift.clientId !== clientId));
    setManualShiftPublishError(null);
    setSubmitError(undefined);
  };

  const handleCancelManualShift = (shiftId: number) => {
    setManualShiftPublishError(null);

    if (!containerId || !graphId) {
      setManualShiftPublishError(t("Schedule is not ready yet."));
      return;
    }

    cancelManualShiftSwapMutation.mutate(
      {
        containerId,
        graphId,
        id: shiftId,
      },
      {
        onError: error => {
          setManualShiftPublishError(toManualShiftPublishError(error));
        },
      },
    );
  };

  const handleRefreshManualShift = (shift: ShiftSwap) => {
    setManualShiftPublishError(null);
    if (!containerId || !graphId) {
      setManualShiftPublishError(t("Schedule is not ready yet."));
      return;
    }
    setRefreshedManualShiftId(null);
    if (refreshSuccessTimeoutRef.current !== null) window.clearTimeout(refreshSuccessTimeoutRef.current);
    setRefreshingManualShiftId(shift.id);
    refreshManualShiftSwapMutation.mutate({
      containerId,
      graphId,
      id: shift.id,
      expectedPublishedAtUtc: shift.refreshedAtUtc ?? shift.createdAtUtc,
    }, {
      onSuccess: () => {
        setRefreshingManualShiftId(null);
        setRefreshedManualShiftId(shift.id);
        refreshSuccessTimeoutRef.current = window.setTimeout(() => {
          setRefreshedManualShiftId(null);
          refreshSuccessTimeoutRef.current = null;
        }, 3000);
      },
      onError: error => {
        setRefreshingManualShiftId(null);
        setManualShiftPublishError(toManualShiftPublishError(error));
      },
    });
  };

  const saveDisabled = !!activeApprovalReadback || !hasLoadedEditor || isLoading || hasLoadError || isPolicyUnavailable || isSaving || generateMutation.isPending;
  const graphLabel = (id: number) =>
    baselinePersistedByIdRef.current[id]?.graph.name ?? sessionGraphs.find(graph => graph.id === id)?.name ?? t("Schedule {0}", id);

  return (
    <div className={styles.page}>
      <PageHeader
        title={isCreate ? t("Add Schedule") : t("Schedule Edit")}
        subtitle={isCreate ? t("Create a new saved schedule for this container") : t("Update schedule details, employees, matrix content and styling")}
        onBack={() => {
          if (saveInFlightRef.current) return;

          navigate(isCreate
            ? `/container?openContainerId=${containerId ?? ""}`
            : `/container/${containerId}/graphs/${graphId}${sessionSearch}`);
        }}
        onCollapseChange={setIsHeaderCollapsed}
        maxWidth={pageHeaderMaxWidth}
        rightSlot={
          showSessionTabs ? (
            <div className={styles.headerActionCluster}>
              <CompactSizeHeaderToggle
                checked={isCompactMatrix}
                onToggle={() => setIsCompactMatrix(current => !current)}
              />

              <ContainerGraphSessionTabs
                className={styles.sessionSection}
                items={sessionGraphs.map(item => ({
                  graphId: item.id,
                  label: item.name,
                  active: item.id === graphId,
                }))}
                onSelect={selectGraphTab}
                actionSlot={
                  <div className={styles.saveActions}>
                    <IosButton
                      label={t("Save")}
                      busy={sessionOperation === "save"}
                      busyLabel={t("Saving...")}
                      icon={<SaveIcon size={18} />}
                      disabled={saveDisabled || !canEdit}
                      onClick={() => setSavePhase("confirming")}
                    />
                  </div>
                }
              />
            </div>
          ) : (
            <div className={styles.headerActions}>
              <CompactSizeHeaderToggle
                checked={isCompactMatrix}
                onToggle={() => setIsCompactMatrix(current => !current)}
              />
            </div>
          )
        }
      />

      {isCheckingLocks ? (
        <ManagerEditLockDialog
          open
          title={t("Checking edit access")}
          message={t("Please wait while we check whether this schedule can be edited.")}
        />
      ) : null}

      {!canEdit && !isCheckingLocks ? (
        <ManagerEditLockDialog
          open
          message={editLockMessage ?? t("Could not confirm edit access. Return to the schedule and try again.")}
          actionText={t("Back to schedule")}
          onClose={handleEditLockDialogClose}
        />
      ) : null}

      {activeApprovalReadback && sessionOperation === null && (
        <IosButton label={t("Retry")} variant="secondary" disabled={!canEdit || hasUnsavedCorrectionChanges}
          onClick={() => void recoverCorrectionReadback()} />
      )}
      {correctionReview && correctionReview.request.containerId === containerId &&
        correctionReview.request.scheduleId === graphId && (
          <EditorCorrectionApprovalDialog
            target={{ kind: "correction", containerId, graphId, requestId: correctionReview.request.id }}
            trigger={correctionReview.trigger}
            fallbackFocusRef={editorSurfaceRef}
            onClose={() => setCorrectionReview(null)}
            session={{
              containerId, graphId, lock: editorLock,
              disabled: isSaving || generateMutation.isPending || Boolean(activeApprovalReadback) || correctionCellLocked(correctionReview.request),
              hasUnsavedChanges: hasUnsavedCorrectionChanges,
              startDecision: startCorrectionDecision,
              finishDecision: finishCorrectionDecision,
              onApproved: () => refreshApprovedCorrection(correctionReview.request),
            }}
          />
        )}
      {canEdit ? (
        <div ref={editorSurfaceRef} tabIndex={-1} className={styles.editorSurface} inert={isSaving}>
        <ContainerGraphEditor
        urlopCellKeys={urlopCellKeys}
        corrections={correctionsQuery.data}
        lockedCellKeys={lockedCellKeys}
        cellLockAction={{
          count: selectedLockCells.length, unlock: unlockSelection, onToggle: handleToggleCellLocks,
          disabled: Boolean(activeApprovalReadback || correctionReview),
        }}
        protectedCorrectionValues={protectedCorrectionValues}
        pendingCorrectionIds={pendingCorrectionIds}
        onPendingCorrectionClick={openCorrectionReview}
        graph={effectiveGraph}
        isHeaderCollapsed={isHeaderCollapsed}
        compactSize={isCompactMatrix}
        form={form}
        formErrors={formErrors}
        shops={shopsQuery.data ?? []}
        availabilityGroups={matchingAvailabilityGroups}
        employees={employeesQuery.data ?? []}
        schedulePresets={schedulePresetsQuery.data ?? []}
        shiftSwapLog={shiftSwapLogQuery.data ?? []}
        isShiftSwapLogLoading={shiftSwapLogQuery.isLoading}
        shiftSwapLogError={shiftSwapLogQuery.error}
        isCorrectionsLoading={correctionsQuery.isLoading}
        correctionsError={correctionsQuery.error}
        selectedSchedulePresetId={selectedSchedulePresetId}
        graphEmployeeRows={graphEmployeeRows}
        manualColumns={manualColumns}
        pendingManualShiftPublishes={pendingManualShiftPublishes}
        selectedEmployeeId={selectedEmployeeId}
        scheduleColumns={scheduleColumns}
        cellMap={matrixCellMap}
        visualHintMap={visualHintMap}
        visualHintDetailMap={visualHintDetailMap}
        cellErrors={cellErrors}
        validationSignal={validationSignal}
        styleMap={styleMap}
        dayConflictMap={dayConflictMap}
        totals={totals}
        previewColumns={previewColumns}
        previewCellMap={previewCellMap}
        previewYear={previewYear}
        previewMonth={previewMonth}
        previewAvailabilitySelection={previewAvailabilitySelection}
        previewAvailabilityOptions={previewAvailabilityOptions}
        binds={bindRows}
        selectedBindClientId={selectedBindClientId}
        bindValueByKey={activeBindValueByKey}
        valueBindKeys={valueBindKeys}
        fillColorBinds={fillColorBindsQuery.data ?? []}
        fillColorByKey={fillColorByKey}
        textColorBinds={textColorBindsQuery.data ?? []}
        textColorByKey={textColorByKey}
        selectedCellKeys={selectedCellKeys}
        previewSelectedCellKeys={previewSelectedCellKeys}
        fillColor={fillColor}
        textColor={textColor}
        isLoading={isLoading}
        hasLoadError={hasLoadError}
        isSaving={isSaving}
        isSubmittingSave={sessionOperation === "save"}
        isGenerating={generateMutation.isPending}
        isSaveBlocked={saveDisabled}
        isGenerationBlocked={isPolicyUnavailable}
        isStylingBusy={false}
        hasUnsavedChanges={hasUnsavedChanges}
        hasUnsavedCorrectionChanges={hasUnsavedCorrectionChanges}
        showMatrixSaveAction={!showSessionTabs}
        isBindsLoading={bindsQuery.isLoading && bindRows.length === 0}
        isBindBusy={createBindMutation.isPending || updateBindMutation.isPending || deleteBindMutation.isPending}
        isFillColorBindBusy={upsertFillColorBindMutation.isPending || deleteFillColorBindMutation.isPending}
        isTextColorBindBusy={upsertTextColorBindMutation.isPending || deleteTextColorBindMutation.isPending}
        isSchedulePresetsLoading={schedulePresetsQuery.isLoading}
        isPublishingManualShift={createManualShiftSwapMutation.isPending || isSaving}
        isCancellingManualShift={cancelManualShiftSwapMutation.isPending}
        refreshingManualShiftId={refreshingManualShiftId}
        refreshedManualShiftId={refreshedManualShiftId}
        submitError={submitError}
        bindErrorMessage={bindError ?? (bindsQuery.isError && bindRows.length === 0 ? t("Could not load bind information.") : undefined)}
        manualShiftPublishError={manualShiftPublishError}
        onFieldChange={setFieldValue}
        onSelectedEmployeeIdChange={setSelectedEmployeeId}
        onPreviewAvailabilitySelectionChange={setPreviewAvailabilitySelection}
        onApplySchedulePreset={handleApplySchedulePreset}
        onCreateSchedulePreset={handleCreateSchedulePreset}
        onSelectedBindChange={clientId => {
          setSelectedBindClientId(clientId);
          setBindError(undefined);
        }}
        onBindFieldChange={handleBindFieldChange}
        onBindCommit={handleBindCommit}
        onAddEmployee={handleAddEmployee}
        onRemoveEmployee={setEmployeeRemoveTargetId}
        onAddBind={handleAddBind}
        onDeleteBind={handleDeleteBind}
        onManualColumnLabelChange={handleManualColumnLabelChange}
        onAddManualColumn={handleAddManualColumn}
        onDeleteManualColumn={handleDeleteManualColumn}
        onPublishManualShift={handlePublishManualShift}
        onCancelManualShift={handleCancelManualShift}
        onRefreshManualShift={handleRefreshManualShift}
        onCancelPendingManualShift={handleCancelPendingManualShift}
        onEmployeePriorityChange={(employeeId, checked) => {
          if (graphEmployeeRows.find(row => row.employeeId === employeeId)?.isPriority !== checked) {
            captureUndoSnapshot(`employee-priority:${employeeId}`);
          }
          setGraphEmployeeRows(current => current.map(row => row.employeeId === employeeId ? { ...row, isPriority: checked } : row));
          setSelectedSchedulePresetId(null);
          setSubmitError(undefined);
        }}
        onEmployeeMinHoursChange={(employeeId, value) => {
          if (graphEmployeeRows.find(row => row.employeeId === employeeId)?.minHoursMonth !== value) {
            captureUndoSnapshot(`employee-min-hours:${employeeId}`);
          }

          setGraphEmployeeRows(current => current.map(row => (row.employeeId === employeeId ? { ...row, minHoursMonth: value } : row)));
          setSelectedSchedulePresetId(null);
          setSubmitError(undefined);
        }}
        onColumnMove={handleColumnMove}
        onCellChange={(employeeId, dayOfMonth, value) => {
          if (urlopCellKeys.has(getGraphCellKey(employeeId, dayOfMonth))) return;
          const manualColumnId = getManualColumnIdFromEmployeeId(employeeId);
          if (manualColumnId !== null) {
            const currentValue = manualColumns
              .find(column => column.columnId === manualColumnId)
              ?.cells[String(dayOfMonth)] ?? "";
            const persisted = (shiftSwapLogQuery.data ?? []).filter(shift => shift.status === "open" && shift.isManagerCreated && shift.manualColumnId === manualColumnId && shift.dayOfMonth === dayOfMonth)
              .map(shift => ({ fromTime: shift.fromTime.slice(0, 5), toTime: shift.toTime.slice(0, 5) }));
            if (persisted.some((period, index) => !canReserveManualShift(value, persisted.slice(0, index), period))) {
              setManualShiftPublishError(t("Cancel open manual offers before changing their demand.")); return;
            }
            if (currentValue !== value) {
              captureUndoSnapshot(`manual-cell:${manualColumnId}:${dayOfMonth}`);
            }

            setManualColumns(currentColumns => currentColumns.map(column => {
              if (column.columnId !== manualColumnId) {
                return column;
              }

              const normalizedValue = normalizeManualColumnCellValue(value);
              const nextCells = { ...column.cells };

              if (normalizedValue === null) {
                delete nextCells[String(dayOfMonth)];
              } else {
                nextCells[String(dayOfMonth)] = normalizedValue;
              }

              return { ...column, cells: nextCells };
            }));
            setPendingManualShiftPublishes(current => {
              const reserved = [...persisted];
              return current.filter(shift => {
                if (shift.manualColumnId !== manualColumnId || shift.dayOfMonth !== dayOfMonth) return true;
                if (!canReserveManualShift(value, reserved, shift)) return false;
                reserved.push(shift); return true;
              });
            });
            setSubmitError(undefined);
            setManualShiftPublishError(null);
            return;
          }

          const key = getGraphCellKey(employeeId, dayOfMonth);
          if (lockedCellKeys.has(key) || protectedCorrectionValues.has(key) || (protectedEmployees.has(employeeId) && !rosterIds.has(employeeId))) return;
          if ((cellMap[key] ?? "") !== value) {
            if (graphId !== null) correctionDraftConflictsRef.current.get(graphId)?.delete(key);
            captureUndoSnapshot(`cell:${key}`);
            editIntentRef.current = { ...editIntentRef.current, editedCells: new Set([...editIntentRef.current.editedCells, key]) };
          }

          setCellMap(current => ({ ...current, [key]: value }));
          setCellErrors(current => {
            const parsedCell = parseGraphCellContent(value);
            const nextErrors = { ...current };

            if (parsedCell.kind === "invalid") {
              nextErrors[key] = parsedCell.error;
            } else {
              delete nextErrors[key];
            }

            return nextErrors;
          });
        }}
        onSelectedCellKeysChange={setSelectedCellKeys}
        onPreviewSelectedCellKeysChange={setPreviewSelectedCellKeys}
        onFillColorChange={setFillColor}
        onTextColorChange={setTextColor}
        onApplyFillColor={() => void handleApplyStyleProperty("fill")}
        onApplyFillColorShortcut={(nextFillColor, cellKeys) => {
          setFillColor(nextFillColor);
          handleApplyStyleProperty("fill", nextFillColor, cellKeys);
        }}
        onBindFillColor={async (key, nextFillColor) => {
          await runMutation(upsertFillColorBindMutation.mutate, { key, fillColor: nextFillColor });
        }}
        onDeleteFillColorBind={async id => {
          await runMutation(deleteFillColorBindMutation.mutate, id);
        }}
        onApplyTextColor={() => void handleApplyStyleProperty("text")}
        onApplyTextColorShortcut={(nextTextColor, cellKeys) => {
          setTextColor(nextTextColor);
          handleApplyStyleProperty("text", nextTextColor, cellKeys);
        }}
        onBindTextColor={async (key, nextTextColor) => {
          await runMutation(upsertTextColorBindMutation.mutate, { key, textColor: nextTextColor });
        }}
        onDeleteTextColorBind={async id => {
          await runMutation(deleteTextColorBindMutation.mutate, id);
        }}
        onClearCellStyle={() => void handleClearCellStyle()}
        onClearAllCellStyles={() => void handleClearAllCellStyles()}
        canUndo={undoDepth > 0}
        onUndo={handleUndo}
        onVersionCheckoutComplete={() => {

          runWithoutPrompt(() => navigate(0));
        }}
        onSave={() => { if (!saveDisabled) setSavePhase("confirming"); }}
        onGenerate={() => void handleGenerate()}
        />
        </div>
      ) : null}

      <ConfirmDialog
        open={employeeRemoveTargetId !== null}
        title={t("Remove employee")}
        message={t("Are you sure you want to remove '{0}' from this schedule? Their schedule cells in this editor will be removed.", employeeRemoveTargetLabel)}
        onCancel={() => setEmployeeRemoveTargetId(null)}
        onConfirm={handleRemoveEmployeeConfirm}
        confirmText={t("Remove")}
      />
      <ConfirmDialog
        open={bindDeleteTarget !== null}
        title={t("Delete bind")}
        message={t("Are you sure you want to delete '{0}' from the bind list?", bindDeleteLabel)}
        onCancel={() => setBindDeleteTarget(null)}
        onConfirm={handleDeleteBindConfirm}
        confirmText={deleteBindMutation.isPending ? t("Deleting...") : t("Delete")}
        confirmDisabled={deleteBindMutation.isPending}
        cancelDisabled={deleteBindMutation.isPending}
      />

      <ConfirmDialog
        open={savePhase !== "idle"}
        title={sessionGraphNames.length > 1 ? t("Save schedule session") : t("Save schedule")}
        message={savePhase === "failed" ? saveIssue ?? t("Could not save this schedule.") :
          savePhase === "stopRequested" ? t("Finishing current schedule…") :
          isSaving ? (saveProgress.stage === "checking"
            ? t("Checking schedules: {0}/{1}", saveProgress.checkedCount, saveProgress.dirtyTotal)
            : saveProgress.stage === "verifying"
              ? t("Verifying schedules: {0}/{1} verified", saveProgress.verifiedCount, saveProgress.dirtyTotal)
              : t("Saving schedules: {0}/{1} verified", saveProgress.verifiedCount, saveProgress.dirtyTotal)) :
          sessionGraphNames.length > 1
            ? t("Save changes for the schedules in this editing session?")
            : t("Save changes for '{0}'?", sessionGraphNames[0])
        }
        footerSlot={isSaving && saveProgress.dirtyTotal > 0 ? (
          <div className={styles.saveProgress} aria-live="polite">
            <progress aria-label={t("Verified save progress")} max={saveProgress.dirtyTotal * 2}
              value={saveProgress.checkedCount + saveProgress.verifiedCount} />
            <span>{saveProgress.currentGraphName}</span>
          </div>
        ) : savePhase === "confirming" && sessionGraphNames.length > 0 ? (
            <div className={styles.dialogList}>
              <span className={styles.dialogListTitle}>
                {sessionGraphNames.length > 1 ? t("Open schedules") : t("Selected schedule")}
              </span>
              <span className={styles.dialogListValue}>{sessionGraphNames.join(", ")}</span>
            </div>
          ) : null
        }
        onCancel={() => {
          if (saveInFlightRef.current) {
            stopRequestedRef.current = true;
            setSavePhase("stopRequested");
            if (!isCreate && activeWriteGraphRef.current === null) editorReadAbortRef.current?.abort();
          } else setSavePhase("idle");
        }}
        onConfirm={() => void handleSave()}
        confirmText={savePhase === "failed" ? t("Try again") : isSaving ? t("Saving...") : t("Save")}
        cancelText={isSaving ? t("Cancel saving") : savePhase === "failed" ? t("Return to editor") : t("Cancel")}
        confirmDisabled={isSaving}
        cancelDisabled={savePhase === "stopRequested" || (isCreate && isSaving)}
        variant="confirm"
      />

      {unsavedChangesDialog}
    </div>
  );
}
