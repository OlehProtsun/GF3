import type { EmployeeSchedule } from "@entities/employee-schedule/model/types";

export type ShiftCorrectionSchedule = Pick<
  EmployeeSchedule,
  "id" | "name" | "year" | "month" | "publicationStatus" | "lastUpdatedAtUtc" | "slots"
> & { shopName?: EmployeeSchedule["shopName"]; blockedSlotReasons?: Record<number, "pending_swap"> };

export type ShiftCorrectionStatus = "pending" | "approved" | "rejected" | "cancelled";

export type ShiftCorrectionRequest = {
  id: number;
  containerId: number;
  scheduleId: number;
  scheduleSlotId: number | null;
  isDayOffRequest: boolean;
  requestType?: "adjustShift" | "addShift" | "removeShift";
  originalShifts?: Array<{ slotId: number; fromTime: string; toTime: string }>;
  scheduleName: string;
  shopName: string;
  year: number;
  month: number;
  dayOfMonth: number;
  employeeId: number;
  employeeName: string;
  originalFromTime: string | null;
  originalToTime: string | null;
  requestedFromTime: string | null;
  requestedToTime: string | null;
  comment: string | null;
  status: ShiftCorrectionStatus;
  createdAtUtc: string;
  reviewedAtUtc?: string | null;
  isCellLocked?: boolean;
  activeGraphCellValue?: string | null;
  cancelledAtUtc?: string | null;
  reviewedByManagerName?: string | null;
};

export type ShiftCorrectionHistory = {
  items: ShiftCorrectionRequest[];
  nextBeforeId: number | null;
};

export type CreateShiftCorrectionInput = {
  scheduleId: number;
  comment?: string | null;
} & (
  | ({ requestType?: never; requestedFromTime: string; requestedToTime: string } &
    ({ scheduleSlotId: number; dayOfMonth?: never } | { dayOfMonth: number; scheduleSlotId?: never }))
  | { requestType: "removeShift"; dayOfMonth: number; scheduleSlotId?: never; requestedFromTime?: never; requestedToTime?: never }
);

export type ShiftCorrectionSetting = {
  highlightColor: string;
};
