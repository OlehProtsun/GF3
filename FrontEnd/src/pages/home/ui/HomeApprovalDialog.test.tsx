import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import { ApiError } from "@shared/api/httpClient";
import { setLanguage } from "@shared/i18n";
import { EditorCorrectionApprovalDialog, HomeApprovalDialog } from "./HomeApprovalDialog";
import type { HomeApprovalTarget } from "./homeActivity";

const mocks = vi.hoisted(() => ({
  lock: vi.fn(), lockMessage: vi.fn(), correction: vi.fn(), contract: vi.fn(), approve: vi.fn(), reject: vi.fn(), review: vi.fn(),
}));
vi.mock("@app/providers/PresenceProvider", () => ({ useManagerEditLocks: mocks.lock, buildManagerEditLockMessage: mocks.lockMessage }));
vi.mock("@entities/shift-corrections/api/shiftCorrectionsApi", () => ({ shiftCorrectionsApi: {
  getGraphRequest: mocks.correction, approve: mocks.approve, reject: mocks.reject,
} }));
vi.mock("@entities/shift-swap-approvals/api/shiftSwapApprovalsApi", () => ({ shiftSwapApprovalsApi: {
  getGraphRequest: mocks.contract, review: mocks.review,
} }));

const common = { id: 25, containerId: 3, scheduleId: 9, scheduleName: "November", shopName: "Main",
  year: 2026, month: 11, dayOfMonth: 4, employeeId: 7, employeeName: "Worker", status: "pending",
  createdAtUtc: "2026-11-04T08:00:00Z" };
const correction = { ...common, isDayOffRequest: true, requestedFromTime: "08:00", requestedToTime: "12:00" };
const contract = { ...common, kind: "claim", fromTime: "08:00", toTime: "12:00", fromEmployeeName: "Original Worker" };

beforeEach(() => {
  setLanguage("en");
  vi.resetAllMocks();
  mocks.lock.mockReturnValue({ hasAcknowledgedLocks: true, isCheckingLocks: false, isLockedByOther: false });
  mocks.correction.mockResolvedValue(correction);
  mocks.contract.mockResolvedValue(contract);
});

function mount(kind: HomeApprovalTarget["kind"], removeTrigger = false) {
  const client = new QueryClient();
  function Fixture() {
    const fallback = useRef<HTMLDivElement>(null);
    const [trigger, setTrigger] = useState<HTMLElement | null>(null);
    return <>
      <div ref={fallback} tabIndex={0}>Stable feed</div>
      {(!trigger || !removeTrigger) && <button type="button" onClick={event => setTrigger(event.currentTarget)}>Open request</button>}
      {trigger && <HomeApprovalDialog target={{ kind, containerId: 3, graphId: 9, requestId: 25 }}
        trigger={trigger} fallbackFocusRef={fallback} onClose={() => setTrigger(null)} />}
    </>;
  }
  const user = userEvent.setup();
  render(<QueryClientProvider client={client}><Fixture /></QueryClientProvider>);
  return { user, open: () => user.click(screen.getByRole("button", { name: "Open request" })) };
}

test("editor review reuses the supplied lock and disables decisions when ownership is lost", async () => {
  const client = new QueryClient();
  const fallback = { current: document.createElement("div") };
  const trigger = document.createElement("button");
  document.body.append(trigger);
  const close = vi.fn();
  const session = {
    containerId: 3, graphId: 9, disabled: false, hasUnsavedChanges: false,
    lock: { hasAcknowledgedLocks: true, isCheckingLocks: false, isLockedByOther: false, lockedByOtherState: null },
    startDecision: vi.fn(() => true), finishDecision: vi.fn(), onApproved: vi.fn(async () => {}),
  };
  const target = { kind: "correction" as const, containerId: 3, graphId: 9, requestId: 25 };
  const dialog = (hasAcknowledgedLocks: boolean, graphId = 9) => <QueryClientProvider client={client}>
    <EditorCorrectionApprovalDialog target={target} trigger={trigger} fallbackFocusRef={fallback}
      onClose={close} session={{ ...session, graphId, lock: { ...session.lock, hasAcknowledgedLocks } }} />
  </QueryClientProvider>;
  const view = render(dialog(true));
  const user = userEvent.setup();
  expect(await screen.findByRole("button", { name: "Approve" })).toBeEnabled();
  expect(screen.queryByRole("button", { name: "Go to schedule" })).toBeNull();
  expect(mocks.lock).not.toHaveBeenCalled();
  view.rerender(dialog(false));
  expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Reject" })).toBeDisabled();
  await user.keyboard("{Escape}");
  expect(close).toHaveBeenCalledOnce();
  view.rerender(dialog(true, 10));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(trigger).toHaveFocus();
  expect(mocks.lock).not.toHaveBeenCalled();
  trigger.remove();
});

test("Fast Approve blocks both decisions for a locked cell, even without an edit-session lock", async () => {
  mocks.correction.mockResolvedValue({ ...correction, isCellLocked: true });
  const { open } = mount("correction");
  await open();
  const dialog = within(screen.getByRole("dialog", { name: "Review request" }));
  expect(await dialog.findByRole("button", { name: "Approve" })).toBeDisabled();
  expect(dialog.getByRole("button", { name: "Reject" })).toBeDisabled();
  expect(dialog.getByText("Unlock the affected schedule cells first.")).toBeVisible();
});

test.each([false, true])("blocks review while checking or locked by another manager (locked=%s)", async locked => {
  mocks.lock.mockReturnValue({ isCheckingLocks: !locked, isLockedByOther: locked, lockedByOtherState: { lockedBy: "Other manager" } });
  mocks.lockMessage.mockReturnValue("This schedule is locked by Other manager.");
  const { open } = mount("correction");
  await open();
  const dialog = within(screen.getByRole("dialog", { name: "Review request" }));
  expect(await dialog.findByRole("button", { name: "Approve" })).toBeDisabled();
  expect(dialog.getByRole("button", { name: "Reject" })).toBeDisabled();
  expect(dialog.getByText(locked ? "This schedule is locked by Other manager." : "Checking schedule edit locks...")).toBeVisible();
  expect(mocks.lock).toHaveBeenLastCalledWith([{ resourceType: "schedule", resourceId: "3:9", containerId: 3, graphId: 9 }]);
  expect(mocks.correction).toHaveBeenCalledExactlyOnceWith(3, 9, 25, expect.any(AbortSignal));
  expect(mocks.contract).not.toHaveBeenCalled();
});

test("suspends the parent for contract confirmation and restores the feed when the trigger is gone", async () => {
  const { open, user } = mount("contract", true);
  await open();
  const parent = screen.getByRole("dialog", { name: "Review request" });
  expect(within(parent).getByRole("button", { name: "Close" })).toHaveFocus();
  const approve = await within(parent).findByRole("button", { name: "Approve" });
  await user.click(approve);
  const child = screen.getByRole("dialog", { name: "Approve shift transfer?" });
  expect(parent).not.toContainElement(child);
  expect(within(child).getByRole("button", { name: "Cancel" })).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(child).not.toBeInTheDocument();
  expect(parent).toBeVisible();
  expect(approve).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(parent).not.toBeInTheDocument();
  expect(screen.getByText("Stable feed")).toHaveFocus();
  expect(mocks.review).not.toHaveBeenCalled();
});

test("keeps the active dialog open during review then renders the terminal result", async () => {
  let finish: (value: typeof correction) => void = () => {};
  mocks.reject.mockReturnValue(new Promise(resolve => { finish = resolve; }));
  const { open, user } = mount("correction");
  await open();
  const parent = screen.getByRole("dialog", { name: "Review request" });
  const dialog = within(parent);
  await user.click(await dialog.findByRole("button", { name: "Reject" }));
  expect(dialog.getByRole("button", { name: "Close" })).toBeDisabled();
  expect(dialog.getByRole("button", { name: "Rejecting..." })).toBeDisabled();
  await user.keyboard("{Escape}");
  expect(parent).toBeVisible();
  const terminal = { ...correction, status: "rejected" };
  mocks.correction.mockResolvedValue(terminal);
  finish(terminal);
  expect(await dialog.findByText("Rejected", { exact: true })).toBeVisible();
  await waitFor(() => expect(dialog.getByRole("button", { name: "Close" })).toBeEnabled());
  expect(dialog.queryByRole("button", { name: "Approve" })).toBeNull();
  expect(mocks.reject).toHaveBeenCalledTimes(1);
});

test("a missing exact request is unavailable without review controls", async () => {
  mocks.correction.mockRejectedValue(new ApiError({ status: 404, message: "Missing" }));
  const { open } = mount("correction");
  await open();
  expect(await screen.findByText("This request is no longer available.")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
});

test.each(["correction", "contract"] as const)("blocks %s decisions after the check times out without ownership", async kind => {
  mocks.lock.mockReturnValue({ hasAcknowledgedLocks: false, isCheckingLocks: false, isLockedByOther: false });
  const { open } = mount(kind);
  await open();
  const dialog = within(screen.getByRole("dialog", { name: "Review request" }));
  expect(await dialog.findByRole("button", { name: "Approve" })).toBeDisabled();
  expect(dialog.getByRole("button", { name: "Reject" })).toBeDisabled();
  expect(dialog.getByRole("button", { name: "Close" })).toBeEnabled();
  expect(dialog.getByRole("status")).toHaveTextContent("Close and reopen this request to try again");
});

test("a review conflict refreshes the exact request and displays its current status", async () => {
  mocks.reject.mockImplementationOnce(async () => {
    mocks.correction.mockResolvedValue({ ...correction, status: "approved" });
    throw new ApiError({ status: 409, message: "This request was already reviewed." });
  });
  const { open, user } = mount("correction");
  await open();
  const dialog = within(screen.getByRole("dialog", { name: "Review request" }));
  await user.click(await dialog.findByRole("button", { name: "Reject" }));
  expect(await dialog.findByText("Approved", { exact: true })).toBeVisible();
  expect(dialog.getByRole("alert")).toHaveTextContent("This request was already reviewed.");
  expect(dialog.queryByRole("button", { name: "Reject" })).toBeNull();
  expect(mocks.reject).toHaveBeenCalledTimes(1);
  expect(mocks.correction.mock.calls.map(args => args.slice(0, 3))).toEqual([[3, 9, 25], [3, 9, 25]]);
});

const correctionReviewCases = ["adjustShift", "addShift", "removeShift"] as const;
const contractReviewCases = ["below_minimum_give", "claim"] as const;

test.each(correctionReviewCases.flatMap(requestType => (["Approve", "Reject"] as const).map(action => ({ requestType, action }))))(
  "reviews a $requestType correction from Home using the graph decision endpoint ($action)", async ({ requestType, action }) => {
    const request = { ...correction, requestType, isDayOffRequest: requestType === "addShift", originalFromTime: "09:00", originalToTime: "13:00" };
    const isApproval = action === "Approve";
    const terminal = { ...request, status: isApproval ? "approved" : "rejected" };
    const decision = isApproval ? mocks.approve : mocks.reject;
    mocks.correction.mockResolvedValue(request);
    decision.mockImplementationOnce(async () => {
      mocks.correction.mockResolvedValue(terminal);
      return terminal;
    });
    const { open, user } = mount("correction");
    await open();
    const dialog = within(screen.getByRole("dialog", { name: "Review request" }));
    await user.click(await dialog.findByRole("button", { name: action }));
    expect(await dialog.findByText(isApproval ? "Approved" : "Rejected", { exact: true })).toBeVisible();
    expect(decision.mock.calls).toEqual([isApproval ? [3, 9, 25, undefined] : [3, 9, 25]]);
  },
);

test.each(contractReviewCases.flatMap(kind => (["Approve", "Reject"] as const).map(action => ({ kind, action }))))(
  "reviews a $kind contract exception from Home using the graph decision endpoint ($action)", async ({ kind, action }) => {
    const request = { ...contract, kind };
    const isApproval = action === "Approve";
    const terminal = { ...request, status: isApproval ? "approved" : "rejected" };
    mocks.contract.mockResolvedValue(request);
    mocks.review.mockImplementationOnce(async () => {
      mocks.contract.mockResolvedValue(terminal);
      return terminal;
    });
    const { open, user } = mount("contract");
    await open();
    const dialog = within(screen.getByRole("dialog", { name: "Review request" }));
    await user.click(await dialog.findByRole("button", { name: action }));
    if (kind === "claim" && isApproval) {
      const confirm = within(screen.getByRole("dialog", { name: "Approve shift transfer?" }));
      await user.click(confirm.getByRole("button", { name: "Approve" }));
    }
    expect(await dialog.findByText(isApproval ? "Approved" : "Rejected", { exact: true })).toBeVisible();
    expect(mocks.review).toHaveBeenCalledExactlyOnceWith({ containerId: 3, graphId: 9, id: 25, action: isApproval ? "approve" : "reject" });
  },
);
