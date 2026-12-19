import { beforeEach as beforeEnglishTest } from "vitest";
import { setLanguage as setTestLanguage } from "@shared/i18n";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { BrowserRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { EmployeeSchedule } from "@entities/employee-schedule";
import { EmployeeSchedulePage } from "./EmployeeSchedulePage";
import styles from "./EmployeeSchedulePage.module.css";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { PublicHolidayVisibilityProvider } from "@app/providers/PublicHolidayVisibilityProvider";
import { ApiError } from "@shared/api/httpClient";
import { publicHolidaySettingsApi } from "@entities/public-holidays/api/publicHolidaySettingsApi";

beforeEnglishTest(() => setTestLanguage("en"));
vi.mock("@entities/urlop", async importOriginal => ({ ...await importOriginal<typeof import("@entities/urlop")>(),
  useEmployeeApprovedUrlopQuery: () => ({ data: mocks.approvedUrlop(), error: null }),
}));

const mocks = vi.hoisted(() => ({
  scheduleQuery: vi.fn(),
  candidatesQuery: vi.fn(),
  exportPdf: vi.fn(),
  listPublic: vi.fn(),
  getPublic: vi.fn(),
  exportPublicPdf: vi.fn(),
  downloadPdf: vi.fn(),
  matrix: vi.fn(),
  scrollIntoView: vi.fn(),
  approvedUrlop: vi.fn(),
  saveColumnOrder: vi.fn(),
  uiStateQuery: {
    data: { scheduleColumnOrders: {}, readNotificationIds: [] },
    refetch: vi.fn(),
  },
}));

vi.mock("@entities/employee-schedule/api/employeeScheduleApi", () => ({
  employeeScheduleApi: { exportPdf: mocks.exportPdf, listPublic: mocks.listPublic, getPublic: mocks.getPublic, exportPublicPdf: mocks.exportPublicPdf },
}));
vi.mock("@entities/exports/lib/download", () => ({ downloadExportFile: mocks.downloadPdf }));

vi.mock("@app/providers/AuthProvider", () => ({
  useAuth: () => ({
    session: {
      employeeId: 12,
      displayName: "Zoe Young",
      userName: "zoe",
    },
  }),
}));

vi.mock("@entities/employee-schedule", () => ({
  useEmployeeScheduleListQuery: () => mocks.scheduleQuery(),
}));

vi.mock("@entities/shift-corrections", () => ({
  useEmployeeCorrectionSchedulesQuery: (enabled: boolean) => mocks.candidatesQuery(enabled),
  useEmployeeShiftCorrectionsQuery: () => ({ data: [], isLoading: false, isError: false }),
  useCreateShiftCorrectionMutation: () => ({ mutate: vi.fn(), isPending: false, error: null }),
}));
vi.mock("@entities/shift-swaps", () => ({
  useEmployeeShiftSwapsQuery: () => ({ data: [], isLoading: false, isError: false }),
}));

vi.mock("@entities/employee-ui-state", () => ({
  employeeUiStateApi: {
    saveScheduleColumnOrder: mocks.saveColumnOrder,
  },
  useEmployeeUiStateQuery: () => mocks.uiStateQuery,
}));
vi.mock("@entities/containers/ui/ContainerGraphMatrix", () => ({
  ContainerGraphMatrix: (props: {
    title: ReactNode;
    icon?: ReactNode;
    headerCenterSlot?: ReactNode;
    headerRightSlot?: ReactNode;
    graph: EmployeeSchedule;
    columns: Array<{ employeeId: number; label: string }>;
    cellMap: Record<string, string>;
    onColumnHeaderClick?: (column: { employeeId: number; label: string }) => void;
  }) => {
    mocks.matrix(props);

    return (
      <section data-testid="schedule-matrix">
        {props.icon}
        <h2>{props.title}</h2>
        {props.headerCenterSlot}
        {props.headerRightSlot}
        <span>{props.graph.name}</span>
        <span>{props.columns.map(column => column.label).join(", ")}</span>
        {props.onColumnHeaderClick
          ? props.columns.map(column => (
            <button
              key={column.employeeId}
              type="button"
              aria-label={"Customize " + column.label}
              onClick={() => props.onColumnHeaderClick?.(column)}
            >
              {column.label}
            </button>
          ))
          : null}
        <span>{JSON.stringify(props.cellMap)}</span>
      </section>
    );
  },
}));

const schedules: EmployeeSchedule[] = [
  {
    id: 1,
    containerId: 2,
    containerName: "Main Container",
    shopId: 4,
    shopName: "Central Shop",
    name: "May Schedule",
    year: 2026,
    month: 5,
    publicationStatus: "public",
    lastUpdatedAtUtc: "2026-06-28T12:45:00Z",
    employees: [
      {
        id: 10,
        employeeId: 12,
        firstName: "Zoe",
        lastName: "Young",
        displayName: "Zoe Young",
        minHoursMonth: 80,
        displayOrder: 2,
      },
      {
        id: 11,
        employeeId: 7,
        firstName: "Adam",
        lastName: "Blue",
        displayName: "Adam Blue",
        minHoursMonth: 60,
        displayOrder: 1,
      },
    ],
    relatedScheduleAssignments: [
      { employeeId: 7, dayOfMonth: 13, scheduleId: 2, scheduleName: "Second May Schedule" },
      { employeeId: 12, dayOfMonth: 10, scheduleId: 2, scheduleName: "Second May Schedule" },
      { employeeId: 12, dayOfMonth: 10, scheduleId: 3, scheduleName: "Late May Schedule" },
    ],
    slots: [
      { id: 1, dayOfMonth: 10, slotNo: 1, employeeId: 12, fromTime: "08:00", toTime: "12:00", status: "ASSIGNED" },
      { id: 2, dayOfMonth: 11, slotNo: 1, employeeId: 12, fromTime: "22:00", toTime: "02:00", status: "ASSIGNED" },
      { id: 3, dayOfMonth: 12, slotNo: 1, employeeId: 7, fromTime: "09:00", toTime: "13:00", status: "ASSIGNED" },
    ],
  },
  {
    id: 2,
    containerId: 3,
    containerName: "Second Container",
    shopId: 5,
    shopName: "North Shop",
    name: "Second May Schedule",
    year: 2026,
    month: 5,
    publicationStatus: "public",
    employees: [
      {
        id: 12,
        employeeId: 12,
        firstName: "Zoe",
        lastName: "Young",
        displayName: "Zoe Young",
        minHoursMonth: null,
        displayOrder: 1,
      },
    ],
    slots: [
      { id: 4, dayOfMonth: 10, slotNo: 1, employeeId: 12, fromTime: "13:00", toTime: "17:00", status: "ASSIGNED" },
    ],
  },
];

function renderPage() {
  window.history.replaceState({}, "", "/schedule");
  const client = new QueryClient();

  return render(
    <BrowserRouter>
      <EmployeeSchedulePage />
    </BrowserRouter>,
    { wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> },
  );
}

function mockReducedMotion(reduced = false) {
  vi.stubGlobal("matchMedia", vi.fn((query: string) => ({
    matches: reduced && query === "(prefers-reduced-motion: reduce)",
    media: query,
    onchange: null,
    addListener: vi.fn(), removeListener: vi.fn(),
    addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
  })));
}

afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

beforeEach(() => {
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: { configurable: true, value(this: HTMLDialogElement) { this.open = true; } },
    close: { configurable: true, value(this: HTMLDialogElement) { this.open = false; } },
  });
  mockReducedMotion();
  window.localStorage.clear();
  mocks.scheduleQuery.mockReset();
  mocks.saveColumnOrder.mockReset().mockResolvedValue(undefined);
  mocks.uiStateQuery.refetch.mockReset().mockResolvedValue(undefined);
  mocks.candidatesQuery.mockReset().mockReturnValue({ data: schedules });
  mocks.exportPdf.mockReset();
  mocks.listPublic.mockReset().mockResolvedValue([]);
  mocks.getPublic.mockReset();
  mocks.exportPublicPdf.mockReset();
  mocks.downloadPdf.mockReset();
  Object.defineProperty(navigator, "share", { configurable: true, value: undefined });
  Object.defineProperty(navigator, "canShare", { configurable: true, value: undefined });
  mocks.matrix.mockClear();
  mocks.scrollIntoView.mockClear();
  mocks.approvedUrlop.mockReset().mockReturnValue([]);
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
    configurable: true,
    value: mocks.scrollIntoView,
  });
});

describe("EmployeeSchedulePage", () => {
  test.each([true, false])("daily and summary dates respect holiday visibility %s without changing worked shifts", async enabled => {
    const spy = vi.spyOn(publicHolidaySettingsApi, "get").mockResolvedValue({ showPublicHolidays: enabled });
    mocks.scheduleQuery.mockReturnValue({ data: [{ ...schedules[0], slots: [
      { id: 501, dayOfMonth: 1, slotNo: 1, employeeId: 12, fromTime: "09:00", toTime: "15:00", status: "ASSIGNED" },
    ] }], isLoading: false });
    await act(async () => { render(<QueryClientProvider client={new QueryClient()}><PublicHolidayVisibilityProvider enabled>
      <BrowserRouter><EmployeeSchedulePage /></BrowserRouter>
    </PublicHolidayVisibilityProvider></QueryClientProvider>); });
    const summary = screen.getByRole("table", { name: "Schedule hours summary" });
    const date = within(summary).getByText("fr./01");
    expect(date.classList.contains(styles.hoursSummaryDateHoliday)).toBe(enabled);
    expect(date.getAttribute("title")).toBe(enabled ? "Labour Day" : null);
    expect(date.parentElement).toHaveTextContent("6h");
    const originalMatrix = mocks.matrix.mock.calls.at(-1)?.[0];
    await userEvent.click(screen.getByRole("button", { name: "Show daily schedule view" }));
    const day = screen.getByRole("tab", { name: /^Friday 1, working day/ });
    expect(day).toHaveClass(styles.dailyScheduleDayWorking);
    expect(day.classList.contains(styles.dailyScheduleDayHoliday)).toBe(enabled);
    expect(day.getAttribute("title")).toBe(enabled ? "Labour Day" : null);
    expect(day.getAttribute("aria-label")?.includes("Labour Day")).toBe(enabled);
    await userEvent.click(day);
    expect(day).toHaveClass(styles.dailyScheduleDaySelected);
    expect(day.classList.contains(styles.dailyScheduleDayHoliday)).toBe(enabled);
    const off = screen.getByRole("tab", { name: /^Sunday 3, day off/ });
    expect(off).toHaveClass(styles.dailyScheduleDayOff);
    expect(off.classList.contains(styles.dailyScheduleDayHoliday)).toBe(enabled);
    expect(off.getAttribute("title")).toBe(enabled ? "Constitution Day" : null);
    expect(off.getAttribute("aria-label")?.includes("Constitution Day")).toBe(enabled);
    await userEvent.click(off);
    expect(off).toHaveClass(styles.dailyScheduleDayOff, styles.dailyScheduleDaySelected);
    expect(off.classList.contains(styles.dailyScheduleDayHoliday)).toBe(enabled);
    await userEvent.click(screen.getByRole("button", { name: "Show schedule matrix view" }));
    expect(screen.getByTestId("schedule-matrix")).toBeInTheDocument();
    expect(mocks.matrix.mock.calls.at(-1)?.[0].cellMap).toEqual(originalMatrix.cellMap);
    expect(mocks.matrix.mock.calls.at(-1)?.[0].columns).toEqual(originalMatrix.columns);
    expect(within(screen.getByRole("table", { name: "Schedule hours summary" })).getByText("fr./01").parentElement).toHaveTextContent("6h");
    spy.mockRestore();
  });
  test("downloads one PDF directly without a preview and preserves matrix and scroll", async () => {
    let resolve!: (value: unknown) => void;
    mocks.exportPdf.mockImplementation(() => new Promise(done => { resolve = done; }));
    mocks.scheduleQuery.mockReturnValue({ data: schedules, isLoading: false });
    const open = vi.spyOn(window, "open");
    const print = vi.spyOn(window, "print");
    renderPage();
    const matrix = screen.getByTestId("schedule-matrix");
    matrix.scrollTop = 75;
    const button = screen.getByRole("button", { name: "Export schedule to PDF" });
    await userEvent.setup().dblClick(button);
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("aria-busy", "true");
    expect(screen.getByRole("status", { name: "Creating PDF..." })).toBeVisible();
    expect(mocks.exportPdf).toHaveBeenCalledTimes(1);
    expect(mocks.exportPdf).toHaveBeenCalledWith(1, expect.any(AbortSignal));
    await act(async () => resolve({ blob: new Blob(["%PDF-"], { type: "application/pdf" }), fileName: "schedule.pdf" }));
    expect(mocks.downloadPdf).toHaveBeenCalledWith(expect.objectContaining({ fileName: "schedule.pdf" }), "schedule.pdf");
    expect(button).toBeEnabled();
    expect(screen.queryByRole("status", { name: "Creating PDF..." })).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByTestId("schedule-matrix")).toBe(matrix);
    expect(matrix.scrollTop).toBe(75);
    expect(mocks.matrix.mock.calls.at(-1)?.[0].graph.id).toBe(1);
    expect(open).not.toHaveBeenCalled();
    expect(print).not.toHaveBeenCalled();
  });

  test("hides the PDF generation indicator before native sharing completes", async () => {
    let resolvePdf!: (value: unknown) => void;
    let resolveShare!: () => void;
    mocks.exportPdf.mockImplementation(() => new Promise(resolve => { resolvePdf = resolve; }));
    const share = vi.fn(() => new Promise<void>(resolve => { resolveShare = resolve; }));
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    Object.defineProperty(navigator, "canShare", { configurable: true, value: () => true });
    mocks.scheduleQuery.mockReturnValue({ data: schedules, isLoading: false });
    renderPage();
    await userEvent.setup().click(screen.getByRole("button", { name: "Export schedule to PDF" }));
    expect(screen.getByRole("status", { name: "Creating PDF..." })).toBeVisible();
    await act(async () => resolvePdf({ blob: new Blob(["%PDF-"], { type: "application/pdf" }), fileName: "schedule.pdf" }));
    expect(share).toHaveBeenCalledOnce();
    expect(screen.queryByRole("status", { name: "Creating PDF..." })).not.toBeInTheDocument();
    await act(async () => resolveShare());
  });

  test.each(["success", "AbortError", "NotAllowedError", "DataError"])("shares PDF directly and handles %s", async result => {
    const share = vi.fn();
    if (result === "success") share.mockResolvedValue(undefined);
    else share.mockRejectedValue(new DOMException("Share failed", result));
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    Object.defineProperty(navigator, "canShare", { configurable: true, value: () => true });
    mocks.exportPdf.mockResolvedValue({ blob: new Blob(["%PDF-"], { type: "application/pdf" }), fileName: "schedule.pdf" });
    mocks.scheduleQuery.mockReturnValue({ data: schedules, isLoading: false });
    renderPage();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Export schedule to PDF" }));
    expect(share).toHaveBeenCalledWith({ files: [expect.objectContaining({ name: "schedule.pdf", type: "application/pdf" })] });
    expect(mocks.downloadPdf).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    if (result === "NotAllowedError") {
      expect(screen.getByText("PDF is ready. Tap PDF again to share, or download it.")).toBeVisible();
      share.mockResolvedValueOnce(undefined);
      await user.click(screen.getByRole("button", { name: "Share PDF" }));
      expect(mocks.exportPdf).toHaveBeenCalledOnce();
      expect(share).toHaveBeenCalledTimes(2);
      expect(screen.queryByText("PDF is ready. Tap PDF again to share, or download it.")).not.toBeInTheDocument();
    } else if (result === "DataError") {
      expect(screen.getByText("Could not export this schedule to PDF.")).toBeVisible();
    } else {
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    }
  });

  test("offers a direct download when sharing is blocked, without another export request", async () => {
    Object.defineProperty(navigator, "share", { configurable: true, value: vi.fn().mockRejectedValue(new DOMException("Gesture required", "NotAllowedError")) });
    Object.defineProperty(navigator, "canShare", { configurable: true, value: () => true });
    mocks.exportPdf.mockResolvedValue({ blob: new Blob(["%PDF-"], { type: "application/pdf" }), fileName: null });
    mocks.scheduleQuery.mockReturnValue({ data: schedules, isLoading: false });
    renderPage();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Export schedule to PDF" }));
    await user.click(screen.getByRole("button", { name: "Download PDF" }));
    expect(mocks.downloadPdf).toHaveBeenCalledWith(expect.objectContaining({ fileName: "GF3_Graph_1.pdf" }), "GF3_Graph_1.pdf");
    expect(mocks.exportPdf).toHaveBeenCalledOnce();
  });

  test.each([401, 404, 500, "empty", "mime"])("keeps the schedule visible after PDF failure %s", async failure => {
    if (typeof failure === "number") mocks.exportPdf.mockRejectedValue(new Error(`PDF ${failure}`));
    else mocks.exportPdf.mockResolvedValue({ blob: new Blob(failure === "empty" ? [] : ["html"],
      { type: failure === "mime" ? "text/html" : "application/pdf" }) });
    mocks.scheduleQuery.mockReturnValue({ data: schedules, isLoading: false });
    renderPage();
    await userEvent.setup().click(screen.getByRole("button", { name: "Export schedule to PDF" }));
    expect(await screen.findByText(typeof failure === "number" ? `PDF ${failure}` : "Could not export this schedule to PDF.")).toBeVisible();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByTestId("schedule-matrix")).toHaveTextContent("May Schedule");
    expect(screen.queryByRole("status", { name: "Creating PDF..." })).not.toBeInTheDocument();
  });

  test("aborts stale exports when selecting another schedule or unmounting", async () => {
    let resolve!: (value: unknown) => void;
    mocks.exportPdf.mockImplementation(() => new Promise(done => { resolve = done; }));
    mocks.scheduleQuery.mockReturnValue({ data: schedules, isLoading: false });
    const view = renderPage();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Export schedule to PDF" }));
    const signal = mocks.exportPdf.mock.calls[0][1] as AbortSignal;
    await user.click(screen.getByRole("button", { name: "Select schedule. Current schedule: May Schedule" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Second May Schedule/ }));
    expect(signal.aborted).toBe(true);
    expect(screen.queryByRole("status", { name: "Creating PDF..." })).not.toBeInTheDocument();
    await act(async () => resolve({ blob: new Blob(["%PDF-"], { type: "application/pdf" }) }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(mocks.downloadPdf).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Export schedule to PDF" }));
    const secondSignal = mocks.exportPdf.mock.calls[1][1] as AbortSignal;
    view.unmount();
    expect(secondSignal.aborted).toBe(true);
  });
  test.each([true, undefined])("centers the Daily day safely with reduced motion %s", async reduced => {
    if (reduced === undefined) vi.stubGlobal("matchMedia", undefined);
    else mockReducedMotion(reduced);
    mocks.scheduleQuery.mockReturnValue({ data: schedules, isLoading: false, error: null });
    renderPage();
    await userEvent.setup().click(screen.getByRole("button", { name: "Show daily schedule view" }));
    expect(mocks.scrollIntoView).toHaveBeenCalledWith({ behavior: reduced ? "auto" : "smooth", block: "nearest", inline: "center" });
    expect(screen.getByRole("button", { name: "Show schedule matrix view" })).toHaveFocus();
  });

  test("keeps the stage stable when selecting another schedule", async () => {
    mocks.scheduleQuery.mockReturnValue({ data: schedules, isLoading: false, error: null });
    renderPage();
    const stage = screen.getByTestId("schedule-matrix").parentElement;
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Select schedule. Current schedule: May Schedule" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Second May Schedule/ }));
    expect(screen.getByTestId("schedule-matrix").parentElement).toBe(stage);
    expect(stage).toHaveAttribute("data-motion-key", "2:matrix");
  });
  test("summarizes current employee work across public schedules and feeds selected schedule to the matrix", () => {
    mocks.scheduleQuery.mockReturnValue({
      data: schedules,
      isLoading: false,
      error: null,
    });

    renderPage();
    expect(screen.queryByRole("region", { name: "Salary calculator" })).not.toBeInTheDocument();

    expect(screen.getByRole("heading", { name: "Hey, Zoe" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Now" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Tomorrow" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Select schedule. Current schedule: May Schedule" })).toHaveTextContent("May 2026");
    expect(screen.getByText(/28 Jun 2026/)).toBeInTheDocument();

    expect(within(screen.getByRole("table", { name: "Schedule hours summary" }))
      .getByText("May Schedule, Second May Schedule")).toBeInTheDocument();
    expect(screen.getByTestId("schedule-matrix")).toHaveTextContent("May Schedule");
    expect(screen.getByTestId("schedule-matrix")).toHaveTextContent("Adam Blue, Zoe Young");
    expect(screen.getByTestId("schedule-matrix")).toHaveTextContent('"12:10":"08:00 - 12:00, Late May Schedule, Second May Schedule"');
    expect(screen.getByTestId("schedule-matrix")).toHaveTextContent('"12:11":"22:00 - 02:00"');
    expect(screen.getByTestId("schedule-matrix")).toHaveTextContent('"7:12":"09:00 - 13:00"');
    expect(screen.getByTestId("schedule-matrix")).toHaveTextContent('"7:13":"Second May Schedule"');

    expect(mocks.matrix).toHaveBeenCalledWith(expect.objectContaining({
      readOnly: true,
      showColumnTotals: false,
      graph: expect.objectContaining({ id: 1 }),
      cellMap: expect.objectContaining({
        "7:13": "Second May Schedule",
        "12:10": "08:00 - 12:00, Late May Schedule, Second May Schedule",
      }),
    }));
    const matrixProps = mocks.matrix.mock.calls.at(-1)?.[0];
    expect(matrixProps).not.toHaveProperty("onVisualHintClick");
    expect(matrixProps).not.toHaveProperty("onVisualHintCellClick");
  });

  test("merges touching shifts in the employee schedule display map", () => {
    mocks.scheduleQuery.mockReturnValue({
      data: [{
        ...schedules[0],
        relatedScheduleAssignments: [],
        slots: [
          { id: 10, dayOfMonth: 10, slotNo: 1, employeeId: 12, fromTime: "09:00", toTime: "15:00", status: "ASSIGNED" },
          { id: 11, dayOfMonth: 10, slotNo: 2, employeeId: 12, fromTime: "15:00", toTime: "21:00", status: "ASSIGNED" },
          { id: 12, dayOfMonth: 11, slotNo: 1, employeeId: 12, fromTime: "09:00", toTime: "15:00", status: "ASSIGNED" },
          { id: 13, dayOfMonth: 11, slotNo: 2, employeeId: 12, fromTime: "16:00", toTime: "21:00", status: "ASSIGNED" },
        ],
      }],
      isLoading: false,
      error: null,
    });

    renderPage();

    expect(mocks.matrix.mock.calls.at(-1)?.[0].cellMap).toMatchObject({
      "12:10": "09:00 - 21:00",
      "12:11": "09:00 - 15:00, 16:00 - 21:00",
    });
  });

  test("switches to a daily view, marks work days, and orders early, all-day, and late workers", async () => {
    const user = userEvent.setup();
    const dailySchedule: EmployeeSchedule = {
      ...schedules[0],
      relatedScheduleAssignments: [
        ...(schedules[0].relatedScheduleAssignments ?? []),
        { employeeId: 7, dayOfMonth: 10, scheduleId: 35, scheduleName: "F35" },
        { employeeId: 12, dayOfMonth: 14, scheduleId: 35, scheduleName: "F35" },
      ],
      employees: [
        ...(schedules[0].employees ?? []),
        { id: 12, employeeId: 5, firstName: "Alex", lastName: "All Day", displayName: "Alex All Day", displayOrder: 3 },
        { id: 13, employeeId: 9, firstName: "Liam", lastName: "Late", displayName: "Liam Late", displayOrder: 4 },
      ],
      slots: [
        ...schedules[0].slots,
        { id: 20, dayOfMonth: 10, slotNo: 1, employeeId: 5, fromTime: "00:00", toTime: "00:00", status: "ASSIGNED" },
        { id: 21, dayOfMonth: 10, slotNo: 1, employeeId: 9, fromTime: "18:00", toTime: "22:00", status: "ASSIGNED" },
        { id: 22, dayOfMonth: 10, slotNo: 7, employeeId: 12, fromTime: "14:00", toTime: "15:00", status: "ASSIGNED" },
        { id: 23, dayOfMonth: 14, slotNo: 2, employeeId: null, fromTime: "08:00", toTime: "12:00", status: "UNASSIGNED" },
      ],
    };
    mocks.scheduleQuery.mockReturnValue({ data: [dailySchedule], isLoading: false, error: null });
    mocks.approvedUrlop.mockReturnValue([{ shopId: 4, employeeId: 7, employeeName: "Adam Blue", date: "2026-05-10" }]);

    renderPage();
    const viewToggle = screen.getByRole("button", { name: "Show daily schedule view" });
    const stage = screen.getByTestId("schedule-matrix").parentElement;
    expect(stage).toHaveAttribute("data-employee-motion", "schedule-content");
    expect(stage).toHaveAttribute("data-motion-key", "1:matrix");
    expect(viewToggle).toHaveAttribute("aria-pressed", "false");
    await user.click(viewToggle);

    expect(stage).toHaveAttribute("data-motion-key", "1:daily");
    const workDay = screen.getByRole("tab", { name: "Sunday 10, working day" });
    const dayOff = screen.getByRole("tab", { name: "Saturday 9, day off" });
    expect(workDay).toHaveClass(styles.dailyScheduleDayWorking, styles.dailyScheduleDaySelected);
    expect(dayOff).toHaveClass(styles.dailyScheduleDayOff);
    expect(mocks.scrollIntoView).toHaveBeenCalledWith({
      behavior: "smooth",
      block: "nearest",
      inline: "center",
    });
    expect(mocks.scrollIntoView.mock.contexts.at(-1)).toBe(workDay);
    expect(screen.getByRole("button", { name: "Show schedule matrix view" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Show schedule matrix view" })).toHaveFocus();

    const workerCards = within(screen.getByRole("tabpanel", { name: "Sunday 10" })).getAllByRole("article");
    expect(workerCards.map(card => card.textContent)).toEqual([
      "Zoe Young08:00 - 12:00, 14:00 - 15:00, Late May Schedule, Second May Schedule",
      "Alex All DayAll day",
      "Liam Late18:00 - 22:00",
      "Adam BlueF35",
    ]);

    await user.click(dayOff);
    expect(screen.getByText("No one is scheduled.")).toBeInTheDocument();

    const relatedOnlyDay = screen.getByRole("tab", { name: "Thursday 14, working day" });
    expect(relatedOnlyDay).toHaveClass(styles.dailyScheduleDayWorking);
    await user.click(relatedOnlyDay);
    const relatedOnlyPanel = within(screen.getByRole("tabpanel", { name: "Thursday 14" }));
    expect(relatedOnlyPanel.getByRole("article").textContent).toBe("Zoe YoungF35");
    expect(relatedOnlyPanel.queryByText("08:00 - 12:00")).not.toBeInTheDocument();
    expect(relatedOnlyPanel.queryByText("No one is scheduled.")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Show schedule matrix view" }));
    expect(screen.getByTestId("schedule-matrix")).toBeInTheDocument();
    const matrix = mocks.matrix.mock.calls.at(-1)?.[0];
    expect(matrix.mutedSuffixMap["12:14"]).toBe("F35");
    expect(matrix.urlopCellKeys).toContain("7:10");
    expect(screen.getByRole("button", { name: "Show daily schedule view" })).toHaveFocus();
  });

  test("normalizes related schedule names and marks work days only for the signed-in employee", async () => {
    const user = userEvent.setup();
    const dailySchedule: EmployeeSchedule = {
      ...schedules[0],
      relatedScheduleAssignments: [
        ...(schedules[0].relatedScheduleAssignments ?? []),
        { employeeId: 12, dayOfMonth: 10, scheduleId: 2, scheduleName: " Second May Schedule " },
        { employeeId: 12, dayOfMonth: 10, scheduleId: 35, scheduleName: "   " },
        { employeeId: 12, dayOfMonth: 14, scheduleId: 35, scheduleName: "Different Day Schedule" },
        { employeeId: 0, dayOfMonth: 10, scheduleId: 35, scheduleName: "Invalid Employee Schedule" },
      ],
    };
    mocks.scheduleQuery.mockReturnValue({ data: [dailySchedule], isLoading: false, error: null });
    renderPage();

    await user.click(screen.getByRole("button", { name: "Show daily schedule view" }));
    await user.click(screen.getByRole("tab", { name: "Sunday 10, working day" }));
    const workPanel = within(screen.getByRole("tabpanel", { name: "Sunday 10" }));
    expect(workPanel.getByRole("article").textContent).toBe(
      "Zoe Young08:00 - 12:00, Late May Schedule, Schedule #35, Second May Schedule",
    );

    const otherEmployeeDay = screen.getByRole("tab", { name: "Wednesday 13, day off" });
    expect(otherEmployeeDay).toHaveClass(styles.dailyScheduleDayOff);
    await user.click(otherEmployeeDay);
    const otherEmployeePanel = within(screen.getByRole("tabpanel", { name: "Wednesday 13" }));
    expect(otherEmployeePanel.getByRole("article").textContent).toBe("Adam BlueSecond May Schedule");
  });

  test.each(["missing", "empty"])("preserves daily shifts and empty days with %s related assignments", async state => {
    const user = userEvent.setup();
    const dailySchedule: EmployeeSchedule = { ...schedules[0], relatedScheduleAssignments: [] };
    if (state === "missing") delete dailySchedule.relatedScheduleAssignments;
    mocks.scheduleQuery.mockReturnValue({ data: [dailySchedule], isLoading: false, error: null });
    renderPage();

    await user.click(screen.getByRole("button", { name: "Show daily schedule view" }));
    await user.click(screen.getByRole("tab", { name: "Sunday 10, working day" }));
    const workPanel = within(screen.getByRole("tabpanel", { name: "Sunday 10" }));
    expect(workPanel.getByRole("article").textContent).toBe("Zoe Young08:00 - 12:00");

    await user.click(screen.getByRole("tab", { name: "Wednesday 13, day off" }));
    const emptyPanel = within(screen.getByRole("tabpanel", { name: "Wednesday 13" }));
    expect(emptyPanel.getByText("No one is scheduled.")).toBeVisible();
    expect(emptyPanel.queryByRole("article")).not.toBeInTheDocument();
  });

  test("lets the employee customize and persist the schedule column order", async () => {
    const user = userEvent.setup();
    mocks.scheduleQuery.mockReturnValue({
      data: schedules,
      isLoading: false,
      error: null,
    });

    renderPage();

    await user.click(screen.getByRole("button", { name: "Customize Adam Blue" }));

    const dialog = screen.getByRole("dialog", { name: "Customize schedule" });
    expect(within(dialog).getByText("Adam Blue")).toBeInTheDocument();
    expect(within(dialog).getByText("Zoe Young")).toBeInTheDocument();

    within(dialog).getAllByRole("listitem").forEach((row, index) => {
      vi.spyOn(row, "getBoundingClientRect").mockReturnValue(DOMRect.fromRect({ x: 0, y: index * 60, width: 280, height: 52 }));
    });
    within(dialog).getByRole("button", { name: "Reorder Zoe Young" }).focus();
    await user.keyboard("[Space]");
    await user.keyboard("[ArrowUp]");
    await user.keyboard("[Space]");
    await user.click(within(dialog).getByRole("button", { name: "Apply" }));

    const latestMatrixProps = mocks.matrix.mock.calls.at(-1)?.[0];
    expect(latestMatrixProps.columns.map((column: { label: string }) => column.label)).toEqual([
      "Zoe Young",
      "Adam Blue",
    ]);

    const storedValue = JSON.parse(
      window.localStorage.getItem("gf3:employee-schedule-column-order:v1:employee-12") ?? "null",
    );
    expect(storedValue).toEqual({
      version: 1,
      scheduleOrders: {
        "1": [12, 7],
      },
    });
  });
  test("lets the employee choose the month and year used by Summary", async () => {
    vi.setSystemTime(new Date("2026-05-15T12:00:00Z"));
    const user = userEvent.setup();
    const periodSchedules: EmployeeSchedule[] = [
      ...schedules,
      {
        id: 3,
        containerId: 6,
        containerName: "June Container",
        shopId: 8,
        shopName: "East Shop",
        name: "June Schedule",
        year: 2026,
        month: 6,
        publicationStatus: "public",
        slots: [
          { id: 5, dayOfMonth: 5, slotNo: 1, employeeId: 12, fromTime: "10:00", toTime: "12:00", status: "ASSIGNED" },
        ],
      },
      {
        id: 4,
        containerId: 7,
        containerName: "Past Container",
        shopId: 9,
        shopName: "West Shop",
        name: "May 2025 Schedule",
        year: 2025,
        month: 5,
        publicationStatus: "public",
        slots: [
          { id: 6, dayOfMonth: 7, slotNo: 1, employeeId: 12, fromTime: "09:00", toTime: "12:00", status: "ASSIGNED" },
        ],
      },
    ];

    mocks.scheduleQuery.mockReturnValue({
      data: periodSchedules,
      isLoading: false,
      error: null,
    });

    renderPage();

    const summaryTable = screen.getByRole("table", { name: "Schedule hours summary" });
    const monthSelect = screen.getByRole("button", { name: "Summary month" });
    const yearSelect = screen.getByRole("button", { name: "Summary year" });

    expect(monthSelect).toHaveTextContent("May");
    expect(yearSelect).toHaveTextContent("2026");

    await user.click(monthSelect);
    const monthOptions = screen.getByRole("listbox", { name: "Summary month" });
    await user.click(within(monthOptions).getByRole("option", { name: "June" }));

    expect(summaryTable).toHaveAttribute("data-motion-key", "2026:6:rows");
    expect(document.querySelector('[data-employee-motion="schedule-value"]')).toHaveAttribute("data-motion-key", "2026:6:2h");
    expect(monthSelect).toHaveTextContent("June");
    expect(within(summaryTable).getByText("June Schedule")).toBeInTheDocument();
    expect(within(summaryTable).getAllByText("2h")).toHaveLength(2);

    await user.click(yearSelect);
    const yearOptions = screen.getByRole("listbox", { name: "Summary year" });
    await user.click(within(yearOptions).getByRole("option", { name: "2025" }));

    expect(summaryTable).toHaveAttribute("data-motion-key", "2025:5:rows");
    expect(document.querySelector('[data-employee-motion="schedule-value"]')).toHaveAttribute("data-motion-key", "2025:5:3h");
    expect(yearSelect).toHaveTextContent("2025");
    expect(monthSelect).toHaveTextContent("May");
    expect(within(summaryTable).getByText("May 2025 Schedule")).toBeInTheDocument();
    expect(within(summaryTable).getAllByText("3h")).toHaveLength(2);
  });

  test("shows a loading and empty state when no public schedule is available", () => {
    mocks.scheduleQuery.mockReturnValue({
      data: [],
      isLoading: true,
      error: null,
    });

    const { rerender } = renderPage();

    expect(screen.getByText("Checking public schedules for your account.")).toBeInTheDocument();

    mocks.scheduleQuery.mockReturnValue({
      data: [],
      isLoading: false,
      error: null,
    });
    rerender(
      <BrowserRouter>
        <EmployeeSchedulePage />
      </BrowserRouter>,
    );

    expect(screen.getByText("No published schedules assigned to you")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Go to Availability/i })).toHaveAttribute("href", "/availability");
  });
});


describe("schedule selector", () => {
  test("opens the correction catalog when the employee has no own schedules", async () => {
    mocks.scheduleQuery.mockReturnValue({ data: [], isLoading: false });
    mocks.candidatesQuery.mockReturnValue({ data: [{ ...schedules[0], slots: [] }] });
    renderPage();
    expect(mocks.candidatesQuery).toHaveBeenLastCalledWith(false);
    await userEvent.click(screen.getByRole("button", { name: "Request a shift correction" }));
    expect(mocks.candidatesQuery).toHaveBeenLastCalledWith(true);
    const dialog = within(screen.getByRole("dialog", { name: "Request a shift change" }));
    expect(dialog.getByRole("button", { name: /^May Schedule/ })).toBeVisible();
    expect(screen.queryByTestId("schedule-matrix")).toBeNull();
  });

  test("passes historical markers to the matrix independently of correction history", () => {
    mocks.scheduleQuery.mockReturnValue({ data: [{ ...schedules[0], approvedCorrectionDays: [19] }], isLoading: false });
    renderPage();
    expect(mocks.matrix.mock.lastCall?.[0].readOnlyCellAdornments.get("12:19")).toMatchObject({ tone: "corrected", count: 1 });
  });
  test("shows assignments from all public schedules and allows opening the time editor", async () => {
    const first = { ...schedules[0], relatedScheduleAssignments: [
      { employeeId: 12, dayOfMonth: 14, scheduleId: 3, scheduleName: "Related" },
    ] };
    const second = { ...schedules[1], shopName: "F27", slots: [{ ...schedules[1].slots[0], dayOfMonth: 15 }] };
    mocks.candidatesQuery.mockReturnValue({ data: [first, second, {
      ...second, id: 3, name: "Related", shopName: "F36", slots: [{ ...second.slots[0], id: 50, dayOfMonth: 14 }],
    }] });
    mocks.scheduleQuery.mockReturnValue({ data: [first, second], isLoading: false, error: null });
    renderPage();
    await userEvent.click(screen.getByRole("button", { name: "Request a shift correction" }));
    const dialog = screen.getByRole("dialog", { name: "Request a shift change" });
    await userEvent.click(within(dialog).getByRole("button", { name: /^May Schedule/ }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Continue" }));
    for (const day of [14, 15]) {
      const row = within(dialog).getByRole("radio", { name: new RegExp(`\\b${day}\\b.*You have shifts in other schedules`) });
      expect(row).toBeEnabled();
      expect(row).toHaveTextContent(day === 14 ? "F36 · 13:00–17:00" : "F27 · 13:00–17:00");
    }
    await userEvent.click(within(dialog).getByRole("radio", { name: /\b14\b.*You have shifts in other schedules/ }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Continue" }));
    expect(within(dialog).getByLabelText("Start time")).toBeEnabled();
  });

  test("keeps Adjust independent from schedule selection in both view modes", async () => {
    mocks.scheduleQuery.mockReturnValue({ data: schedules, isLoading: false, error: null });
    const user = userEvent.setup();
    renderPage();

    for (const mode of ["matrix", "daily"]) {
      const trigger = screen.getByRole("button", { name: "Select schedule. Current schedule: May Schedule" });
      const adjust = screen.getByRole("button", { name: "Request a shift correction" });
      expect(trigger.parentElement).toBe(adjust.parentElement);
      expect(trigger).not.toContainElement(adjust);
      await user.click(adjust);
      expect(screen.getByRole("dialog", { name: "Request a shift change" })).toBeInTheDocument();
      expect(screen.queryByRole("dialog", { name: "Select schedule" })).not.toBeInTheDocument();
      await user.keyboard("{Escape}");
      if (mode === "matrix") await user.click(screen.getByRole("button", { name: "Show daily schedule view" }));
    }
  });
  test("shows every month immediately and updates the matrix and metadata when selecting an older schedule", async () => {
    vi.setSystemTime(new Date("2026-05-15T12:00:00Z"));
    const user = userEvent.setup();
    const older = { ...schedules[1], id: 3, name: "March Schedule", month: 3, lastUpdatedAtUtc: "2026-03-04T12:01:00Z" };
    const later = { ...schedules[1], id: 4, name: "October Schedule", month: 10 };
    mocks.scheduleQuery.mockReturnValue({ data: [older, schedules[1], later, schedules[0]], isLoading: false });
    renderPage();
    await user.click(screen.getByRole("button", { name: "Select schedule. Current schedule: May Schedule" }));
    const dialog = screen.getByRole("dialog", { name: "Select schedule" });
    const firstRow = within(dialog).getByRole("button", { name: /^May Schedule/ });
    expect(within(dialog).getAllByRole("heading", { level: 3 }).map(heading => heading.textContent)).toEqual([
      "May 2026", "October 2026", "March 2026",
    ]);
    expect(firstRow.parentElement).toContainElement(within(dialog).getByRole("button", { name: /^Second May Schedule/ }));
    expect(within(dialog).queryByRole("button", { name: "View other schedules" })).not.toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "View More", exact: true })).toBeVisible();
    expect(screen.getByRole("button", { name: "Export schedule to PDF" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Request a shift correction" })).toBeInTheDocument();
    expect(firstRow).toHaveAttribute("aria-pressed", "true");
    expect(firstRow).toHaveFocus();
    expect(within(dialog).getByText(/Updated 28 Jun 2026/)).toBeVisible();
    await user.click(within(dialog).getByRole("button", { name: /^March Schedule/ }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    const trigger = screen.getByRole("button", { name: "Select schedule. Current schedule: March Schedule" });
    expect(trigger).toHaveTextContent("March 2026");
    expect(trigger).toHaveTextContent(/Updated 04 Mar 2026/);
    expect(mocks.matrix.mock.calls.at(-1)?.[0].graph.id).toBe(3);
  });

  test("opens a related published preview without replacing the selected own schedule", async () => {
    const user = userEvent.setup();
    const preview = { ...schedules[0], id: 77, name: "Related Preview", allowSwap: false };
    mocks.scheduleQuery.mockReturnValue({ data: [schedules[0]], isLoading: false });
    mocks.listPublic.mockResolvedValue([preview]);
    mocks.getPublic.mockResolvedValue(preview);
    renderPage();
    const trigger = screen.getByRole("button", { name: "Select schedule. Current schedule: May Schedule" });
    await user.click(trigger);
    expect(mocks.listPublic).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: /^Related Preview/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "View More", exact: true }));
    await user.click(await screen.findByRole("button", { name: /^Related Preview/ }));
    const view = screen.getByRole("dialog", { name: "Schedule Preview" });
    const matrix = await within(view).findByTestId("schedule-matrix");
    expect(within(matrix).getByText("Related Preview", { exact: true })).toBeVisible();
    expect(mocks.getPublic).toHaveBeenCalledWith(77, expect.any(AbortSignal));
    expect(within(view).queryByRole("button", { name: "Request a shift correction" })).toBeNull();
    await user.click(within(view).getByRole("button", { name: "Close", exact: true }));
    expect(trigger).toHaveTextContent("May Schedule");
    const ownMatrix = screen.getByTestId("schedule-matrix");
    expect(ownMatrix).toHaveTextContent("May Schedule");
    expect(ownMatrix).not.toHaveTextContent("Related Preview");
  });

  test("Escape, close button and overlay dismiss without changing selection", async () => {
    const user = userEvent.setup();
    mocks.scheduleQuery.mockReturnValue({ data: schedules, isLoading: false });
    renderPage();
    const trigger = screen.getByRole("button", { name: "Select schedule. Current schedule: May Schedule" });
    for (const method of ["escape", "close", "overlay"]) {
      await user.click(trigger);
      const dialog = screen.getByRole("dialog", { name: "Select schedule" });
      if (method === "escape") await user.keyboard("{Escape}");
      else if (method === "close") await user.click(within(dialog).getByRole("button", { name: "Close" }));
      else await user.click(dialog);
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(trigger).toHaveFocus();
      expect(mocks.matrix.mock.calls.at(-1)?.[0].graph.id).toBe(1);
    }
  });

  test("one schedule without update uses fallback in header and selector", async () => {
    const user = userEvent.setup();
    mocks.scheduleQuery.mockReturnValue({ data: [schedules[1]], isLoading: false });
    renderPage();
    const trigger = screen.getByRole("button", { name: "Select schedule. Current schedule: Second May Schedule" });
    expect(trigger).toHaveTextContent("Not recorded yet");
    expect(trigger).not.toHaveTextContent("Updated Not recorded yet");
    await user.click(trigger);
    const dialog = screen.getByRole("dialog", { name: "Select schedule" });
    expect(within(dialog).getByText("Not recorded yet")).toBeVisible();
    expect(dialog.querySelector('time[datetime=""]')).toBeNull();
  });
});

test.each([404, 500])("keeps the employee schedule open when optional column sync returns %s", async status => {
  const key = "gf3:employee-schedule-column-order:v1:employee-12";
  const stored = { version: 1, scheduleOrders: { "1": [12, 7], "999": [12] } };
  window.localStorage.setItem(key, JSON.stringify(stored));
  mocks.scheduleQuery.mockReturnValue({ data: [schedules[0]], isLoading: false, error: null });
  mocks.saveColumnOrder.mockRejectedValueOnce(new ApiError({ status, message: status === 404 ? "Not Found" : "Server Error" }));
  await act(async () => { renderPage(); });
  expect(screen.getByTestId("schedule-matrix")).toBeInTheDocument();
  expect(mocks.saveColumnOrder.mock.calls).toEqual([[1, [12, 7]]]);
  expect(JSON.parse(window.localStorage.getItem(key)!)).toEqual(stored);
  if (status === 404) expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  else expect(screen.getByRole("alert")).toHaveTextContent("Could not sync the column order.");
});
