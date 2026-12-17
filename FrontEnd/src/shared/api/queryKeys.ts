export const queryKeys = {
  urlop: {
    all: ["urlop"] as const,
    managerShopSummaries: () => ["urlop", "managerShopSummaries"] as const,
    employeeCalendar: () => ["urlop", "employeeCalendar"] as const,
    employeeApproved: (shopId: number, year: number, month: number) => ["urlop", "employeeApproved", shopId, year, month] as const,
    managerMonth: (shopId: number, year: number, month: number) => ["urlop", "managerMonth", shopId, year, month] as const,
    approved: (from: string, to: string, shopId?: number) => ["urlop", "approved", from, to, shopId ?? null] as const,
  },
  employmentContracts: { settings: () => ["employmentContracts", "settings"] as const },
  priorityGenerationSettings: {
    current: () => ["priorityGenerationSettings", "current"] as const,
  },
  publicHolidaySettings: {
    current: () => ["publicHolidaySettings", "current"] as const,
  },
  home: {
    navBadges: () => ["home", "navBadges"] as const,
    dashboard: (date?: string) => date ? ["home", "dashboard", date] as const : ["home", "dashboard"] as const,
    activity: () => ["home", "activity"] as const,
  },
  employeeUiState: {
    availabilityTimePresets: (employeeId: number) => ["employeeUiState", "availabilityTimePresets", employeeId] as const,
    current: () => ["employeeUiState", "current"] as const,
  },
  employeeProfile: {
    me: () => ["employeeProfile", "me"] as const,
  },
  managerProfile: {
    updating: () => ["managerProfile", "updating"] as const,
    me: () => ["managerProfile", "me"] as const,
    list: () => ["managerProfile", "list"] as const,
  },
  managerNotepad: {
    current: () => ["managerNotepad", "current"] as const,
    shareTargets: () => ["managerNotepad", "shareTargets"] as const,
    draftRecovery: () => ["managerNotepad", "draftRecovery"] as const,
    versions: (noteId: number) => ["managerNotepad", "versions", noteId] as const,
  },
  managerGraphFillColorBinds: {
    current: () => ["managerGraphFillColorBinds", "current"] as const,
  },
  managerGraphTextColorBinds: {
    current: () => ["managerGraphTextColorBinds", "current"] as const,
  },
  systemNews: {
    all: ["systemNews"] as const,
    visible: () => ["systemNews", "visible"] as const,
    admin: () => ["systemNews", "admin"] as const,
  },
  employeeAvailability: {
    all: ["employeeAvailability"] as const,
    list: () => ["employeeAvailability", "list"] as const,
    byId: (id: number) => ["employeeAvailability", "byId", id] as const,
  },
  employeeSchedules: {
    correctionCandidates: () => ["employeeSchedules", "correctionCandidates"] as const,
    all: ["employeeSchedules"] as const,
    list: () => ["employeeSchedules", "list"] as const,
    publicList: () => ["employeeSchedules", "publicCatalog"] as const,
    publicDetail: (scheduleId: number) => ["employeeSchedules", "publicDetail", scheduleId] as const,
  },
  shiftSwaps: {
    employeeApprovals: () => ["shiftSwaps", "employeeApprovals"] as const,
    graphApprovals: (containerId: number, graphId: number) => ["shiftSwaps", "graphApprovals", containerId, graphId] as const,
    graphApprovalById: (containerId: number, graphId: number, id: number) =>
      ["shiftSwaps", "graphApprovals", containerId, graphId, "request", id] as const,
    candidates: (params: object | null) => ["shiftSwaps", "returnCandidates", params] as const,
    preview: (payload: object | null) => ["shiftSwaps", "preview", payload] as const,
    all: ["shiftSwaps"] as const,
    employee: () => ["shiftSwaps", "employee"] as const,
    employees: () => ["shiftSwaps", "employees"] as const,
    employeeCorrections: () => ["shiftSwaps", "employeeCorrections"] as const,
    employeeCorrectionHistory: (beforeId?: number, reviewedSince?: string) =>
      ["shiftSwaps", "employeeCorrectionHistory", beforeId, reviewedSince] as const,
    graphCorrections: (containerId: number, graphId: number) => ["shiftSwaps", "graphCorrections", containerId, graphId] as const,
    graphCorrectionById: (containerId: number, graphId: number, id: number) =>
      ["shiftSwaps", "graphCorrections", containerId, graphId, "request", id] as const,
    correctionSettings: () => ["shiftSwaps", "correctionSettings"] as const,
    graphLog: (containerId: number, graphId: number) => ["shiftSwaps", "graphLog", containerId, graphId] as const,
    graphHighlightSetting: (containerId: number, graphId: number) => ["shiftSwaps", "graphHighlightSetting", containerId, graphId] as const,
    graphManualHighlightSetting: (containerId: number, graphId: number) => ["shiftSwaps", "graphManualHighlightSetting", containerId, graphId] as const,
    container: (containerId: number) => ["shiftSwaps", "container", containerId] as const,
  },
  employeeLaunches: { list: () => ["employeeLaunches", "list"] as const },
  workflowLogs: {
    all: ["workflowLogs"] as const,
    list: () => ["workflowLogs", "list"] as const,
    analyticsAll: ["workflowLogs", "analytics"] as const,
    analytics: (period: string) => ["workflowLogs", "analytics", period] as const,
    settings: () => ["workflowLogs", "settings"] as const,
  },
  communications: {
    all: ["communications"] as const,
    managerList: () => ["communications", "managerList"] as const,
    employeePendingAll: ["communications", "employeePending"] as const,
    employeePending: (employeeId: number) => ["communications", "employeePending", employeeId] as const,
  },
  employees: {
    all: ["employees"] as const,
    list: () => ["employees", "list"] as const,
    byId: (id: number) => ["employees", "byId", id] as const,
  },
  shops: {
    all: ["shops"] as const,
    list: () => ["shops", "list"] as const,
    byId: (id: number) => ["shops", "byId", id] as const,
  },
  health: {
    status: () => ["health", "status"] as const,
  },
  adminDb: {
    metadata: () => ["adminDb", "metadata"] as const,
    hash: () => ["adminDb", "hash"] as const,
  },
  regulations: {
    all: ["regulations"] as const,
    pending: (accountKey: string) => ["regulations", "pending", accountKey] as const,
    myHistory: (accountKey: string) => ["regulations", "history", "me", accountKey] as const,
    employeeHistory: (employeeId: number) => ["regulations", "history", "employee", employeeId] as const,
    admin: () => ["regulations", "admin"] as const,
    adminAcceptances: () => ["regulations", "admin", "acceptances"] as const,
  },
  containers: {
    all: ["containers"] as const,
    list: () => ["containers", "list"] as const,
    byId: (id: number) => ["containers", "byId", id] as const,
    graphs: (containerId: number) => ["containers", containerId, "graphs"] as const,
    schedulePresets: () => ["containers", "schedulePresets"] as const,
    graphById: (containerId: number, graphId: number) => ["containers", containerId, "graphs", graphId] as const,
    graphSlots: (containerId: number, graphId: number) => ["containers", containerId, "graphs", graphId, "slots"] as const,
    graphSlotsBatches: (containerId: number) => ["containers", containerId, "graphs", "slotsBatch"] as const,
    graphSlotsBatch: (containerId: number, graphIds: readonly number[]) =>
      ["containers", containerId, "graphs", "slotsBatch", ...graphIds] as const,
    graphEmployees: (containerId: number, graphId: number) => ["containers", containerId, "graphs", graphId, "employees"] as const,
    graphCellStyles: (containerId: number, graphId: number) => ["containers", containerId, "graphs", graphId, "cellStyles"] as const,
    graphVersions: (containerId: number, graphId: number) => ["containers", containerId, "graphs", graphId, "versions"] as const,
    graphRecordsPrefix: (containerId: number) => ["containers", containerId, "graphRecords"] as const,
    graphRecords: (containerId: number, graphIdsKey: string) => ["containers", containerId, "graphRecords", graphIdsKey] as const,
  },
  availabilityBinds: {
    all: ["availabilityBinds"] as const,
    list: () => ["availabilityBinds", "list"] as const,
    active: () => ["availabilityBinds", "active"] as const,
    byId: (id: number) => ["availabilityBinds", "byId", id] as const,
  },
  availabilityGroups: {
    all: ["availabilityGroups"] as const,
    list: () => ["availabilityGroups", "list"] as const,
    byId: (id: number) => ["availabilityGroups", "byId", id] as const,
    items: (id: number) => ["availabilityGroups", "items", id] as const,
    members: (id: number) => ["availabilityGroups", id, "members"] as const,
    slots: (id: number) => ["availabilityGroups", id, "slots"] as const,
    transferSources: (id: number, memberId: number) => ["availabilityGroups", id, "members", memberId, "transferSources"] as const,
    transferPreview: (employeeIdsKey: string, year: number, month: number, targetGroupId: number | null) =>
      ["availabilityGroups", "transferPreview", employeeIdsKey, year, month, targetGroupId ?? "new"] as const,
    transferHints: (id: number) => ["availabilityGroups", id, "transferHints"] as const,
  },
};
