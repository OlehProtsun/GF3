import { act, fireEvent, render as rtlRender, screen, waitFor } from "@testing-library/react";
import type { ReactElement } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import type { ComponentProps } from "react";
import type { ContainerGraphEditor } from "@entities/containers/ui/ContainerGraphEditor";
import type { Graph, GraphSlot, GraphCellStyle, GraphEmployee } from "@entities/containers/model/types";
import type { SaveGraphWorkspaceEmployeeAssignment } from "@entities/containers/api/queries";
import type { Employee } from "@entities/employees/model/types";
import type { AvailabilitySlot } from "@entities/availability-groups/model/types";
import type { ShiftSwap } from "@entities/shift-swaps/model/types";
import { buildGraphNoteContent, parseGraphNoteContent } from "@entities/containers/model/graphNote";
import { buildGraphDraftSlots } from "@entities/containers/model/graphWorkspace";
import * as savePacer from "@shared/api/graphSavePacer";
import { setLanguage, t } from "@shared/i18n";
import { ApiError, RequestCanceledError } from "@shared/api/httpClient";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ContainerGraphEditPage } from "./ContainerGraphEditPage";

type EditorProps = ComponentProps<typeof ContainerGraphEditor>;
vi.mock("@entities/urlop", async importOriginal => ({ ...await importOriginal<typeof import("@entities/urlop")>(),
  useGraphApprovedUrlopQuery: () => ({ data: [], error: null, isError: false }),
}));
const mocks = vi.hoisted(() => ({
  params: { containerId: "1", graphId: "1" as string | undefined },
  location: { key: "test", pathname: "/container/1/graphs/1/edit", search: "?openGraphIds=1,2" },
  graphs: [] as Graph[], slots: [] as GraphSlot[], offers: [] as ShiftSwap[], styles: [] as GraphCellStyle[],
  graphEmployees: [{ id: 1, scheduleId: 1, employeeId: 1, displayOrder: 0, isPriority: false }],
  employees: [{ id: 1, firstName: "Ada", lastName: "Lovelace", hasLoginAccount: true, isOnline: false }] as Employee[],
  contractSettings: { data: { automaticWeekdayAvailability: false } as { automaticWeekdayAvailability: boolean } | undefined, isError: false },
  availabilitySlots: [] as AvailabilitySlot[],
  shops: [{ id: 1, name: "Shop" }], groups: [{ id: 1, name: "Availability", year: 2026, month: 2 }],
  members: [{ id: 1, employeeId: 1, displayOrder: 0 }], empty: [],
  container: { id: 1, name: "Container" },
  generate: vi.fn(), save: vi.fn(), publish: vi.fn(), navigate: vi.fn(),
  commit: vi.fn(), listStyles: vi.fn(), graphById: vi.fn(),
  offersByGraph: new Map<number, ShiftSwap[]>(),
  savedSlots: new Map<number, GraphSlot[]>(),
  savedEmployees: new Map<number, GraphEmployee[]>(),
  editor: null as EditorProps | null,
}));
let queryClient: QueryClient;

vi.mock("@app/providers/AuthProvider", () => ({ useAuth: () => ({ session: null }) }));
vi.mock("react-router-dom", async importOriginal => ({
  ...await importOriginal<object>(), useParams: () => mocks.params, useLocation: () => mocks.location, useNavigate: () => mocks.navigate,
}));
vi.mock("@app/providers/PresenceProvider", () => ({
  managerEditResourceTypes: { graph: "graph" }, useManagerEditLocks: () => ({ lockedByOtherState: null, isCheckingLocks: false, hasAcknowledgedLocks: true }),
  buildManagerEditLockMessage: () => null,
}));
vi.mock("@shared/lib/useUnsavedChangesPrompt", () => ({ useUnsavedChangesPrompt: () => ({ dialog: null, runWithoutPrompt: (callback: () => void) => callback() }) }));
vi.mock("@shared/ui/ConfirmDialog", () => ({ ConfirmDialog: ({ open, message, onConfirm }: { open: boolean; message: string; onConfirm: () => void }) => open ? <div role="dialog"><p>{message}</p><button onClick={onConfirm}>Confirm save</button></div> : null }));
vi.mock("@entities/containers", async importOriginal => {
  const actual = await importOriginal<Record<string, unknown>>();
  const query = (data: unknown) => ({ data, isLoading: false, isError: false });
  const mutation = () => ({ mutate: vi.fn(), isPending: false });
  const overrides: Record<string, unknown> = {};
  for (const key of Object.keys(actual)) {
    if (key.startsWith("use") && key.endsWith("Query")) overrides[key] = () => query(mocks.empty);
    if (key.startsWith("use") && key.endsWith("Mutation")) overrides[key] = mutation;
  }
  return { ...actual, ...overrides,
    useContainerByIdQuery: () => query(mocks.container), useContainerGraphsQuery: () => query(mocks.graphs),
    useGraphByIdQuery: () => query(mocks.graphs.find(graph => graph.id === Number(mocks.params.graphId))),
    useGraphEmployeesQuery: () => {
      const id = Number(mocks.params.graphId);
      return query(mocks.savedEmployees.get(id) ?? mocks.graphEmployees.map(row => ({ ...row, scheduleId: id })));
    },
    useGraphSlotsQuery: () => query(mocks.savedSlots.get(Number(mocks.params.graphId)) ?? mocks.slots),
    useGraphCellStylesQuery: () => query(mocks.styles),
    useGenerateGraphPreviewMutation: () => ({ mutate: mocks.generate, isPending: false }),
    useSaveGraphWorkspaceMutation: () => ({ mutate: mocks.save, isPending: false }),
    containersApi: { ...actual.containersApi as object,
      graphById: mocks.graphById, listGraphCellStyles: mocks.listStyles, commitGraphVersion: mocks.commit,
      listGraphVersions: async () => ({ currentVersionId: null, versions: [] }),
      listGraphEmployees: async (_: number, id: number) => mocks.savedEmployees.get(id) ?? mocks.graphEmployees,
      listGraphSlots: async (_: number, id: number) => mocks.savedSlots.get(id) ?? mocks.slots,
    },
    ContainerGraphEditor: (props: EditorProps) => {
      mocks.editor = props;
      return <div>
        <button onClick={props.onGenerate}>Generate</button><button onClick={props.onSave}>Save editor</button>
        <button onClick={props.onUndo}>Undo</button>
        <output data-testid="columns">{JSON.stringify(props.manualColumns)}</output>
        <output data-testid="matrix">{JSON.stringify(props.cellMap)}</output>
        <output data-testid="errors">{props.submitError}</output>
      </div>;
    },
  };
});
vi.mock("@entities/employment-contracts", () => ({ useEmploymentContractSettingsQuery: () => mocks.contractSettings }));
vi.mock("@entities/employees/api/queries", () => ({ useEmployeesListQuery: () => ({ data: mocks.employees }) }));
vi.mock("@entities/shops/api/queries", () => ({ useShopsListQuery: () => ({ data: mocks.shops }) }));
vi.mock("@entities/availability-groups", async importOriginal => ({ ...await importOriginal<object>(),
  useAvailabilityGroupsListQuery: () => ({ data: mocks.groups }), useAvailabilityGroupMembersQuery: () => ({ data: mocks.members }),
  useAvailabilityGroupSlotsQuery: () => ({ data: mocks.availabilitySlots }),
}));
vi.mock("@entities/availability-binds", async importOriginal => ({ ...await importOriginal<object>(),
  useAvailabilityBindsListQuery: () => ({ data: mocks.empty }),
  useCreateAvailabilityBindMutation: () => ({ isPending: false }), useUpdateAvailabilityBindMutation: () => ({ isPending: false }), useDeleteAvailabilityBindMutation: () => ({ isPending: false }),
}));
vi.mock("@entities/shift-swaps", async importOriginal => ({ ...await importOriginal<object>(),
  shiftSwapsApi: { listGraphLog: async (_: number, id: number) => mocks.offersByGraph.get(id) ?? mocks.offers },
  useGraphShiftSwapLogQuery: () => ({ data: mocks.offers }), useCreateManagerManualShiftSwapMutation: () => ({ mutate: mocks.publish, isPending: false }),
  useCancelManagerManualShiftSwapMutation: () => ({ mutate: vi.fn(), isPending: false }),
}));

const graph: Graph = { id: 1, containerId: 1, shopId: 1, name: "Graph one", year: 2026, month: 2, publicationStatus: "public", allowSwap: true,
  peoplePerShift: 1, shift1Time: "08:00 - 12:00", shift2Time: "12:00 - 16:00", maxHoursPerEmpMonth: 160, maxConsecutiveDays: 5,
  maxConsecutiveFull: 3, maxFullPerMonth: 10, availabilityGroupId: 1 };
const preview = () => Array.from({ length: 28 }, (_, i): GraphSlot[] => ([{
  id: i + 1, scheduleId: 1, dayOfMonth: i + 1, slotNo: 1, employeeId: i ? 1 : null, status: i ? 1 : 0, fromTime: "08:00", toTime: "12:00",
}, { id: i + 100, scheduleId: 1, dayOfMonth: i + 1, slotNo: 1, employeeId: 1, status: 1, fromTime: "12:00", toTime: "16:00" }])).flat();
const render = (ui: ReactElement) => rtlRender(ui, {
  wrapper: ({ children }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>,
});
beforeEach(() => {
  setLanguage("en"); vi.clearAllMocks();
  mocks.contractSettings = { data: { automaticWeekdayAvailability: false }, isError: false };
  mocks.employees = [{ id: 1, firstName: "Ada", lastName: "Lovelace", contractType: "zlecenie", hasLoginAccount: true, isOnline: false }];
  mocks.availabilitySlots = [];
  mocks.graphEmployees = [{ id: 1, scheduleId: 1, employeeId: 1, displayOrder: 0, isPriority: false }];
  mocks.members = [{ id: 1, employeeId: 1, displayOrder: 0 }];
  mocks.groups = [{ id: 1, name: "Availability", year: 2026, month: 2 }];
  mocks.params = { containerId: "1", graphId: "1" };
  mocks.location.search = "?openGraphIds=1,2";
  mocks.graphs = [{ ...graph }, { ...graph, id: 2, name: "Graph two" }];
  queryClient = new QueryClient();
  mocks.slots = []; mocks.offers = []; mocks.styles = []; mocks.editor = null;
  mocks.generate.mockImplementation((_variables, callbacks) => callbacks.onSuccess({ slots: preview() }));
  mocks.savedSlots.clear(); mocks.savedEmployees.clear(); mocks.offersByGraph.clear();
  mocks.save.mockImplementation((variables, callbacks) => {
    const { graphId: id = 1, payload, employeeAssignments, existingSlots, cellMap } = variables;
    mocks.graphs = mocks.graphs.map(item => item.id === id ? { ...item, ...payload } : item);
    mocks.savedEmployees.set(id, employeeAssignments.map((row: SaveGraphWorkspaceEmployeeAssignment, displayOrder: number) =>
      ({ ...row, id: row.id ?? displayOrder + 1, scheduleId: id, displayOrder })));
    mocks.savedSlots.set(id, buildGraphDraftSlots({ scheduleId: id, existingSlots,
      employeeIds: employeeAssignments.map((row: { employeeId: number }) => row.employeeId),
      year: payload.year, month: payload.month, cellMap,
    }).slots);
    callbacks.onSuccess({ graphId: id });
  });
  mocks.publish.mockImplementation((variables, callbacks) => {
    const { graphId: id, ...offer } = variables;
    const offers = mocks.offersByGraph.get(id) ?? mocks.offers;
    const slotId = 1000 + offers.length;
    const created = { ...offer, id: slotId, scheduleId: id, scheduleSlotId: slotId, status: "open", isManagerCreated: true };
    mocks.offersByGraph.set(id, [...offers, created]);
    mocks.savedSlots.set(id, [...mocks.savedSlots.get(id) ?? [], {
      ...offer, id: slotId, scheduleId: id, slotNo: 1, employeeId: null, status: 0,
    }]);
    callbacks.onSuccess(created);
  });
  mocks.listStyles.mockResolvedValue([]); mocks.commit.mockResolvedValue({});
  mocks.graphById.mockImplementation((_containerId, id) => Promise.resolve(mocks.graphs.find(graph => graph.id === id)));
});
const columns = () => mocks.editor!.manualColumns;
const generate = async () => { fireEvent.click(screen.getByText("Generate")); await waitFor(() => expect(mocks.generate).toHaveBeenCalled()); };

test("preview displays generated matrix cell, repeats stably, saves provenance and reloads", async () => {
  const view = render(<ContainerGraphEditPage />);
  await generate();
  expect(columns()).toHaveLength(1); expect(columns()[0].label).toBe("do obstawienia");
  expect(mocks.editor!.hasUnsavedChanges).toBe(true);
  expect(mocks.editor!.cellMap["-1:1"]).toBe("08:00 - 12:00");
  expect(mocks.editor!.scheduleColumns[0].employeeId).toBe(-1);
  act(() => mocks.editor!.onColumnMove?.(-1, 1));
  expect(mocks.editor!.scheduleColumns[0].employeeId).toBe(-1);
  const original = structuredClone(columns());
  await generate(); expect(columns()).toEqual(original);
  expect(mocks.publish).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Save editor")); fireEvent.click(screen.getByText("Confirm save"));
  await waitFor(() => expect(mocks.commit).toHaveBeenCalled());
  const savedNote = mocks.save.mock.calls[0][0].payload.note;
  expect(parseGraphNoteContent(savedNote).manualColumns[0].source).toBe("generated-unfilled");
  view.unmount(); mocks.graphs = [{ ...graph, note: savedNote }];
  render(<ContainerGraphEditPage />); expect(columns()).toEqual(original);
});

test("a linked save sends the preview receipt only for its originating graph and preserves manual overrides", async () => {
  // Keep the 2-graph fixture deterministic: the real HTTP pacer deliberately sleeps after request 12.
  vi.spyOn(savePacer, "createGraphSavePacer").mockImplementationOnce(() => ({ run: send => send(), noteRateLimit: () => {} }));
  mocks.savedEmployees.set(2, mocks.graphEmployees.map(row => ({ ...row, scheduleId: 2 })));
  mocks.generate.mockImplementation((_variables, callbacks) => callbacks.onSuccess({ slots: preview(), generationReceipt: "from-graph-1" }));
  const view = render(<ContainerGraphEditPage />);
  await generate();
  act(() => mocks.editor!.onCellChange(1, 2, "09:00 - 10:00"));
  fireEvent.click(screen.getByRole("tab", { name: "Graph two" }));
  mocks.params = { containerId: "1", graphId: "2" }; view.rerender(<ContainerGraphEditPage />);
  act(() => mocks.editor!.onCellChange(1, 1, "10:00 - 11:00"));
  fireEvent.click(screen.getByText("Save editor")); fireEvent.click(screen.getByText("Confirm save"));
  await waitFor(() => expect(mocks.navigate).toHaveBeenLastCalledWith(expect.stringMatching(/^\/container\/1\/graphs\/2(?:\?|$)/)));
  expect(mocks.save).toHaveBeenCalledTimes(2);
  const saved = mocks.save.mock.calls.map(([input]) => input);
  const generated = saved.find(input => input.graphId === 1);
  expect(generated.generationReceipt).toBe("from-graph-1");
  expect(generated.cellMap["1:2"]).toBe("09:00 - 10:00");
  expect(JSON.stringify(generated.payload)).not.toContain("from-graph-1");
  expect(saved.find(input => input.graphId === 2).generationReceipt).toBeUndefined();
});

test.each(["undo", "regenerate", "empty", "no-receipt"] as const)("preview evidence follows the applied draft after %s", async action => {
  mocks.generate.mockImplementationOnce((_p, cb) => cb.onSuccess({ slots: preview(), generationReceipt: "first" }));
  render(<ContainerGraphEditPage />);
  await generate();
  if (action === "undo") fireEvent.click(screen.getByText("Undo"));
  else {
    mocks.generate.mockImplementationOnce((_p, cb) => cb.onSuccess({
      slots: action === "empty" ? [] : preview(), generationReceipt: action === "no-receipt" ? null : "second",
    }));
    await generate();
  }
  act(() => mocks.editor!.onCellChange(1, 1, "10:00 - 11:00"));
  fireEvent.click(screen.getByText("Save editor")); fireEvent.click(screen.getByText("Confirm save"));
  await waitFor(() => expect(mocks.save).toHaveBeenCalledOnce());
  const receipt = mocks.save.mock.calls[0][0].generationReceipt;
  expect(receipt ?? null).toBe(action === "empty" ? "first" : action === "regenerate" ? "second" : null);
});

test("externally accepted shift refreshes a clean editor and timestamp-only noise allows a dirty save", async () => {
  mocks.graphs[0].note = buildGraphNoteContent("", [{ id: 4, label: "Auto", source: "generated-unfilled", cells: { "1": "08:00 - 12:00" } }], [1, -4]);
  const view = render(<ContainerGraphEditPage />);
  const accepted = buildGraphNoteContent("", [{ id: 4, label: "Auto", source: "generated-unfilled", cells: {} }], [1, -4], [
    { employeeId: -4, dayOfMonth: 1, backgroundColorArgb: -4528387, textColorArgb: null },
  ]);
  mocks.graphs = [{ ...mocks.graphs[0], note: accepted }];
  view.rerender(<ContainerGraphEditPage />);
  await waitFor(() => expect(mocks.editor!.styleMap["-4:1"].backgroundColorArgb).toBe(-4528387));
  expect(columns()[0].cells).toEqual({});
  act(() => mocks.editor!.onFieldChange("name")("Dirty name"));
  mocks.graphById.mockImplementation(async () => ({ ...mocks.graphs[0], lastUpdatedAtUtc: "2026-10-24T22:00:00Z" }));
  fireEvent.click(screen.getByText("Save editor")); fireEvent.click(screen.getByText("Confirm save"));
  await waitFor(() => expect(mocks.commit).toHaveBeenCalledOnce());
  expect(mocks.save).toHaveBeenCalledOnce();
});

test("a persisted shift change still conflicts with a dirty workspace", async () => {
  render(<ContainerGraphEditPage />);
  act(() => mocks.editor!.onFieldChange("name")("Dirty name"));
  mocks.savedSlots.set(1, preview());
  fireEvent.click(screen.getByText("Save editor")); fireEvent.click(screen.getByText("Confirm save"));
  expect(await screen.findByText("Other saved changes were detected. Your edits are still here. Automatic merge is unavailable.")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Review issue" })).not.toBeInTheDocument();
  expect(mocks.save).not.toHaveBeenCalled();
  expect(mocks.editor!.form.name).toBe("Dirty name");
});

test.each(["error", "missing", "empty"])("failed or malformed %s preview keeps columns", async kind => {
  mocks.graphs[0].note = buildGraphNoteContent("", [{ id: 4, label: "Auto", cells: { "1": "09:00 - 13:00" }, source: "generated-unfilled" }]);
  mocks.generate.mockImplementation((_variables, callbacks) => kind === "error" ? callbacks.onError(new Error("Preview failed")) : callbacks.onSuccess(kind === "empty" ? { slots: [] } : {}));
  render(<ContainerGraphEditPage />); const before = structuredClone(columns());
  await generate(); expect(columns()).toEqual(before);
  expect(screen.getByTestId("errors")).toHaveTextContent(kind === "error" ? "Preview failed" : "returned no slots");
});

test("open and queued offers survive regeneration without duplicating seats; undo restores generated state", async () => {
  mocks.graphs[0].note = buildGraphNoteContent("", [{ id: 4, label: "Auto", cells: { "1": "08:00 - 12:00", "2": "08:00 - 12:00" }, source: "generated-unfilled" }]);
  mocks.offers = [{ scheduleId: 1, manualColumnId: 4, dayOfMonth: 1, fromTime: "08:00", toTime: "12:00", isManagerCreated: true, status: "open" } as ShiftSwap];
  render(<ContainerGraphEditPage />);
  act(() => mocks.editor!.onPublishManualShift({ manualColumnId: 4, dayOfMonth: 2, fromTime: "08:00", toTime: "12:00", targetEmployeeId: null }));
  await generate();
  expect(columns()).toHaveLength(1); expect(Object.keys(columns()[0].cells)).toEqual(["1", "2"]);
  expect(mocks.editor!.pendingManualShiftPublishes).toHaveLength(1);
  expect(mocks.publish).not.toHaveBeenCalled();
  act(() => mocks.editor!.onCancelPendingManualShift?.(mocks.editor!.pendingManualShiftPublishes[0].clientId));
  await generate(); expect(columns()[0].cells).toEqual({ "1": "08:00 - 12:00" });
  fireEvent.click(screen.getByText("Undo")); expect(columns()[0].cells).toEqual({ "1": "08:00 - 12:00", "2": "08:00 - 12:00" });
});

test("undo removes new generated columns and session navigation preserves each graph draft", async () => {
  const view = render(<ContainerGraphEditPage />); await generate();
  fireEvent.click(screen.getByText("Undo")); expect(columns()).toEqual([]);
  await generate(); const first = structuredClone(columns());
  fireEvent.click(screen.getByRole("tab", { name: "Graph two" }));
  mocks.params = { containerId: "1", graphId: "2" }; view.rerender(<ContainerGraphEditPage />);
  expect(columns()).toEqual([]);
  fireEvent.click(screen.getByRole("tab", { name: "Graph one" }));
  mocks.params = { containerId: "1", graphId: "1" }; view.rerender(<ContainerGraphEditPage />);
  expect(columns()).toEqual(first);
});

test.each(["success", "error"])("ignores stale %s response after graph session changes", async outcome => {
  let callbacks: { onSuccess: (value: { slots: GraphSlot[] }) => void; onError: (error: Error) => void };
  mocks.generate.mockImplementation((_variables, value) => { callbacks = value; });
  const view = render(<ContainerGraphEditPage />); await generate();
  fireEvent.click(screen.getByRole("tab", { name: "Graph two" }));
  mocks.params = { containerId: "1", graphId: "2" }; view.rerender(<ContainerGraphEditPage />);
  await act(async () => { if (outcome === "success") callbacks.onSuccess({ slots: preview() }); else callbacks.onError(new Error("Stale failure")); });
  expect(columns()).toEqual([]); expect(screen.getByTestId("errors")).toBeEmptyDOMElement();
});

test("only latest preview applies, with request form values and latest custom columns", async () => {
  const callbacks: Array<{ onSuccess: (value: { slots: GraphSlot[] }) => void }> = [];
  mocks.generate.mockImplementation((_variables, value) => callbacks.push(value));
  render(<ContainerGraphEditPage />); await generate(); await generate();
  act(() => mocks.editor!.onAddManualColumn());
  act(() => mocks.editor!.onFieldChange("peoplePerShift", "3"));
  await act(async () => callbacks[1].onSuccess({ slots: preview() }));
  expect(columns()).toHaveLength(2); expect(columns()[0].source).toBeUndefined();
  const current = structuredClone(columns());
  await act(async () => callbacks[0].onSuccess({ slots: [] }));
  expect(columns()).toEqual(current); expect(screen.getByTestId("errors")).toBeEmptyDOMElement();
});

test("styled generated columns retain empty cells, selection and custom columns", async () => {
  mocks.graphs[0].note = buildGraphNoteContent("", [
    { id: 4, label: "Auto", cells: { "1": "08:00 - 12:00" }, source: "generated-unfilled" },
    { id: 5, label: "Custom", cells: { "1": "Keep me" } },
  ], [1, -4, -5], [
    { employeeId: -4, dayOfMonth: 1, backgroundColorArgb: 123, textColorArgb: null },
    { employeeId: -5, dayOfMonth: 1, backgroundColorArgb: 456, textColorArgb: null },
  ]);
  mocks.generate.mockImplementation((_variables, callbacks) => callbacks.onSuccess({ slots: preview().map(slot => ({ ...slot, employeeId: 1, status: 1 })) }));
  render(<ContainerGraphEditPage />);
  act(() => mocks.editor!.onSelectedCellKeysChange(["-4:1", "-5:1"]));
  await generate();
  await waitFor(() => expect(columns()[0].cells).toEqual({}));
  expect(columns().map(column => column.columnId)).toEqual([4, 5]);
  expect(columns()[1].cells).toEqual({ "1": "Keep me" });
  expect(mocks.editor!.scheduleColumns[0].employeeId).toBe(-4);
  expect(mocks.editor!.selectedCellKeys).toEqual(["-4:1", "-5:1"]);
  expect(mocks.editor!.styleMap["-4:1"].backgroundColorArgb).toBe(123);
  expect(mocks.editor!.styleMap["-5:1"].backgroundColorArgb).toBe(456);
});

test("stale response cannot update a newly opened create-mode session", async () => {
  let resolve: (value: { slots: GraphSlot[] }) => void;
  mocks.generate.mockImplementation((_variables, callbacks) => { resolve = callbacks.onSuccess; });
  const view = render(<ContainerGraphEditPage />); await generate();
  mocks.params = { containerId: "1", graphId: undefined }; view.rerender(<ContainerGraphEditPage />);
  await act(async () => resolve({ slots: preview() }));
  expect(columns()).toEqual([]); expect(screen.getByTestId("errors")).toBeEmptyDOMElement();
});

test("same-day pending offers keep partial mode through edits, undo and save", async () => {
  mocks.graphs[0].note=buildGraphNoteContent("old text",[{id:7,label:"Manual",cells:{"1":"09:00-15:00,15:00-21:00"}}]);
  render(<ContainerGraphEditPage />);
  act(()=>mocks.editor!.onPublishManualShift({manualColumnId:7,dayOfMonth:1,fromTime:"09:00",toTime:"15:00",allowPartialAcceptance:true}));
  act(()=>mocks.editor!.onPublishManualShift({manualColumnId:7,dayOfMonth:1,fromTime:"15:00",toTime:"21:00",allowPartialAcceptance:false}));
  expect(mocks.editor!.pendingManualShiftPublishes).toHaveLength(2);
  act(()=>mocks.editor!.onCellChange(-7,1,"09:00-15:00"));
  expect(mocks.editor!.pendingManualShiftPublishes).toEqual([expect.objectContaining({allowPartialAcceptance:true,fromTime:"09:00",toTime:"15:00"})]);
  fireEvent.click(screen.getByText("Undo"));expect(mocks.editor!.pendingManualShiftPublishes).toHaveLength(2);
  fireEvent.click(screen.getByText("Save editor"));fireEvent.click(screen.getByText("Confirm save"));
  await waitFor(()=>expect(mocks.publish).toHaveBeenCalledTimes(2));
  expect(mocks.publish.mock.calls[0][0]).toEqual(expect.objectContaining({allowPartialAcceptance:true}));
  expect(parseGraphNoteContent(mocks.save.mock.calls[0][0].payload.note).note).toBe("old text");
});

test("persisted manual demand requires cancellation before destructive edits", () => {
  mocks.graphs[0].note=buildGraphNoteContent("old text",[{id:7,label:"Manual",cells:{"1":"09:00-21:00"}}]);
  mocks.offers=[{scheduleId:1,id:1,manualColumnId:7,dayOfMonth:1,fromTime:"09:00",toTime:"21:00",isManagerCreated:true,status:"open"} as ShiftSwap];
  render(<ContainerGraphEditPage />);
  act(()=>mocks.editor!.onCellChange(-7,1,"09:00-15:00"));
  expect(columns()[0].cells["1"]).toBe("09:00-21:00");
  expect(mocks.editor!.manualShiftPublishError).toBe("Cancel open manual offers before changing their demand.");
  act(()=>mocks.editor!.onDeleteManualColumn(7));expect(columns()).toHaveLength(1);
});

test("deleting a draft manual column clears its offer, selection and styles and Undo restores them", () => {
  mocks.graphs[0].note = buildGraphNoteContent("", [{ id: 7, label: "Demand", cells: { "1": "09:00-13:00" } }],
    [1, -7], [{ employeeId: -7, dayOfMonth: 1, backgroundColorArgb: 456, textColorArgb: null }]);
  render(<ContainerGraphEditPage />);
  act(() => mocks.editor!.onPublishManualShift({ manualColumnId: 7, dayOfMonth: 1, fromTime: "09:00", toTime: "13:00", allowPartialAcceptance: false }));
  act(() => mocks.editor!.onSelectedCellKeysChange(["-7:1", "1:1"]));
  expect(mocks.editor!.pendingManualShiftPublishes).toHaveLength(1);
  act(() => mocks.editor!.onDeleteManualColumn(7));
  expect(columns()).toEqual([]);
  expect(mocks.editor!.pendingManualShiftPublishes).toEqual([]);
  expect(mocks.editor!.selectedCellKeys).toEqual(["1:1"]);
  expect(mocks.editor!.styleMap["-7:1"]).toBeUndefined();
  act(() => mocks.editor!.onUndo());
  expect(columns().map(column => column.columnId)).toEqual([7]);
  expect(mocks.editor!.pendingManualShiftPublishes).toHaveLength(1);
  expect(mocks.editor!.styleMap["-7:1"].backgroundColorArgb).toBe(456);
  expect(mocks.save).not.toHaveBeenCalled();
});

test.each([false, true])("inserts at ordinary edges, preserves tabs, and saves column order (generated=%s)", async generated => {
  if (generated) mocks.graphs[0].note = buildGraphNoteContent("Fixture", [
    { id: 4, label: "Auto", cells: { "1": "08:00 - 12:00" }, source: "generated-unfilled" },
  ]);
  const view = render(<ContainerGraphEditPage />);
  const prefix = generated ? [-4] : [];
  act(() => mocks.editor!.onAddManualColumn("start"));
  const left = generated ? 5 : 1;
  act(() => mocks.editor!.onAddManualColumn("end"));
  const right = left + 1;
  const expected = [...prefix, -left, 1, -right];
  const order = () => mocks.editor!.scheduleColumns.map(column => column.employeeId);
  expect(order()).toEqual(expected);
  act(() => mocks.editor!.onUndo());
  expect(order()).toEqual(expected.slice(0, -1));
  act(() => mocks.editor!.onAddManualColumn("end"));
  expect(order()).toEqual(expected);
  act(() => mocks.editor!.onManualColumnLabelChange(left, "Left"));
  act(() => mocks.editor!.onCellChange(-left, 2, "09:00 - 13:00"));
  fireEvent.click(screen.getByRole("tab", { name: "Graph two" }));
  mocks.params = { containerId: "1", graphId: "2" }; view.rerender(<ContainerGraphEditPage />);
  expect(columns()).toEqual([]);
  fireEvent.click(screen.getByRole("tab", { name: "Graph one" }));
  mocks.params = { containerId: "1", graphId: "1" }; view.rerender(<ContainerGraphEditPage />);
  expect(order()).toEqual(expected);
  expect(mocks.save).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Save editor"));
  fireEvent.click(screen.getByText("Confirm save"));
  await waitFor(() => expect(mocks.commit).toHaveBeenCalled());
  const stored = parseGraphNoteContent(mocks.save.mock.calls[0][0].payload.note);
  expect(stored.columnOrder).toEqual(expected);
  expect(stored.manualColumns.find(column => column.id === left)).toMatchObject({ label: "Left", cells: { "2": "09:00 - 13:00" } });
});

test("priority follows employee IDs through unsaved preview, undo, open graphs and save", async () => {
  const view = render(<ContainerGraphEditPage />);
  expect(mocks.editor!.graphEmployeeRows[0].isPriority).toBe(false);
  act(() => mocks.editor!.onEmployeePriorityChange(1, true));
  expect(mocks.editor!.hasUnsavedChanges).toBe(true);
  await generate();
  expect(mocks.generate.mock.calls.at(-1)![0].payload.employees[0].isPriority).toBe(true);
  expect(mocks.save).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("tab", { name: "Graph two" }));
  mocks.params = { containerId: "1", graphId: "2" }; view.rerender(<ContainerGraphEditPage />);
  expect(mocks.editor!.graphEmployeeRows[0].isPriority).toBe(false);
  fireEvent.click(screen.getByRole("tab", { name: "Graph one" }));
  mocks.params = { containerId: "1", graphId: "1" }; view.rerender(<ContainerGraphEditPage />);
  expect(mocks.editor!.graphEmployeeRows[0].isPriority).toBe(true);
  act(() => mocks.editor!.onEmployeePriorityChange(1, false));
  fireEvent.click(screen.getByText("Undo"));
  expect(mocks.editor!.graphEmployeeRows[0].isPriority).toBe(true);
  fireEvent.click(screen.getByText("Save editor")); fireEvent.click(screen.getByText("Confirm save"));
  await waitFor(() => expect(mocks.save).toHaveBeenCalled());
  expect(mocks.save.mock.calls.at(-1)![0].employeeAssignments[0].isPriority).toBe(true);
});

test("availability refresh preserves the saved roster, and choosing a different group applies its members", () => {
  const view = render(<ContainerGraphEditPage />);
  act(() => mocks.editor!.onEmployeePriorityChange(1, true));
  mocks.members = [{ id: 2, employeeId: 2, displayOrder: 0 }];
  view.rerender(<ContainerGraphEditPage />);
  expect(mocks.editor!.graphEmployeeRows).toEqual([{ id: 1, employeeId: 1, minHoursMonth: "", isPriority: true }]);
  mocks.groups.push({ id: 2, name: "Other", year: 2026, month: 2 });
  view.rerender(<ContainerGraphEditPage />);
  act(() => mocks.editor!.onFieldChange("availabilityGroupId")("2"));
  expect(mocks.editor!.graphEmployeeRows).toEqual([{ id: null, employeeId: 2, minHoursMonth: "", isPriority: false }]);
});

test.each(["success", "error"])("ignores stale %s after selecting different availability", async outcome => {
  let callbacks: { onSuccess: (value: { slots: GraphSlot[] }) => void; onError: (error: Error) => void };
  mocks.generate.mockImplementation((_variables, value) => { callbacks = value; });
  mocks.groups.push({ id: 2, name: "Other", year: 2026, month: 2 });
  render(<ContainerGraphEditPage />);
  act(() => mocks.editor!.onEmployeePriorityChange(1, true));
  await generate();
  act(() => mocks.editor!.onFieldChange("availabilityGroupId")("2"));
  await act(async () => outcome === "success" ? callbacks.onSuccess({ slots: preview() }) : callbacks.onError(new Error("Obsolete availability")));
  expect(columns()).toEqual([]);
  expect(screen.getByTestId("errors")).toBeEmptyDOMElement();
  expect(mocks.editor!.graphEmployeeRows[0].isPriority).toBe(true);
});

test.each(["en", "pl", "uk"] as const)("priority survives error feedback and retry in %s", async language => {
  setLanguage(language);
  render(<ContainerGraphEditPage />);
  act(() => mocks.editor!.onEmployeePriorityChange(1, true));
  const message = t("Could not generate this schedule.");
  const errors: Error[] = [400, 404, 500].map(status => new ApiError({ status, message }));
  errors.push(new TypeError("Failed to fetch"), new RequestCanceledError());
  for (const error of errors) {
    mocks.generate.mockImplementationOnce((_variables, callbacks) => callbacks.onError(error));
    await generate();
    await waitFor(() => expect(screen.getByTestId("errors")).toHaveTextContent(error instanceof TypeError ? message : error.message));
    expect(mocks.editor!.graphEmployeeRows[0].isPriority).toBe(true);
    expect(mocks.editor!.isGenerating).toBe(false);
  }
  await generate();
  await waitFor(() => expect(columns()).toHaveLength(1));
  expect(screen.getByTestId("errors")).toBeEmptyDOMElement();
  expect(mocks.generate.mock.calls.at(-1)![0].payload.employees[0].isPriority).toBe(true);
});


test("availability preview overlays the same calendar as profiles and red hints follow effective weekends", () => {
  mocks.employees[0].contractType = "o_prace";
  mocks.contractSettings.data = { automaticWeekdayAvailability: true };
  mocks.availabilitySlots = [{ id: 90, availabilityGroupMemberId: 1, dayOfMonth: 2, kind: 1, intervalStr: null }];
  const view = render(<ContainerGraphEditPage />);
  expect(mocks.editor!.previewCellMap["1:2"]).toBe("+");
  expect(mocks.editor!.previewCellMap["1:1"]).toBe("-");
  expect(mocks.editor!.previewCellMap["1:28"]).toBe("-");
  expect(mocks.editor!.styleMap["1:2"]).toBeUndefined();
  expect(mocks.editor!.styleMap["1:1"]).toBeDefined();
  expect(mocks.availabilitySlots).toHaveLength(1);
  mocks.contractSettings.data = { automaticWeekdayAvailability: false };
  view.rerender(<ContainerGraphEditPage />);
  expect(mocks.editor!.previewCellMap).toEqual({ "1:2": "-" });
  expect(mocks.editor!.styleMap["1:2"]).toBeDefined();
});

test("graph availability policy loading and errors block preview presentation", () => {
  mocks.graphs = [];
  mocks.contractSettings.data = undefined;
  const view = render(<ContainerGraphEditPage />);
  expect(mocks.editor!.isLoading).toBe(true);
  mocks.contractSettings.isError = true;
  view.rerender(<ContainerGraphEditPage />);
  expect(mocks.editor!.hasLoadError).toBe(true);
});

test("preview sends the edited draft and reserved empty cell, then uses residual vacancy intervals", async () => {
  render(<ContainerGraphEditPage />);
  act(() => mocks.editor!.onCellChange(1, 1, "09:00 - 11:00"));
  act(() => mocks.editor!.onSelectedCellKeysChange(["1:1", "1:2"]));
  act(() => mocks.editor!.cellLockAction!.onToggle());
  mocks.generate.mockImplementationOnce((_variables, callbacks) => callbacks.onSuccess({
    slots: [
      { id: 1, employeeId: 1, scheduleId: 1, dayOfMonth: 1, slotNo: 1, fromTime: "09:00", toTime: "11:00", status: 1 },
      { id: 2, employeeId: null, scheduleId: 1, dayOfMonth: 1, slotNo: 1, fromTime: "11:00", toTime: "12:00", status: 0 },
    ],
  }));
  fireEvent.click(screen.getByRole("button", { name: "Generate" }));
  await waitFor(() => expect(mocks.editor!.manualColumns).toEqual([
    expect.objectContaining({ cells: { "1": "11:00 - 12:00" } }),
  ]));
  expect(mocks.generate.mock.calls[0][0].payload).toMatchObject({
    expectedLockedCells: [],
    fixedCells: [
      { employeeId: 1, dayOfMonth: 1, intervals: [{ fromTime: "09:00", toTime: "11:00" }] },
      { employeeId: 1, dayOfMonth: 2, intervals: [] },
    ],
  });
  expect(mocks.editor!.cellMap["1:1"]).toBe("09:00 - 11:00");
  expect(mocks.editor!.cellMap["1:2"] ?? "-").toBe("-");
  expect(mocks.save).not.toHaveBeenCalled();
});

test("preview discards output if assignments or locks change before it returns", async () => {
  const view = render(<ContainerGraphEditPage />);
  act(() => mocks.editor!.onCellChange(1, 1, "09:00 - 11:00"));
  act(() => mocks.editor!.onSelectedCellKeysChange(["1:1"]));
  act(() => mocks.editor!.cellLockAction!.onToggle());
  let finish: ((result: { slots: GraphSlot[] }) => void) | undefined;
  mocks.generate.mockImplementationOnce((_variables, callbacks) => { finish = callbacks.onSuccess; });
  fireEvent.click(screen.getByRole("button", { name: "Generate" }));
  await waitFor(() => expect(finish).toBeDefined());

  mocks.graphs = mocks.graphs.map(item => item.id === 1 ? { ...item, lockedCells: [{ employeeId: 1, dayOfMonth: 7 }] } : item);
  act(() => mocks.editor!.onCellChange(1, 3, "08:00 - 09:00"));
  view.rerender(<ContainerGraphEditPage />);
  await act(async () => finish!({ slots: preview() }));
  expect(mocks.editor!.submitError).toBe("Cell locks or assignments changed. Refresh and generate again.");
  expect(mocks.editor!.cellMap["1:1"]).toBe("09:00 - 11:00");
  expect(mocks.editor!.cellMap["1:3"]).toBe("08:00 - 09:00");
  expect(mocks.editor!.manualColumns).toEqual([]);
});
