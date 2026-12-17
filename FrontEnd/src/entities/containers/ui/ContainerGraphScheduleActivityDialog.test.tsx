import { useState, type ComponentProps, type ReactNode } from "react";
import { act, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { setLanguage } from "@shared/i18n";
import type { ShiftCorrectionRequest } from "@entities/shift-corrections";
import type { ContractShiftApproval } from "@entities/shift-swap-approvals";
import type { ShiftSwap } from "@entities/shift-swaps";
import { shiftCorrectionsApi } from "@entities/shift-corrections/api/shiftCorrectionsApi";
import { ContainerGraphScheduleActivityDialog } from "./ContainerGraphScheduleActivityDialog";

const date = { year: 2026, month: 10, dayOfMonth: 21, createdAtUtc: "2026-10-21T11:00:00Z", scheduleName: "October", shopName: "Central" };
const correction: ShiftCorrectionRequest = { ...date, id: 8, containerId: 1, scheduleId: 3, scheduleSlotId: 1,
  employeeId: 2, employeeName: "Correction Worker", status: "pending", isDayOffRequest: false, comment: "Plain <b>text</b>",
  originalFromTime: "08:00", originalToTime: "14:00", requestedFromTime: "08:00", requestedToTime: "16:00" };
const approval = { ...date, id: 8, status: "pending", kind: "claim", employeeName: "Contract Worker",
  fromEmployeeName: "Swap Giver", fromTime: "08:00", toTime: "14:00" } as ContractShiftApproval;
const swap = { ...date, id: 8, status: "accepted", requestKind: "exchange", fromEmployeeName: "Swap Giver",
  acceptedByEmployeeName: "Swap Receiver", fromTime: "08:00", toTime: "14:00", returnFromTime: "17:15", returnToTime: "22:00",
  returnYear: 2026, returnMonth: 11, returnDayOfMonth: 4, returnShopName: "West", returnScheduleName: "November" } as ShiftSwap;

type Props = ComponentProps<typeof ContainerGraphScheduleActivityDialog>;
const source = { loading: false, retry: vi.fn() };
const base: Omit<Props, "open" | "onClose"> = {
  containerId: 1, graphId: 3, correctionSource: source, contractSource: source, swapSource: source,
  corrections: [correction], contracts: [approval], swaps: [swap],
  manual: { year: 2026, month: 10, columns: [{ columnId: 3, label: "Cover", cells: { 20: "09:00 - 15:00" } }],
    employees: [{ id: 1, firstName: "Ada", lastName: "Worker", isOnline: false, hasLoginAccount: true }], onPublishShift: vi.fn() },
  schedule: "October", shop: "Central", disabled: false, hasUnsavedChanges: false, onApproved: vi.fn(), onCompare: vi.fn(),
  colors: { correction: { loading: false, save: vi.fn() }, manual: { loading: false, save: vi.fn() }, swap: { loading: false, save: vi.fn() } },
};

beforeEach(() => {
  setLanguage("en");
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

function Harness(props: Partial<Props>) {
  const [open, setOpen] = useState(false);
  return <>
    <button onClick={() => setOpen(true)}>Open details</button>
    <ContainerGraphScheduleActivityDialog {...base} {...props} open={open} onClose={() => setOpen(false)} />
  </>;
}

async function start(props: Partial<Props> = {}) {
  const user = userEvent.setup();
  const client = new QueryClient();
  const view = render(<Harness {...props} />, { wrapper: ({ children }: { children: ReactNode }) =>
    <QueryClientProvider client={client}>{children}</QueryClientProvider> });
  const trigger = screen.getByRole("button", { name: "Open details" });
  await user.click(trigger);
  const dialog = within(screen.getByRole("dialog", { name: "Schedule Activity" }));
  return { user, view, trigger, dialog, list: dialog.getByRole("region", { name: "Activity list" }), detail: dialog.getByRole("region", { name: "Activity details" }) };
}

test("keeps overlapping IDs distinct and derives totals and filtered counts from live activity", async () => {
  const { user, dialog, list, detail, view } = await start();
  expect(dialog.getAllByRole("tab").map(element => element.textContent)).toEqual(["All3", "Shift Corrections2", "Manual shifts0", "Swap log1"]);
  expect(within(list).getAllByRole("button")).toHaveLength(3);
  await user.click(within(list).getByRole("button", { name: /Correction Worker/ }));
  expect(within(detail).getByText("Plain <b>text</b>")).toBeVisible();
  view.rerender(<Harness corrections={[]} />);
  expect(within(detail).getByRole("heading", { name: "Contract approval" })).toBeVisible();
  await user.click(dialog.getByRole("button", { name: "All statuses" }));
  expect(dialog.getByRole("menuitemradio", { name: "Pending 1" })).toBeVisible();
  await user.click(dialog.getByRole("menuitemradio", { name: "Accepted 1" }));
  expect(within(list).queryByRole("button", { name: /Contract Worker/ })).not.toBeInTheDocument();
  await user.type(dialog.getByRole("searchbox"), "West 17:15");
  await user.click(dialog.getByRole("tab", { name: /Swap log/ }));
  expect(dialog.getByRole("searchbox")).toHaveValue("West 17:15");
  expect(within(list).getByRole("button", { name: /Swap Receiver/ })).toBeVisible();
  expect(within(detail).getByText("West · November")).toBeVisible();
  await user.clear(dialog.getByRole("searchbox"));
  await user.click(dialog.getByRole("tab", { name: /^All/ }));
  expect(dialog.getByRole("button", { name: "Accepted" })).toBeVisible();
});

test("Manual stays accessible at zero and keeps private and custom-time choices across tabs", async () => {
  const { user, dialog, detail } = await start();
  await user.click(dialog.getByRole("tab", { name: "Manual shifts 0" }));
  const detailView = within(detail);
  expect(detailView.getByRole("button", { name: "Publish shift" })).toBeEnabled();
  await user.click(detailView.getByRole("button", { name: "Specific employee" }));
  expect(detailView.getByRole("button", { name: "Publish shift" })).toBeDisabled();
  await user.click(detailView.getByRole("button", { name: "employee list" }));
  await user.keyboard("{Escape}");
  expect(dialog.getByRole("tab", { name: "Manual shifts 0" })).toBeVisible();
  const employeeSelect = detailView.getByRole("button", { name: "employee list" });
  expect(employeeSelect).toHaveAttribute("aria-expanded", "false");
  await user.click(employeeSelect);
  await user.click(screen.getByRole("option", { name: /Ada Worker/ }));
  await user.click(detailView.getByRole("button", { name: "Allow custom time" }));
  await user.click(dialog.getByRole("tab", { name: /^All/ }));
  await user.click(dialog.getByRole("tab", { name: "Manual shifts 0" }));
  expect(detailView.getByRole("button", { name: "Allow custom time" })).toHaveAttribute("aria-pressed", "true");
  await user.click(detailView.getByRole("button", { name: "Publish shift" }));
  expect(base.manual.onPublishShift).toHaveBeenLastCalledWith({
    manualColumnId: 3, dayOfMonth: 20, fromTime: "09:00", toTime: "15:00", allowPartialAcceptance: true, targetEmployeeId: 1,
  });
});

test("a pending correction is rejected once across selection changes", async () => {
  const reject = vi.spyOn(shiftCorrectionsApi, "reject").mockImplementation(() => new Promise(() => {}));
  const { dialog, detail, list, user } = await start({ hasUnsavedChanges: true });
  await user.click(within(list).getByRole("button", { name: /Correction Worker/ }));
  const rejectButton = within(detail).getByRole("button", { name: "Reject" });
  expect(within(detail).getByRole("button", { name: "Approve" })).toBeDisabled();
  act(() => { rejectButton.click(); rejectButton.click(); });
  await user.click(dialog.getByRole("tab", { name: /Swap log/ }));
  await user.click(dialog.getByRole("tab", { name: /^All/ }));
  expect(within(detail).getByRole("button", { name: "Rejecting..." })).toBeDisabled();
  expect(reject).toHaveBeenCalledOnce();
  expect(reject.mock.calls[0].slice(0, 3)).toEqual([1, 3, correction.id]);
});

test("a claim confirmation cannot approve a removed request", async () => {
  const { user, detail, list, view } = await start();
  await user.click(within(list).getByRole("button", { name: /Contract Worker/ }));
  await user.click(within(detail).getByRole("button", { name: "Approve" }));
  const confirmation = screen.getByRole("dialog", { name: "Approve shift transfer?" });
  view.rerender(<Harness contracts={[]} />);
  expect(within(confirmation).getByRole("button", { name: "Approve" })).toBeDisabled();
  await user.keyboard("{Escape}");
  expect(confirmation).not.toBeInTheDocument();
  expect(within(detail).getByRole("heading", { name: "Shift correction" })).toBeVisible();
});

test("settings stage values, prevent duplicate writes and retry only a failed color", async () => {
  const correctionSave = vi.fn<Props["colors"]["correction"]["save"]>();
  const manualSave = vi.fn<Props["colors"]["manual"]["save"]>();
  const { user, dialog } = await start({ colors: { ...base.colors,
    correction: { value: "#FDE68A", loading: false, save: correctionSave },
    manual: { value: "#BAE6FD", loading: false, save: manualSave },
  } });
  await user.click(dialog.getByRole("button", { name: "Highlight colors" }));
  await user.click(dialog.getByRole("button", { name: "Approved corrections" }));
  await user.click(dialog.getByRole("button", { name: "Rose" }));
  await user.click(dialog.getByRole("button", { name: "Manual shifts", exact: true }));
  await user.click(dialog.getByRole("button", { name: "Mint" }));
  expect(correctionSave).not.toHaveBeenCalled();
  const done = dialog.getByRole("button", { name: "Done" });
  act(() => { done.click(); done.click(); });
  expect(correctionSave).toHaveBeenCalledOnce();
  expect(manualSave).toHaveBeenCalledOnce();
  await act(async () => {
    correctionSave.mock.calls[0][1].onSuccess();
    manualSave.mock.calls[0][1].onError(new Error("Color conflict"));
  });
  expect(dialog.getByRole("alert")).toBeVisible();
  expect(dialog.getByRole("button", { name: "Mint" })).toHaveAttribute("aria-pressed", "true");
  await user.click(dialog.getByRole("button", { name: "Done" }));
  expect(correctionSave).toHaveBeenCalledOnce();
  expect(manualSave).toHaveBeenCalledTimes(2);
  await act(async () => manualSave.mock.calls[1][1].onSuccess());
  expect(dialog.queryByRole("button", { name: "Done" })).not.toBeInTheDocument();
});

test("keyboard tabs, focus trap, portal and focus return survive reopening", async () => {
  const { dialog, user, trigger } = await start({ swaps: [] });
  const close = dialog.getByRole("button", { name: "Close" });
  expect(close).toHaveFocus();
  expect(screen.getByRole("dialog").parentElement?.parentElement).toBe(document.body);
  expect(document.body.style.overflow).toBe("hidden");
  await user.click(dialog.getByRole("tab", { name: /^All/ }));
  await user.keyboard("{End}");
  expect(dialog.getByRole("tab", { name: /Swap log/ })).toHaveAttribute("aria-selected", "true");
  trigger.focus();
  expect(close).toHaveFocus();
  dialog.getByRole("button", { name: "Highlight colors" }).focus();
  await user.tab({ shift: true });
  expect(dialog.getByRole("region", { name: "Activity list" })).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(trigger).toHaveFocus();
  expect(document.body.style.overflow).toBe("");
  await user.click(trigger);
  expect(screen.getByRole("tab", { name: /^All/ })).toHaveAttribute("aria-selected", "true");
});

test("distinguishes loading, retryable failures, empty activity and an empty search", async () => {
  const { user, view, dialog, list } = await start({
    corrections: [], contracts: [], swaps: [], correctionSource: { ...source, loading: true },
  });
  expect(within(list).getByRole("status")).toHaveTextContent("Loading activity");
  const retry = vi.fn();
  view.rerender(<Harness corrections={[]} contracts={[]} swaps={[]} correctionSource={{ loading: false, error: new Error("Offline"), retry }} />);
  expect(within(list).getByRole("alert")).toHaveTextContent("Could not load schedule activity.");
  await user.click(within(list).getByRole("button", { name: "Retry" }));
  expect(retry).toHaveBeenCalledOnce();
  view.rerender(<Harness corrections={[]} contracts={[]} swaps={[]} />);
  expect(within(list).getByRole("status")).toHaveTextContent("No schedule activity yet.");
  await user.type(dialog.getByRole("searchbox"), "unknown");
  expect(within(list).getByRole("status")).toHaveTextContent("No activity matches your filters.");
});

test("groups actual event times by Warsaw day across DST and leaves missing event dates unknown", async () => {
  vi.setSystemTime(new Date("2026-03-30T06:00:00Z"));
  const today = { ...correction, id: 21, employeeName: "Newest worker", status: "approved" as const, reviewedAtUtc: "2026-03-29T22:10:00Z" };
  const yesterday = { ...correction, id: 22, employeeName: "Yesterday worker", createdAtUtc: "2026-03-29T21:59:00Z" };
  const earlier = { ...correction, id: 23, employeeName: "Earlier worker", createdAtUtc: "2026-03-28T22:50:00Z" };
  const unknown = { ...correction, id: 24, employeeName: "Undated worker", status: "approved" as const, reviewedAtUtc: null };
  const { user, dialog, list, detail } = await start({ corrections: [unknown, earlier, yesterday, today], contracts: [], swaps: [] });

  const dayGroups = within(list).getAllByRole("heading", { level: 3 });
  expect(dayGroups.map(heading => heading.textContent)).toEqual(["Today30 Mar 2026", "Yesterday29 Mar 2026", "28 Mar 2026", "Unknown date"]);
  const todayRow = within(list).getByRole("button", { name: /Newest worker/ });
  expect(todayRow).toHaveTextContent("00:10");
  expect(todayRow.querySelector("time")).toHaveAttribute("datetime", "2026-03-29T22:10:00.000Z");
  expect(detail.querySelector("time")).toHaveTextContent("30 Mar 2026 · 00:10");
  expect(detail).toHaveTextContent(/Wednesday.*21 October/); // Scheduled shift date is separate.
  expect(within(list).getByRole("button", { name: /Yesterday worker/ })).toHaveTextContent("23:59");
  await todayRow.focus();
  await user.keyboard("{ArrowDown}{Enter}");
  expect(detail.querySelector("time")).toHaveTextContent("29 Mar 2026 · 23:59");
  await user.click(within(list).getByRole("button", { name: /Undated worker/ }));
  expect(detail.querySelector("time")).toBeNull();
  expect(within(detail).getByText("Unknown date")).toBeVisible();
  await user.type(dialog.getByRole("searchbox"), "00:10");
  expect(within(list).getAllByRole("button")).toEqual([within(list).getByRole("button", { name: /Newest worker/ })]);
});

test("opens the selected exchange when entered from a matrix cell", async () => {
  const unrelated = { ...swap, id: 9, fromEmployeeName: "Latest Giver", acceptedAtUtc: "2026-10-22T11:00:00Z" };
  const { dialog, list, detail } = await start({ targetSwapId: swap.id, swaps: [swap, unrelated] });
  expect(dialog.getByRole("tab", { name: /Swap log/ })).toHaveAttribute("aria-selected", "true");
  expect(within(list).getByRole("button", { name: /Swap Giver.*Swap Receiver/ })).toHaveAttribute("aria-pressed", "true");
  expect(within(detail).getByRole("group", { name: "Swap Giver", exact: true })).toBeVisible();
});

test("refreshes an open manual offer when the log omits eligibility and respects explicit ineligibility", async () => {
  const offer = { ...swap, id: 21, status: "open", requestKind: "give", isManagerCreated: true, acceptedAtUtc: null,
    manualColumnId: 3, visibility: "public" } satisfies ShiftSwap;
  const onRefreshPublishedShift = vi.fn();
  const manual = { ...base.manual, publishedShifts: [offer], onRefreshPublishedShift };
  const { dialog, user, detail, view } = await start({ manual });
  await user.click(dialog.getByRole("tab", { name: "Manual shifts 1" }));
  await user.click(dialog.getByRole("button", { name: /08:00 – 14:00/ }));
  const refresh = within(detail).getByRole("button", { name: /Refresh shift on/ });
  await user.click(refresh);
  expect(onRefreshPublishedShift).toHaveBeenCalledExactlyOnceWith(offer);

  view.rerender(<Harness manual={{ ...manual, refreshingPublishedShiftId: offer.id }} />);
  expect(refresh).toBeDisabled();

  view.rerender(<Harness manual={{ ...manual, publishedShifts: [{ ...offer, manualOfferRefreshStatus: "finished" }] }} />);
  expect(refresh).toBeDisabled();
  expect(within(detail).getAllByText("Finished")).toHaveLength(2);

  view.rerender(<Harness manual={{ ...manual, publishedShifts: [{ ...offer, manualOfferRefreshStatus: "unavailable" }] }} />);
  expect(refresh).toBeDisabled();
  await user.click(refresh);
  expect(onRefreshPublishedShift).toHaveBeenCalledTimes(1);
});

test("locked corrections block both decisions and direct targets never fall through to a contract", async () => {
  const { view, detail, list } = await start({ targetCorrectionId: 8, corrections: [] });
  expect(within(detail).getByRole("status")).toHaveTextContent("This request is no longer available.");
  expect(within(detail).queryByText("Contract Worker")).toBeNull();
  view.rerender(<Harness targetCorrectionId={8} corrections={[{ ...correction, isCellLocked: true }]} />);
  expect(within(list).getByRole("button", { name: /Correction Worker/ })).toHaveAttribute("aria-pressed", "true");
  expect(within(detail).getByText("Unlock the affected schedule cells first.")).toBeVisible();
  for (const name of ["Approve", "Reject"]) expect(within(detail).getByRole("button", { name })).toBeDisabled();
  view.rerender(<Harness targetCorrectionId={8} corrections={[correction]} />);
  for (const name of ["Approve", "Reject"]) expect(within(detail).getByRole("button", { name })).toBeEnabled();
});
