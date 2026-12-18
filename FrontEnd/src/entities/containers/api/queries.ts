import { t } from "@shared/i18n";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { Graph, GraphCellLock, GraphEmployee, GraphSlot } from "@entities/containers/model/types";
import { buildGraphWorkspaceSaveSlots, graphSaveFields, normalizeGraphCellLocks, normalizeGraphSlots } from "@entities/containers/model/graphSaveIntegrity";
import { stableSerialize } from "@shared/lib/stableSerialize";
import type { GraphMatrixCellMap } from "@entities/containers/model/graphWorkspace";
import { queryKeys } from "@shared/api/queryKeys";
import { graphEditorSaveMutationKey, isGraphSaveTrafficActive } from "@shared/api/graphSaveTraffic";
import { containersApi, managerGraphFillColorBindsApi, managerGraphTextColorBindsApi } from "./containersApi";
import type {
  GenerateGraphRequestDto,
  GenerateGraphPreviewRequestDto,
  SaveContainerDto,
  SaveGraphDto,
  SaveGraphEmployeeDto,
  SaveGraphSlotDto,
  SaveSchedulePresetDto,
  SaveManagerGraphFillColorBindDto,
  SaveManagerGraphTextColorBindDto,
  UpsertGraphCellStyleDto,
  UpdateGraphsPublicationDto,
} from "./dto";

export const useManagerGraphFillColorBindsQuery = () =>
  useQuery({
    queryKey: queryKeys.managerGraphFillColorBinds.current(),
    queryFn: ({ signal }) => managerGraphFillColorBindsApi.list(signal),
  });

export function useUpsertManagerGraphFillColorBindMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: SaveManagerGraphFillColorBindDto) => managerGraphFillColorBindsApi.upsert(payload),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.managerGraphFillColorBinds.current() }),
  });
}

export function useDeleteManagerGraphFillColorBindMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (id: number) => managerGraphFillColorBindsApi.remove(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.managerGraphFillColorBinds.current() }),
  });
}

export const useManagerGraphTextColorBindsQuery = () =>
  useQuery({
    queryKey: queryKeys.managerGraphTextColorBinds.current(),
    queryFn: ({ signal }) => managerGraphTextColorBindsApi.list(signal),
  });

export function useUpsertManagerGraphTextColorBindMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: SaveManagerGraphTextColorBindDto) => managerGraphTextColorBindsApi.upsert(payload),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.managerGraphTextColorBinds.current() }),
  });
}

export function useDeleteManagerGraphTextColorBindMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (id: number) => managerGraphTextColorBindsApi.remove(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.managerGraphTextColorBinds.current() }),
  });
}

export type SaveGraphWorkspaceEmployeeAssignment = {
  isPriority: boolean;
  id: number | null;
  employeeId: number;
  minHoursMonth?: number | null;
};

export type SaveGraphWorkspaceInput = {
  containerId: number;
  graphId: number | null;
  payload: SaveGraphDto;
  employeeAssignments: SaveGraphWorkspaceEmployeeAssignment[];
  cellMap: GraphMatrixCellMap;
  lockedCells?: GraphCellLock[];
  existingGraph?: Graph;
  existingEmployees?: GraphEmployee[];
  existingSlots?: GraphSlot[];
  verifySourceAssignments?: boolean;
  generationReceipt?: string | null;
  signal?: AbortSignal;
  runSaveRequest?: <T>(send: () => Promise<T>) => Promise<T>;
};

export type SaveGraphWorkspaceResult = {
  graphId: number;
};

export type GraphSlotsBatchResult = Record<number, GraphSlot[]>;

async function mapInPairs<T, R>(items: readonly T[], run: (item: T) => Promise<R>, signal?: AbortSignal): Promise<R[]> {
  const results: R[] = [];
  for (let i = 0; i < items.length; i += 2) {
    signal?.throwIfAborted();
    const pair = await Promise.allSettled(items.slice(i, i + 2).map(run));
    for (const result of pair) {
      if (result.status === "rejected") throw result.reason;
      results.push(result.value);
    }
  }
  return results;
}

async function syncGraphWorkspace({
  containerId,
  graphId,
  payload,
  employeeAssignments,
  cellMap,
  lockedCells,
  existingGraph,
  existingEmployees = [],
  existingSlots = [],
  verifySourceAssignments,
  generationReceipt,
  signal,
  runSaveRequest = send => send(),
}: SaveGraphWorkspaceInput): Promise<SaveGraphWorkspaceResult & { changed: boolean }> {
  signal?.throwIfAborted();
  let resolvedGraphId = graphId;
  let slotReceipt = generationReceipt;
  const previousLocks = normalizeGraphCellLocks(existingGraph?.lockedCells);
  const locksChanged = lockedCells !== undefined &&
    stableSerialize(normalizeGraphCellLocks(lockedCells)) !== stableSerialize(previousLocks);
  const expectedNote = existingGraph?.note ?? null;
  const nextNote = payload.note ?? null;
  const notePatch = existingGraph && locksChanged && nextNote !== expectedNote
    ? { expected: expectedNote, value: nextNote } : undefined;
  const graphPayload = notePatch ? { ...payload, note: expectedNote ?? undefined } : payload;
  const graphChanged = !existingGraph ||
    stableSerialize(graphSaveFields({ ...existingGraph, ...graphPayload, note: graphPayload.note })) !==
    stableSerialize(graphSaveFields(existingGraph));

  if (resolvedGraphId === null) {
    const createdGraph = await runSaveRequest(() => containersApi.createGraph(containerId,
      generationReceipt ? { ...payload, generationReceipt } : payload));
    resolvedGraphId = createdGraph.id;
    // The preview for a new draft is unbound. Never use it to classify a persisted graph directly.
    slotReceipt = generationReceipt ? createdGraph.generationReceipt : undefined;
  } else if (graphChanged) {
    await runSaveRequest(() => containersApi.updateGraph(containerId, resolvedGraphId as number, graphPayload));
  }

  const uniqueAssignments = [...employeeAssignments]
    .filter(assignment => Number.isInteger(assignment.employeeId) && assignment.employeeId > 0)
    .reduce<SaveGraphWorkspaceEmployeeAssignment[]>((accumulator, assignment) => {
      if (accumulator.some(item => item.employeeId === assignment.employeeId)) {
        return accumulator;
      }

      accumulator.push(assignment);
      return accumulator;
    }, []);

  const displayOrderByEmployeeId = new Map(
    uniqueAssignments.map((assignment, index) => [assignment.employeeId, index] as const),
  );
  const existingEmployeeByEmployeeId = new Map(existingEmployees.map(employee => [employee.employeeId, employee]));
  const selectedEmployeeIds = uniqueAssignments.map(assignment => assignment.employeeId);
  const selectedEmployeeIdSet = new Set(selectedEmployeeIds);

  const employeesToCreate = uniqueAssignments.filter(assignment => !existingEmployeeByEmployeeId.has(assignment.employeeId));
  const employeesToRemove = existingEmployees.filter(employee => !selectedEmployeeIdSet.has(employee.employeeId));

  if (employeesToCreate.length > 0) {
    const createdEmployees = await mapInPairs(employeesToCreate, employee =>
      runSaveRequest(() => containersApi.createGraphEmployee(containerId, resolvedGraphId as number, {
        employeeId: employee.employeeId,
        minHoursMonth: employee.minHoursMonth ?? null,
        isPriority: employee.isPriority,
        displayOrder: displayOrderByEmployeeId.get(employee.employeeId) ?? 0,
      })), signal,
    );

    createdEmployees.forEach(employee => {
      existingEmployeeByEmployeeId.set(employee.employeeId, employee);
    });
  }

  const employeesToUpdate = uniqueAssignments.flatMap(assignment => {
    const existingEmployee = existingEmployeeByEmployeeId.get(assignment.employeeId);
    const displayOrder = displayOrderByEmployeeId.get(assignment.employeeId);

    if (!existingEmployee || displayOrder === undefined) {
      return [];
    }

    const minHoursChanged = (existingEmployee.minHoursMonth ?? null) !== (assignment.minHoursMonth ?? null);
    const displayOrderChanged = existingEmployee.displayOrder !== displayOrder;

    if (!minHoursChanged && !displayOrderChanged && (existingEmployee.isPriority ?? false) === assignment.isPriority) {
      return [];
    }

    return [{ assignment, existingEmployee, displayOrder }];
  });

  if (employeesToUpdate.length > 0) {
    await mapInPairs(employeesToUpdate, ({ assignment, existingEmployee, displayOrder }) =>
      runSaveRequest(() => containersApi.updateGraphEmployee(containerId, resolvedGraphId as number, existingEmployee.id, {
        employeeId: assignment.employeeId,
        minHoursMonth: assignment.minHoursMonth ?? null,
        isPriority: assignment.isPriority,
        displayOrder,
      })), signal,
    );
  }

  const draft = buildGraphWorkspaceSaveSlots({
    scheduleId: resolvedGraphId as number,
    existingSlots,
    employeeIds: selectedEmployeeIds,
    year: payload.year,
    month: payload.month,
    cellMap,
  }, Boolean(existingGraph), lockedCells);

  if (Object.keys(draft.errors).length > 0) {
    throw new Error(Object.values(draft.errors)[0] ?? t("The schedule matrix contains invalid time ranges."));
  }

  const slotsChanged = graphId === null || !existingGraph ||
    stableSerialize(normalizeGraphSlots(draft.slots)) !== stableSerialize(normalizeGraphSlots(existingSlots));
  signal?.throwIfAborted();
  if (slotsChanged || locksChanged) {
    const expectedAssignments = verifySourceAssignments || locksChanged ? existingSlots.filter(slot => slot.employeeId != null)
      .map(slot => [slot.dayOfMonth, slot.employeeId, slot.fromTime, slot.toTime].join(",")).sort().join(";") : undefined;
    await runSaveRequest(() => containersApi.replaceGraphSlots(containerId, resolvedGraphId as number, {
      ...(expectedAssignments === undefined ? {} : { expectedAssignments }),
      ...(slotsChanged && slotReceipt ? { generationReceipt: slotReceipt } : {}),
      ...(locksChanged ? { expectedLockedCells: previousLocks, lockedCells, ...(notePatch ? { notePatch } : {}) } : {}),
      ...(slotsChanged ? { slots: draft.slots.map(slot => ({
        ...((locksChanged || previousLocks.length > 0) && !slot.employeeId && slot.id > 0 ? { existingSlotId: slot.id } : {}),
        dayOfMonth: slot.dayOfMonth,
        slotNo: slot.slotNo,
        fromTime: slot.fromTime,
        toTime: slot.toTime,
        employeeId: slot.employeeId ?? null,
        status: slot.status,
      })) } : {}),
    }));
  }

  if (employeesToRemove.length > 0) {
    await mapInPairs(employeesToRemove, employee =>
      runSaveRequest(() => containersApi.removeGraphEmployee(containerId, resolvedGraphId as number, employee.id)), signal,
    );
  }

  signal?.throwIfAborted();
  return {
    graphId: resolvedGraphId as number,
    changed: graphId === null || graphChanged || slotsChanged || locksChanged ||
      employeesToCreate.length > 0 || employeesToUpdate.length > 0 || employeesToRemove.length > 0,
  };
}

export const useContainersListQuery = (refreshKey?: string) =>
  useQuery({
    queryKey: refreshKey
      ? [...queryKeys.containers.list(), refreshKey]
      : queryKeys.containers.list(),
    staleTime: 300_000,
    // Keep the containers list request alive through StrictMode remounts in dev.
    queryFn: () => containersApi.list(),
  });

export const useContainerByIdQuery = (id: number | null, enabled = true) =>
  useQuery({
    queryKey: ["containers", "byId", id ?? 0],
    enabled: enabled && id !== null,
    cancelOnUnmount: true,
    queryFn: ({ signal }) => containersApi.byId(id as number, signal),
  });

export function useCreateContainerMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: SaveContainerDto) => containersApi.create(payload),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.containers.all }),
  });
}

export function useUpdateContainerMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: SaveContainerDto }) =>
      containersApi.update(id, payload),
    onSuccess: (_, variables) => {
      qc.invalidateQueries({ queryKey: queryKeys.containers.all });
      qc.invalidateQueries({ queryKey: queryKeys.containers.byId(variables.id) });
    },
  });
}

export function useDeleteContainerMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => containersApi.remove(id),
    onSuccess: (_, id) => {
      qc.invalidateQueries({ queryKey: queryKeys.containers.all });
      qc.invalidateQueries({ queryKey: queryKeys.containers.byId(id) });
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphs(id) });
      qc.invalidateQueries({ queryKey: queryKeys.containers.schedulePresets() });
    },
  });
}

export const useContainerGraphsQuery = (containerId: number | null, enabled = true) =>
  useQuery({
    queryKey: ["containers", containerId ?? 0, "graphs"],
    enabled: enabled && containerId !== null,
    cancelOnUnmount: true,
    queryFn: ({ signal }) => containersApi.listGraphs(containerId as number, signal),
  });

export const useSchedulePresetsQuery = (containerId: number | null, enabled = true) =>
  useQuery({
    queryKey: queryKeys.containers.schedulePresets(),
    enabled: enabled && Number.isInteger(containerId) && containerId !== null && containerId > 0,
    cancelOnUnmount: true,
    queryFn: ({ signal }) => containersApi.listSchedulePresets(containerId as number, signal),
  });

export function useCreateSchedulePresetMutation() {
  const qc = useQueryClient();

  return useMutation({
    mutationFn: ({ containerId, payload }: { containerId: number; payload: SaveSchedulePresetDto }) =>
      containersApi.createSchedulePreset(containerId, payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: queryKeys.containers.schedulePresets() });
    },
  });
}

export const useGraphByIdQuery = (containerId: number | null, graphId: number | null, enabled = true) =>
  useQuery({
    queryKey: queryKeys.containers.graphById(containerId ?? 0, graphId ?? 0),
    enabled: enabled && containerId !== null && graphId !== null,
    cancelOnUnmount: true,
    queryFn: ({ signal }) => containersApi.graphById(containerId as number, graphId as number, signal),
  });

export function useCreateGraphMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, payload }: { containerId: number; payload: SaveGraphDto }) =>
      containersApi.createGraph(containerId, payload),
    onSuccess: (_, variables) =>
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphs(variables.containerId) }),
  });
}

export function useUpdateGraphMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, graphId, payload }: { containerId: number; graphId: number; payload: SaveGraphDto }) =>
      containersApi.updateGraph(containerId, graphId, payload),
    onSuccess: (_, variables) => {
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphs(variables.containerId) });
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphById(variables.containerId, variables.graphId) });
    },
  });
}

export function useDeleteGraphMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, graphId }: { containerId: number; graphId: number }) =>
      containersApi.removeGraph(containerId, graphId),
    onSuccess: (_, variables) => {
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphs(variables.containerId) });
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphById(variables.containerId, variables.graphId) });
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphSlots(variables.containerId, variables.graphId) });
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphEmployees(variables.containerId, variables.graphId) });
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphCellStyles(variables.containerId, variables.graphId) });
    },
  });
}

export function useSaveGraphWorkspaceMutation() {
  const qc = useQueryClient();

  return useMutation({
    mutationKey: graphEditorSaveMutationKey,
    mutationFn: async (variables: SaveGraphWorkspaceInput): Promise<SaveGraphWorkspaceResult> => {
      const { graphId, changed } = await syncGraphWorkspace(variables);
      const { containerId } = variables;
      if (changed && !isGraphSaveTrafficActive(qc, containerId)) {
        const { containers } = queryKeys;
        if (!variables.existingGraph) {
          qc.invalidateQueries({ queryKey: containers.list() });
          qc.invalidateQueries({ queryKey: containers.byId(containerId), exact: true });
        }
        qc.invalidateQueries({ queryKey: containers.graphs(containerId), exact: true });
        for (const key of [containers.graphById, containers.graphEmployees, containers.graphSlots, containers.graphCellStyles, containers.graphVersions]) {
          qc.invalidateQueries({ queryKey: key(containerId, graphId), exact: true });
        }
        const batches = containers.graphSlotsBatches(containerId);
        qc.invalidateQueries({ queryKey: batches, predicate: ({ queryKey }) => queryKey.slice(batches.length).includes(graphId) });
        qc.invalidateQueries({ queryKey: containers.graphRecordsPrefix(containerId) });
        qc.invalidateQueries({ queryKey: queryKeys.employeeSchedules.all });
        qc.invalidateQueries({ queryKey: queryKeys.shiftSwaps.all });
      }
      return { graphId };
    },
  });
}

export function useUpdateGraphsPublicationMutation() {
  const qc = useQueryClient();

  return useMutation({
    mutationFn: ({ containerId, payload }: { containerId: number; payload: UpdateGraphsPublicationDto }) =>
      containersApi.updateGraphsPublication(containerId, payload),
    onSuccess: (_, variables) => {
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphs(variables.containerId) });
      qc.invalidateQueries({ queryKey: queryKeys.employeeSchedules.all });
      qc.invalidateQueries({ queryKey: queryKeys.shiftSwaps.all });
    },
  });
}

export const useGenerateGraphMutation = () =>
  useMutation({
    mutationFn: ({ containerId, graphId, payload }: { containerId: number; graphId: number; payload: GenerateGraphRequestDto }) =>
      containersApi.generateGraph(containerId, graphId, payload),
  });

export const useGenerateGraphPreviewMutation = () =>
  useMutation({
    mutationFn: ({ containerId, payload }: { containerId: number; payload: GenerateGraphPreviewRequestDto }) =>
      containersApi.generateGraphPreview(containerId, payload),
  });

export const useGraphSlotsQuery = (containerId: number | null, graphId: number | null, enabled = true) =>
  useQuery({
    queryKey: queryKeys.containers.graphSlots(containerId ?? 0, graphId ?? 0),
    enabled: enabled && containerId !== null && graphId !== null,
    cancelOnUnmount: true,
    queryFn: ({ signal }) => containersApi.listGraphSlots(containerId as number, graphId as number, signal),
  });

export const useGraphVersionsQuery = (
  containerId: number | null,
  graphId: number | null,
  enabled = true,
) => useQuery({
  queryKey: queryKeys.containers.graphVersions(containerId ?? 0, graphId ?? 0),
  enabled: enabled && containerId !== null && graphId !== null,
  queryFn: ({ signal }) => containersApi.listGraphVersions(containerId as number, graphId as number, signal),
});

export function useCheckoutGraphVersionMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({ containerId, graphId, versionId }: { containerId: number; graphId: number; versionId: number }) =>
      containersApi.checkoutGraphVersion(containerId, graphId, versionId),
    onSuccess: (_, variables) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.containers.graphVersions(variables.containerId, variables.graphId) });
      queryClient.invalidateQueries({ queryKey: queryKeys.containers.graphs(variables.containerId) });
      queryClient.invalidateQueries({ queryKey: queryKeys.containers.graphById(variables.containerId, variables.graphId) });
      queryClient.invalidateQueries({ queryKey: queryKeys.containers.graphEmployees(variables.containerId, variables.graphId) });
      queryClient.invalidateQueries({ queryKey: queryKeys.containers.graphSlots(variables.containerId, variables.graphId) });
      queryClient.invalidateQueries({ queryKey: queryKeys.containers.graphCellStyles(variables.containerId, variables.graphId) });
      queryClient.invalidateQueries({ queryKey: queryKeys.employeeSchedules.all });
      queryClient.invalidateQueries({ queryKey: queryKeys.shiftSwaps.all });
    },
  });
}

export function useDeleteGraphVersionMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({ containerId, graphId, versionId }: { containerId: number; graphId: number; versionId: number }) =>
      containersApi.removeGraphVersion(containerId, graphId, versionId),
    onSuccess: (_, variables) => queryClient.invalidateQueries({
      queryKey: queryKeys.containers.graphVersions(variables.containerId, variables.graphId),
    }),
  });
}

export const useGraphSlotsBatchQuery = (containerId: number | null, graphIds: number[], enabled = true) => {
  const client = useQueryClient();
  const normalizedGraphIds = [...new Set(
    graphIds.filter(graphId => Number.isInteger(graphId) && graphId > 0),
  )].sort((left, right) => left - right);

  return useQuery({
    queryKey: queryKeys.containers.graphSlotsBatch(containerId ?? 0, normalizedGraphIds),
    enabled: enabled && containerId !== null && normalizedGraphIds.length > 0,
    cancelOnUnmount: true,
    staleTime: 30_000,
    retry: 0,
    queryFn: async ({ signal }) => {
      const id = containerId as number;
      const slotEntries = await mapInPairs(normalizedGraphIds, async graphId => {
        const key = queryKeys.containers.graphSlots(id, graphId);
        const cached = client.getQueryState<GraphSlot[]>(key);
        if (cached.data !== undefined && cached.updatedAt !== 0 && Date.now() - cached.updatedAt < 30_000) {
          return [graphId, cached.data] as const;
        }

        const release = client.observeQuery(key, true);
        signal.addEventListener("abort", release, { once: true });
        try {
          const slots = await client.fetchQuery(key, ({ signal: slotSignal }) => containersApi.listGraphSlots(id, graphId, slotSignal));
          return [graphId, slots] as const;
        } finally {
          signal.removeEventListener("abort", release);
          if (!signal.aborted) release();
        }
      }, signal);

      return slotEntries.reduce<GraphSlotsBatchResult>((accumulator, [graphId, slots]) => {
        accumulator[graphId] = slots;
        return accumulator;
      }, {});
    },
  });
};

export function useCreateGraphSlotMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, graphId, payload }: { containerId: number; graphId: number; payload: SaveGraphSlotDto }) =>
      containersApi.createGraphSlot(containerId, graphId, payload),
    onSuccess: (_, variables) =>
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphSlots(variables.containerId, variables.graphId) }),
  });
}

export function useUpdateGraphSlotMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, graphId, slotId, payload }: { containerId: number; graphId: number; slotId: number; payload: SaveGraphSlotDto }) =>
      containersApi.updateGraphSlot(containerId, graphId, slotId, payload),
    onSuccess: (_, variables) =>
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphSlots(variables.containerId, variables.graphId) }),
  });
}

export function useDeleteGraphSlotMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, graphId, slotId }: { containerId: number; graphId: number; slotId: number }) =>
      containersApi.removeGraphSlot(containerId, graphId, slotId),
    onSuccess: (_, variables) =>
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphSlots(variables.containerId, variables.graphId) }),
  });
}

export const useGraphEmployeesQuery = (containerId: number | null, graphId: number | null, enabled = true) =>
  useQuery({
    queryKey: queryKeys.containers.graphEmployees(containerId ?? 0, graphId ?? 0),
    enabled: enabled && containerId !== null && graphId !== null,
    cancelOnUnmount: true,
    queryFn: ({ signal }) => containersApi.listGraphEmployees(containerId as number, graphId as number, signal),
  });

export function useCreateGraphEmployeeMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, graphId, payload }: { containerId: number; graphId: number; payload: SaveGraphEmployeeDto }) =>
      containersApi.createGraphEmployee(containerId, graphId, payload),
    onSuccess: (_, variables) =>
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphEmployees(variables.containerId, variables.graphId) }),
  });
}

export function useUpdateGraphEmployeeMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, graphId, graphEmployeeId, payload }: { containerId: number; graphId: number; graphEmployeeId: number; payload: SaveGraphEmployeeDto }) =>
      containersApi.updateGraphEmployee(containerId, graphId, graphEmployeeId, payload),
    onSuccess: (_, variables) =>
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphEmployees(variables.containerId, variables.graphId) }),
  });
}

export function useDeleteGraphEmployeeMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, graphId, graphEmployeeId }: { containerId: number; graphId: number; graphEmployeeId: number }) =>
      containersApi.removeGraphEmployee(containerId, graphId, graphEmployeeId),
    onSuccess: (_, variables) =>
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphEmployees(variables.containerId, variables.graphId) }),
  });
}

export const useGraphCellStylesQuery = (containerId: number | null, graphId: number | null, enabled = true) =>
  useQuery({
    queryKey: queryKeys.containers.graphCellStyles(containerId ?? 0, graphId ?? 0),
    enabled: enabled && containerId !== null && graphId !== null,
    cancelOnUnmount: true,
    queryFn: ({ signal }) => containersApi.listGraphCellStyles(containerId as number, graphId as number, signal),
  });

export function useUpsertGraphCellStyleMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, graphId, payload }: { containerId: number; graphId: number; payload: UpsertGraphCellStyleDto }) =>
      containersApi.upsertGraphCellStyle(containerId, graphId, payload),
    onSuccess: (_, variables) =>
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphCellStyles(variables.containerId, variables.graphId) }),
  });
}

export function useDeleteGraphCellStyleMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, graphId, styleId }: { containerId: number; graphId: number; styleId: number }) =>
      containersApi.removeGraphCellStyle(containerId, graphId, styleId),
    onSuccess: (_, variables) =>
      qc.invalidateQueries({ queryKey: queryKeys.containers.graphCellStyles(variables.containerId, variables.graphId) }),
  });
}
