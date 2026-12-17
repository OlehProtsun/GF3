import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { setLanguage } from "@shared/i18n";
import { createInitialGraphForm } from "../model/graphForm";
import { buildGraphTotals, type GraphMatrixColumn } from "../model/graphWorkspace";
import type { Graph } from "../model/types";
import type { ShiftSwap } from "@entities/shift-swaps";
import { ContainerGraphEditor } from "./ContainerGraphEditor";

const mocks = vi.hoisted(() => ({ remove: vi.fn(), removeManual: vi.fn(), add: vi.fn() }));
vi.mock("@entities/shift-corrections", async importOriginal => ({
  ...await importOriginal<typeof import("@entities/shift-corrections")>(),
  useGraphShiftCorrectionsQuery: () => ({ data: [] }),
  useShiftCorrectionSettingQuery: () => ({}),
}));
vi.mock("@entities/shift-swap-approvals", async importOriginal => ({
  ...await importOriginal<typeof import("@entities/shift-swap-approvals")>(),
  useGraphContractApprovalsQuery: () => ({ data: [] }),
}));
vi.mock("@entities/containers/api/queries", async importOriginal => ({
  ...await importOriginal<typeof import("@entities/containers/api/queries")>(),
  useGraphManualShiftHighlightSettingQuery: () => ({}),
  useGraphShiftSwapHighlightSettingQuery: () => ({}),
}));

const graph: Graph = { id: 1, containerId: 1, shopId: 1, name: "First graph", year: 2026, month: 11,
  note: "", publicationStatus: "private", allowSwap: true, peoplePerShift: 1,
  shift1Time: "08:00 - 12:00", shift2Time: "12:00 - 16:00", maxHoursPerEmpMonth: 160,
  maxConsecutiveDays: 5, maxConsecutiveFull: 3, maxFullPerMonth: 10 };
const worker: GraphMatrixColumn = { kind: "employee", employeeId: 2, graphEmployeeId: 1, manualColumnId: null,
  label: "Worker", minHoursMonth: null, totalMinutes: 0, totalText: "" };
const manual: GraphMatrixColumn = { ...worker, kind: "manual", employeeId: -3, graphEmployeeId: null, manualColumnId: 3, label: "Manual demand" };
type Props = ComponentProps<typeof ContainerGraphEditor>;
const noop = () => undefined;
const asyncNoop = async () => undefined;
const base: Props = {
  graph, form: createInitialGraphForm(), formErrors: {}, shops: [], availabilityGroups: [], employees: [], schedulePresets: [],
  selectedSchedulePresetId: null, graphEmployeeRows: [], binds: [], manualColumns: [{ columnId: 3, label: "Manual demand", cells: {} }],
  selectedEmployeeId: null, selectedBindClientId: null, scheduleColumns: [worker, manual], cellMap: {}, cellErrors: {}, styleMap: {},
  dayConflictMap: {}, totals: buildGraphTotals([], []), previewColumns: [{ employeeId: 4, memberId: 1, label: "Preview worker" }],
  previewCellMap: {}, previewYear: 2026, previewMonth: 11, previewAvailabilitySelection: "", previewAvailabilityOptions: [],
  bindValueByKey: new Map(), valueBindKeys: new Set(), fillColorBinds: [], fillColorByKey: new Map(),
  textColorBinds: [], textColorByKey: new Map(), selectedCellKeys: [], previewSelectedCellKeys: [],
  fillColor: "#FFFFFF", textColor: "#000000", isLoading: false, hasLoadError: false, isSaving: false, isGenerating: false,
  isStylingBusy: false, isBindsLoading: false, isBindBusy: false, isFillColorBindBusy: false,
  isTextColorBindBusy: false, isSchedulePresetsLoading: false, canUndo: false,
  onFieldChange: () => noop, onSelectedEmployeeIdChange: noop, onPreviewAvailabilitySelectionChange: noop,
  onSelectedBindChange: noop, onApplySchedulePreset: noop, onCreateSchedulePreset: asyncNoop, onBindFieldChange: noop,
  onBindCommit: noop, onAddEmployee: noop, onRemoveEmployee: mocks.remove, onAddBind: noop, onDeleteBind: noop,
  onManualColumnLabelChange: noop, onAddManualColumn: mocks.add, onDeleteManualColumn: mocks.removeManual,
  onPublishManualShift: noop, onCancelManualShift: noop, onRefreshManualShift: noop, onCancelPendingManualShift: noop,
  onEmployeePriorityChange: noop, onEmployeeMinHoursChange: noop, onColumnMove: noop, onCellChange: noop,
  onSelectedCellKeysChange: noop, onPreviewSelectedCellKeysChange: noop, onFillColorChange: noop, onTextColorChange: noop,
  onApplyFillColor: noop, onApplyFillColorShortcut: noop, onBindFillColor: asyncNoop, onDeleteFillColorBind: asyncNoop,
  onApplyTextColor: noop, onApplyTextColorShortcut: noop, onBindTextColor: asyncNoop, onDeleteTextColorBind: asyncNoop,
  onClearCellStyle: noop, onClearAllCellStyles: noop, onUndo: noop, onVersionCheckoutComplete: noop, onSave: noop, onGenerate: noop,
};

beforeEach(() => {
  setLanguage("en");
  vi.clearAllMocks();
  vi.stubGlobal("matchMedia", vi.fn((query: string) => ({ matches: query === "(min-width: 961px)", addEventListener: vi.fn(), removeEventListener: vi.fn() })));
});
afterEach(() => vi.unstubAllGlobals());

test("the cell lock action follows Versions and reflects the authorized selection", () => {
  const client = new QueryClient();
  const onToggle = vi.fn();
  const element = (count: number, unlock = false, disabled = false) => <QueryClientProvider client={client}>
    <ContainerGraphEditor {...base} cellLockAction={{ count, unlock, disabled, onToggle }} />
  </QueryClientProvider>;
  const view = render(element(0));
  const versions = screen.getByText("Versions").closest("button")!;
  const toolbar = within(versions.parentElement!);
  const lock = toolbar.getByRole("button", { name: "Lock", exact: true });
  expect(versions.nextElementSibling).toBe(lock);
  expect(lock).toBeDisabled();
  view.rerender(element(2));
  expect(lock).toBeEnabled();
  expect(lock).toHaveAttribute("title", "Lock selected cells (2)");
  fireEvent.click(lock);
  expect(onToggle).toHaveBeenCalledTimes(1);
  view.rerender(element(2, true, true));
  const unlock = toolbar.getByRole("button", { name: "Unlock", exact: true });
  expect(unlock).toBeDisabled();
  expect(unlock).toHaveAttribute("title", "Unlock selected cells (2)");
});

test("the editable matrix delegates column actions and closes stale menus", async () => {
  const client = new QueryClient();
  const element = (props: Partial<Props> = {}) => <QueryClientProvider client={client}>
    <ContainerGraphEditor {...base} {...props} />
  </QueryClientProvider>;
  const view = render(element());
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Actions for Worker" }));
  await user.click(screen.getByRole("menuitem", { name: "Remove from schedule" }));
  expect(mocks.remove).toHaveBeenCalledExactlyOnceWith(2);
  const deleteColumn = () => user.click(screen.getByRole("button", { name: "Delete manual column" }));
  await deleteColumn();
  const confirmation = () => within(screen.getByRole("dialog", { name: "Delete manual column?" }));
  await user.click(confirmation().getByRole("button", { name: "Cancel" }));
  expect(mocks.removeManual).not.toHaveBeenCalled();
  await deleteColumn();
  await user.click(confirmation().getByRole("button", { name: "Delete column" }));
  expect(mocks.removeManual).toHaveBeenCalledExactlyOnceWith(3);
  await user.click(screen.getByRole("button", { name: "Actions for Worker" }));
  view.rerender(element({ scheduleColumns: [manual] }));
  expect(screen.queryByRole("menu")).toBeNull();
  await deleteColumn();
  view.rerender(element({ graph: { ...graph, id: 2 }, manualShiftPublishError: "Cancel open manual offers first." }));
  expect(screen.queryByRole("menu")).toBeNull();
  expect(screen.queryByRole("dialog", { name: "Delete manual column?" })).toBeNull();
  expect(screen.getByText("Cancel open manual offers first.")).toBeVisible();
  const preview = screen.getByRole("columnheader", { name: "Preview worker" }).closest("table")!;
  expect(within(preview).queryByRole("button", { name: /Actions for|Add manual column/ })).toBeNull();
  expect(screen.getAllByRole("button", { name: /Add manual column/ })).toHaveLength(2);
}, 15_000);

test("publication reflects the current roster, draft, and saved graph", () => {
  const client = new QueryClient();
  const element = (props: Partial<Props> = {}) => (
    <QueryClientProvider client={client}>
      <ContainerGraphEditor {...base} {...props} />
    </QueryClientProvider>
  );
  const row = (employeeId: number) => ({ id: null, employeeId, minHoursMonth: "", isPriority: false });
  const view = render(element({ graph: null }));
  fireEvent.click(screen.getByRole("button", { name: "Expand Publication" }));
  const radios = within(screen.getByRole("radiogroup", { name: "Schedule publication status" }));
  expect(radios.getByRole("radio", { name: "Private" })).toBeChecked();
  const status = within(screen.getByText("Status", { exact: true }).parentElement!);
  expect(status.getByText("Private")).toBeVisible();
  expect(screen.getByText("0 employees")).toBeVisible();
  expect(screen.getByText("No employees assigned.")).toBeVisible();
  expect(screen.getByText("Not saved yet")).toBeVisible();

  view.rerender(element({ graphEmployeeRows: [row(2), row(2), row(3), row(0), row(-1), row(NaN), row(1.5)] }));
  expect(screen.getByText("2 employees")).toBeVisible();
  expect(screen.getByText("Will have access after publication.")).toBeVisible();
  expect(screen.queryByText("Not saved yet")).toBeNull();

  const publicForm = { ...base.form, publicationStatus: "public" } as const;
  view.rerender(element({ form: publicForm, graphEmployeeRows: [row(3)], hasUnsavedChanges: true }));
  expect(radios.getByRole("radio", { name: "Public" })).toBeChecked();
  expect(status.getByText("Public")).toBeVisible();
  expect(screen.getByText("1 employee")).toBeVisible();
  expect(screen.getByText("Assigned employees can access this schedule after saving.")).toBeVisible();
  expect(screen.getByText("Unsaved changes")).toBeVisible();
  expect(screen.getByText("Saved as Private. The selected status takes effect after saving.")).toBeVisible();

  view.rerender(element({ form: publicForm, graph: { ...graph, publicationStatus: "public" }, graphEmployeeRows: [row(3)] }));
  expect(screen.queryByText("Unsaved changes")).toBeNull();
  expect(screen.queryByText(/The selected status takes effect/)).toBeNull();

  view.rerender(element({ graph: { ...graph, id: 2 }, graphEmployeeRows: [row(5), row(6), row(7)] }));
  expect(radios.getByRole("radio", { name: "Private" })).toBeChecked();
  expect(screen.getByText("3 employees")).toBeVisible();
});

test("publication controls update the draft and details opens the existing activity dialog", async () => {
  const client = new QueryClient();
  const onFieldChange = vi.fn();
  const onSave = vi.fn();
  const element = (form: Props["form"]) => (
    <QueryClientProvider client={client}>
      <ContainerGraphEditor
        {...base}
        form={form}
        onFieldChange={field => value => onFieldChange(field, value)}
        onSave={onSave}
      />
    </QueryClientProvider>
  );
  const view = render(element({ ...base.form, allowSwap: true }));
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Expand Publication" }));
  const radios = within(screen.getByRole("radiogroup", { name: "Schedule publication status" }));
  await user.click(radios.getByRole("radio", { name: "Public" }));
  expect(onFieldChange).toHaveBeenLastCalledWith("publicationStatus", "public");

  view.rerender(element({ ...base.form, publicationStatus: "public", allowSwap: true }));
  await user.click(radios.getByRole("radio", { name: "Private" }));
  expect(onFieldChange).toHaveBeenLastCalledWith("publicationStatus", "private");

  const toggle = screen.getByRole("switch", { name: "Allow swap" });
  expect(toggle).toBeChecked();
  toggle.focus();
  await user.keyboard(" ");
  expect(onFieldChange).toHaveBeenLastCalledWith("allowSwap", false);
  view.rerender(element({ ...base.form, allowSwap: false }));
  expect(toggle).not.toBeChecked();
  await user.click(toggle);
  expect(onFieldChange).toHaveBeenLastCalledWith("allowSwap", true);
  expect(onSave).not.toHaveBeenCalled();

  const details = screen.getByRole("button", { name: "Open details" });
  await user.click(details);
  expect(screen.getByRole("dialog", { name: "Schedule Activity" })).toBeVisible();
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog", { name: "Schedule Activity" })).toBeNull();
  expect(details).toHaveFocus();
});

test("the swap marker follows normalized draft values and opens the same history record each time", async () => {
  const client = new QueryClient();
  const user = userEvent.setup();
  const onCellChange = vi.fn();
  const swap = {
    id: 21, status: "accepted", requestKind: "give", scheduleId: 1, year: 2026, month: 11, dayOfMonth: 1,
    fromTime: "08:00", toTime: "12:00", fromEmployeeName: "Sender", acceptedByEmployeeName: "Worker",
    shiftHours: 4, acceptedAtUtc: "2026-11-01T06:00:00Z",
    activeGraphCells: [{ scheduleId: 1, year: 2026, month: 11, employeeId: 2, dayOfMonth: 1, value: "08:00 - 12:00" }],
  } as ShiftSwap;
  const element = (value: string) => (
    <QueryClientProvider client={client}>
      <ContainerGraphEditor {...base} form={{ ...base.form, year: "2026", month: "11" }}
        cellMap={{ "2:1": value }} onCellChange={onCellChange}
        shiftSwapLog={[swap, { ...swap, id: 22, activeGraphCells: undefined }]} />
    </QueryClientProvider>
  );
  const view = render(element("08:00–10:00, 10:00 - 12:00"));
  const cell = () => within(view.container.querySelector<HTMLElement>('[data-cell-key="2:1"]')!);
  const marker = () => cell().getByRole("button", { name: "Swap", exact: true });
  expect(marker()).toBeVisible();
  fireEvent.doubleClick(cell().getByRole("button", { name: /Worker day 1$/ }));
  const input = cell().getByRole("textbox", { name: "Worker day 1", exact: true });
  expect(marker()).toBeVisible();
  fireEvent.change(input, { target: { value: "09:00 - 12:00" } });
  expect(cell().queryByRole("button", { name: "Swap", exact: true })).toBeNull();
  expect(input).toHaveFocus();
  await user.keyboard("{Enter}");
  expect(onCellChange).toHaveBeenCalledWith(2, 1, "09:00 - 12:00");
  view.rerender(element("09:00 - 12:00"));
  expect(cell().queryByRole("button", { name: "Swap", exact: true })).toBeNull();
  view.rerender(element("08:00 - 12:00"));
  for (const _ of [1, 2]) {
    await user.click(marker());
    await user.click(within(screen.getByRole("dialog", { name: "Swap" })).getByRole("button", { name: "Details" }));
    const activity = within(screen.getByRole("dialog", { name: "Schedule Activity" }));
    expect(activity.getByRole("tab", { name: /Swap log/ })).toHaveAttribute("aria-selected", "true");
    const rows = within(activity.getByRole("region", { name: "Activity list" })).getAllByRole("button");
    expect(rows.find(row => row.getAttribute("data-activity-key") === "swap:21")).toHaveAttribute("aria-pressed", "true");
    expect(rows.find(row => row.getAttribute("data-activity-key") === "swap:22")).toHaveAttribute("aria-pressed", "false");
    await user.keyboard("{Escape}");
    expect(marker()).toHaveFocus();
  }
}, 15_000);

test("the approved cell opens only its own correction and hides its marker on the first edit", async () => {
  const client = new QueryClient();
  const user = userEvent.setup();
  const approved = {
    id: 21, status: "approved", scheduleId: 1, containerId: 1, year: 2026, month: 11,
    dayOfMonth: 1, employeeId: 2, employeeName: "Worker", scheduleSlotId: 17,
    scheduleName: "First graph", shopName: "Shop", isDayOffRequest: false, requestType: "adjustShift",
    originalFromTime: "08:00", originalToTime: "11:00", requestedFromTime: "08:00", requestedToTime: "12:00",
    comment: "Correct record", createdAtUtc: "2026-10-01T10:00:00Z", reviewedAtUtc: "2026-10-02T10:00:00Z",
    activeGraphCellValue: "08:00 - 12:00",
  } as const;
  const element = (value: string) => <QueryClientProvider client={client}>
    <ContainerGraphEditor {...base} form={{ ...base.form, year: "2026", month: "11" }}
      cellMap={{ "2:1": value }} corrections={[
        { ...approved, id: 22, activeGraphCellValue: undefined, comment: "Earlier record" },
        approved, { ...approved, id: 23, scheduleId: 99 }, { ...approved, id: 24, month: 10 },
      ]} />
  </QueryClientProvider>;
  const view = render(element("08:00–10:00, 10:00 - 12:00"));
  const cell = () => within(view.container.querySelector<HTMLElement>('[data-cell-key="2:1"]')!);
  const marker = () => cell().getByRole("button", { name: "Correction approved", exact: true });
  await user.click(marker());
  const popover = within(screen.getByRole("dialog", { name: "Correction approved" }));
  expect(popover.getByText("08:00 – 11:00 → 08:00 – 12:00")).toBeVisible();
  await user.click(popover.getByRole("button", { name: "Details" }));
  const activity = within(screen.getByRole("dialog", { name: "Schedule Activity" }));
  expect(activity.getByRole("tab", { name: /Shift Corrections/ })).toHaveAttribute("aria-selected", "true");
  expect(activity.getByRole("region", { name: "Activity details" })).toHaveTextContent("Correct record");
  expect(activity.getByRole("region", { name: "Activity list" }).querySelector('[aria-pressed="true"]')).toHaveAttribute("data-activity-key", "correction:21");
  await user.keyboard("{Escape}");
  expect(marker()).toHaveFocus();
  fireEvent.doubleClick(cell().getByRole("button", { name: /Worker day 1$/ }));
  const input = cell().getByRole("textbox", { name: "Worker day 1" });
  expect(marker()).toBeVisible();
  fireEvent.change(input, { target: { value: "09:00 - 12:00" } });
  expect(cell().queryByRole("button", { name: "Correction approved", exact: true })).toBeNull();
  expect(input).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(marker()).toBeVisible();
  view.rerender(element("09:00 - 12:00"));
  expect(cell().queryByRole("button", { name: "Correction approved", exact: true })).toBeNull();
}, 15_000);
