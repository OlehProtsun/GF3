import { useMutation } from "@tanstack/react-query";
import { exportsApi } from "./exportsApi";
import type { ExportOptions } from "@entities/exports/model/types";

export const useExportGraphExcelMutation = () => useMutation({ mutationFn: ({ containerId, graphId, options }: { containerId: number; graphId: number; options?: ExportOptions }) => exportsApi.exportGraphExcel(containerId, graphId, options) });
export const useExportGraphPdfMutation = () => useMutation({ mutationFn: ({ containerId, graphId }: { containerId: number; graphId: number }) => exportsApi.exportGraphPdf(containerId, graphId) });
export const useExportContainerExcelMutation = () => useMutation({ mutationFn: ({ containerId, options }: { containerId: number; options?: ExportOptions }) => exportsApi.exportContainerExcel(containerId, options) });
