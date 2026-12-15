import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { queryKeys } from "@shared/api/queryKeys";
import { setLanguage, t } from "@shared/i18n";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { EmployeeSchedule } from "@entities/employee-schedule";
import type { ShiftSwap, ShiftSwapEmployee } from "@entities/shift-swaps";
import { EmployeeSwapPage } from "./EmployeeSwapPage";
import { SwapOfferDetailsDialog } from "./SwapOfferDetailsDialog";
import styles from "./EmployeeSwapPage.module.css";
import { BrowserRouter } from "react-router-dom";

const mocks = vi.hoisted(() => ({
  schedulesQuery: vi.fn(),
  swapsQuery: vi.fn(),
  employeesQuery: vi.fn(),
  createMutate: vi.fn(),
  preview: vi.fn(),
  acceptMutate: vi.fn(),
  rejectMutate: vi.fn(),
  claimMutate: vi.fn(),
  cancelMutate: vi.fn(),
  setPinMutate: vi.fn(),
  approvalsQuery: vi.fn(),
  cancelApprovalMutation: vi.fn(),
  cancelApproval: vi.fn(),
  initialPinnedSwapIds: [] as number[],
  mutationState: {
    createPending: false,
    acceptPending: false,
    cancelPending: false,
  },
}));

vi.mock("@app/providers/AuthProvider", () => ({
  useAuth: () => ({
    session: {
      employeeId: 12,
      displayName: "Owner Worker",
      userName: "owner",
    },
  }),
}));

vi.mock("@entities/employee-schedule", () => ({
  useEmployeeScheduleListQuery: () => mocks.schedulesQuery(),
}));

vi.mock("@entities/shift-swap-approvals", async importOriginal => ({
  ...await importOriginal<typeof import("@entities/shift-swap-approvals")>(),
  useEmployeeContractApprovalsQuery: () => mocks.approvalsQuery(),
  useCreateContractClaimMutation: () => ({ mutate: mocks.claimMutate, isPending: false }),
  useCancelContractApprovalMutation: () => mocks.cancelApprovalMutation(),
}));

vi.mock("@entities/employee-ui-state", async () => {
  const { useState } = await import("react");
  let updatePinnedIds: ((updater: (current: number[]) => number[]) => void) | null = null;

  return {
    useEmployeeUiStateQuery: () => {
      const [pinnedSwapIds, setPinnedSwapIds] = useState<number[]>(() => mocks.initialPinnedSwapIds);
      updatePinnedIds = updater => setPinnedSwapIds(updater);
      return {
        data: { scheduleColumnOrders: {}, readNotificationIds: [], pinnedSwapIds },
        error: null,
      };
    },
    useSetEmployeeSwapPinMutation: () => ({
      mutate: ({ swapId, pinned }: { swapId: number; pinned: boolean }) => {
        mocks.setPinMutate({ swapId, pinned });
        updatePinnedIds?.(current => pinned
          ? [swapId, ...current.filter(id => id !== swapId)]
          : current.filter(id => id !== swapId));
      },
      isPending: false,
    }),
  };
});

vi.mock("@entities/shift-swaps", async importOriginal => ({
  ...(await importOriginal<typeof import("@entities/shift-swaps")>()),
  useShiftSwapPreviewQuery: (payload: unknown) => {
    const preview = mocks.preview(payload);
    return { ...preview, refetchWithSignal: async () => preview.data };
  },
  useShiftSwapReturnCandidatesQuery: () => ({ data: { items: [], hasMore: false }, isFetching: false }),
  useEmployeeShiftSwapsQuery: () => mocks.swapsQuery(),
  useEmployeeShiftSwapEmployeesQuery: () => mocks.employeesQuery(),
  useCreateEmployeeShiftSwapMutation: () => ({
    mutate: mocks.createMutate,
    isPending: mocks.mutationState.createPending,
    error: null,
  }),
  useAcceptEmployeeShiftSwapMutation: () => ({
    mutate: mocks.acceptMutate,
    isPending: mocks.mutationState.acceptPending,
    error: null,
  }),
  useRejectEmployeeShiftSwapMutation: () => ({ mutate: mocks.rejectMutate, isPending: false }),
  useCancelEmployeeShiftSwapMutation: () => ({
    mutate: mocks.cancelMutate,
    isPending: mocks.mutationState.cancelPending,
    error: null,
  }),
}));

const schedules: EmployeeSchedule[] = [
  {
    id: 10,
    containerId: 2,
    containerName: "Main Container",
    shopId: 4,
    shopName: "Central Shop",
    name: "May Schedule",
    year: 2026,
    month: 5,
    publicationStatus: "public",
    employees: [
      {
        id: 1,
        employeeId: 12,
        firstName: "Owner",
        lastName: "Worker",
        displayName: "Owner Worker",
        minHoursMonth: 80,
        displayOrder: 1,
      },
      {
        id: 2,
        employeeId: 7,
        firstName: "Target",
        lastName: "Worker",
        displayName: "Target Worker",
        minHoursMonth: 80,
        displayOrder: 2,
      },
    ],
    slots: [
      { id: 100, dayOfMonth: 1, slotNo: 1, employeeId: 12, fromTime: "08:00", toTime: "16:00", status: "ASSIGNED" },
      { id: 101, dayOfMonth: 2, slotNo: 1, employeeId: 7, fromTime: "09:00", toTime: "13:00", status: "ASSIGNED" },
    ],
  },
];

const targetEmployees: ShiftSwapEmployee[] = [
  {
    id: 7,
    firstName: "Target",
    lastName: "Worker",
    displayName: "Target Worker",
  },
  {
    id: 12,
    firstName: "Owner",
    lastName: "Worker",
    displayName: "Owner Worker",
  },
];

function createSwap(overrides: Partial<ShiftSwap> = {}): ShiftSwap {
  return {
    id: 5,
    scheduleId: 10,
    scheduleSlotId: 100,
    scheduleName: "May Schedule",
    containerName: "Main Container",
    shopName: "Central Shop",
    year: 2026,
    month: 5,
    dayOfMonth: 1,
    fromTime: "08:00",
    toTime: "16:00",
    fromEmployeeId: 7,
    fromEmployeeName: "Owner Worker",
    targetEmployeeId: null,
    targetEmployeeName: null,
    acceptedByEmployeeId: null,
    acceptedByEmployeeName: null,
    visibility: "public",
    status: "open",
    createdAtUtc: "2026-05-01T08:00:00.000Z",
    acceptedAtUtc: null,
    shiftHours: 8,
    currentEmployeeHoursBefore: 0,
    currentEmployeeHoursAfter: 8,
    currentEmployeeWorkDaysBefore: 0,
    currentEmployeeWorkDaysAfter: 1,
    currentEmployeeFreeDaysBefore: 31,
    currentEmployeeFreeDaysAfter: 30,
    fromEmployeeHoursBefore: 8,
    fromEmployeeHoursAfter: 0,
    isManagerCreated: false,
    manualColumnId: null,
    manualColumnName: null,
    isCreatedByCurrentEmployee: false,
    isScheduleLocked: false,
    canAccept: true,
    canAcceptFull: true,
    allowPartialAcceptance: false,
    eligibleClaimWindows: [],
    canCancel: false,
    ...overrides,
  };
}

let queryClient: QueryClient;
function renderPage() {
  return render(<QueryClientProvider client={queryClient}><BrowserRouter><EmployeeSwapPage /></BrowserRouter></QueryClientProvider>);
}

beforeEach(() => {
  window.history.replaceState({}, "", "/swap");
  setLanguage("en");
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  // jsdom does not implement the browser's modal dialog methods.
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: { configurable: true, value(this: HTMLDialogElement) { this.open = true; } },
    close: { configurable: true, value(this: HTMLDialogElement) { this.open = false; } },
  });
  vi.spyOn(window, "scrollTo").mockClear().mockImplementation(() => {});
  window.localStorage.clear();
  mocks.schedulesQuery.mockReset();
  mocks.swapsQuery.mockReset();
  mocks.employeesQuery.mockReset();
  mocks.createMutate.mockReset();
  mocks.approvalsQuery.mockReset().mockReturnValue({ data: [], error: null });
  mocks.cancelApproval.mockReset();
  mocks.cancelApprovalMutation.mockReset().mockReturnValue({ mutate: mocks.cancelApproval, isPending: false, error: null });
  mocks.preview.mockImplementation((payload: { fromTime: string; toTime: string; targetEmployeeId?: number; scheduleSlotId: number } | null) => ({
    data: payload ? { requestKind: "give", targetEmployeeId: payload.targetEmployeeId, targetEmployeeName: payload.targetEmployeeId ? "Target Worker" : "Everyone",
      source: { slotId: payload.scheduleSlotId, scheduleId: 10, scheduleName: "May Schedule", shopName: "Central Shop", year: 2026, month: 5, dayOfMonth: 1,
        fromTime: payload.fromTime, toTime: payload.toTime, durationMinutes: 450 }, projectedMonths: [], isValid: true } : undefined,
    isFetching: false, error: null,
  }));
  mocks.acceptMutate.mockReset();
  mocks.rejectMutate.mockReset();
  mocks.cancelMutate.mockReset();
  mocks.setPinMutate.mockReset();
  mocks.initialPinnedSwapIds = [];
  mocks.mutationState.createPending = false;
  mocks.mutationState.acceptPending = false;
  mocks.mutationState.cancelPending = false;

  mocks.schedulesQuery.mockReturnValue({ data: schedules, isLoading: false, error: null });
  mocks.swapsQuery.mockReturnValue({ data: [], isLoading: false, error: null });
  mocks.employeesQuery.mockReturnValue({ data: targetEmployees, isLoading: false, error: null });
});

const privateRejectionOffer = {
  visibility: "private" as const, canReject: true, targetEmployeeId: 12, fromEmployeeId: 7,
};

describe("EmployeeSwapPage", () => {
  test.each([
    { visibility: "public" as const }, { isCreatedByCurrentEmployee: true }, { isManagerCreated: true }, { canReject: false },
  ])("does not offer rejection with %j", async overrides => {
    mocks.swapsQuery.mockReturnValue({ data: [createSwap({ ...privateRejectionOffer, ...overrides })], error: null });
    renderPage();
    await userEvent.click(screen.getByRole("button", { name: "View offer details for May Schedule" }));
    expect(screen.queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
  });

  test("confirms one rejection, keeps the result after refresh, and restores focus", async () => {
    const user = userEvent.setup();
    const swap = createSwap({ ...privateRejectionOffer, canAccept: false, isScheduleLocked: true });
    mocks.swapsQuery.mockReturnValue({ data: [swap], error: null });
    const view = renderPage();
    await user.click(screen.getByRole("button", { name: "View offer details for May Schedule" }));
    expect(screen.queryByRole("button", { name: "Accept shift" })).not.toBeInTheDocument();
    const reject = screen.getByRole("button", { name: "Reject" });
    await user.click(reject);
    let dialog = screen.getByRole("dialog", { name: "Reject this offer?" });
    expect(within(dialog).getByText(/May Schedule.*Central Shop/)).toBeVisible();
    expect(within(dialog).getByRole("button", { name: "Back" })).toHaveFocus();
    expect(mocks.rejectMutate).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole("button", { name: "Back" }));
    expect(reject).toHaveFocus();
    expect(mocks.rejectMutate).not.toHaveBeenCalled();

    await user.click(reject);
    dialog = screen.getByRole("dialog", { name: "Reject this offer?" });
    await user.dblClick(within(dialog).getByRole("button", { name: "Reject" }));
    expect(mocks.rejectMutate).toHaveBeenCalledExactlyOnceWith(swap.id, expect.any(Object));
    mocks.swapsQuery.mockReturnValue({ data: [], error: null });
    act(() => mocks.rejectMutate.mock.calls[0][1].onSuccess(swap));
    view.rerender(<QueryClientProvider client={queryClient}><BrowserRouter><EmployeeSwapPage /></BrowserRouter></QueryClientProvider>);
    const result = screen.getByRole("dialog", { name: "Offer rejected" });
    expect(within(result).getByText("The sender has been notified.")).toBeVisible();
    expect(within(result).getByText("Your schedule stays the same.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "View offer details for May Schedule" })).not.toBeInTheDocument();
    await user.click(within(result).getByRole("button", { name: "Done" }));
    expect(result).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create offer" })).toHaveFocus();
    await user.click(screen.getByRole("button", { name: "Swap history" }));
    expect(screen.getByText("Accepted, cancelled and rejected swaps will appear here.")).toBeVisible();
  });

  test("shows a rejection failure and leaves the offer available", async () => {
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({ data: [createSwap(privateRejectionOffer)], error: null });
    renderPage();
    await user.click(screen.getByRole("button", { name: "View offer details for May Schedule" }));
    expect(screen.getByRole("button", { name: "Accept shift" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Reject" }));
    await user.click(within(screen.getByRole("dialog", { name: "Reject this offer?" })).getByRole("button", { name: "Reject" }));
    act(() => mocks.rejectMutate.mock.calls[0][1].onError(new Error("Rejection failed")));
    expect(within(screen.getByRole("dialog", { name: "Offer details" })).getByText("Rejection failed")).toBeVisible();
    expect(screen.queryByRole("dialog", { name: "Offer rejected" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reject" })).toBeEnabled();
  });

  test("does not submit when the offer disappears during rejection confirmation", async () => {
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({ data: [createSwap(privateRejectionOffer)], error: null });
    const view = renderPage();
    await user.click(screen.getByRole("button", { name: "View offer details for May Schedule" }));
    await user.click(screen.getByRole("button", { name: "Reject" }));
    const dialog = within(screen.getByRole("dialog", { name: "Reject this offer?" }));
    mocks.swapsQuery.mockReturnValue({ data: [], error: null });
    view.rerender(<QueryClientProvider client={queryClient}><BrowserRouter><EmployeeSwapPage /></BrowserRouter></QueryClientProvider>);
    expect(dialog.getByRole("button", { name: "Reject" })).toBeDisabled();
    expect(dialog.getByText("This offer is no longer available. The swap list has been refreshed.")).toBeVisible();
    await user.click(dialog.getByRole("button", { name: "Back" }));
    expect(mocks.rejectMutate).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog", { name: "Offer details" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create offer" })).toHaveFocus();
  });

  test("opens rejected sender history from its link with no transition actions", async () => {
    window.history.replaceState({}, "", "/swap?swapId=5");
    mocks.swapsQuery.mockReturnValue({ data: [createSwap({
      id: 5, status: "rejected", visibility: "private", isCreatedByCurrentEmployee: true,
      targetEmployeeName: "Target Worker", rejectedAtUtc: "2026-05-10T10:00:00Z",
    })], error: null });
    renderPage();
    const card = await screen.findByRole("button", { name: "View offer details for May Schedule" });
    expect(card).toHaveTextContent("Rejected");
    await userEvent.click(card);
    const dialog = within(screen.getByRole("dialog", { name: "Offer details" }));
    expect(dialog.getByText("Rejected by")).toBeVisible();
    expect(dialog.getByText("Rejected at")).toBeVisible();
    expect(dialog.queryByRole("button", { name: /Accept shift|Cancel offer|Reject/ })).not.toBeInTheDocument();
  });

  test.each([false, true].flatMap(isManagerCreated => [false, true].flatMap(canAccept =>
    (["public", "private"] as const).map(visibility => ({ isManagerCreated, canAccept, visibility }))))) (
  "shows Partial after $visibility and eligibility for manager=$isManagerCreated, canAccept=$canAccept", ({ isManagerCreated, canAccept, visibility }) => {
    mocks.initialPinnedSwapIds = [5];
    mocks.swapsQuery.mockReturnValue({ data: [createSwap({
      requestKind: "give", allowPartialAcceptance: true, isManagerCreated, canAccept, visibility,
      manualColumnId: isManagerCreated ? 3 : null,
    })], error: null });
    renderPage();
    const card = screen.getByRole("button", { name: "View offer details for May Schedule" }).closest("article")!;
    const badges = card.querySelector(`.${styles.offerBadges}`)!;
    expect(Array.from(badges.children, badge => badge.textContent)).toEqual([
      visibility === "private" ? "Private" : "Public", canAccept ? "Can" : "Can’t", "Partial",
    ]);
    expect(within(card).getByText("Partial").parentElement).toHaveClass(styles.badge, styles.badgePartial);
    expect(card).toHaveClass(styles.offerCardPinned);
    expect(within(card).getByRole("button", { name: "Unpin May Schedule swap" })).toHaveAttribute("aria-pressed", "true");
  });

  test.each([
    { allowPartialAcceptance: false, requestKind: "give" as const },
    { allowPartialAcceptance: undefined, requestKind: undefined },
    { allowPartialAcceptance: true, requestKind: "exchange" as const },
  ])("hides Partial without explicit supported configuration: %j", configuration => {
    mocks.swapsQuery.mockReturnValue({ data: [createSwap({
      ...configuration, fromTime: "10:00", toTime: "12:00",
      eligibleClaimWindows: [{ fromTime: "10:30", toTime: "11:30" }],
    })], error: null });
    renderPage();
    expect(screen.queryByText("Partial")).not.toBeInTheDocument();
    expect(screen.getByText("Public")).toBeInTheDocument();
    expect(within(screen.getByRole("button", { name: "View offer details for May Schedule" })).getByText("Can")).toBeInTheDocument();
  });

  test("keeps Partial visible on a locked own offer", () => {
    mocks.swapsQuery.mockReturnValue({ data: [createSwap({
      allowPartialAcceptance: true, isCreatedByCurrentEmployee: true, isScheduleLocked: true, canAccept: false,
    })], error: null });
    renderPage();
    expect(screen.getByText("Partial")).toBeInTheDocument();
    expect(screen.getByText("My offer")).toBeInTheDocument();
    expect(screen.getByText("Locked")).toBeInTheDocument();
  });

  test.each([
    ["en", "Partial"], ["pl", "Częściowo"], ["uk", "Частково"],
  ] as const)("localizes Partial in %s", (language, label) => {
    setLanguage(language);
    mocks.swapsQuery.mockReturnValue({ data: [createSwap({ allowPartialAcceptance: true })], error: null });
    renderPage();
    expect(screen.getByText(label)).toBeInTheDocument();
  });

  test("query navigation clears obstructing filters, scrolls the app list and cancels old highlights", async () => {
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({ data: [createSwap({ id: 5 }), createSwap({ id: 6, year: 2000, scheduleName: "Other schedule" })], error: null });
    renderPage();
    await user.type(screen.getByRole("searchbox"), "no match");
    expect(screen.queryByRole("button", { name: "View offer details for Other schedule" })).not.toBeInTheDocument();
    const list = screen.getByRole("region", { name: "Swap offers" });
    list.style.overflowY = "auto";
    Object.defineProperties(list, { scrollHeight: { configurable: true, value: 1000 }, clientHeight: { configurable: true, value: 100 } });
    act(() => { window.history.pushState({}, "", "/swap?swapId=6"); window.dispatchEvent(new PopStateEvent("popstate")); });
    const target = await screen.findByRole("button", { name: "View offer details for Other schedule" });
    await waitFor(() => expect(target).toHaveFocus());
    expect(target.closest("article")).toHaveClass(styles.deepLinkedOffer);
    expect(within(list).getByRole("heading", { name: "Past shift offers" })).toBeVisible();
    expect(screen.getByRole("searchbox")).toHaveValue("");
    expect(list.scrollTop).toBeGreaterThanOrEqual(0);
    expect(window.scrollTo).not.toHaveBeenCalled();
    act(() => { window.history.pushState({}, "", "/swap?swapId=5"); window.dispatchEvent(new PopStateEvent("popstate")); });
    await waitFor(() => expect(screen.getByRole("button", { name: "View offer details for May Schedule" })).toHaveFocus());
    expect(target.closest("article")).not.toHaveClass(styles.deepLinkedOffer);
  });

  test.each(["open", "accepted"] as const)("deep link focuses the authorized %s card", async status => {
    window.history.replaceState({}, "", "/swap?swapId=5");
    mocks.swapsQuery.mockReturnValue({ data: [createSwap({ status })], error: null });
    renderPage();
    const button = await screen.findByRole("button", { name: "View offer details for May Schedule" });
    await waitFor(() => expect(button).toHaveFocus());
    expect(button.closest("article")).toHaveClass(styles.deepLinkedOffer);
    expect(screen.queryByRole("dialog", { name: "Offer details" })).not.toBeInTheDocument();
    if (status === "accepted") expect(screen.getByRole("dialog", { name: "Recent swap activity" })).toBeVisible();
  });

  test.each(["?swapId=999", "?swapId=-1"])("deep link safely reports %s", async query => {
    window.history.replaceState({}, "", `/swap${query}`);
    mocks.swapsQuery.mockReturnValue({ data: [], isLoading: false, error: null });
    renderPage();
    expect(screen.getByText(query.includes("999") ? "This swap is unavailable or you do not have access." : "This swap link is invalid.")).toBeVisible();
  });

  test("does not report missing data while loading or on API error", () => {
    window.history.replaceState({}, "", "/swap?swapId=5");
    mocks.swapsQuery.mockReturnValue({ isLoading: true, error: null });
    const page = renderPage();
    expect(screen.queryByText("This swap is unavailable or you do not have access.")).not.toBeInTheDocument();
    mocks.swapsQuery.mockReturnValue({ isLoading: false, error: new Error("API unavailable") });
    page.rerender(<QueryClientProvider client={queryClient}><BrowserRouter><EmployeeSwapPage /></BrowserRouter></QueryClientProvider>);
    expect(screen.queryByText("This swap is unavailable or you do not have access.")).not.toBeInTheDocument();
    expect(screen.getByText("API unavailable")).toBeVisible();
  });

  test.each([false, true])("copies the canonical link independently; clipboard failure: %s", async fails => {
    const user = userEvent.setup();
    const clipboard = vi.spyOn(navigator.clipboard, "writeText");
    clipboard.mockClear();
    if (fails) clipboard.mockRejectedValue(new Error("Unavailable"));
    else clipboard.mockResolvedValue(undefined);
    const share = vi.fn();
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    mocks.swapsQuery.mockReturnValue({ data: [createSwap()], error: null });
    renderPage();
    await user.click(screen.getByRole("button", { name: "Copy swap link for May Schedule" }));
    expect(clipboard).toHaveBeenCalledExactlyOnceWith(`${window.location.origin}/swap?swapId=5`);
    expect(share).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog", { name: "Offer details" })).not.toBeInTheDocument();
    expect(mocks.setPinMutate).not.toHaveBeenCalled();
    expect(screen.getByRole("status")).toHaveTextContent(fails ? "Could not copy this link" : "Link copied");
  });
  test.each(["open", "accepted"] as const)("marks only manager manual offers in %s cards", async status => {
    const user = userEvent.setup();
    mocks.initialPinnedSwapIds = [4];
    mocks.swapsQuery.mockReturnValue({ data: [
      createSwap({ id: 1, status, isManagerCreated: true, manualColumnId: 3 }),
      createSwap({ id: 2, status, isManagerCreated: true }),
      createSwap({ id: 3, status }),
      createSwap({ id: 4, status }),
      createSwap({ id: 5, status, isManagerCreated: true, manualColumnId: 0 }),
    ], error: null });
    renderPage();
    if (status !== "open") await user.click(screen.getByRole("button", { name: "Swap history" }));
    expect(screen.getAllByRole("img", { name: "Manager-posted shift" })).toHaveLength(1);
    const indicator = screen.getByRole("img", { name: "Manager-posted shift" });
    expect(indicator).toHaveTextContent("🔥");
    const card = indicator.closest("article")!;
    await user.click(within(card).getByRole("button", { name: "Pin May Schedule swap" }));
    expect(mocks.setPinMutate).toHaveBeenCalledWith({ swapId: 1, pinned: true });
    await user.click(within(card).getByRole("button", { name: "View offer details for May Schedule" }));
    expect(screen.getByRole("dialog", { name: "Offer details" })).toBeVisible();
    await user.click(within(screen.getByRole("dialog", { name: "Offer details" })).getByRole("button", { name: "Close" }));
    if (status !== "open") await user.click(within(screen.getByRole("dialog", { name: "Recent swap activity" })).getByRole("button", { name: "Close" }));
  });

  test("unequal Exchange confirmation preserves both participants, graphs and exact times", async () => {
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({ data: [createSwap({ requestKind: "exchange", visibility: "private", targetEmployeeId: 12,
      targetEmployeeName: "Target Worker", fromTime: "09:17", toTime: "13:43", shiftHours: 4.43,
      returnScheduleId: 20, returnScheduleSlotId: 200, returnScheduleName: "June Return", returnShopName: "Second Shop",
      returnYear: 2026, returnMonth: 6, returnDayOfMonth: 3, returnFromTime: "10:00", returnToTime: "16:00", returnShiftHours: 6 })], error: null });
    renderPage();
    await user.click(screen.getByRole("button", { name: "View offer details for May Schedule" }));
    const details = screen.getByRole("dialog", { name: "Offer details" });
    expect(details).toHaveTextContent("Owner Worker");
    expect(details).toHaveTextContent("09:17 – 13:43"); expect(details).toHaveTextContent("10:00 – 16:00");
    await user.click(within(details).getByRole("button", { name: "Accept shift" }));
    const confirmation = screen.getByRole("dialog", { name: "Accept this shift?" });
    for (const text of ["May Schedule", "June Return", "09:17–13:43", "10:00–16:00", "Owner Worker"]) expect(confirmation).toHaveTextContent(text);
    expect(mocks.acceptMutate).not.toHaveBeenCalled();
    await user.dblClick(within(confirmation).getByRole("button", { name: "Accept shift" }));
    expect(mocks.acceptMutate).toHaveBeenCalledTimes(1);
  });

  test("creates a private custom-period offer from one of the current employee shifts", async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "Create offer" }));
    await user.click(screen.getByRole("button", { name: /May Schedule/i }));

    const dialog = screen.getByRole("dialog", { name: "Create a swap offer" });
    await user.click(within(dialog).getByRole("radio", { name: /08:00.*16:00/i }));
    await user.click(within(dialog).getByRole("button", { name: "Custom period" }));
    await user.click(within(dialog).getByRole("button", { name: "Increase From" }));
    await user.click(within(dialog).getByRole("button", { name: "Decrease To" }));
    await user.click(within(dialog).getByRole("button", { name: "Confirm shift" }));

    await user.click(screen.getByRole("button", { name: "Continue" }));
    await user.click(screen.getByRole("button", { name: "Specific employee" }));
    expect(screen.getByRole("button", { name: /Target Worker/i })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: /Target Worker/i }));
    await user.click(screen.getByRole("button", { name: "Save selection" }));
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await user.click(screen.getByRole("button", { name: "Send request" }));

    expect(mocks.createMutate).toHaveBeenCalledWith(
      {
        requestKind: "give",
        allowPartialAcceptance: false,
        scheduleId: 10,
        scheduleSlotId: 100,
        fromTime: "08:15",
        toTime: "15:45",
        targetEmployeeId: 7,
      },
      expect.objectContaining({
        onSuccess: expect.any(Function),
        onError: expect.any(Function),
      }),
    );
  });

  test("creates an offer from the selected fragment after a shift was split", async () => {
    const user = userEvent.setup();
    mocks.schedulesQuery.mockReturnValue({
      data: [{
        ...schedules[0],
        slots: [
          { id: 110, dayOfMonth: 1, slotNo: 1, employeeId: 12, fromTime: "09:00", toTime: "10:00", status: "ASSIGNED" },
          { id: 111, dayOfMonth: 1, slotNo: 2, employeeId: 12, fromTime: "11:00", toTime: "15:00", status: "ASSIGNED" },
        ],
      }],
      isLoading: false,
      error: null,
    });
    renderPage();

    await user.click(screen.getByRole("button", { name: "Create offer" }));
    await user.click(screen.getByRole("button", { name: /May Schedule/i }));
    const dialog = screen.getByRole("dialog", { name: "Create a swap offer" });
    await user.click(within(dialog).getByRole("radio", { name: /11:00.*15:00/i }));
    await user.click(within(dialog).getByRole("button", { name: "Custom period" }));
    await user.click(within(dialog).getByRole("button", { name: "Increase From" }));
    await user.click(within(dialog).getByRole("button", { name: "Decrease To" }));
    await user.click(within(dialog).getByRole("button", { name: "Confirm shift" }));
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await user.click(screen.getByRole("button", { name: "Send request" }));

    expect(mocks.createMutate).toHaveBeenCalledWith(
      {
        requestKind: "give",
        allowPartialAcceptance: false,
        scheduleId: 10,
        scheduleSlotId: 111,
        fromTime: "11:15",
        toTime: "14:45",
        targetEmployeeId: null,
      },
      expect.objectContaining({
        onSuccess: expect.any(Function),
        onError: expect.any(Function),
      }),
    );
  });

  test("keeps the offer action disabled until a shift is selected", async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "Create offer" }));

    expect(screen.getByRole("heading", { name: "Choose a schedule" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    expect(mocks.createMutate).not.toHaveBeenCalled();
  });

  test("filters open swap offers by employee names and schedule name", async () => {
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({
      data: [
        createSwap({
          id: 5,
          scheduleName: "Morning Core",
          fromEmployeeName: "Alicia Stone",
        }),
        createSwap({
          id: 6,
          scheduleName: "Night Support",
          fromEmployeeName: "Bohdan Reed",
          targetEmployeeName: "Marta Lane",
          visibility: "private",
        }),
      ],
      isLoading: false,
      error: null,
    });

    renderPage();

    const searchInput = screen.getByRole("searchbox", { name: "Search swaps by giver, receiver, date or schedule" });

    expect(screen.getByText("Morning Core")).toBeInTheDocument();
    expect(screen.getByText("Night Support")).toBeInTheDocument();

    await user.type(searchInput, "Marta");
    await waitFor(() => expect(screen.queryByText("Morning Core")).not.toBeInTheDocument());
    expect(screen.getByText("Night Support")).toBeInTheDocument();

    await user.clear(searchInput);
    await user.type(searchInput, "Alicia Stone");
    await waitFor(() => expect(screen.queryByText("Night Support")).not.toBeInTheDocument());
    expect(screen.getByText("Morning Core")).toBeInTheDocument();

    await user.clear(searchInput);
    await user.type(searchInput, "support");
    await waitFor(() => expect(screen.queryByText("Morning Core")).not.toBeInTheDocument());
    expect(screen.getByText("Night Support")).toBeInTheDocument();

    await user.clear(searchInput);
    await user.type(searchInput, "01/05/2026");
    await waitFor(() => expect(screen.getByText("Morning Core")).toBeInTheDocument());
    expect(screen.getByText("Night Support")).toBeInTheDocument();

    await user.clear(searchInput);
    await user.type(searchInput, "missing");
    await waitFor(() => expect(screen.queryByText("Night Support")).not.toBeInTheDocument());
    expect(screen.getByText('No open swap offers match "missing".')).toBeInTheDocument();
  });

  test("opens details without expanding the card and keeps pinning independent", async () => {
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({
      data: [
        createSwap({ id: 5, scheduleName: "Morning Core" }),
        createSwap({ id: 6, scheduleName: "Night Support" }),
      ],
      isLoading: false,
      error: null,
    });

    renderPage();

    const card = screen.getByText("Night Support").closest("article");
    expect(card).not.toBeNull();
    await user.click(within(card as HTMLElement).getByText("Night Support"));

    expect(card).not.toHaveAttribute("data-expanded");
    expect(screen.getByRole("dialog", { name: "Offer details" })).toBeInTheDocument();
    expect(card).toHaveAttribute("data-pinned", "false");
    expect(mocks.setPinMutate).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(card).not.toHaveAttribute("data-expanded");
    expect(screen.getByRole("button", { name: "View offer details for Night Support" })).toHaveFocus();

    await user.click(within(card as HTMLElement).getByRole("button", { name: "Pin Night Support swap" }));

    expect(card).toHaveClass(styles.offerCardPinned);
    expect(card).toHaveAttribute("data-pinned", "true");
    expect(mocks.setPinMutate).toHaveBeenLastCalledWith({ swapId: 6, pinned: true });

    await user.click(within(card as HTMLElement).getByText("Night Support"));
    expect(card).not.toHaveAttribute("data-expanded");
    expect(screen.getByRole("dialog", { name: "Offer details" })).toBeInTheDocument();
    expect(card).toHaveAttribute("data-pinned", "true");

    if (screen.queryByRole("dialog", { name: "Offer details" })) await user.click(screen.getByRole("button", { name: "Close" }));
    await user.click(within(card as HTMLElement).getByRole("button", { name: "Unpin Night Support swap" }));
    expect(screen.getByRole("dialog", { name: "Unpin swap?" })).toBeInTheDocument();
    expect(card).toHaveAttribute("data-pinned", "true");

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(card).toHaveAttribute("data-pinned", "true");

    if (screen.queryByRole("dialog", { name: "Offer details" })) await user.click(screen.getByRole("button", { name: "Close" }));
    await user.click(within(card as HTMLElement).getByRole("button", { name: "Unpin Night Support swap" }));
    await user.click(screen.getByRole("button", { name: "Unpin" }));
    expect(card).toHaveAttribute("data-pinned", "false");
    expect(mocks.setPinMutate).toHaveBeenLastCalledWith({ swapId: 6, pinned: false });
  });

  test("keeps long offer and history lists available in their dedicated panels", async () => {
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({
      data: [
        ...Array.from({ length: 5 }, (_, index) => createSwap({
          id: index + 1,
          scheduleName: `Open ${index + 1}`,
        })),
        ...Array.from({ length: 5 }, (_, index) => createSwap({
          id: index + 101,
          scheduleName: `History ${index + 1}`,
          status: "accepted",
        })),
      ],
      isLoading: false,
      error: null,
    });

    renderPage();

    const offersSection = screen.getByRole("heading", { name: "Open swaps" }).closest("section");
    await user.click(screen.getByRole("button", { name: "Swap history" }));
    const historySection = screen.getByRole("heading", { name: "Recent swap activity" }).closest("section");
    expect(offersSection?.querySelector(`.${styles.offerListScrollable}`)).not.toBeNull();
    expect(historySection?.querySelector(`.${styles.offerListScrollable}`)).not.toBeNull();
  });

  test("accepts open offers, cancels own offers, and disables locked offers", async () => {
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({
      data: [
        createSwap({ id: 5, canAccept: true, canCancel: false }),
        createSwap({
          id: 6,
          scheduleName: "Own offer",
          acceptanceUnavailableReason: "This is your own swap offer.",
          visibility: "private",
          targetEmployeeId: 7,
          targetEmployeeName: "Target Worker",
          isCreatedByCurrentEmployee: true,
          canAccept: false,
          canCancel: true,
        }),
        createSwap({
          id: 7,
          scheduleName: "Locked offer",
          isScheduleLocked: true,
          canAccept: false,
          canCancel: false,
        }),
        createSwap({
          id: 8,
          scheduleName: "Overlap offer",
          canAccept: false,
          canCancel: false,
          acceptanceUnavailableReason: "You already work during this time.",
          currentEmployeeHoursBefore: 8,
          currentEmployeeHoursAfter: 8,
          currentEmployeeWorkDaysBefore: 1,
          currentEmployeeWorkDaysAfter: 1,
          currentEmployeeFreeDaysBefore: 30,
          currentEmployeeFreeDaysAfter: 30,
        }),
      ],
      isLoading: false,
      error: null,
    });

    renderPage();

    const mayCard = screen.getByRole("button", { name: "Pin May Schedule swap" }).closest("article") as HTMLElement;
    await user.click(within(mayCard).getByText("May Schedule"));
    await user.click(screen.getByRole("button", { name: "Accept shift" }));
    expect(mocks.acceptMutate).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Accept shift" }));
    act(() => mocks.acceptMutate.mock.calls[0][1].onSuccess());
    const ownCard = screen.getByRole("button", { name: "Pin Own offer swap" }).closest("article") as HTMLElement;
    await user.click(within(ownCard).getByText("Own offer"));
    expect(within(ownCard).queryByRole("button", { name: "Accept shift" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel offer" }));
    act(() => mocks.cancelMutate.mock.calls[0][1].onSuccess());
    const lockedCard = screen.getByRole("button", { name: "Pin Locked offer swap" }).closest("article") as HTMLElement;
    await user.click(within(lockedCard).getByText("Locked offer"));
    expect(within(lockedCard).queryByRole("button", { name: "Accept shift" })).not.toBeInTheDocument();
    expect(within(screen.getByRole("dialog", { name: "Offer details" })).queryByRole("button", { name: "Accept shift" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close" }));
    const overlapCard = screen.getByRole("button", { name: "Pin Overlap offer swap" }).closest("article") as HTMLElement;
    await user.click(within(overlapCard).getByText("Overlap offer"));
    expect(within(overlapCard).queryByRole("button", { name: "Accept shift" })).not.toBeInTheDocument();

    expect(mocks.acceptMutate).toHaveBeenCalledWith({ id: 5 }, expect.objectContaining({
      onError: expect.any(Function),
    }));
    expect(mocks.cancelMutate).toHaveBeenCalledWith(6, expect.objectContaining({
      onError: expect.any(Function),
    }));
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.getByText("Schedule is locked while a manager is editing it.")).toBeInTheDocument();
    expect(screen.getByText("You already work during this time.")).toBeInTheDocument();
    expect(screen.getAllByText("Locked")).toHaveLength(1);
    expect(screen.getAllByText("Can")).toHaveLength(2);
    expect(screen.getAllByText("Can\u2019t")).toHaveLength(2);
    expect(screen.getByText("My offer")).toBeInTheDocument();
    expect(screen.getByText("This is your own swap offer.")).toBeInTheDocument();
    expect(screen.getByText("Private")).toBeInTheDocument();
  });
  test.each([
    ["public", {}],
    ["private", { visibility: "private", targetEmployeeId: 12 }],
    ["manager", { isManagerCreated: true, manualColumnName: "Manual counter" }],
    ["manager without column", { isManagerCreated: true, manualColumnName: null }],
  ] as [string, Partial<ShiftSwap>][])("confirms %s offer with full summary", async (_kind, overrides) => {
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({ data: [createSwap(overrides)], error: null });
    renderPage();
    await user.click(screen.getByText("May Schedule"));
    await user.click(screen.getByRole("button", { name: "Accept shift" }));
    const dialog = screen.getByRole("dialog", { name: "Accept this shift?" });
    expect(dialog.parentElement).toBe(document.body);
    const message = within(dialog).getByText(/Acceptance updates your schedule/);
    for (const detail of ["May Schedule", "Central Shop", "01.05.2026", "08:00–16:00", "8h",
      overrides.isManagerCreated ? overrides.manualColumnName || "Open shift" : "Owner Worker"]) {
      expect(message).toHaveTextContent(detail);
    }
    expect(mocks.acceptMutate).not.toHaveBeenCalled();
  });

  test.each(["Back", "Escape", "backdrop"])("%s closes acceptance without a request", async method => {
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({ data: [createSwap()], error: null });
    renderPage();
    await user.click(screen.getByText("May Schedule"));
    await user.click(screen.getByRole("button", { name: "Accept shift" }));
    if (method === "Back") await user.click(screen.getByRole("button", { name: "Back" }));
    if (method === "Escape") await user.keyboard("{Escape}");
    if (method === "backdrop") fireEvent.mouseDown(screen.getByRole("dialog", { name: "Accept this shift?" }));
    expect(screen.queryByRole("dialog", { name: "Accept this shift?" })).not.toBeInTheDocument();
    expect(mocks.acceptMutate).not.toHaveBeenCalled();
  });

  test("confirm submits once, disables controls and closes on success", async () => {
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({ data: [createSwap()], error: null });
    renderPage();
    await user.click(screen.getByText("May Schedule"));
    await user.click(screen.getByRole("button", { name: "Accept shift" }));
    await user.dblClick(screen.getByRole("button", { name: "Accept shift" }));
    expect(mocks.acceptMutate).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Accept shift" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Back" })).toBeDisabled();
    await user.keyboard("{Escape}");
    fireEvent.mouseDown(screen.getByRole("dialog", { name: "Accept this shift?" }));
    expect(screen.getByRole("dialog", { name: "Accept this shift?" })).toBeInTheDocument();
    act(() => mocks.acceptMutate.mock.calls[0][1].onSuccess());
    expect(screen.queryByRole("dialog", { name: "Accept this shift?" })).not.toBeInTheDocument();
    const result = screen.getByRole("dialog", { name: "Swap accepted successfully!" });
    expect(within(result).getByText("Completed")).toBeVisible();
    await user.click(within(result).getByRole("button", { name: "Done" }));
    expect(result).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "View offer details for May Schedule" })).toHaveFocus();
  });

  test("manager approval submission shows pending instead of a completed transfer", async () => {
    mocks.claimMutate.mockClear();
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({ data: [createSwap({ requiresManagerApproval: true, canRequestManagerApproval: true })], error: null });
    renderPage();
    await user.click(screen.getByRole("button", { name: "View offer details for May Schedule" }));
    await user.click(screen.getByRole("button", { name: "Request manager approval" }));
    const confirmation = screen.getByRole("dialog", { name: "Request manager approval?" });
    await user.click(within(confirmation).getByRole("button", { name: "Request manager approval" }));
    act(() => mocks.claimMutate.mock.calls[0][1].onSuccess());
    const result = screen.getByRole("dialog", { name: "Request sent for approval" });
    expect(within(result).getByText("Pending manager approval")).toBeVisible();
    expect(within(result).queryByText("Completed")).not.toBeInTheDocument();
    expect(mocks.acceptMutate).not.toHaveBeenCalled();
    await user.click(within(result).getByRole("button", { name: "Done" }));
    expect(result).not.toBeInTheDocument();
  });

  test("server error refreshes authoritative data and allows fresh confirmation", async () => {
    const user = userEvent.setup();
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    mocks.swapsQuery.mockReturnValue({ data: [createSwap()], error: null });
    renderPage();
    await user.click(screen.getByText("May Schedule"));
    await user.click(screen.getByRole("button", { name: "Accept shift" }));
    await user.click(screen.getByRole("button", { name: "Accept shift" }));
    act(() => mocks.acceptMutate.mock.calls[0][1].onError(new Error("Server conflict")));
    expect(screen.getByText("Server conflict")).toBeInTheDocument();
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.shiftSwaps.all });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.employeeSchedules.all });
    await user.click(screen.getByRole("button", { name: "View offer details for May Schedule" }));
    await user.click(screen.getByRole("button", { name: "Accept shift" }));
    await user.click(screen.getByRole("button", { name: "Accept shift" }));
    expect(mocks.acceptMutate).toHaveBeenCalledTimes(2);
  });

  test.each(["missing", "ineligible", "terminal"])("disables confirmation of a %s offer from the updated cache", async kind => {
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({ data: [createSwap()], error: null });
    const page = renderPage();
    await user.click(screen.getByText("May Schedule"));
    await user.click(screen.getByRole("button", { name: "Accept shift" }));
    mocks.swapsQuery.mockReturnValue({ data: kind === "missing" ? [] :
      [createSwap(kind === "ineligible" ? { canAccept: false } : { status: "accepted" })], error: null });
    page.rerender(<QueryClientProvider client={queryClient}><BrowserRouter><EmployeeSwapPage /></BrowserRouter></QueryClientProvider>);
    const confirmation = screen.getByRole("button", { name: "Accept shift" });
    expect(confirmation).toBeDisabled();
    await user.click(confirmation);
    expect(mocks.acceptMutate).not.toHaveBeenCalled();
    expect(screen.getByText("This offer is no longer available. The swap list has been refreshed.")).toBeInTheDocument();
  });

  test("localizes acceptance confirmation in Polish", async () => {
    setLanguage("pl");
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({ data: [createSwap()], error: null });
    renderPage();
    await user.click(screen.getByText("May Schedule"));
    await user.click(screen.getByRole("button", { name: t("Accept shift") }));
    expect(screen.getByRole("dialog", { name: t("Accept this shift?") })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: t("Accept shift") })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: t("Back") }));
    expect(mocks.acceptMutate).not.toHaveBeenCalled();
  });
  test.each(["creator", "recipient", "accepted recipient", "cancelled creator", "neutral"])("Exchange details preserve unequal durations and %s perspective", async viewpoint => {
    const user = userEvent.setup();
    const own = viewpoint.endsWith("creator");
    const incoming = viewpoint.endsWith("recipient");
    const historical = viewpoint.startsWith("accepted") || viewpoint.startsWith("cancelled");
    const sourceId = own ? 12 : 7, targetId = incoming ? 12 : 7;
    const differentMonth = viewpoint !== "recipient";
    const swap = createSwap({ requestKind: "exchange", fromEmployeeId: sourceId, fromEmployeeName: own ? "Owner Worker" : "Source Worker",
      targetEmployeeId: viewpoint === "neutral" ? 9 : targetId, targetEmployeeName: "Return Worker",
      visibility: "private", fromTime: "08:15", shiftHours: 7.75,
      returnScheduleId: 20, returnScheduleName: "Return Schedule", returnShopName: "North Store", returnYear: 2026, returnMonth: differentMonth ? 6 : 5,
      returnDayOfMonth: 3, returnFromTime: "10:00", returnToTime: "14:15", returnShiftHours: 4.25,
      isCreatedByCurrentEmployee: own, canCancel: viewpoint === "creator", canAccept: viewpoint === "recipient",
      ...(viewpoint === "cancelled creator" ? { status: "cancelled" } : {}),
      ...(viewpoint === "accepted recipient" ? {
        status: "accepted", acceptedByEmployeeId: 12, acceptedByEmployeeName: "Recorded Recipient",
        beforeSnapshot: { rows: [{ employeeId: 12, employeeName: "Recorded Recipient", kind: "employee", dayValues: {} }] },
        afterSnapshot: { rows: [{ employeeId: 12, employeeName: "Recorded Recipient", kind: "employee", dayValues: { 1: "08:15 - 16:00" } }] },
        returnBeforeSnapshot: { rows: [{ employeeId: 12, employeeName: "Recorded Recipient", kind: "employee", dayValues: { 3: "10:00 - 14:15" } }] },
        returnAfterSnapshot: { rows: [{ employeeId: 12, employeeName: "Recorded Recipient", kind: "employee", dayValues: {} }] },
      } : {}),
    });
    const returnSchedule: EmployeeSchedule = { ...schedules[0], id: 20, name: "Return Schedule", shopName: "North Store",
      month: swap.returnMonth!, slots: [{ id: 200, dayOfMonth: 3, slotNo: 1, employeeId: targetId,
        fromTime: "10:00", toTime: "14:15", status: "ASSIGNED" }] };
    swap.returnScheduleSlotId = 200;
    if (!differentMonth) swap.returnDayOfMonth = returnSchedule.slots[0].dayOfMonth = 1;
    mocks.schedulesQuery.mockReturnValue({ data: [
      { ...schedules[0], slots: [{ ...schedules[0].slots[0], employeeId: sourceId, fromTime: "08:15" }] },
      returnSchedule,
    ], error: null });
    mocks.swapsQuery.mockReturnValue({ data: [swap], error: null }); renderPage();
    if (historical) await user.click(screen.getByRole("button", { name: "Swap history" }));
    const launcher = screen.getByRole("button", { name: "View offer details for May Schedule" });
    expect(within(launcher).getByText("Swap shifts")).toBeInTheDocument();
    expect(within(launcher).queryByText("Return Schedule")).not.toBeInTheDocument();
    await user.click(launcher);
    const details = within(screen.getByRole("dialog", { name: "Offer details" }));
    const source = details.getByRole("region", { name: own ? "Your shift (you give)" : incoming ? "Employee shift (they give)" : "Offered shift" });
    const returned = details.getByRole("region", { name: incoming ? "Shift you receive" : "Recipient" });
    expect(source).toHaveTextContent(/Give.*08:15 – 16:00.*May Schedule.*Central Shop.*7\.75h.*Receive.*10:00 – 14:15.*Return Schedule.*North Store.*4\.25h/);
    expect(returned).toHaveTextContent(/Give.*10:00 – 14:15.*Receive.*08:15 – 16:00/);
    expect(source).toHaveTextContent("1 May 2026");
    expect(source).toHaveTextContent(differentMonth ? "3 Jun 2026" : "1 May 2026");
    expect(source).toHaveTextContent(own ? "Owner Worker" : "Source Worker");
    expect(returned).toHaveTextContent(viewpoint === "accepted recipient" ? "Recorded Recipient" : incoming ? "Owner Worker" : "Return Worker");
    expect(source.parentElement?.firstElementChild).toBe(incoming ? returned : source);
    expect(details.queryByRole("button", { name: "Accept shift" }) !== null).toBe(viewpoint === "recipient");
    expect(details.queryByRole("button", { name: "Cancel offer" }) !== null).toBe(viewpoint === "creator");
    if (own && !historical) {
      expect(details.getAllByText("1 May 2026")).toHaveLength(4);
      expect(details.getAllByText("3 Jun 2026")).toHaveLength(4);
      expect(details.getAllByLabelText("Before (current)").map(cell => cell.textContent)).toEqual(["08:15 – 16:00", "Day off", "Day off", "10:00 – 14:15"]);
      expect(details.getAllByLabelText("After acceptance").map(cell => cell.textContent)).toEqual(["Day off", "10:00 – 14:15", "08:15 – 16:00", "Day off"]);
      const scroller = details.getByRole("region", { name: "Review details" });
      expect(scroller.parentElement).toHaveAttribute("data-scroll-layout", "independent");
      expect(scroller).toHaveAttribute("tabindex", "0");
      expect(scroller).not.toContainElement(details.getByRole("button", { name: "Cancel offer" }));
    }
    if (viewpoint === "recipient") {
      const [recipientBefore, sourceBefore] = details.getAllByLabelText("Before (current)");
      const [recipientAfter, sourceAfter] = details.getAllByLabelText("After acceptance");
      expect(recipientBefore).toHaveTextContent(/10:00 – 14:15.*Return Schedule/);
      expect(recipientAfter).toHaveTextContent(/08:15 – 16:00.*May Schedule/);
      expect(sourceBefore).toHaveTextContent(/08:15 – 16:00.*May Schedule/);
      expect(sourceAfter).toHaveTextContent(/10:00 – 14:15.*Return Schedule/);
    }
    if (viewpoint === "accepted recipient") {
      expect(details.getAllByLabelText("Before").map(cell => cell.textContent)).toEqual(["Day off", "10:00 – 14:15", "Schedule unavailable", "Schedule unavailable"]);
      expect(details.getAllByLabelText("After").map(cell => cell.textContent)).toEqual(["08:15 – 16:00", "Day off", "Schedule unavailable", "Schedule unavailable"]);
    }
    if (swap.status === "cancelled") expect(details.getByText("Schedule unavailable")).toBeVisible();
    await user.click(details.getByRole("button", { name: "Close" })); expect(launcher).toHaveFocus();
    if (historical) expect(screen.getByRole("dialog", { name: "Recent swap activity" })).toBeInTheDocument();
  });

  test.each(["own", "public", "incoming", "accepted", "cancelled", "legacy"] as const)("Give details show the %s perspective and available schedule data", async scenario => {
    const incoming = scenario === "incoming";
    const accepted = scenario === "accepted" || scenario === "legacy";
    const open = !accepted && scenario !== "cancelled";
    const sourceId = incoming ? 7 : 12;
    const targetId = incoming ? 12 : 7;
    const swap = createSwap({
      fromEmployeeId: sourceId, fromEmployeeName: incoming ? "Source Worker" : "Owner Worker",
      targetEmployeeId: open && scenario !== "public" ? targetId : null,
      targetEmployeeName: open && scenario !== "public" ? "Target Worker" : null,
      visibility: open && scenario !== "public" ? "private" : "public",
      status: open ? "open" : accepted ? "accepted" : "cancelled",
      canAccept: incoming, canCancel: open && !incoming, allowPartialAcceptance: incoming,
      eligibleClaimWindows: [{ fromTime: "08:00", toTime: "16:00" }],
      ...(scenario === "accepted" ? {
        acceptedByEmployeeId: 7, acceptedByEmployeeName: "Actual Recipient", fromTime: "10:00", toTime: "12:00",
        beforeSnapshot: { rows: [
          { employeeId: 12, employeeName: "Owner Worker", kind: "employee", dayValues: { 1: "08:00 - 16:00" } },
          { employeeId: 7, employeeName: "Actual Recipient", kind: "employee", dayValues: {} },
        ] },
        afterSnapshot: { rows: [
          { employeeId: 12, employeeName: "Owner Worker", kind: "employee", dayValues: { 1: "08:00 - 10:00, 12:00 - 16:00" } },
          { employeeId: 7, employeeName: "Actual Recipient", kind: "employee", dayValues: { 1: "10:00 - 12:00" } },
        ] },
      } : {}),
    });
    const currentSchedule = { ...schedules[0],
      slots: [{ ...schedules[0].slots[0], employeeId: sourceId, ...(open ? {} : { fromTime: "18:00", toTime: "22:00" }) }] };
    const user = userEvent.setup();
    render(<QueryClientProvider client={queryClient}><SwapOfferDetailsDialog swap={swap} schedules={[currentSchedule]}
      currentEmployeeId={12} currentEmployeeName="Owner Worker" busy={false}
      onClose={vi.fn()} onAccept={vi.fn()} onCancel={vi.fn()} /></QueryClientProvider>);
    const details = within(screen.getByRole("dialog", { name: "Offer details" }));
    const source = details.getByRole("region", { name: incoming ? "Employee shift (they give)" : "Your shift (you give)" });
    const target = details.getByRole("region", { name: incoming ? "Shift you receive" : "Recipient" });
    const bounds = scenario === "accepted" ? "10:00 – 12:00" : "08:00 – 16:00";
    expect(source).toHaveTextContent("Give");
    expect(source).toHaveTextContent(bounds);
    expect(target).toHaveTextContent("Receive");
    expect(target).toHaveTextContent(bounds);
    expect(target).toHaveTextContent(incoming ? "Owner Worker" : scenario === "accepted" ? "Actual Recipient"
      : scenario === "legacy" ? "Not available" : scenario === "own" ? "Target Worker" : "Everyone");
    expect(details.queryByRole("button", { name: "Accept shift" }) !== null).toBe(incoming);
    expect(details.queryByRole("button", { name: "Cancel offer" }) !== null).toBe(open && !incoming);
    if (incoming) {
      await user.click(details.getByRole("button", { name: "Custom period" }));
      fireEvent.change(details.getByLabelText("From", { selector: "input" }), { target: { value: "10:00" } });
      fireEvent.change(details.getByLabelText("To", { selector: "input" }), { target: { value: "12:00" } });
      expect(target).toHaveTextContent(/Receive.*10:00 – 12:00.*May Schedule.*Central Shop.*2h/);
      expect(details.getAllByLabelText("Before (current)").map(cell => cell.textContent)).toEqual(["Day off", "08:00 – 16:00"]);
      expect(details.getAllByLabelText("After acceptance").map(cell => cell.textContent)).toEqual(["10:00 – 12:00", "08:00 – 10:0012:00 – 16:00"]);
    } else if (open) {
      expect(details.getAllByLabelText("Before (current)").map(cell => cell.textContent)).toEqual(["08:00 – 16:00", scenario === "own" ? "Day off" : "Schedule unavailable"]);
      expect(details.getAllByLabelText("After acceptance").map(cell => cell.textContent)).toEqual(["Day off", scenario === "own" ? "08:00 – 16:00" : "Schedule unavailable"]);
    } else {
      expect(details.queryByText(/18:00|22:00/)).not.toBeInTheDocument();
      expect(details.queryByLabelText("Before (current)")).not.toBeInTheDocument();
      if (scenario === "accepted") {
        expect(source).toHaveTextContent("2h");
        expect(details.getAllByLabelText("Before").map(cell => cell.textContent)).toEqual(["08:00 – 16:00", "Day off"]);
        expect(details.getAllByLabelText("After").map(cell => cell.textContent)).toEqual(["08:00 – 10:0012:00 – 16:00", "10:00 – 12:00"]);
      } else {
        expect(details.getAllByText("Schedule unavailable").length).toBeGreaterThan(0);
      }
    }
  });

  test.each(["cancel", "backdrop", "close"])("details %s restores focus and locks background without mutating", async method => {
    const user = userEvent.setup(); mocks.swapsQuery.mockReturnValue({ data: [createSwap()], error: null }); renderPage();
    const launcher = screen.getByRole("button", { name: "View offer details for May Schedule" });
    launcher.focus(); await user.keyboard("{Enter}");
    const dialog = screen.getByRole("dialog", { name: "Offer details" });
    expect(document.body.style.position).toBe("fixed");
    if (method === "cancel") fireEvent(dialog, new Event("cancel", { bubbles: true, cancelable: true }));
    else if (method === "backdrop") fireEvent.click(dialog);
    else await user.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog", { name: "Offer details" })).not.toBeInTheDocument();
    expect(document.body.style.position).not.toBe("fixed"); expect(launcher).toHaveFocus();
    expect(mocks.acceptMutate).not.toHaveBeenCalled(); expect(mocks.cancelMutate).not.toHaveBeenCalled();
  });

  test("cancel error stays in details and successful retry closes it", async () => {
    const user = userEvent.setup(); mocks.swapsQuery.mockReturnValue({ data: [createSwap({ isCreatedByCurrentEmployee: true, canAccept: false, canCancel: true })], error: null }); renderPage();
    await user.click(screen.getByRole("button", { name: "View offer details for May Schedule" }));
    await user.click(screen.getByRole("button", { name: "Cancel offer" }));
    act(() => mocks.cancelMutate.mock.calls[0][1].onError(new Error("Cancel failed")));
    expect(within(screen.getByRole("dialog", { name: "Offer details" })).getByText("Cancel failed")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel offer" }));
    act(() => mocks.cancelMutate.mock.calls[1][1].onSuccess());
    expect(screen.queryByRole("dialog", { name: "Offer details" })).not.toBeInTheDocument();
  });

  test.each(["missing", "locked", "accepted"])("details refreshes current %s offer and never accepts stale data", async change => {
    const user = userEvent.setup(); mocks.swapsQuery.mockReturnValue({ data: [createSwap()], error: null }); const page = renderPage();
    await user.click(screen.getByRole("button", { name: "View offer details for May Schedule" }));
    mocks.swapsQuery.mockReturnValue({ data: change === "missing" ? [] : [createSwap(change === "locked" ? { canAccept: false, isScheduleLocked: true } : { status: "accepted" })], error: null });
    page.rerender(<QueryClientProvider client={queryClient}><BrowserRouter><EmployeeSwapPage /></BrowserRouter></QueryClientProvider>);
    if (change === "missing") {
      expect(screen.queryByRole("dialog", { name: "Offer details" })).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Create offer" })).toHaveFocus();
    } else if (change === "locked") expect(screen.queryByRole("button", { name: "Accept shift" })).not.toBeInTheDocument();
    else {
      expect(screen.queryByRole("button", { name: "Accept shift" })).not.toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Close" }));
      expect(screen.getByRole("button", { name: "Create offer" })).toHaveFocus();
    }
    expect(mocks.acceptMutate).not.toHaveBeenCalled();
  });

  test.each([true, false])("legacy return duration only derives from valid bounds: %s", async valid => {
    const user = userEvent.setup(); mocks.swapsQuery.mockReturnValue({ data: [createSwap({ requestKind: "exchange", returnScheduleName: "Return", returnShiftHours: null,
      returnFromTime: valid ? "10:00" : null, returnToTime: "14:15" })], error: null }); renderPage();
    await user.click(screen.getByRole("button", { name: "View offer details for May Schedule" }));
    const recipient = within(screen.getByRole("region", { name: "Recipient" }));
    const transfer = recipient.getByText("Give", { exact: true }).parentElement;
    expect(transfer).toHaveTextContent("Return");
    expect(transfer).not.toHaveTextContent(/undefined|Central Shop/);
    if (valid) expect(transfer).toHaveTextContent(/10:00 – 14:15.*4\.25h/);
    else {
      expect(transfer).toHaveTextContent("Not available – 14:15");
      expect(transfer).not.toHaveTextContent(/\d+h/);
    }
  });

  test("History places swaps directly after the header when approvals are empty", async () => {
    mocks.swapsQuery.mockReturnValue({ data: [createSwap({ status: "accepted" })], error: null });
    renderPage();
    await userEvent.click(screen.getByRole("button", { name: "Swap history" }));
    const history = within(screen.getByRole("dialog", { name: "Recent swap activity" }));
    expect(history.queryByRole("region", { name: "My approval requests" })).not.toBeInTheDocument();
    const offers = history.getByRole("region", { name: "Swap history" });
    expect(offers.previousElementSibling).toContainElement(history.getByRole("heading"));
    expect(offers).toHaveTextContent("May Schedule");
  });

  test("History retains pending and reviewed approvals and cancellation without a heading", async () => {
    const shift = { scheduleName: "May Schedule", dayOfMonth: 8, month: 5, year: 2026, fromTime: "09:00", toTime: "15:00" };
    mocks.approvalsQuery.mockReturnValue({ data: [
      { ...shift, id: 8, kind: "claim", status: "pending" },
      { ...shift, id: 9, kind: "below_minimum_give", status: "rejected", failureReason: "Manager declined." },
    ] });
    renderPage();
    await userEvent.click(screen.getByRole("button", { name: "Swap history" }));
    const history = within(screen.getByRole("dialog", { name: "Recent swap activity" }));
    const requests = within(history.getByRole("region", { name: "My approval requests" }));
    expect(requests.queryByRole("heading")).not.toBeInTheDocument();
    expect(requests.getByText("Shift pickup approval")).toBeVisible();
    expect(requests.getByText("Monthly minimum exception")).toBeVisible();
    expect(requests.getByText("Pending")).toBeVisible();
    expect(requests.getByText("Rejected")).toBeVisible();
    expect(requests.getByText("Manager declined.")).toBeVisible();
    await userEvent.click(requests.getByRole("button", { name: "Cancel request" }));
    expect(mocks.cancelApproval).toHaveBeenCalledExactlyOnceWith(8, expect.anything());
  });

  test("History shows approval load and cancellation errors even with an empty list", async () => {
    mocks.approvalsQuery.mockReturnValue({ data: [], error: new Error("Could not retrieve approvals.") });
    mocks.cancelApprovalMutation.mockReturnValue({ error: new Error("Could not cancel this request.") });
    renderPage();
    await userEvent.click(screen.getByRole("button", { name: "Swap history" }));
    const history = within(screen.getByRole("dialog", { name: "Recent swap activity" }));
    expect(history.getByText("Could not retrieve approvals.")).toBeVisible();
    expect(history.getByText("Could not cancel this request.")).toBeVisible();
    expect(history.queryByRole("heading", { name: "My approval requests" })).not.toBeInTheDocument();
  });

  test("History locks independent root scrolling, preserves nested locks and restores focus and styles", async () => {
    const user = userEvent.setup();
    mocks.swapsQuery.mockReturnValue({ data: [createSwap({ status: "accepted", canAccept: false, canCancel: false })], error: null });
    const root = document.createElement("div"); root.id = "root"; root.style.overflowY = "auto"; root.scrollTop = 123;
    const container = document.createElement("div"); root.append(container); document.body.append(root);
    const previousBody = document.body.style.cssText;
    const page = render(<QueryClientProvider client={queryClient}><BrowserRouter><EmployeeSwapPage /></BrowserRouter></QueryClientProvider>, { container });
    try {
      const launcher = screen.getByRole("button", { name: "Swap history" }); await user.click(launcher);
      const history = screen.getByRole("dialog", { name: "Recent swap activity" });
      expect(history.parentElement).toBe(document.body); expect(root).not.toContainElement(history);
      expect(root.style.overflowY).toBe("hidden"); expect(document.body.style.position).toBe("fixed");
      const offerLauncher = within(history).getByRole("button", { name: "View offer details for May Schedule" });
      await user.click(offerLauncher);
      await user.click(within(screen.getByRole("dialog", { name: "Offer details" })).getByRole("button", { name: "Close" }));
      expect(offerLauncher).toHaveFocus(); expect(root.style.overflowY).toBe("hidden"); expect(document.body.style.position).toBe("fixed");
      fireEvent(history, new Event("cancel", { bubbles: true, cancelable: true }));
      expect(root.style.overflowY).toBe("auto"); expect(root.scrollTop).toBe(123);
      expect(document.body.style.cssText).toBe(previousBody); expect(launcher).toHaveFocus();
      await user.click(launcher); await user.click(within(history).getByRole("button", { name: "Close" }));
      expect(root.style.overflowY).toBe("auto"); expect(root.scrollTop).toBe(123);
    } finally { page.unmount(); root.remove(); }
  });

  test("History unpin confirmation stays inside its native dialog and Escape keeps History open", async () => {
    const user = userEvent.setup(); mocks.initialPinnedSwapIds = [5];
    mocks.swapsQuery.mockReturnValue({ data: [createSwap({ status: "cancelled", canAccept: false, canCancel: false })], error: null });
    renderPage(); await user.click(screen.getByRole("button", { name: "Swap history" }));
    const history = screen.getByRole("dialog", { name: "Recent swap activity" });
    await user.click(within(history).getByRole("button", { name: "Unpin May Schedule swap" }));
    expect(history).toContainElement(screen.getByRole("dialog", { name: "Unpin swap?" }));
    fireEvent(history, new Event("cancel", { bubbles: true, cancelable: true }));
    expect(screen.queryByRole("dialog", { name: "Unpin swap?" })).not.toBeInTheDocument();
    expect(history).toHaveAttribute("open"); expect(document.body.style.position).toBe("fixed");
    await user.click(within(history).getByRole("button", { name: "Unpin May Schedule swap" }));
    await user.click(screen.getByRole("button", { name: "Unpin", exact: true }));
    expect(mocks.setPinMutate).toHaveBeenLastCalledWith({ swapId: 5, pinned: false });
    expect(history).toHaveAttribute("open");
  });

});

test.each(["en", "pl", "uk"] as const)("flexible overlap claims server free window with exact summary and payload (%s)", async language => {
  setLanguage(language); const user = userEvent.setup();
  mocks.swapsQuery.mockReturnValue({ data: [createSwap({ allowPartialAcceptance: true, canAcceptFull: false,
    fromTime: "09:00", toTime: "21:00", shiftHours: 12, eligibleClaimWindows: [{ fromTime: "09:00", toTime: "15:00" }] })], error: null });
  renderPage(); await user.click(screen.getByText("May Schedule"));
  expect(screen.queryByRole("button", { name: t("Full shift"), exact: true })).toBeNull();
  expect(screen.getByText(t("You already work during part of this shift; you can claim {0}.", "09:00–15:00"))).toBeVisible();
  fireEvent.change(screen.getByDisplayValue("15:00"), { target: { value: "18:00" } });
  expect(screen.getByRole("button", { name: t("Accept shift") })).toBeDisabled();
  fireEvent.change(screen.getByDisplayValue("18:00"), { target: { value: "15:00" } });
  await user.click(screen.getByRole("button", { name: t("Accept shift") }));
  expect(screen.getByRole("dialog", { name: t("Accept this shift?") })).toHaveTextContent("09:00–15:00");
  await user.dblClick(screen.getByRole("button", { name: t("Accept shift") }));
  expect(mocks.acceptMutate).toHaveBeenCalledTimes(1);
  expect(mocks.acceptMutate).toHaveBeenCalledWith({ id: 5, fromTime: "09:00", toTime: "15:00" }, expect.anything());
});

test.each(["en", "pl", "uk"] as const)("details switches full/custom modes with live time controls (%s)", async language => {
  setLanguage(language);
  const user = userEvent.setup();
  mocks.swapsQuery.mockReturnValue({ data: [createSwap({ allowPartialAcceptance: true,
    eligibleClaimWindows: [{ fromTime: "08:00", toTime: "16:00" }] })], error: null });
  renderPage();
  await user.click(screen.getByText("May Schedule"));
  const dialog = within(screen.getByRole("dialog", { name: t("Offer details") }));
  expect(dialog.getByText(t("Allow custom time"))).toBeVisible();
  expect(dialog.getByRole("button", { name: t("Full shift"), exact: true })).toHaveAttribute("aria-pressed", "true");
  expect(dialog.queryByLabelText(t("From"), { selector: "input" })).not.toBeInTheDocument();
  await user.click(dialog.getByRole("button", { name: t("Custom period"), exact: true }));
  expect(dialog.getByRole("status", { name: t("Claim period") })).toHaveTextContent("08:00–16:00");
  const from = dialog.getByLabelText(t("From"), { selector: "input" });
  expect(from).toHaveAttribute("type", "time");
  expect(from).toHaveAttribute("min", "08:00");
  expect(from).toHaveAttribute("max", "16:00");
  expect(from).toHaveAttribute("step", "900");
  expect(dialog.getByRole("button", { name: t("Decrease {0}", t("From")) })).toBeDisabled();
  expect(dialog.getByRole("button", { name: t("Increase {0}", t("To")) })).toBeDisabled();
  await user.click(dialog.getByRole("button", { name: t("Increase {0}", t("From")) }));
  expect(from).toHaveValue("08:15");
  expect(dialog.getByRole("status", { name: t("Claim period") })).toHaveTextContent("08:15–16:00");
  await user.click(dialog.getByRole("button", { name: t("Decrease {0}", t("To")) }));
  expect(dialog.getByRole("status", { name: t("Claim period") })).toHaveTextContent("08:15–15:45");
  fireEvent.change(from, { target: { value: "17:00" } });
  expect(dialog.getByRole("alert")).toHaveTextContent(t("Choose one continuous period inside an available claim window."));
  expect(dialog.getByRole("button", { name: t("Accept shift") })).toBeDisabled();
  await user.click(dialog.getByRole("button", { name: t("Full shift"), exact: true }));
  expect(dialog.queryByLabelText(t("From"), { selector: "input" })).not.toBeInTheDocument();
  await user.click(dialog.getByRole("button", { name: t("Accept shift") }));
  const confirmation = within(screen.getByRole("dialog", { name: t("Accept this shift?") }));
  await user.click(confirmation.getByRole("button", { name: t("Accept shift") }));
  expect(mocks.acceptMutate).toHaveBeenCalledWith({ id: 5 }, expect.anything());
});

test("strict details omits custom banner, modes and controls", async () => {
  const user = userEvent.setup();
  mocks.swapsQuery.mockReturnValue({ data: [createSwap()], error: null });
  renderPage(); await user.click(screen.getByText("May Schedule"));
  const dialog = within(screen.getByRole("dialog", { name: "Offer details" }));
  expect(dialog.queryByText("Allow custom time")).not.toBeInTheDocument();
  expect(dialog.queryByRole("button", { name: "Custom period" })).not.toBeInTheDocument();
  expect(dialog.queryByLabelText("From", { selector: "input" })).not.toBeInTheDocument();
  expect(dialog.getByRole("button", { name: "Accept shift" })).toBeEnabled();
});

test("details retains errors and blocks footer and close actions while busy", () => {
  const onAccept = vi.fn(), onClose = vi.fn(), onCancel = vi.fn();
  render(<QueryClientProvider client={queryClient}><SwapOfferDetailsDialog swap={createSwap({ canCancel: true })} currentEmployeeId={12}
    busy error="Server conflict" onAccept={onAccept} onClose={onClose} onCancel={onCancel} /></QueryClientProvider>);
  const dialog = within(screen.getByRole("dialog", { name: "Offer details" }));
  expect(dialog.getByText("Server conflict")).toBeVisible();
  const accept = dialog.getByRole("button", { name: "Accept shift" });
  expect(accept).toBeDisabled(); expect(accept).toHaveAttribute("aria-busy", "true");
  expect(dialog.getByRole("button", { name: "Cancel offer" })).toBeDisabled();
  expect(dialog.getByRole("button", { name: "Close" })).toBeDisabled();
  fireEvent.click(accept);
  expect(onAccept).not.toHaveBeenCalled();
});

test("flexible claim cannot span disjoint free windows", async () => {
  const user = userEvent.setup(); mocks.swapsQuery.mockReturnValue({ data: [createSwap({ allowPartialAcceptance: true, canAcceptFull: false,
    fromTime: "09:00", toTime: "21:00", eligibleClaimWindows: [{ fromTime: "09:00", toTime: "12:00" }, { fromTime: "15:00", toTime: "21:00" }] })], error: null });
  renderPage(); await user.click(screen.getByText("May Schedule"));
  fireEvent.change(screen.getByDisplayValue("12:00"), { target: { value: "18:00" } });
  expect(screen.getByRole("button", { name: "Accept shift" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "15:00–21:00", exact: true }));
  expect(screen.getByDisplayValue("15:00")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Accept shift" }));
  await user.click(screen.getByRole("button", { name: "Accept shift" }));
  expect(mocks.acceptMutate).toHaveBeenCalledWith({ id: 5, fromTime: "15:00", toTime: "21:00" }, expect.anything());
});

describe("Past shift offers", () => {
  const divider = "Past shift offers";
  const list = () => screen.getByRole("region", { name: t("Swap offers") });
  const order = () => Array.from(list().children).flatMap(child => {
    const id = child.getAttribute("data-swap-id");
    if (id) return [id];
    return child.matches("h3") ? [child.textContent] : [];
  });
  const november = (id: number, dayOfMonth: number, overrides: Partial<ShiftSwap> = {}) =>
    createSwap({ id, month: 11, dayOfMonth, ...overrides });
  const showOffers = (...data: ShiftSwap[]) => mocks.swapsQuery.mockReturnValue({ data, error: null });

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-11-12T12:00:00Z"));
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    setLanguage("en");
  });

  test("stably partitions pinned and regular offers by their valid source date", () => {
    mocks.initialPinnedSwapIds = [3, 5];
    showOffers(
      november(1, 3, { requestKind: "exchange", returnYear: 2026, returnMonth: 11, returnDayOfMonth: 15 }),
      november(2, 12, { isFinished: true, canAccept: false }),
      november(3, 8, { allowPartialAcceptance: true }),
      november(4, 29, { month: 2 }),
      november(5, 15),
      november(6, 9),
      november(7, 9, { dayOfMonth: undefined }),
    );
    renderPage();
    expect(order()).toEqual(["5", "2", "4", "7", divider, "3", "1", "6"]);
    expect(within(list()).getAllByRole("heading", { name: divider })).toHaveLength(1);
    expect(screen.getByText("7 offers")).toBeVisible();
  });

  test("groups filtered results and counts only cards toward scrolling", async () => {
    const user = userEvent.setup();
    mocks.initialPinnedSwapIds = [3, 4];
    showOffers(
      november(1, 3, { scheduleName: "Old mine", isCreatedByCurrentEmployee: true, canAccept: false }),
      november(2, 12, { scheduleName: "Current available" }),
      november(3, 6, { scheduleName: "Old pinned", canAccept: false }),
      november(4, 4, { scheduleName: "Past available" }),
      november(5, 14, { scheduleName: "Future locked", canAccept: false }),
    );
    renderPage();
    expect(list()).toHaveClass(styles.offerListScrollable);
    const filters = within(screen.getByRole("group", { name: "Filter swap offers" }));
    await user.click(filters.getByRole("button", { name: "My offers" }));
    expect(order()).toEqual([divider, "1"]);
    await user.click(filters.getByRole("button", { name: "Can" }));
    expect(order()).toEqual(["2", divider, "4"]);
    await user.click(filters.getByRole("button", { name: "Pinned" }));
    expect(order()).toEqual([divider, "3", "4"]);
    await user.click(filters.getByRole("button", { name: "All" }));
    const search = screen.getByRole("searchbox");
    await user.type(search, "available");
    expect(order()).toEqual(["2", divider, "4"]);
    expect(screen.getByText("2 of 5")).toBeVisible();
    await user.clear(search);
    await user.type(search, "Current");
    expect(order()).toEqual(["2"]);
    await user.clear(search);
    await user.type(search, "no matches");
    expect(order()).toEqual([]);
    await user.clear(search);
    showOffers(november(1, 3), november(2, 12), november(3, 6), november(4, 4));
    fireEvent.click(filters.getByRole("button", { name: "Pinned" }));
    fireEvent.click(filters.getByRole("button", { name: "All" }));
    expect(order()).toEqual(["2", divider, "3", "4", "1"]);
    expect(list()).not.toHaveClass(styles.offerListScrollable);
  });

  test("keeps accepted and cancelled offers in history without a divider", async () => {
    showOffers(november(5, 3, { status: "accepted" }), november(6, 4, { status: "cancelled" }));
    renderPage();
    expect(order()).toEqual([]);
    expect(within(list()).getByText("Your next shift swap starts here.")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Swap history" }));
    const history = screen.getByRole("dialog", { name: "Recent swap activity" });
    expect(within(history).getByRole("region", { name: "Swap history" }).querySelectorAll("[data-swap-id]")).toHaveLength(2);
    expect(within(history).queryByRole("heading", { name: divider })).not.toBeInTheDocument();
  });

  test.each([
    ["2026-11-11T22:59:59Z", 11],
    ["2026-07-11T21:59:59Z", 7],
  ])("moves the same card at Warsaw midnight from %s", (instant, month) => {
    vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"] });
    vi.setSystemTime(new Date(instant));
    showOffers(november(5, 11, { month }));
    const page = renderPage();
    const card = list().querySelector('[data-swap-id="5"]');
    expect(order()).toEqual(["5"]);
    act(() => vi.advanceTimersByTime(1000));
    expect(order()).toEqual([divider, "5"]);
    expect(list().querySelector('[data-swap-id="5"]')).toBe(card);
    page.unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  test("cancels the timer while hidden and resynchronizes after the Warsaw new year", () => {
    vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"] });
    vi.setSystemTime(new Date("2026-12-31T22:59:59Z"));
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    showOffers(november(5, 31, { month: 12 }));
    const page = renderPage();
    expect(order()).toEqual(["5"]);
    hidden.mockReturnValue(true);
    fireEvent(document, new Event("visibilitychange"));
    expect(vi.getTimerCount()).toBe(0);
    act(() => vi.advanceTimersByTime(1000));
    expect(order()).toEqual(["5"]);
    hidden.mockReturnValue(false);
    fireEvent(document, new Event("visibilitychange"));
    expect(order()).toEqual([divider, "5"]);
    expect(vi.getTimerCount()).toBe(1);
    page.unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  test.each([
    ["en", "7 days until cancellation"],
    ["pl", "7 dni do anulowania"],
    ["uk", "Днів до скасування: 7"],
  ] as const)("shows the rollout grace deadline and excludes manual and closed offers in %s", async (locale, badge) => {
    setLanguage(locale);
    const lifecycle = {
      overdueAtUtc: "2026-11-12T12:00:00Z",
      autoCancelAtUtc: "2026-11-19T12:00:00Z",
    };
    showOffers(
      november(5, 1, { ...lifecycle, scheduleName: "Employee", allowPartialAcceptance: true }),
      november(6, 1, { ...lifecycle, scheduleName: "Manual", isManagerCreated: true }),
      november(7, 12, { ...lifecycle, overdueAtUtc: "2026-11-12T23:00:00Z" }),
      november(8, 1, { ...lifecycle, status: "accepted" }),
      november(9, 1, { ...lifecycle, status: "cancelled" }),
    );
    renderPage();
    expect(within(list()).getAllByText(badge)).toHaveLength(1);
    const button = within(list()).getByRole("button", { name: t("View offer details for {0}", "Employee") });
    expect(button).toHaveAccessibleDescription(new RegExp(badge));
    expect(within(list()).getByText(t("Partial"))).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: t("Swap history") }));
    expect(within(screen.getByRole("dialog", { name: t("Recent swap activity") })).queryByText(badge)).not.toBeInTheDocument();
  });

  test("uses server time for Warsaw midnight and updates the countdown when returning from the background", () => {
    vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"] });
    vi.setSystemTime(new Date("2026-03-26T14:00:00Z"));
    const offer = createSwap({
      year: 2026, month: 3, dayOfMonth: 27,
      lifecycleObservedAtUtc: "2026-03-27T22:59:59Z",
      overdueAtUtc: "2026-03-27T23:00:00Z",
      autoCancelAtUtc: "2026-04-03T22:00:00Z",
    });
    queryClient.setQueryData(queryKeys.shiftSwaps.employee(), [offer]);
    showOffers(offer);
    const page = renderPage();
    expect(within(list()).queryByText("7 days until cancellation")).not.toBeInTheDocument();
    act(() => vi.advanceTimersByTime(1000));
    expect(within(list()).getByRole("heading", { name: divider })).toBeVisible();
    expect(within(list()).getByText("7 days until cancellation")).toBeVisible();
    vi.setSystemTime(new Date("2026-03-31T01:00:00Z"));
    fireEvent(document, new Event("visibilitychange"));
    expect(within(list()).getByText("2 days until cancellation")).toBeVisible();
    vi.setSystemTime(new Date("2026-04-01T01:00:00Z"));
    fireEvent(document, new Event("visibilitychange"));
    expect(within(list()).getByText("1 day until cancellation")).toBeVisible();
    vi.setSystemTime(new Date("2026-04-02T03:00:00Z"));
    fireEvent(document, new Event("visibilitychange"));
    expect(within(list()).getByText("Less than 1 day until cancellation")).toBeVisible();
    page.unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  test("blocks acceptance at the deadline and reflects an auto-cancelled offer in open details and history", async () => {
    const offer = november(5, 5, {
      overdueAtUtc: "2026-11-05T23:00:00Z",
      autoCancelAtUtc: "2026-11-12T23:00:00Z",
    });
    showOffers(offer);
    const page = renderPage();
    const user = userEvent.setup();
    await user.click(within(list()).getByRole("button", { name: "View offer details for May Schedule" }));
    const details = screen.getByRole("dialog", { name: "Offer details" });
    expect(within(details).getByRole("button", { name: "Accept shift" })).toBeEnabled();

    vi.setSystemTime(new Date(offer.autoCancelAtUtc!));
    fireEvent(document, new Event("visibilitychange"));
    expect(within(details).queryByRole("button", { name: "Accept shift" })).not.toBeInTheDocument();

    showOffers({ ...offer, status: "cancelled", canAccept: false });
    page.rerender(<QueryClientProvider client={queryClient}><BrowserRouter><EmployeeSwapPage /></BrowserRouter></QueryClientProvider>);
    expect(within(details).queryByRole("button", { name: "Accept shift" })).not.toBeInTheDocument();
    expect(within(details).getAllByText("Cancelled").length).toBeGreaterThan(0);
    expect(within(list()).queryByRole("heading", { name: divider })).not.toBeInTheDocument();
    await user.click(within(details).getByRole("button", { name: "Close" }));
    await user.click(screen.getByRole("button", { name: "Swap history" }));
    const history = screen.getByRole("region", { name: "Swap history" });
    expect(within(history).getByText("Cancelled")).toBeVisible();
    expect(mocks.acceptMutate).not.toHaveBeenCalled();
  });

  test("ignores stale automatic cancellation dates for a private offer", async () => {
    showOffers(november(5, 1, {
      visibility: "private", fromEmployeeId: 7, targetEmployeeId: 12,
      overdueAtUtc: "2026-11-01T23:00:00Z", autoCancelAtUtc: "2026-11-08T23:00:00Z",
    }));
    renderPage();
    expect(within(list()).queryByText("Automatic cancellation due")).not.toBeInTheDocument();
    await userEvent.click(within(list()).getByRole("button", { name: "View offer details for May Schedule" }));
    await userEvent.click(within(screen.getByRole("dialog", { name: "Offer details" })).getByRole("button", { name: "Accept shift" }));
    const confirmation = screen.getByRole("dialog", { name: "Accept this shift?" });
    expect(within(confirmation).getByRole("button", { name: "Accept shift" })).toBeEnabled();
  });

  test("opens a past Polish offer and accepts it while finished manual offers stay blocked", async () => {
    setLanguage("pl");
    const user = userEvent.setup();
    showOffers(november(5, 3), november(6, 4, {
      scheduleName: "Manual", isManagerCreated: true, manualColumnId: 3, isFinished: true, canAccept: false,
    }));
    renderPage();
    expect(order()).toEqual(["Po terminie", "5", "6"]);
    expect(within(list()).getByRole("heading", { name: "Po terminie" })).toBeVisible();
    await user.click(within(list()).getByRole("button", { name: t("View offer details for {0}", "Manual") }));
    const details = screen.getByRole("dialog", { name: t("Offer details") });
    expect(within(details).queryByRole("button", { name: t("Accept shift") })).not.toBeInTheDocument();
    await user.click(within(details).getByRole("button", { name: t("Close") }));
    await user.click(within(list()).getByRole("button", { name: t("View offer details for {0}", "May Schedule") }));
    await user.click(within(screen.getByRole("dialog", { name: t("Offer details") })).getByRole("button", { name: t("Accept shift") }));
    await user.click(within(screen.getByRole("dialog", { name: t("Accept this shift?") })).getByRole("button", { name: t("Accept shift") }));
    expect(mocks.acceptMutate).toHaveBeenCalledExactlyOnceWith({ id: 5 }, expect.anything());
  });
});
