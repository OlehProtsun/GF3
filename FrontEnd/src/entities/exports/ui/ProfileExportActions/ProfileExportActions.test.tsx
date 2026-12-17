import { StrictMode, useState } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { t } from "@shared/i18n";
import { ExcelIcon, PdfDocumentIcon } from "@shared/ui/icons";
import { exportsApi } from "../../api/exportsApi";
import { ContainerPdfExportDialog } from "../ContainerPdfExportDialog/ContainerPdfExportDialog";
import { ProfileExportActions } from "./ProfileExportActions";

const schedules = [
  { id: 3, name: "First schedule", year: 2026, month: 12, shopName: "Shop A", employeeCount: 6, assignedHoursText: "34h 0m" },
  { id: 5, name: "Second schedule", year: 2026, month: 11 },
  { id: 6, name: "Third schedule", year: 2026, month: 11 },
];
const file = { blob: new Blob([new Uint8Array(2048)], { type: "application/pdf" }), fileName: null, contentType: "application/pdf" };

function instrumentDownloads() {
  const names: string[] = [];
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    names.push(this.download);
  });
  const createObjectURL = vi.fn(() => "blob:test");
  const revokeObjectURL = vi.fn();
  vi.stubGlobal("URL", Object.assign(class extends URL {}, { createObjectURL, revokeObjectURL }));
  return { names, click, revokeObjectURL };
}

function deferredPdf() {
  let resolve!: (value: typeof file) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<typeof file>((complete, fail) => {
    resolve = complete;
    reject = fail;
  });
  return { promise, resolve, reject };
}

function ExportHarness() {
  const [trigger, setTrigger] = useState<HTMLButtonElement | null>(null);
  return (
    <>
      <ProfileExportActions onExportExcel={() => {}} onExportPdf={event => setTrigger(event.currentTarget)} />
      {trigger && <ContainerPdfExportDialog
        containerId={1}
        containerName="December"
        schedules={schedules}
        trigger={trigger}
        onClose={() => setTrigger(null)}
      />}
    </>
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("Manager export controls", () => {
  it("uses the Excel and PDF icons with accessible labels and disables both while preparing PDF", () => {
    const onExportExcel = vi.fn();
    const onExportPdf = vi.fn();
    const { rerender } = render(<ProfileExportActions onExportExcel={onExportExcel} onExportPdf={onExportPdf} />);
    const excel = screen.getByRole("button", { name: t("Export to Excel") });
    const pdf = screen.getByRole("button", { name: t("Export schedule to PDF") });
    const icons = render(<><ExcelIcon size={17} /><PdfDocumentIcon size={17} /></>);
    const [excelIcon, pdfIcon] = icons.container.querySelectorAll("svg");
    expect(excel.querySelector("svg")).toEqual(excelIcon);
    expect(pdf.querySelector("svg")).toEqual(pdfIcon);
    fireEvent.click(excel);
    fireEvent.click(pdf);
    expect(onExportExcel).toHaveBeenCalledOnce();
    expect(onExportPdf).toHaveBeenCalledOnce();

    rerender(<ProfileExportActions onExportExcel={onExportExcel} onExportPdf={onExportPdf} isPdfPending />);
    const pending = screen.getByRole("button", { name: t("Preparing PDF...") });
    expect(pending).toBeDisabled();
    expect(excel).toBeDisabled();
    fireEvent.click(pending);
    expect(onExportPdf).toHaveBeenCalledOnce();
  });

  it("prepares in sequence, counts failures and downloads cached files individually and in bulk", async () => {
    const { names, revokeObjectURL } = instrumentDownloads();
    const first = deferredPdf();
    const second = deferredPdf();
    const request = vi.spyOn(exportsApi, "exportGraphPdf")
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)
      .mockResolvedValue(file);
    render(<StrictMode><ExportHarness /></StrictMode>);
    fireEvent.click(screen.getByRole("button", { name: t("Export schedule to PDF") }));
    const dialog = screen.getByRole("dialog", { name: t("PDF export") });
    const progress = within(dialog).getByRole("progressbar");
    expect(dialog).toHaveAccessibleDescription(`December · ${t("{0} documents", 3)}`);
    expect(within(dialog).getAllByRole("listitem")).toHaveLength(3);
    expect(within(dialog).getByText("Shop A")).toBeVisible();
    expect(within(dialog).getByRole("button", { name: t("Download all ({0})", 0) })).toBeDisabled();
    expect(progress).toHaveAttribute("aria-valuenow", "0");
    await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
    expect(within(dialog).getByText(t("Preparing PDF..."))).toBeVisible();

    await act(() => first.resolve(file));
    expect(progress).toHaveAttribute("aria-valuenow", "1");
    expect(request).toHaveBeenCalledTimes(2);
    expect(within(dialog).getByText(t("{0} KB", 2))).toBeVisible();
    await act(() => second.reject(new Error("Schedule deleted")));
    expect(progress).toHaveAttribute("aria-valuenow", "3");
    expect(within(dialog).getByRole("status")).toHaveTextContent(t("Some PDFs could not be prepared"));
    expect(within(dialog).getByText("Schedule deleted")).toBeVisible();
    expect(names).toEqual([]);

    vi.useFakeTimers();
    fireEvent.click(within(dialog).getByRole("button", { name: t("Download PDF · {0}", schedules[0].name) }));
    fireEvent.click(within(dialog).getByRole("button", { name: t("Download all ({0})", 2) }));
    expect(names).toEqual(["first-schedule-3-2026-12.pdf", "first-schedule-3-2026-12.pdf", "third-schedule-6-2026-11.pdf"]);
    expect(request).toHaveBeenCalledTimes(3);
    expect(within(dialog).getByText(t("If your browser blocks multiple downloads, allow them or download each PDF individually."))).toBeVisible();
    vi.runAllTimers();
    expect(revokeObjectURL).toHaveBeenCalledTimes(3);
    vi.useRealTimers();

    const retry = within(dialog).getByRole("button", { name: t("Retry PDF · {0}", schedules[1].name) });
    fireEvent.click(retry);
    fireEvent.click(retry);
    await within(dialog).findByRole("button", { name: t("Download all ({0})", 3) });
    expect(request.mock.calls.map(call => call[1])).toEqual([3, 5, 6, 5]);
    expect(within(dialog).getByRole("button", { name: t("Refresh") })).toBeDisabled();
  });

  it("refreshes failed or changed files, preserves other cached files and reports download initiation failure", async () => {
    const { names, click, revokeObjectURL } = instrumentDownloads();
    const request = vi.spyOn(exportsApi, "exportGraphPdf").mockRejectedValueOnce(undefined).mockResolvedValue(file);
    const props = { containerId: 1, containerName: "December", onClose: vi.fn() };
    const { rerender } = render(<ContainerPdfExportDialog {...props} schedules={schedules} />);
    expect(await screen.findByText(t("Could not prepare PDF."))).toBeVisible();
    await screen.findByRole("button", { name: t("Download all ({0})", 2) });

    const updated = [schedules[0], { ...schedules[1], lastUpdatedAtUtc: "2026-12-15T12:00:00Z" }, schedules[2]];
    rerender(<ContainerPdfExportDialog {...props} schedules={updated} />);
    fireEvent.click(screen.getByRole("button", { name: t("Refresh") }));
    await screen.findByRole("button", { name: t("Download all ({0})", 3) });
    expect(request.mock.calls.map(call => call[1])).toEqual([3, 5, 6, 3, 5]);

    vi.useFakeTimers();
    click.mockImplementationOnce(() => { throw new Error("Cannot click"); });
    const download = screen.getByRole("button", { name: t("Download PDF · {0}", schedules[0].name) });
    fireEvent.click(download);
    expect(screen.getByRole("alert")).toHaveTextContent(t("Could not start the download. Try again."));
    expect(document.querySelector("a[download]")).toBeNull();
    fireEvent.click(download);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(names).toEqual(["first-schedule-3-2026-12.pdf"]);
    vi.runAllTimers();
    expect(revokeObjectURL).toHaveBeenCalledTimes(2);
  });

  it("aborts on close and unmount and discards late results after reopening", async () => {
    const old = deferredPdf();
    const current = deferredPdf();
    const request = vi.spyOn(exportsApi, "exportGraphPdf")
      .mockReturnValueOnce(old.promise)
      .mockReturnValueOnce(current.promise);
    const { unmount } = render(<ExportHarness />);
    const trigger = screen.getByRole("button", { name: t("Export schedule to PDF") });
    fireEvent.click(trigger);
    await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
    const close = screen.getByRole("button", { name: t("Close") });
    expect(close).toHaveFocus();
    fireEvent.click(close);
    expect(trigger).toHaveFocus();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(request.mock.calls[0][2]?.aborted).toBe(true);

    fireEvent.click(trigger);
    await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
    await act(() => old.resolve(file));
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "0");
    expect(request).toHaveBeenCalledTimes(2);
    unmount();
    expect(request.mock.calls[1][2]?.aborted).toBe(true);
    await act(() => current.resolve(file));
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("reports a complete failure and leaves bulk download disabled", async () => {
    vi.spyOn(exportsApi, "exportGraphPdf").mockRejectedValue(new Error("Server unavailable"));
    render(<ContainerPdfExportDialog containerId={1} containerName="December" schedules={schedules} onClose={vi.fn()} />);
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(t("Could not prepare PDFs")));
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "3");
    expect(screen.getByRole("button", { name: t("Download all ({0})", 0) })).toBeDisabled();
    expect(screen.getByRole("button", { name: t("Refresh") })).toBeEnabled();
  });
});
