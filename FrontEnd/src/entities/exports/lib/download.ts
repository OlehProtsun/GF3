import { ApiError } from "@shared/api/httpClient";
import { exportsApi } from "../api/exportsApi";
import type { ExportFile } from "../model/types";

type ExportKind = "excel" | "pdf";

function buildSafeName(value: string, fallback: string) {
  const safeName = value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");

  return safeName || fallback;
}

export function buildGraphExportFallbackFilename(kind: ExportKind, graphName: string, year: number, month: number) {
  const suffix = `${year}-${String(month).padStart(2, "0")}`;
  const extension = kind === "excel" ? "xlsx" : "pdf";

  return `${buildSafeName(graphName, "schedule")}-${suffix}.${extension}`;
}

export function buildContainerExportFallbackFilename(containerName: string) {
  return `${buildSafeName(containerName, "container")}.xlsx`;
}

export function downloadExportFile(file: ExportFile, fallbackFileName: string) {
  const fileName = file.fileName?.trim() || fallbackFileName;
  const url = URL.createObjectURL(file.blob);
  const anchor = document.createElement("a");

  anchor.href = url;
  anchor.download = fileName;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();

  window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
}

export async function downloadGraphPdfs(containerId: number, graphs: readonly { id: number; name: string; year: number; month: number }[]) {
  const failures: { name: string; error: unknown }[] = [];
  for (const graph of graphs) {
    try {
      const file = await exportsApi.exportGraphPdf(containerId, graph.id);
      downloadExportFile(file, buildGraphExportFallbackFilename("pdf", `${graph.name}-${graph.id}`, graph.year, graph.month));
    } catch (error) {
      failures.push({ name: graph.name, error });
    }
  }
  return failures;
}

export function getExportErrorMessage(error: unknown, fallbackMessage: string) {
  if (error instanceof ApiError) {
    return error.message;
  }

  if (error instanceof Error && error.message.trim()) {
    return error.message;
  }

  return fallbackMessage;
}

export function runMutation<TData, TVariables>(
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
