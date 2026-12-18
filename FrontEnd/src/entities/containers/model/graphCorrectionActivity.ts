import type { ShiftCorrectionRequest } from "@entities/shift-corrections/model/types";
import { getGraphCellKey, normalizeGraphSwapCellValue, type GraphMatrixCellMap } from "./graphWorkspace";

type GraphCorrectionScope = { id: number | null; containerId: number | null; year: number; month: number };

/** A badge is evidence of active server-side correction lineage, not simply matching historical times. */
export function getActiveGraphApprovalsByCell(
  requests: readonly ShiftCorrectionRequest[],
  graph: GraphCorrectionScope,
  cells: GraphMatrixCellMap,
  protectedValues?: ReadonlyMap<string, string>,
) {
  const active = new Map<string, ShiftCorrectionRequest>();
  for (const request of requests) {
    if (request.status !== "approved" || request.activeGraphCellValue == null ||
        request.scheduleId !== graph.id || request.containerId !== graph.containerId ||
        request.year !== graph.year || request.month !== graph.month) continue;
    const key = getGraphCellKey(request.employeeId, request.dayOfMonth);
    if (normalizeGraphSwapCellValue(protectedValues?.get(key) ?? cells[key] ?? "") ===
        normalizeGraphSwapCellValue(request.activeGraphCellValue)) active.set(key, request);
  }
  return active;
}
