import type {
  Container,
  Graph,
  GraphCellLock,
  GraphCellStyle,
  GraphEmployee,
  GraphSlot,
  SchedulePreset,
  SchedulePresetEmployee,
} from "@entities/containers/model/types";

export type ContainerDto = Container;
export type GraphDto = Graph;
export type GraphSlotDto = GraphSlot;
export type GraphEmployeeDto = GraphEmployee;
export type GraphCellStyleDto = GraphCellStyle;
export type SchedulePresetDto = SchedulePreset;
export type SchedulePresetEmployeeDto = SchedulePresetEmployee;

export type GraphVersionDto = {
  id: number;
  parentVersionId?: number | null;
  versionNumber: number;
  branchName: string;
  createdAtUtc: string;
  authorName: string;
  employeeCount: number;
  slotCount: number;
  cellStyleCount: number;
  isCurrent: boolean;
};

export type GraphVersionTreeDto = {
  currentVersionId?: number | null;
  versions: GraphVersionDto[];
};

export type SaveContainerDto = { name: string; note?: string };
export type UpdateGraphsPublicationDto = {
  publicationStatus: Graph["publicationStatus"];
  allowSwap?: boolean | null;
};
export type SaveGraphDto = {
  shopId: number;
  name: string;
  year: number;
  month: number;
  publicationStatus?: Graph["publicationStatus"];
  allowSwap?: boolean;
  peoplePerShift: number;
  shift1Time: string;
  shift2Time: string;
  maxHoursPerEmpMonth: number;
  maxConsecutiveDays: number;
  maxConsecutiveFull: number;
  maxFullPerMonth: number;
  note?: string;
  availabilityGroupId?: number | null;
};

// Only the create response can rebind a preview receipt from a new draft to its assigned graph id.
export type GenerationReceiptDto = { generationReceipt?: string | null };
export type GenerateGraphRequestDto = { overwrite?: boolean; dryRun?: boolean; returnSlots?: boolean };
export type GenerateGraphPreviewEmployeeDto = {
  isPriority?: boolean;
  employeeId: number;
  minHoursMonth?: number | null;
  displayOrder: number;
};
export type GenerateGraphPreviewRequestDto = {
  graphId?: number | null;
  graph: SaveGraphDto;
  employees: GenerateGraphPreviewEmployeeDto[];
  expectedLockedCells?: GraphCellLock[];
  fixedCells?: Array<GraphCellLock & { intervals: Array<{ fromTime: string; toTime: string }> }>;
};
export type GenerateGraphResponseDto = GenerationReceiptDto & {
  containerId: number;
  graphId: number;
  generatedSlotsCount: number;
  writtenSlotsCount: number;
  slots?: GraphSlotDto[];
};

export type SaveGraphSlotDto = {
  existingSlotId?: number;
  dayOfMonth: number;
  slotNo: number;
  fromTime: string;
  toTime: string;
  employeeId?: number | null;
  status: number | string;
};

export type ReplaceGraphSlotsDto = GenerationReceiptDto & {
  expectedAssignments?: string;
  expectedLockedCells?: GraphCellLock[];
  lockedCells?: GraphCellLock[];
  notePatch?: { expected: string | null; value: string | null };
  slots?: SaveGraphSlotDto[];
};

export type SaveGraphEmployeeDto = {
  isPriority?: boolean;
  employeeId: number;
  minHoursMonth?: number | null;
  displayOrder: number;
};

export type SaveSchedulePresetEmployeeDto = {
  employeeId: number;
  minHoursMonth: number;
};

export type SaveSchedulePresetDto = {
  name: string;
  scheduleName: string;
  shopId: number;
  year: number;
  month: number;
  peoplePerShift: number;
  shift1Time: string;
  shift2Time: string;
  maxHoursPerEmpMonth: number;
  maxConsecutiveDays: number;
  maxConsecutiveFull: number;
  maxFullPerMonth: number;
  availabilityGroupId?: number | null;
  employees: SaveSchedulePresetEmployeeDto[];
};

export type UpsertGraphCellStyleDto = {
  dayOfMonth: number;
  employeeId: number;
  backgroundColorArgb?: number | null;
  textColorArgb?: number | null;
};

export type GraphCellStyleFieldPatchDto = {
  employeeId: number;
  dayOfMonth: number;
  changeBackgroundColor: boolean;
  expectedBackgroundColorArgb?: number | null;
  backgroundColorArgb?: number | null;
  changeTextColor: boolean;
  expectedTextColorArgb?: number | null;
  textColorArgb?: number | null;
};

export type BatchUpdateGraphCellStylesDto = { changes: GraphCellStyleFieldPatchDto[] };

export type ManagerGraphFillColorBindDto = {
  id: number;
  key: string;
  fillColor: string;
};

export type SaveManagerGraphFillColorBindDto = {
  key: string;
  fillColor: string;
};

export type ManagerGraphTextColorBindDto = {
  id: number;
  key: string;
  textColor: string;
};

export type SaveManagerGraphTextColorBindDto = {
  key: string;
  textColor: string;
};
