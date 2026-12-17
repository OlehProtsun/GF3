import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { ShiftSwap } from "@entities/shift-swaps";
import { setLanguage } from "@shared/i18n";
import { ContainerSwapsDialog } from "./ContainerSwapsDialog";

const base: ShiftSwap = {
  id: 1, scheduleId: 27, scheduleSlotId: 2701, scheduleName: "F27", containerName: "North",
  shopName: "F27", year: 2026, month: 10, dayOfMonth: 4, fromTime: "09:00", toTime: "21:00",
  fromEmployeeId: 1, fromEmployeeName: "Judyta Noga", targetEmployeeId: 2, targetEmployeeName: "Oleh Protsun",
  visibility: "public", status: "accepted", createdAtUtc: "2026-09-20T10:00:00Z",
  acceptedAtUtc: "2026-09-21T10:00:00Z", shiftHours: 12, currentEmployeeHoursBefore: 0,
  currentEmployeeHoursAfter: 12, currentEmployeeWorkDaysBefore: 0, currentEmployeeWorkDaysAfter: 1,
  currentEmployeeFreeDaysBefore: 0, currentEmployeeFreeDaysAfter: 0, fromEmployeeHoursBefore: 12,
  fromEmployeeHoursAfter: 0, isManagerCreated: false, isCreatedByCurrentEmployee: false, isScheduleLocked: false,
  canAccept: false, canCancel: false, allowPartialAcceptance: false, canAcceptFull: false, eligibleClaimWindows: [],
};
const exchange: ShiftSwap = {
  ...base, id: 2, requestKind: "exchange", scheduleName: "F27", acceptedByEmployeeName: "Oleh Protsun",
  returnScheduleId: 35, returnScheduleName: "F35", returnShopName: "West", returnYear: 2026,
  returnMonth: 10, returnDayOfMonth: 6, returnFromTime: "09:00", returnToTime: "22:00", returnShiftHours: 13,
};
const open: ShiftSwap = { ...base, id: 3, status: "open", acceptedByEmployeeName: null, canCancel: true };
const callbacks = {
  onRetry: vi.fn(), onClose: vi.fn(), onView: vi.fn(), onCancel: vi.fn(), onDelete: vi.fn(),
};
const props = { open: true, swaps: [base, exchange, open], isLoading: false, isError: false, actionError: null,
  isActionPending: false, ...callbacks };

beforeEach(() => {
  setLanguage("en");
  vi.clearAllMocks();
  vi.stubGlobal("matchMedia", () => ({ matches: false }));
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

function list() {
  return within(screen.getByRole("region", { name: "Swaps" }));
}

function detail() {
  return within(screen.getByRole("region", { name: "Details" }));
}

test("shows counts and finds exchanges by either schedule, with both shifts in the detail pane", async () => {
  const user = userEvent.setup();
  render(<ContainerSwapsDialog {...props} />);
  expect(screen.getByRole("dialog", { name: "Container Swaps" })).toBeVisible();
  expect(screen.getByRole("tab", { name: "All 3" })).toHaveAttribute("aria-selected", "true");
  expect(list().getAllByRole("button")).toHaveLength(3);
  await user.click(screen.getByRole("tab", { name: "Exchange 1" }));
  expect(list().getAllByRole("button")).toHaveLength(1);
  expect(detail().getByRole("group", { name: "Judyta Noga" })).toHaveTextContent("F27");
  expect(detail().getByRole("group", { name: "Oleh Protsun" })).toHaveTextContent("F35");
  await user.type(screen.getByRole("searchbox"), "F35");
  expect(list().getAllByRole("button")).toHaveLength(1);
  await user.clear(screen.getByRole("searchbox"));
  await user.click(screen.getByRole("tab", { name: "Open 1" }));
  expect(list().getAllByRole("button")).toHaveLength(1);
  expect(detail().getByText("Giveaway to Oleh Protsun")).toBeVisible();
});

test("uses the selected swap for view, comparison, cancel and delete", async () => {
  const user = userEvent.setup();
  render(<ContainerSwapsDialog {...props} />);
  await user.click(detail().getByRole("button", { name: "View" }));
  expect(callbacks.onView).toHaveBeenCalledWith(base);
  const exchangeRow = list().getByRole("button", { name: /⇄/ });
  await user.click(exchangeRow);
  expect(exchangeRow).toHaveAttribute("aria-pressed", "true");
  await user.click(detail().getByRole("button", { name: "View Comparison" }));
  expect(callbacks.onView).toHaveBeenCalledWith(exchange);
  await user.click(screen.getByRole("tab", { name: "Open 1" }));
  await user.click(detail().getByRole("button", { name: "Cancel" }));
  expect(callbacks.onCancel).toHaveBeenCalledWith(open);
  await user.click(detail().getByRole("button", { name: "Delete" }));
  expect(callbacks.onDelete).toHaveBeenCalledWith(open);
  await user.click(screen.getByRole("button", { name: "Close" }));
  expect(callbacks.onClose).toHaveBeenCalledOnce();
});

test("shows transfer direction, visibility and action availability by status", async () => {
  const user = userEvent.setup();
  const accepted: ShiftSwap = { ...base, visibility: "private", acceptedByEmployeeName: "Actual Recipient" };
  const cancelled: ShiftSwap = { ...open, id: 4, visibility: "private", status: "cancelled" };
  render(<ContainerSwapsDialog {...props} swaps={[accepted, cancelled, open]} isActionPending />);

  await user.click(screen.getByRole("tab", { name: "Accepted 1" }));
  expect(list().getByRole("button", { name: /Judyta Noga → Actual Recipient/ })).toHaveTextContent("Private");
  expect(detail().getByText("Accepted")).toBeVisible();
  expect(detail().getByRole("button", { name: "View" })).toBeEnabled();
  expect(detail().queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();

  await user.click(screen.getByRole("tab", { name: "Cancelled 1" }));
  expect(list().getByRole("button", { name: /Judyta Noga → Oleh Protsun/ })).toHaveTextContent("Private");
  expect(detail().getByText("Cancelled")).toBeVisible();
  expect(detail().queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();

  await user.click(screen.getByRole("tab", { name: "Open 1" }));
  expect(list().getByRole("button")).toHaveTextContent("Public");
  expect(detail().getByText("Open")).toBeVisible();
  expect(detail().getByRole("button", { name: "Cancel" })).toBeDisabled();
  expect(detail().getByRole("button", { name: "Delete" })).toBeDisabled();
});

test("shows sourced Warsaw event dates and times, not shift dates or a fallback acceptance", async () => {
  vi.setSystemTime(new Date("2026-03-30T06:00:00Z"));
  const user = userEvent.setup();
  const recent = { ...base, id: 11, fromEmployeeName: "Recent worker", acceptedAtUtc: "2026-03-29T22:10:00Z" };
  const stillOpen = { ...open, id: 12, fromEmployeeName: "Open worker", refreshedAtUtc: "2026-03-29T21:59:00Z" };
  const cancelled: ShiftSwap = { ...base, id: 13, fromEmployeeName: "Cancelled worker", status: "cancelled", cancelledAtUtc: "2026-03-29T21:40:00Z" };
  const rejected: ShiftSwap = { ...base, id: 14, fromEmployeeName: "Rejected worker", status: "rejected", rejectedAtUtc: "2026-03-28T22:50:00Z" };
  const unknown = { ...base, id: 15, fromEmployeeName: "Undated worker", acceptedAtUtc: null };
  render(<ContainerSwapsDialog {...props} swaps={[unknown, rejected, stillOpen, cancelled, recent]} />);
  expect(list().getAllByRole("heading").map(heading => heading.textContent)).toEqual([
    "Today30 Mar 2026", "Yesterday29 Mar 2026", "28 Mar 2026", "Unknown date",
  ]);
  expect(list().getByRole("button", { name: /Recent worker/ })).toHaveAttribute("aria-pressed", "true");
  expect(detail().getByText("30 Mar 2026 · 00:10")).toBeVisible();
  expect(list().getByRole("button", { name: /Open worker/ })).toHaveTextContent("23:59");
  expect(list().getByRole("button", { name: /Cancelled worker/ })).toHaveTextContent("23:40");
  expect(list().getByRole("button", { name: /Rejected worker/ })).toHaveTextContent("23:50");
  await user.click(list().getByRole("button", { name: /Undated worker/ }));
  expect(detail().getByText("Unknown date")).toBeVisible();
  await user.type(screen.getByRole("searchbox"), "Recent 00:10");
  expect(list().getAllByRole("button")).toHaveLength(1);
  expect(list().getByRole("button", { name: /Recent worker/ })).toBeVisible();
});

test("supports loading, retry and empty results", async () => {
  const user = userEvent.setup();
  const { rerender } = render(<ContainerSwapsDialog {...props} isLoading />);
  expect(screen.getByRole("status")).toHaveTextContent("Loading swaps...");
  rerender(<ContainerSwapsDialog {...props} swaps={[]} isError />);
  await user.click(screen.getByRole("button", { name: "Retry" }));
  expect(callbacks.onRetry).toHaveBeenCalledOnce();
  rerender(<ContainerSwapsDialog {...props} swaps={[]} />);
  expect(screen.getByRole("status")).toHaveTextContent("No swaps in this container.");
});

test("locks background scrolling and closes on Escape", async () => {
  const user = userEvent.setup();
  const { rerender } = render(<ContainerSwapsDialog {...props} />);
  expect(document.body.style.overflow).toBe("hidden");
  await user.keyboard("{Escape}");
  expect(callbacks.onClose).toHaveBeenCalledOnce();
  rerender(<ContainerSwapsDialog {...props} open={false} />);
  expect(document.body.style.overflow).toBe("");
});

test("mobile opens a selected detail and restores focus on Back or Escape", async () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  const user = userEvent.setup();
  render(<ContainerSwapsDialog {...props} />);
  const dialog = screen.getByRole("dialog", { name: "Container Swaps" });
  const row = list().getByRole("button", { name: /⇄/ });
  expect(dialog).not.toHaveAttribute("data-mobile-detail");
  await user.click(row);
  expect(dialog).toHaveAttribute("data-mobile-detail");
  const back = screen.getByRole("button", { name: "Back" });
  expect(back).toHaveFocus();
  await user.click(back);
  expect(dialog).not.toHaveAttribute("data-mobile-detail");
  expect(row).toHaveFocus();
  await user.click(row);
  await user.keyboard("{Escape}");
  expect(dialog).not.toHaveAttribute("data-mobile-detail");
  expect(row).toHaveFocus();
  expect(callbacks.onClose).not.toHaveBeenCalled();
});
