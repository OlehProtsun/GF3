import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { queryKeys } from "@shared/api/queryKeys";
import { graphEditorSaveMutationKey, isGraphSaveTrafficActive } from "@shared/api/graphSaveTraffic";
import type { AcceptShiftSwapInput, CreateManagerShiftSwapInput, CreateShiftSwapInput, ShiftSwap } from "../model/types";
import { shiftSwapsApi } from "./shiftSwapsApi";
import type { ShiftSwapCandidateParams, SwapWizardRequest } from "../model/types";

export const useShiftSwapReturnCandidatesQuery = (params: ShiftSwapCandidateParams | null) => useQuery({
  queryKey: queryKeys.shiftSwaps.candidates(params),
  enabled: params !== null,
  staleTime: 0,
  queryFn: async ({ signal }) => {
    const items = [];
    let result;
    for (let page = 1; !result || result.hasMore; page++) {
      result = await shiftSwapsApi.listReturnCandidates({ ...params!, page }, signal);
      items.push(...result.items);
      if (!result.hasMore) break;
    }
    return { ...result!, items, hasMore: false };
  },
});

export const useShiftSwapPreviewQuery = (payload: SwapWizardRequest | null, enabled = true) => useQuery({
  queryKey: queryKeys.shiftSwaps.preview(payload),
  enabled: enabled && payload !== null,
  staleTime: 0,
  queryFn: ({ signal }) => shiftSwapsApi.previewEmployee(payload!, signal),
});

export const useEmployeeShiftSwapsQuery = (enabled = true) =>
  useQuery({
    queryKey: queryKeys.shiftSwaps.employee(),
    enabled,
    staleTime: 30_000,
    queryFn: ({ signal }) => shiftSwapsApi.listEmployee(signal),
  });

export const useEmployeeShiftSwapEmployeesQuery = () =>
  useQuery({
    queryKey: queryKeys.shiftSwaps.employees(),
    staleTime: 300_000,
    queryFn: ({ signal }) => shiftSwapsApi.listEmployees(signal),
  });

export const useGraphShiftSwapLogQuery = (containerId: number | null, graphId: number | null, enabled = true) =>
  useQuery({
    queryKey: queryKeys.shiftSwaps.graphLog(containerId ?? 0, graphId ?? 0),
    enabled: enabled && containerId !== null && graphId !== null,
    staleTime: 30_000,
    queryFn: ({ signal }) => shiftSwapsApi.listGraphLog(containerId as number, graphId as number, signal),
  });

export const useGraphShiftSwapHighlightSettingQuery = (containerId: number | null, graphId: number | null) =>
  useQuery({
    queryKey: queryKeys.shiftSwaps.graphHighlightSetting(containerId ?? 0, graphId ?? 0),
    enabled: Number.isInteger(containerId) && containerId !== null && containerId > 0 && Number.isInteger(graphId) && graphId !== null && graphId > 0,
    staleTime: 300_000,
    queryFn: ({ signal }) => shiftSwapsApi.getHighlightSetting(containerId as number, graphId as number, signal),
  });

export function useSaveGraphShiftSwapHighlightSettingMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, graphId, highlightColor }: { containerId: number; graphId: number; highlightColor: string }) =>
      shiftSwapsApi.saveHighlightSetting(containerId, graphId, highlightColor),
    onSuccess: (data, payload) =>
      queryClient.setQueryData(queryKeys.shiftSwaps.graphHighlightSetting(payload.containerId, payload.graphId), data),
  });
}

export const useGraphManualShiftHighlightSettingQuery = (containerId: number | null, graphId: number | null) =>
  useQuery({
    queryKey: queryKeys.shiftSwaps.graphManualHighlightSetting(containerId ?? 0, graphId ?? 0),
    enabled: Number.isInteger(containerId) && containerId !== null && containerId > 0 && Number.isInteger(graphId) && graphId !== null && graphId > 0,
    staleTime: 300_000,
    queryFn: ({ signal }) => shiftSwapsApi.getManualHighlightSetting(containerId as number, graphId as number, signal),
  });

export function useSaveGraphManualShiftHighlightSettingMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, graphId, highlightColor }: { containerId: number; graphId: number; highlightColor: string }) =>
      shiftSwapsApi.saveManualHighlightSetting(containerId, graphId, highlightColor),
    onSuccess: (data, payload) =>
      queryClient.setQueryData(queryKeys.shiftSwaps.graphManualHighlightSetting(payload.containerId, payload.graphId), data),
  });
}

export const useContainerShiftSwapsQuery = (
  containerId: number | null,
  enabled = true,
) =>
  useQuery({
    queryKey: queryKeys.shiftSwaps.container(containerId ?? 0),
    enabled: enabled && containerId !== null,
    staleTime: 30_000,
    queryFn: ({ signal }) => shiftSwapsApi.listContainer(containerId as number, signal),
  });

export function useCreateEmployeeShiftSwapMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: CreateShiftSwapInput) => shiftSwapsApi.createEmployee(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.shiftSwaps.employee() });
      queryClient.invalidateQueries({ queryKey: ["shiftSwaps", "returnCandidates"] });
      queryClient.invalidateQueries({ queryKey: ["shiftSwaps", "preview"], refetchType: "none" });
      queryClient.invalidateQueries({ queryKey: queryKeys.employeeSchedules.all });
    },
  });
}

export function useCreateManagerManualShiftSwapMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationKey: graphEditorSaveMutationKey,
    mutationFn: (payload: CreateManagerShiftSwapInput) => shiftSwapsApi.createManagerManual(payload),
    onSuccess: (_data, payload) => {
      if (!isGraphSaveTrafficActive(queryClient, payload.containerId)) {
        queryClient.invalidateQueries({ queryKey: queryKeys.shiftSwaps.all });
      }
    },
  });
}

export function useCancelManagerManualShiftSwapMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({ containerId, graphId, id }: { containerId: number; graphId: number; id: number }) =>
      shiftSwapsApi.cancelManagerManual(containerId, graphId, id),
    onSuccess: (_data, payload) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.shiftSwaps.graphLog(payload.containerId, payload.graphId) });
      queryClient.invalidateQueries({ queryKey: queryKeys.shiftSwaps.all });
      queryClient.invalidateQueries({ queryKey: queryKeys.containers.graphSlots(payload.containerId, payload.graphId) });
    },
  });
}

export function useRefreshManagerManualShiftSwapMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({ containerId, graphId, id, expectedPublishedAtUtc }: {
      containerId: number; graphId: number; id: number; expectedPublishedAtUtc: string;
    }) => shiftSwapsApi.refreshManagerManual(containerId, graphId, id, expectedPublishedAtUtc),
    onSuccess: (_data, payload) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.shiftSwaps.graphLog(payload.containerId, payload.graphId) });
      queryClient.invalidateQueries({ queryKey: queryKeys.shiftSwaps.all });
    },
  });
}

export function useCancelContainerShiftSwapMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({ containerId, id }: { containerId: number; id: number }) =>
      shiftSwapsApi.cancelContainer(containerId, id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.shiftSwaps.all });
    },
  });
}

export function useDeleteContainerShiftSwapMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({ containerId, id }: { containerId: number; id: number }) =>
      shiftSwapsApi.deleteContainer(containerId, id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.shiftSwaps.all });
    },
  });
}

export function useAcceptEmployeeShiftSwapMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (input: AcceptShiftSwapInput) => shiftSwapsApi.acceptEmployee(input),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.shiftSwaps.all });
      queryClient.invalidateQueries({ queryKey: ["shiftSwaps", "returnCandidates"] });
      queryClient.invalidateQueries({ queryKey: ["shiftSwaps", "preview"] });
      queryClient.invalidateQueries({ queryKey: queryKeys.employeeSchedules.all });
      queryClient.invalidateQueries({ queryKey: queryKeys.containers.all });
    },
  });
}

export function useRejectEmployeeShiftSwapMutation() {
  const queryClient = useQueryClient();
  const employeeSwapsKey = queryKeys.shiftSwaps.employee();

  return useMutation({
    mutationFn: (id: number) => shiftSwapsApi.rejectEmployee(id),
    onSuccess: (_swap, id) => {
      const current = queryClient.getQueryState<ShiftSwap[]>(employeeSwapsKey).data;
      if (current) queryClient.setQueryData(employeeSwapsKey, current.filter(swap => swap.id !== id));
      void queryClient.invalidateQueries({ queryKey: employeeSwapsKey });
      void queryClient.invalidateQueries({ queryKey: ["shiftSwaps", "returnCandidates"] });
      void queryClient.invalidateQueries({ queryKey: ["shiftSwaps", "preview"], refetchType: "none" });
      void queryClient.invalidateQueries({ queryKey: queryKeys.shiftSwaps.employeeApprovals() });
      void queryClient.invalidateQueries({ queryKey: queryKeys.home.navBadges() });
    },
    onError: () => { void queryClient.invalidateQueries({ queryKey: employeeSwapsKey }); },
  });
}

export function useCancelEmployeeShiftSwapMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (id: number) => shiftSwapsApi.cancelEmployee(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.shiftSwaps.employee() });
    },
  });
}
