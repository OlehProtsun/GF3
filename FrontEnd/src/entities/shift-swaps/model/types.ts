export type ShiftSwapStatus = "open" | "accepted" | "cancelled" | "rejected";
export type ShiftSwapVisibility = "public" | "private";

export type ShiftSwapScheduleSnapshotRow = {
  employeeId: number;
  employeeName: string;
  kind: "employee" | "manual";
  dayValues: Record<number, string>;
};

export type ShiftSwapScheduleSnapshot = {
  rows: ShiftSwapScheduleSnapshotRow[];
};

export type ShiftSwap = {
  activeGraphCells?: Array<{
    scheduleId: number;
    year: number;
    month: number;
    employeeId: number;
    dayOfMonth: number;
    value: string;
  }>;
  isAwaitingManagerApproval?: boolean;
  pickupApprovalPolicyApplies?: boolean;
  requiresManagerApproval?: boolean;
  canRequestManagerApproval?: boolean;
  approvalPendingForCurrentEmployee?: boolean;
  allowPartialAcceptance: boolean;
  canAcceptFull: boolean;
  eligibleClaimWindows: Array<{ fromTime: string; toTime: string }>;
  requestKind?: "give" | "exchange";
  returnScheduleId?: number | null;
  returnScheduleSlotId?: number | null;
  returnScheduleName?: string | null;
  returnShopName?: string | null;
  returnYear?: number | null;
  returnMonth?: number | null;
  returnDayOfMonth?: number | null;
  returnFromTime?: string | null;
  returnToTime?: string | null;
  returnShiftHours?: number | null;
  returnBeforeSnapshot?: ShiftSwapScheduleSnapshot | null;
  returnAfterSnapshot?: ShiftSwapScheduleSnapshot | null;
  currentEmployeeProjectedMonths?: ShiftSwapPreviewMonthStats[] | null;
  id: number;
  scheduleId: number;
  scheduleSlotId: number;
  scheduleName: string;
  containerName: string;
  shopName: string;
  year: number;
  month: number;
  dayOfMonth: number;
  fromTime: string;
  toTime: string;
  fromEmployeeId?: number | null;
  fromEmployeeName: string;
  targetEmployeeId?: number | null;
  targetEmployeeName?: string | null;
  acceptedByEmployeeId?: number | null;
  acceptedByEmployeeName?: string | null;
  visibility: ShiftSwapVisibility;
  status: ShiftSwapStatus;
  createdAtUtc: string;
  refreshedAtUtc?: string | null;
  overdueAtUtc?: string | null;
  autoCancelAtUtc?: string | null;
  overdueNotifiedAtUtc?: string | null;
  lifecycleObservedAtUtc?: string | null;
  manualOfferRefreshStatus?: "available" | "finished" | "unavailable" | null;
  isFinished?: boolean;
  acceptedAtUtc?: string | null;
  rejectedAtUtc?: string | null;
  cancelledAtUtc?: string | null;
  rejectedByEmployeeId?: number | null;
  shiftHours: number;
  currentEmployeeHoursBefore: number;
  currentEmployeeHoursAfter: number;
  currentEmployeeWorkDaysBefore: number;
  currentEmployeeWorkDaysAfter: number;
  currentEmployeeFreeDaysBefore: number;
  currentEmployeeFreeDaysAfter: number;
  fromEmployeeHoursBefore: number;
  fromEmployeeHoursAfter: number;
  isManagerCreated: boolean;
  manualColumnId?: number | null;
  manualColumnName?: string | null;
  isCreatedByCurrentEmployee: boolean;
  isScheduleLocked: boolean;
  canAccept: boolean;
  acceptanceUnavailableReason?: string | null;
  canCancel: boolean;
  canReject?: boolean;
  beforeSnapshot?: ShiftSwapScheduleSnapshot | null;
  afterSnapshot?: ShiftSwapScheduleSnapshot | null;
};

export type ShiftSwapEmployee = {
  requiresWholeEightHourShifts?: boolean;
  id: number;
  firstName: string;
  lastName: string;
  displayName: string;
};

export type CreateShiftSwapInput = {
  allowPartialAcceptance?: boolean;
  requestKind?: "give" | "exchange";
  returnScheduleId?: number;
  returnScheduleSlotId?: number;
  returnFromTime?: string;
  returnToTime?: string;
  scheduleId: number;
  scheduleSlotId: number;
  fromTime: string;
  toTime: string;
  targetEmployeeId?: number | null;
};

export type SwapWizardRequest = CreateShiftSwapInput & (
  | { requestKind: "give"; returnScheduleId?: never; returnScheduleSlotId?: never; returnFromTime?: never; returnToTime?: never }
  | { requestKind: "exchange"; targetEmployeeId: number; returnScheduleId: number; returnScheduleSlotId: number; returnFromTime: string; returnToTime: string }
);

export type ShiftSwapEligibleWindow = { fromTime: string; toTime: string };

export type ShiftSwapReturnCandidate = {
  requiresWholeShift?: boolean;
  scheduleId: number; scheduleName: string; shopName: string;
  year: number; month: number; dayOfMonth: number; slotId: number;
  fromTime: string; toTime: string; durationMinutes: number;
  canSelect: boolean; unavailableReason?: string | null;
  suggestedFromTime?: string | null; suggestedToTime?: string | null;
  eligibleWindows?: ShiftSwapEligibleWindow[];
  reservedWindows?: ShiftSwapEligibleWindow[];
};
export type ShiftSwapReturnCandidatePage = {
  items: ShiftSwapReturnCandidate[]; page: number; pageSize: number; hasMore: boolean;
};
export type ShiftSwapCandidateParams = {
  sourceScheduleId: number; sourceSlotId: number; fromTime: string; toTime: string;
  targetEmployeeId: number; page?: number; pageSize?: number;
};
export type ShiftSwapPreviewMonthStats = {
  year: number; month: number; hoursBefore: number; hoursAfter: number;
  workDaysBefore: number; workDaysAfter: number; freeDaysBefore: number; freeDaysAfter: number;
};
type ShiftSwapPreviewParticipant = { id: number; name: string };
type ShiftSwapPreviewPeriod = { fromTime: string; toTime: string };
export type ShiftSwapPreviewChange = {
  scheduleId: number;
  scheduleName: string;
  shopName: string;
  date: string;
  currentOwner: ShiftSwapPreviewParticipant;
  originalInterval: ShiftSwapPreviewPeriod;
  transferredInterval: ShiftSwapPreviewPeriod;
  proposedRecipient?: ShiftSwapPreviewParticipant | null;
  remainingIntervals: ShiftSwapPreviewPeriod[];
};
export type ShiftSwapPreviewDay = {
  employeeId: number | null;
  date: string;
  before: ShiftSwapPreviewDayInterval[] | null;
  after: ShiftSwapPreviewDayInterval[];
};
type ShiftSwapPreviewDayInterval = ShiftSwapPreviewPeriod & {
  scheduleId: number;
  scheduleName: string;
  shopName: string;
  kind: "unchanged" | "changed" | "received";
};

export type ShiftSwapOfferPreview = {
  requiresManagerException?: boolean;
  managerExceptionReason?: string | null;
  minimumMinutes?: number | null;
  projectedMinutes?: number | null;
  allowPartialAcceptance: boolean;
  requestKind: "give" | "exchange"; targetEmployeeId?: number | null; targetEmployeeName: string;
  source: ShiftSwapReturnCandidate; return?: ShiftSwapReturnCandidate | null;
  projectedMonths: ShiftSwapPreviewMonthStats[]; isValid: boolean; unavailableReason?: string | null;
  shiftChanges?: ShiftSwapPreviewChange[];
  dailyChanges?: ShiftSwapPreviewDay[];
};

export type CreateManagerShiftSwapInput = {
  allowPartialAcceptance: boolean;
  containerId: number;
  graphId: number;
  manualColumnId: number;
  dayOfMonth: number;
  fromTime: string;
  toTime: string;
  targetEmployeeId?: number | null;
};

export type ShiftSwapHighlightSetting = {
  highlightColor: string;
};

export type AcceptShiftSwapInput = { id: number; fromTime?: string; toTime?: string };
