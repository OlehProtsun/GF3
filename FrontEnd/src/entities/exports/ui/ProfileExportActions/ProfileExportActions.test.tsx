import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { t } from "@shared/i18n";
import { exportsApi } from "../../api/exportsApi";
import { downloadGraphPdfs } from "../../lib/download";
import { ProfileExportActions } from "./ProfileExportActions";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("Manager export controls", () => {
  it("offers Excel and direct PDF, and disables both while preparing PDF", () => {
    const onExportExcel = vi.fn();
    const onExportPdf = vi.fn();
    const { rerender } = render(<ProfileExportActions onExportExcel={onExportExcel} onExportPdf={onExportPdf} />);
    fireEvent.click(screen.getByRole("button", { name: t("Export to Excel") }));
    fireEvent.click(screen.getByRole("button", { name: t("Export schedule to PDF") }));
    expect(onExportExcel).toHaveBeenCalledOnce();
    expect(onExportPdf).toHaveBeenCalledOnce();
    expect(screen.getAllByRole("button")).toHaveLength(2);

    rerender(<ProfileExportActions onExportExcel={onExportExcel} onExportPdf={onExportPdf} isPdfPending />);
    const pending = screen.getByRole("button", { name: t("Preparing PDF...") });
    expect(pending).toBeDisabled();
    expect(screen.getByRole("button", { name: t("Export to Excel") })).toBeDisabled();
    fireEvent.click(pending);
    expect(onExportPdf).toHaveBeenCalledOnce();
  });

  it("downloads separate files sequentially, continues after failure and revokes URLs", async () => {
    vi.useFakeTimers();
    const downloaded: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      downloaded.push(this.download);
    });
    const createObjectURL = vi.fn(() => "blob:test");
    const revokeObjectURL = vi.fn();
    vi.stubGlobal("URL", Object.assign(class extends URL {}, { createObjectURL, revokeObjectURL }));
    const file = { blob: new Blob([], { type: "application/pdf" }), fileName: null, contentType: "application/pdf" };
    const failure = new Error("Schedule deleted");
    let finishFirst!: (result: typeof file) => void;
    const request = vi.spyOn(exportsApi, "exportGraphPdf")
      .mockImplementationOnce(() => new Promise(resolve => { finishFirst = resolve; }))
      .mockRejectedValueOnce(failure)
      .mockResolvedValueOnce(file);
    const graphs = [3, 5, 6].map(id => ({ id, name: "同名", year: 2026, month: 12 }));

    expect(await downloadGraphPdfs(1, [])).toEqual([]);
    expect(request).not.toHaveBeenCalled();
    const batch = downloadGraphPdfs(1, graphs);
    expect(request.mock.calls).toEqual([[1, 3]]);
    finishFirst(file);
    expect(await batch).toEqual([{ name: "同名", error: failure }]);
    expect(request.mock.calls).toEqual([[1, 3], [1, 5], [1, 6]]);
    expect(downloaded).toEqual(["3-2026-12.pdf", "6-2026-12.pdf"]);
    expect(createObjectURL).toHaveBeenCalledTimes(2);
    vi.runAllTimers();
    expect(revokeObjectURL).toHaveBeenCalledTimes(2);
  });
});
