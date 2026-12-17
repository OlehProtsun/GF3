import { beforeEach, describe, expect, test, vi } from "vitest";

const requestMock = vi.hoisted(() => vi.fn());

vi.mock("@shared/api/httpClient", () => ({
  request: requestMock,
}));

import { shiftSwapsApi } from "./shiftSwapsApi";

beforeEach(() => {
  requestMock.mockReset();
});

describe("shift swaps api", () => {
  test("manual setting has its own persisted endpoint", () => {
    const signal = new AbortController().signal;
    shiftSwapsApi.getManualHighlightSetting(1, 2, signal);
    expect(requestMock).toHaveBeenLastCalledWith("containers/1/graphs/2/shift-swaps/manual-highlight-setting", { signal });
    shiftSwapsApi.saveManualHighlightSetting(1, 2, "#AABBCC");
    expect(requestMock).toHaveBeenLastCalledWith("containers/1/graphs/2/shift-swaps/manual-highlight-setting", { method: "PUT", body: { highlightColor: "#AABBCC" } });
  });
  test("encodes candidate query times and posts the complete exchange preview unchanged", () => {
    const controller = new AbortController();
    shiftSwapsApi.listReturnCandidates({ sourceScheduleId: 1, sourceSlotId: 2, fromTime: "09:00", toTime: "16:30", targetEmployeeId: 3, page: 2 }, controller.signal);
    const [url, options] = requestMock.mock.calls[0];
    expect(new URLSearchParams(url.split("?")[1]).get("fromTime")).toBe("09:00");
    expect(new URLSearchParams(url.split("?")[1]).get("page")).toBe("2");
    expect(options.signal).toBe(controller.signal);
    const payload = { requestKind: "exchange" as const, scheduleId: 1, scheduleSlotId: 2, fromTime: "09:00", toTime: "16:30", targetEmployeeId: 3,
      returnScheduleId: 4, returnScheduleSlotId: 5, returnFromTime: "10:00", returnToTime: "17:30" };
    shiftSwapsApi.previewEmployee(payload, controller.signal);
    expect(requestMock).toHaveBeenLastCalledWith("employee-shift-swaps/preview", { method: "POST", body: payload, signal: controller.signal });
  });
  test("loads employee swap lists and available target employees with read signals", () => {
    const controller = new AbortController();

    shiftSwapsApi.listEmployee(controller.signal);
    shiftSwapsApi.listEmployees(controller.signal);

    expect(requestMock).toHaveBeenNthCalledWith(1, "employee-shift-swaps", { signal: controller.signal });
    expect(requestMock).toHaveBeenNthCalledWith(2, "employee-shift-swaps/employees", { signal: controller.signal });
  });

  test("creates accepts and cancels employee swap requests on the employee endpoints", () => {
    const payload = {
      scheduleId: 10,
      scheduleSlotId: 20,
      fromTime: "09:00",
      toTime: "13:00",
      targetEmployeeId: 7,
    };

    shiftSwapsApi.createEmployee(payload);
    shiftSwapsApi.acceptEmployee({ id: 5 });
    shiftSwapsApi.cancelEmployee(6);
    shiftSwapsApi.rejectEmployee(7);

    expect(requestMock).toHaveBeenNthCalledWith(1, "employee-shift-swaps", {
      method: "POST",
      body: payload,
    });
    expect(requestMock).toHaveBeenNthCalledWith(2, "employee-shift-swaps/5/accept", { method: "POST" });
    expect(requestMock).toHaveBeenNthCalledWith(3, "employee-shift-swaps/6/cancel", { method: "POST" });
    expect(requestMock).toHaveBeenNthCalledWith(4, "employee-shift-swaps/7/reject", { method: "POST" });
  });

  test("uses container graph endpoints for manager manual swaps and graph logs", () => {
    const controller = new AbortController();

    shiftSwapsApi.createManagerManual({
      containerId: 2,
      graphId: 10,
      manualColumnId: 77,
      dayOfMonth: 15,
      fromTime: "10:00",
      toTime: "14:00",
      targetEmployeeId: null,
    });
    shiftSwapsApi.cancelManagerManual(2, 10, 99);
    shiftSwapsApi.listGraphLog(2, 10, controller.signal);

    expect(requestMock).toHaveBeenNthCalledWith(1, "containers/2/graphs/10/shift-swaps/manual", {
      method: "POST",
      body: {
        manualColumnId: 77,
        dayOfMonth: 15,
        fromTime: "10:00",
        toTime: "14:00",
        targetEmployeeId: null,
      },
    });
    expect(requestMock).toHaveBeenNthCalledWith(2, "containers/2/graphs/10/shift-swaps/99/cancel", {
      method: "POST",
    });
    expect(requestMock).toHaveBeenNthCalledWith(3, "containers/2/graphs/10/shift-swaps", {
      signal: controller.signal,
    });
  });

  test("loads and saves the accepted swap highlight color for a graph", () => {
    const controller = new AbortController();

    shiftSwapsApi.getHighlightSetting(2, 10, controller.signal);
    shiftSwapsApi.saveHighlightSetting(2, 10, "#DBEAFE");

    expect(requestMock).toHaveBeenNthCalledWith(1, "containers/2/graphs/10/shift-swaps/highlight-setting", {
      signal: controller.signal,
    });
    expect(requestMock).toHaveBeenNthCalledWith(2, "containers/2/graphs/10/shift-swaps/highlight-setting", {
      method: "PUT",
      body: { highlightColor: "#DBEAFE" },
    });
  });

  test("uses the whole-container endpoint for manager swap maintenance", () => {
    const controller = new AbortController();

    shiftSwapsApi.listContainer(2, controller.signal);
    shiftSwapsApi.cancelContainer(2, 41);
    shiftSwapsApi.deleteContainer(2, 42);

    expect(requestMock).toHaveBeenNthCalledWith(1, "containers/2/shift-swaps", {
      signal: controller.signal,
    });
    expect(requestMock).toHaveBeenNthCalledWith(2, "containers/2/shift-swaps/41/cancel", { method: "POST" });
    expect(requestMock).toHaveBeenNthCalledWith(3, "containers/2/shift-swaps/42", { method: "DELETE" });
  });
});

test("custom acceptance sends the selected window", () => {
  shiftSwapsApi.acceptEmployee({ id: 5, fromTime: "09:00", toTime: "15:00" });
  expect(requestMock).toHaveBeenCalledWith("employee-shift-swaps/5/accept", { method: "POST", body: { fromTime: "09:00", toTime: "15:00" } });
});
