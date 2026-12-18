import { t } from "@shared/i18n";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useEffectEvent,
  useMemo,
  useRef,
  useState,
  type PropsWithChildren,
} from "react";
import { HubConnectionBuilder, HubConnectionState, LogLevel, type HubConnection } from "@microsoft/signalr";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useAuth } from "@app/providers/AuthProvider";
import type {
  Employee,
  EmployeePresenceUpdate,
} from "@entities/employees/model/types";
import type { WorkflowLog } from "@entities/workflow-logs";
import {
  buildApiUrl,
  getAuthAccessToken,
} from "@shared/api/httpClient";
import { queryKeys } from "@shared/api/queryKeys";
import { deferGraphRealtimeRefresh } from "@shared/api/graphSaveTraffic";
import {
  getEmployeeAvailabilityNotificationId,
  getEmployeeOpenShiftNotificationId,
  getEmployeeOpenShiftScheduleNotificationId,
  getEmployeeScheduleNotificationId,
  getEmployeeSwapAcceptedNotificationId,
  getEmployeeSwapNotificationId,
} from "@shared/lib/employeeNotificationReadState";
import { isDev } from "@shared/lib/isDev";
import { getPwaLaunchMode } from "@shared/lib/pwaDisplayMode";
import { createForegroundActivitySender, foregroundPulseIntervalMs } from "./foregroundActivity";

const presenceHubMethodName = "PresenceChanged";
const scheduleChangedMethodName = "ScheduleChanged";
const managerDataChangedMethodName = "ManagerDataChanged";
const shiftSwapsChangedMethodName = "ShiftSwapsChanged";
const workflowLogCreatedMethodName = "WorkflowLogCreated";
const scheduleEditLockChangedMethodName = "ScheduleEditLockChanged";
const managerEditLockChangedMethodName = "ManagerEditLockChanged";
const sessionRevokedMethodName = "SessionRevoked";
const setManagerEditLocksMethodName = "SetManagerEditLocks";
const getActiveScheduleEditLocksMethodName = "GetActiveScheduleEditLocks";
const recordAppVisitMethodName = "RecordAppVisit";
const recordForegroundActivityMethodName = "RecordForegroundActivity";
const managerEditLockCheckTimeoutMs = 8000;

type ScheduleChangedUpdate = {
  containerId: number;
  graphId: number;
  reason: string;
  changedAtUtc: string;
};

type ManagerDataChangedUpdate = {
  resourceType: string;
  resourceId?: string | null;
  containerId?: number | null;
  graphId?: number | null;
  reason: string;
  changedAtUtc: string;
};

type ShiftSwapsChangedUpdate = {
  containerId?: number | null;
  graphId?: number | null;
  scheduleId?: number | null;
  shiftSwapId?: number | null;
  reason: string;
  changedAtUtc: string;
};

type ScheduleEditLockChangedUpdate = {
  containerId: number;
  graphId: number;
  isLocked: boolean;
  lockedBy?: string | null;
  lockedByManagerId?: number | null;
  changedAtUtc: string;
};

type EmployeeSessionRevokedUpdate = {
  employeeId: number;
  revokedAtUtc: string;
};

type ScheduleEditLockTarget = {
  containerId: number;
  graphId: number;
};

export type ManagerEditLockTarget = {
  resourceType: string;
  resourceId: string;
  containerId?: number | null;
  graphId?: number | null;
};

export type ManagerEditLockState = ManagerEditLockTarget & {
  isLocked: boolean;
  lockedBy?: string | null;
  lockedByManagerId?: number | null;
  changedAtUtc: string;
  sequence: number;
};

type ScheduleLockSnapshot = { sequence: number; states: ManagerEditLockState[] };

export type EmployeeRealtimeNotification = {
  id: string;
  kind: "schedule" | "availability" | "shiftSwap";
  reason: string;
  occurredAtUtc: string;
  containerId?: number | null;
  graphId?: number | null;
  scheduleId?: number | null;
  availabilityId?: number | null;
  shiftSwapId?: number | null;
};

type RealtimeContextValue = {
  setScheduleEditLocks: (locks: ScheduleEditLockTarget[]) => Promise<ManagerEditLockState[]>;
  setManagerEditLocks: (locks: ManagerEditLockTarget[]) => Promise<ManagerEditLockState[]>;
  managerEditLocks: Record<string, ManagerEditLockState>;
  scheduleLocks: ReadonlyMap<string, ManagerEditLockState> | null;
  lockResponse: { targetKey: string; states: ManagerEditLockState[] } | null;
  lockConnectionGeneration: number;
  notifications: EmployeeRealtimeNotification[];
  clearNotifications: () => void;
};

const RealtimeContext = createContext<RealtimeContextValue>({
  setScheduleEditLocks: async () => [],
  setManagerEditLocks: async () => [],
  managerEditLocks: {},
  scheduleLocks: null,
  lockResponse: null,
  lockConnectionGeneration: 0,
  notifications: [],
  clearNotifications: () => undefined,
});

export function useRealtime() {
  return useContext(RealtimeContext);
}

export const managerEditResourceTypes = {
  schedule: "schedule",
  availabilityGroup: "availability-group",
  employee: "employee",
  shop: "shop",
  container: "container",
  availabilityBind: "availability-bind",
  managerProfile: "manager-profile",
  communication: "communication",
} as const;

export function buildManagerEditLockKey(target: Pick<ManagerEditLockTarget, "resourceType" | "resourceId">) {
  return `${target.resourceType.trim().toLowerCase()}:${target.resourceId.trim()}`;
}

export function buildManagerEditLockMessage(state: ManagerEditLockState | null | undefined, fallbackName: string) {
  const lockedBy = state?.lockedBy?.trim() || t("another manager");
  return t("{0} is currently being edited by {1}. You cannot edit it right now.", fallbackName, lockedBy);
}

function scheduleToManagerEditLockTarget(target: ScheduleEditLockTarget): ManagerEditLockTarget {
  return {
    resourceType: managerEditResourceTypes.schedule,
    resourceId: `${target.containerId}:${target.graphId}`,
    containerId: target.containerId,
    graphId: target.graphId,
  };
}

export function useScheduleLockObservation() {
  const { scheduleLocks } = useRealtime();
  const { session } = useAuth();
  const managerId = session?.managerId;
  const applies = session?.role === "manager" && (session.workspaceMode ?? "pc") === "pc";

  const isLockedByOther = useCallback((containerId: number, graphId: number) => {
    const state = scheduleLocks?.get(`${containerId}:${graphId}`);
    return applies && Boolean(state?.isLocked &&
      (state.lockedByManagerId == null || state.lockedByManagerId !== managerId));
  }, [applies, managerId, scheduleLocks]);

  return { isReady: !applies || scheduleLocks != null, isLockedByOther };
}

function managerEditLockStatesEqual(left: ManagerEditLockState | undefined, right: ManagerEditLockState) {
  if (!left) {
    return false;
  }

  return (
    left.resourceType === right.resourceType &&
    left.resourceId === right.resourceId &&
    left.containerId === right.containerId &&
    left.graphId === right.graphId &&
    left.isLocked === right.isLocked &&
    left.lockedBy === right.lockedBy &&
    left.lockedByManagerId === right.lockedByManagerId &&
    left.changedAtUtc === right.changedAtUtc &&
    left.sequence === right.sequence
  );
}

function managerEditLockStatesCoverTargets(targets: ManagerEditLockTarget[], states: ManagerEditLockState[]) {
  const stateKeys = new Set(states.map(buildManagerEditLockKey));
  return targets.every(target => stateKeys.has(buildManagerEditLockKey(target)));
}

function managerEditLockTargetKey(targets: ManagerEditLockTarget[]) {
  return targets.map(buildManagerEditLockKey).sort().join("|");
}

export function useManagerEditLocks(targets: ManagerEditLockTarget[], releaseOnFailure = false) {
  const { setManagerEditLocks, managerEditLocks, scheduleLocks, lockResponse, lockConnectionGeneration } = useRealtime();
  const { session } = useAuth();
  const setManagerEditLocksRef = useRef(setManagerEditLocks);
  const targetKey = useMemo(
    () => managerEditLockTargetKey(targets),
    [targets],
  );
  const stableTargets = useMemo(() => targets, [targetKey]);
  const [resolvedTargetKey, setResolvedTargetKey] = useState("");
  const [timedOut, setTimedOut] = useState<{ key: string; generation: number } | null>(null);
  const [failure, setFailure] = useState<{ key: string; state: ManagerEditLockState | null } | null>(null);

  useEffect(() => {
    setManagerEditLocksRef.current = setManagerEditLocks;
  }, [setManagerEditLocks]);

  useEffect(() => {
    if (!targetKey) return;
    let isDisposed = false;
    setResolvedTargetKey("");
    setFailure(null);

    void setManagerEditLocksRef.current(stableTargets).then((states) => {
      if (
        !isDisposed &&
        managerEditLockStatesCoverTargets(stableTargets, states)
      ) {
        setResolvedTargetKey(targetKey);
      }
    });

    return () => {
      isDisposed = true;
      void setManagerEditLocksRef.current([]);
    };
  }, [stableTargets, targetKey]);

  useEffect(() => {
    if (!targetKey) return;
    const timer = window.setTimeout(() => {
      setTimedOut({ key: targetKey, generation: lockConnectionGeneration });
    }, managerEditLockCheckTimeoutMs);
    return () => window.clearTimeout(timer);
  }, [lockConnectionGeneration, targetKey]);

  const states = useMemo(
    () => stableTargets
      .map(target => managerEditLocks[buildManagerEditLockKey(target)])
      .filter((state): state is ManagerEditLockState => Boolean(state)),
    [managerEditLocks, stableTargets],
  );
  const hasLockStateForEveryTarget = targetKey.length > 0 && stableTargets.every(target =>
    Boolean(managerEditLocks[buildManagerEditLockKey(target)]),
  );
  const hasTimedOut = timedOut?.key === targetKey && timedOut.generation === lockConnectionGeneration;
  const isWaitingForLockResponse = (
    targetKey.length > 0 &&
    resolvedTargetKey !== targetKey &&
    !hasLockStateForEveryTarget &&
    !hasTimedOut
  );
  const acknowledgedStates = lockResponse?.targetKey === targetKey ? lockResponse.states : null;
  const hasAcknowledgedLocks = !targetKey || Boolean(
    session?.managerId != null && acknowledgedStates &&
    managerEditLockStatesCoverTargets(stableTargets, acknowledgedStates) &&
    acknowledgedStates.every(state => {
      if (!state.isLocked || state.lockedByManagerId !== session.managerId) return false;
      if (state.resourceType !== managerEditResourceTypes.schedule) return true;
      const latest = scheduleLocks
        ? scheduleLocks.get(state.resourceId)
        : managerEditLocks[buildManagerEditLockKey(state)];
      return latest?.isLocked && latest.lockedByManagerId === session.managerId;
    }),
  );
  const foreignState = (releaseOnFailure ? acknowledgedStates ?? [] : states).find(state =>
    state.isLocked &&
    (
      state.lockedByManagerId == null ||
      session?.managerId == null ||
      state.lockedByManagerId !== session.managerId
    ),
  ) ?? null;
  const acquisitionFailure = failure?.key === targetKey ? failure : null;

  useEffect(() => {
    if (!releaseOnFailure || !targetKey || hasAcknowledgedLocks || acquisitionFailure ||
        (!acknowledgedStates && !hasTimedOut)) return;
    setFailure({ key: targetKey, state: foreignState });
    void setManagerEditLocksRef.current([]);
  }, [acknowledgedStates, acquisitionFailure, foreignState, hasAcknowledgedLocks, hasTimedOut, releaseOnFailure, targetKey]);

  const lockedByOtherState = acquisitionFailure?.state ?? foreignState;

  return {
    states,
    lockedByOtherState,
    isLockedByOther: lockedByOtherState !== null,
    isCheckingLocks: releaseOnFailure
      ? !hasAcknowledgedLocks && !acquisitionFailure && !acknowledgedStates && !hasTimedOut
      : lockedByOtherState === null && isWaitingForLockResponse,
    hasAcknowledgedLocks: hasAcknowledgedLocks && !acquisitionFailure,
  };
}

function invalidateRealtimeQuery(queryClient: QueryClient, queryKey: readonly unknown[]) {
  void queryClient.invalidateQueries({
    queryKey,
  });
}

function invalidateRealtimeBaselineQueries(queryClient: QueryClient) {
  invalidateRealtimeQuery(queryClient, queryKeys.home.dashboard());
  invalidateRealtimeQuery(queryClient, queryKeys.home.activity());
  invalidateRealtimeQuery(queryClient, queryKeys.home.navBadges());
  invalidateRealtimeQuery(queryClient, queryKeys.containers.all);
  invalidateRealtimeQuery(queryClient, queryKeys.employeeSchedules.all);
  invalidateRealtimeQuery(queryClient, queryKeys.shiftSwaps.all);
  invalidateRealtimeQuery(queryClient, queryKeys.workflowLogs.all);
  invalidateRealtimeQuery(queryClient, queryKeys.employeeLaunches.list());
  invalidateRealtimeQuery(queryClient, queryKeys.employeeAvailability.all);
  invalidateRealtimeQuery(queryClient, queryKeys.employeeUiState.current());
}

function invalidateGraphRealtimeQueries(queryClient: QueryClient, graphs: Map<number, Set<number>>) {
  const { containers } = queryKeys;
  let refreshed = false;
  for (const [containerId, queued] of graphs) {
    const ids = new Set([...queued].filter(id => !deferGraphRealtimeRefresh(queryClient, containerId, id)));
    if (!ids.size) continue;
    refreshed = true;
    queryClient.invalidateQueries({ queryKey: containers.graphs(containerId), exact: true });
    for (const id of ids) {
      for (const key of [containers.graphById, containers.graphSlots, containers.graphEmployees, containers.graphCellStyles, containers.graphVersions]) {
        queryClient.invalidateQueries({ queryKey: key(containerId, id), exact: true });
      }
    }
    const batches = containers.graphSlotsBatches(containerId);
    queryClient.invalidateQueries({
      queryKey: batches,
      predicate: ({ queryKey }) => queryKey.slice(batches.length).some(id => typeof id === "number" && ids.has(id)),
    });
    invalidateRealtimeQuery(queryClient, containers.graphRecordsPrefix(containerId));
  }
  if (refreshed) {
    invalidateRealtimeQuery(queryClient, queryKeys.home.dashboard());
    invalidateRealtimeQuery(queryClient, queryKeys.home.activity());
    invalidateRealtimeQuery(queryClient, queryKeys.home.navBadges());
    invalidateRealtimeQuery(queryClient, queryKeys.employeeSchedules.all);
    invalidateRealtimeQuery(queryClient, queryKeys.shiftSwaps.all);
  }
}

function patchEmployeePresence<T extends Pick<Employee, "id" | "isOnline" | "lastLoginAtUtc">>(
  employee: T,
  update: EmployeePresenceUpdate,
): T {
  if (employee.id !== update.employeeId) {
    return employee;
  }

  return {
    ...employee,
    isOnline: update.isOnline,
    lastLoginAtUtc: update.lastLoginAtUtc ?? employee.lastLoginAtUtc,
  };
}

export function PresenceProvider({ children }: PropsWithChildren) {
  const queryClient = useQueryClient();
  const { status, session, logout } = useAuth();
  const managerPcMode = session?.role === "manager" && (session.workspaceMode ?? "pc") === "pc";
  const managerPhoneMode = session?.role === "manager" && session.workspaceMode === "phone";
  const connectionRef = useRef<HubConnection | null>(null);
  const recordedVisit = useRef<{ actor: string; done: boolean; pending: boolean } | null>(null);
  const [lockConnectionGeneration, setLockConnectionGeneration] = useState(0);
  const lockRequestVersion = useRef(0);
  const desiredManagerEditLocksRef = useRef<ManagerEditLockTarget[]>([]);
  const [lockResponse, setLockResponse] = useState<RealtimeContextValue["lockResponse"]>(null);
  const [managerEditLocks, setManagerEditLocksState] = useState<Record<string, ManagerEditLockState>>({});
  const [scheduleLocks, setScheduleLocks] = useState<ReadonlyMap<string, ManagerEditLockState> | null>(null);
  const scheduleLockObservation = useRef({
    sequence: -1,
    states: new Map<string, ManagerEditLockState>(),
  });
  const [notifications, setNotifications] = useState<EmployeeRealtimeNotification[]>([]);

  useEffect(() => {
    if (status !== "authenticated" || !managerPcMode) {
      desiredManagerEditLocksRef.current = [];
      setManagerEditLocksState({});
    }
  }, [managerPcMode, status]);

  useEffect(() => {
    setNotifications([]);
  }, [session?.role, session?.userName, session?.employeeId]);

  const pushEmployeeNotification = useEffectEvent((notification: EmployeeRealtimeNotification) => {
    if (session?.role !== "employee") {
      return;
    }

    setNotifications(current => [
      notification,
      ...current.filter(item => item.id !== notification.id),
    ].slice(0, 80));
  });

  const applyPresenceUpdate = useEffectEvent((update: EmployeePresenceUpdate) => {
    const employeeQueryKey = queryKeys.employees.byId(update.employeeId);
    const employeeState = queryClient.getQueryState<Employee>(employeeQueryKey);
    if (employeeState.data) {
      queryClient.setQueryData(employeeQueryKey, patchEmployeePresence(employeeState.data, update));
    }

    invalidateRealtimeQuery(queryClient, queryKeys.employees.all);
    if (session?.isSystemManager === true && managerPcMode)
      invalidateRealtimeQuery(queryClient, queryKeys.employeeLaunches.list());
  });

  const queuedGraphRefreshes = useRef(new Map<number, Set<number>>());
  const graphRefreshTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => () => {
    clearTimeout(graphRefreshTimer.current);
    queuedGraphRefreshes.current = new Map();
  }, [queryClient, session?.role, session?.managerId, session?.employeeId]);

  const queueScheduleRefresh = (containerId: number, graphId: number) => {
    if (deferGraphRealtimeRefresh(queryClient, containerId, graphId)) return;
    const ids = queuedGraphRefreshes.current.get(containerId) ?? new Set<number>();
    ids.add(graphId);
    queuedGraphRefreshes.current.set(containerId, ids);
    clearTimeout(graphRefreshTimer.current);
    graphRefreshTimer.current = setTimeout(() => {
      const graphs = queuedGraphRefreshes.current;
      queuedGraphRefreshes.current = new Map();
      invalidateGraphRealtimeQueries(queryClient, graphs);
    }, 300);
  };

  const applyScheduleChanged = useEffectEvent((update: ScheduleChangedUpdate) => {
    queueScheduleRefresh(update.containerId, update.graphId);

    if (update.reason === "manager-schedule-published") {
      pushEmployeeNotification({
        id: getEmployeeScheduleNotificationId(update.graphId),
        kind: "schedule",
        reason: update.reason,
        occurredAtUtc: update.changedAtUtc,
        containerId: update.containerId,
        graphId: update.graphId,
        scheduleId: update.graphId,
      });
    }
  });

  const applyManagerDataChanged = useEffectEvent((update: ManagerDataChangedUpdate) => {
    if (update.resourceType === "manager-notepad") {
      if (managerPcMode) invalidateRealtimeQuery(queryClient, queryKeys.managerNotepad.current());
      return;
    }
    if (update.resourceType === "workflow-logs") {
      if (session?.isSystemManager === true && managerPcMode) {
        invalidateRealtimeQuery(queryClient, queryKeys.workflowLogs.all);
      }
      return;
    }
    if (update.resourceType === "employee-launches") {
      invalidateRealtimeQuery(queryClient, queryKeys.employeeLaunches.list());
      return;
    }
    // The update response installs the replacement token before refreshing the profile/list.
    if (update.resourceType === managerEditResourceTypes.managerProfile &&
        update.reason === "manager-profile-updated" &&
        Number(update.resourceId) === session?.managerId &&
        queryClient.getQueryState<boolean>(queryKeys.managerProfile.updating()).data) {
      return;
    }
    if (update.resourceType === managerEditResourceTypes.schedule) {
      if (update.containerId != null && update.graphId != null) queueScheduleRefresh(update.containerId, update.graphId);
      return;
    }
    invalidateRealtimeBaselineQueries(queryClient);

    const parsedResourceId = update.resourceId ? Number(update.resourceId) : null;
    const resourceId = Number.isFinite(parsedResourceId) ? parsedResourceId : null;

    switch (update.resourceType) {
      case "urlop":
        invalidateRealtimeQuery(queryClient, queryKeys.urlop.all);
        invalidateRealtimeQuery(queryClient, queryKeys.employeeAvailability.all);
        invalidateRealtimeQuery(queryClient, queryKeys.employeeSchedules.all);
        invalidateRealtimeQuery(queryClient, queryKeys.containers.all);
        invalidateRealtimeQuery(queryClient, queryKeys.availabilityGroups.all);
        break;
      case "employment-contract-settings":
        invalidateRealtimeQuery(queryClient, queryKeys.employmentContracts.settings());
        invalidateRealtimeQuery(queryClient, queryKeys.employeeAvailability.all);
        invalidateRealtimeQuery(queryClient, queryKeys.shiftSwaps.all);
        break;
      case managerEditResourceTypes.container:
        invalidateRealtimeQuery(queryClient, queryKeys.containers.all);
        invalidateRealtimeQuery(queryClient, queryKeys.containers.schedulePresets());
        if (resourceId !== null) {
          invalidateRealtimeQuery(queryClient, queryKeys.containers.byId(resourceId));
          invalidateRealtimeQuery(queryClient, queryKeys.containers.graphs(resourceId));
          invalidateRealtimeQuery(queryClient, queryKeys.containers.graphRecordsPrefix(resourceId));
        }
        break;

      case managerEditResourceTypes.availabilityGroup:
        invalidateRealtimeQuery(queryClient, queryKeys.availabilityGroups.all);
        invalidateRealtimeQuery(queryClient, queryKeys.employeeAvailability.all);
        invalidateRealtimeQuery(queryClient, queryKeys.containers.all);
        if (resourceId !== null) {
          invalidateRealtimeQuery(queryClient, queryKeys.availabilityGroups.byId(resourceId));
          invalidateRealtimeQuery(queryClient, queryKeys.availabilityGroups.items(resourceId));
          invalidateRealtimeQuery(queryClient, queryKeys.availabilityGroups.members(resourceId));
          invalidateRealtimeQuery(queryClient, queryKeys.availabilityGroups.slots(resourceId));

          if (update.reason === "manager-availability-published") {
            pushEmployeeNotification({
              id: getEmployeeAvailabilityNotificationId(resourceId),
              kind: "availability",
              reason: update.reason,
              occurredAtUtc: update.changedAtUtc,
              availabilityId: resourceId,
            });
          }
        }
        break;

      case managerEditResourceTypes.communication:
        invalidateRealtimeQuery(queryClient, queryKeys.communications.managerList());
        invalidateRealtimeQuery(queryClient, queryKeys.communications.employeePendingAll);
        break;

      case managerEditResourceTypes.employee:
        invalidateRealtimeQuery(queryClient, queryKeys.employeeProfile.me());
        invalidateRealtimeQuery(queryClient, queryKeys.employeeAvailability.all);
        invalidateRealtimeQuery(queryClient, queryKeys.employees.all);
        invalidateRealtimeQuery(queryClient, queryKeys.availabilityGroups.all);
        invalidateRealtimeQuery(queryClient, queryKeys.containers.all);
        invalidateRealtimeQuery(queryClient, queryKeys.employeeSchedules.all);
        invalidateRealtimeQuery(queryClient, queryKeys.shiftSwaps.all);
        if (resourceId !== null) {
          invalidateRealtimeQuery(queryClient, queryKeys.employees.byId(resourceId));
        }
        break;

      case managerEditResourceTypes.shop:
        invalidateRealtimeQuery(queryClient, queryKeys.shops.all);
        invalidateRealtimeQuery(queryClient, queryKeys.containers.all);
        if (resourceId !== null) {
          invalidateRealtimeQuery(queryClient, queryKeys.shops.byId(resourceId));
        }
        break;

      case managerEditResourceTypes.availabilityBind:
        invalidateRealtimeQuery(queryClient, queryKeys.availabilityBinds.all);
        if (resourceId !== null) {
          invalidateRealtimeQuery(queryClient, queryKeys.availabilityBinds.byId(resourceId));
        }
        break;

      case managerEditResourceTypes.managerProfile:
        invalidateRealtimeQuery(queryClient, queryKeys.managerProfile.me());
        invalidateRealtimeQuery(queryClient, queryKeys.managerProfile.list());
        break;

      default:
        break;
    }
  });

  const applyShiftSwapsChanged = useEffectEvent((update: ShiftSwapsChangedUpdate) => {
    invalidateRealtimeQuery(queryClient, queryKeys.home.navBadges());
    if (update.containerId != null && update.graphId != null &&
        (update.reason.startsWith("manager-schedule-") || update.reason === "manager-manual-shift-offer-created")) {
      queueScheduleRefresh(update.containerId, update.graphId);
    } else {
      invalidateRealtimeQuery(queryClient, queryKeys.shiftSwaps.all);
      if (update.reason !== "employee-swap-rejected") invalidateRealtimeQuery(queryClient, queryKeys.employeeSchedules.all);
    }

    if (update.reason === "manager-manual-shift-offer-created" || update.reason === "employee-swap-created") {
      const scheduleId = update.scheduleId ?? update.graphId ?? null;
      const notificationId = update.reason === "employee-swap-created" && update.shiftSwapId != null
        ? getEmployeeSwapNotificationId(update.shiftSwapId)
        : update.shiftSwapId != null
          ? getEmployeeOpenShiftNotificationId(update.shiftSwapId)
        : scheduleId != null
          ? getEmployeeOpenShiftScheduleNotificationId(scheduleId)
          : getEmployeeOpenShiftNotificationId(null);
      pushEmployeeNotification({
        id: notificationId,
        kind: "shiftSwap",
        reason: update.reason,
        occurredAtUtc: update.changedAtUtc,
        containerId: update.containerId,
        graphId: update.graphId,
        scheduleId,
        shiftSwapId: update.shiftSwapId,
      });
    }

    if (update.reason === "employee-swap-accepted") {
      pushEmployeeNotification({
        id: getEmployeeSwapAcceptedNotificationId(update.shiftSwapId),
        kind: "shiftSwap",
        reason: update.reason,
        occurredAtUtc: update.changedAtUtc,
        containerId: update.containerId,
        graphId: update.graphId,
        scheduleId: update.scheduleId,
        shiftSwapId: update.shiftSwapId,
      });
    }
  });

  const applyWorkflowLogCreated = useEffectEvent((entry: WorkflowLog) => {
    if (session?.role !== "manager" || session.isSystemManager !== true) return;
    const logsQueryKey = queryKeys.workflowLogs.list();
    const current = queryClient.getQueryState<WorkflowLog[]>(logsQueryKey).data;

    if (current) {
      queryClient.setQueryData(
        logsQueryKey,
        [entry, ...current.filter(item => item.id !== entry.id)],
      );
    } else {
      queryClient.invalidateQueries({ queryKey: logsQueryKey, exact: true });
    }
    if (session?.isSystemManager === true && managerPcMode)
      void queryClient.invalidateQueries({ queryKey: queryKeys.workflowLogs.analyticsAll, refetchType: "none" });
  });

  const applySessionRevoked = useEffectEvent((update: EmployeeSessionRevokedUpdate) => {
    if (session?.role === "employee" && session.employeeId === update.employeeId) {
      void logout();
    }
  });

  const applyScheduleEditLockChanged = useEffectEvent((_update: ScheduleEditLockChangedUpdate) => {
    invalidateRealtimeQuery(queryClient, queryKeys.shiftSwaps.employee());
    invalidateRealtimeQuery(queryClient, queryKeys.employeeSchedules.all);
  });

  const applyManagerEditLockStates = useCallback((states: ManagerEditLockState[]) => {
    setManagerEditLocksState(current => {
      const next = { ...current };
      let hasChanges = false;
      states.forEach(state => {
        const lockKey = buildManagerEditLockKey(state);
        if (!managerEditLockStatesEqual(current[lockKey], state)) {
          next[lockKey] = state;
          hasChanges = true;
        }
      });
      return hasChanges ? next : current;
    });
  }, []);

  const applyObservedScheduleLocks = useCallback((states: ManagerEditLockState[], snapshotSequence?: number) => {
    const observation = scheduleLockObservation.current;
    if (snapshotSequence !== undefined) {
      // The snapshot includes every transition through its sequence, including absent locks.
      observation.sequence = snapshotSequence;
      for (const [key, state] of observation.states) {
        if (state.sequence <= snapshotSequence) observation.states.delete(key);
      }
    }

    let changed = false;
    for (const state of states) {
      if (state.resourceType !== managerEditResourceTypes.schedule ||
          !Number.isSafeInteger(state.sequence) || !state.containerId || !state.graphId) continue;
      const previous = observation.states.get(state.resourceId);
      if (state.sequence <= (previous?.sequence ?? -1) ||
          (snapshotSequence === undefined && state.sequence <= observation.sequence)) continue;
      // Retain unlocks so a delayed acquisition cannot restore an older owner.
      observation.states.set(state.resourceId, state);
      changed = true;
    }

    if (observation.sequence >= 0 && (changed || snapshotSequence !== undefined)) {
      setScheduleLocks(new Map([...observation.states].filter(([, state]) => state.isLocked)));
    }
    return changed;
  }, []);

  const publishManagerEditLocks = useCallback(async (locks: ManagerEditLockTarget[]) => {
    const version = ++lockRequestVersion.current;
    const connection = connectionRef.current;
    if (!connection || connection.state !== HubConnectionState.Connected || !managerPcMode) {
      return [];
    }

    try {
      const states = await connection.invoke<ManagerEditLockState[]>(setManagerEditLocksMethodName, locks);
      if (version !== lockRequestVersion.current || connectionRef.current !== connection ||
          connection.state !== HubConnectionState.Connected) return [];
      applyObservedScheduleLocks(states);
      const observation = scheduleLockObservation.current;
      applyManagerEditLockStates(states.flatMap(state => {
        if (state.resourceType !== managerEditResourceTypes.schedule) return [state];
        const latest = observation.states.get(state.resourceId);
        if (latest) return [latest];
        return !state.isLocked && state.sequence === observation.sequence ? [state] : [];
      }));
      setLockResponse({ targetKey: managerEditLockTargetKey(locks), states });
      return states;
    } catch (error) {
      if (isDev) {
        console.warn("[Realtime] Could not publish manager edit locks.", error);
      }
      return [];
    }
  }, [applyManagerEditLockStates, applyObservedScheduleLocks, managerPcMode]);

  const applyManagerEditLockChanged = useEffectEvent((update: ManagerEditLockState) => {
    applyManagerEditLockStates([update]);

    if (update.resourceType === managerEditResourceTypes.schedule) {
      invalidateRealtimeQuery(queryClient, queryKeys.shiftSwaps.employee());
      invalidateRealtimeQuery(queryClient, queryKeys.employeeSchedules.all);
    }

    if (update.resourceType === managerEditResourceTypes.availabilityGroup) {
      invalidateRealtimeQuery(queryClient, queryKeys.availabilityGroups.all);
      invalidateRealtimeQuery(queryClient, queryKeys.employeeAvailability.all);

      const parsedResourceId = Number(update.resourceId);
      if (Number.isFinite(parsedResourceId)) {
        invalidateRealtimeQuery(queryClient, queryKeys.availabilityGroups.byId(parsedResourceId));
        invalidateRealtimeQuery(queryClient, queryKeys.availabilityGroups.items(parsedResourceId));
        invalidateRealtimeQuery(queryClient, queryKeys.availabilityGroups.members(parsedResourceId));
        invalidateRealtimeQuery(queryClient, queryKeys.availabilityGroups.slots(parsedResourceId));
      }
    }

    if (!update.isLocked) {
      const unlockedKey = buildManagerEditLockKey(update);
      const shouldTryAcquire = desiredManagerEditLocksRef.current.some(target =>
        buildManagerEditLockKey(target) === unlockedKey,
      );
      if (shouldTryAcquire) {
        void publishManagerEditLocks(desiredManagerEditLocksRef.current);
      }
    }
  });

  const setManagerEditLocks = useCallback((locks: ManagerEditLockTarget[]) => {
    if (!managerPcMode) return Promise.resolve([]);
    desiredManagerEditLocksRef.current = locks;
    setLockResponse(null);
    if (locks.length > 0) {
      setManagerEditLocksState(current => {
        const next = { ...current };
        let hasChanges = false;
        locks.forEach(lock => {
          const lockKey = buildManagerEditLockKey(lock);
          if (lockKey in next) {
            delete next[lockKey];
            hasChanges = true;
          }
        });
        return hasChanges ? next : current;
      });
    }
    return publishManagerEditLocks(locks);
  }, [publishManagerEditLocks, managerPcMode]);

  const refreshManagerEditLocks = useEffectEvent(() => {
    if (desiredManagerEditLocksRef.current.length > 0) {
      void publishManagerEditLocks(desiredManagerEditLocksRef.current);
    }
  });

  const setScheduleEditLocks = useCallback((locks: ScheduleEditLockTarget[]) => {
    return setManagerEditLocks(locks.map(scheduleToManagerEditLockTarget));
  }, [setManagerEditLocks]);

  const clearNotifications = useCallback(() => {
    setNotifications([]);
  }, []);

  const realtimeContextValue = useMemo<RealtimeContextValue>(() => ({
    setScheduleEditLocks,
    setManagerEditLocks,
    managerEditLocks,
    scheduleLocks,
    lockResponse,
    lockConnectionGeneration,
    notifications,
    clearNotifications,
  }), [clearNotifications, lockConnectionGeneration, lockResponse, managerEditLocks, notifications, scheduleLocks, setManagerEditLocks, setScheduleEditLocks]);

  useEffect(() => {
    if (status !== "authenticated" || !session || !getAuthAccessToken()) {
      recordedVisit.current = null;
      return;
    }
    if (session.role === "manager" && !managerPcMode && !managerPhoneMode) return;

    const actor = `${session.role}:${session.employeeId ?? session.managerId ?? session.userName}`;
    const visit = recordedVisit.current?.actor === actor ? recordedVisit.current : { actor, done: false, pending: false };
    recordedVisit.current = visit;

    const connection = new HubConnectionBuilder()
      .withUrl(buildApiUrl("realtime/presence", { launchMode: getPwaLaunchMode() }), {
        accessTokenFactory: () => getAuthAccessToken() ?? "",
      })
      .withAutomaticReconnect([0, 2000, 5000, 10000])
      .configureLogging(isDev ? LogLevel.Warning : LogLevel.Error)
      .build();
    connectionRef.current = connection;
    let isDisposed = false;
    let snapshotRequest: symbol | null = null;
    let snapshotTimer: number | undefined;
    let startTimer: number | undefined;
    const visibleAndConnected = () =>
      !isDisposed && document.visibilityState === "visible" && connection.state === HubConnectionState.Connected;
    const foreground = createForegroundActivitySender({
      canSend: visibleAndConnected,
      send: () => { void connection.invoke(recordForegroundActivityMethodName).catch(() => undefined); },
    });
    function recordVisibleVisit() {
      if (!visibleAndConnected() || visit.done || visit.pending) return;
      visit.pending = true;
      void connection.invoke(recordAppVisitMethodName).then(() => { visit.done = true; })
        .catch(() => undefined).finally(() => { visit.pending = false; });
    }
    function onInteraction(event: Event) {
      if (document.visibilityState === "visible") foreground.interact(event);
    }
    function onVisibilityChange() {
      if (document.visibilityState !== "visible") foreground.clearInteraction();
      else recordVisibleVisit();
    }
    const interactions = ["pointerdown", "keydown", "wheel"] as const;
    for (const type of interactions) window.addEventListener(type, onInteraction, { capture: true, passive: true });
    document.addEventListener("visibilitychange", onVisibilityChange);
    const activityTimer = window.setInterval(() => {
      recordVisibleVisit();
      foreground.check();
    }, foregroundPulseIntervalMs);

    function clearSnapshot() {
      window.clearTimeout(snapshotTimer);
      snapshotRequest = null;
      scheduleLockObservation.current = { sequence: -1, states: new Map() };
      setScheduleLocks(null);
    }

    function clearConnectionLocks() {
      clearSnapshot();
      lockRequestVersion.current++;
      setLockResponse(null);
      setManagerEditLocksState({});
      setLockConnectionGeneration(generation => generation + 1);
    }

    function loadScheduleLocks() {
      if (isDisposed || !managerPcMode || connection.state !== HubConnectionState.Connected) return;

      const request = Symbol();
      snapshotRequest = request;
      const retry = () => {
        if (snapshotRequest !== request) return;
        snapshotRequest = null;
        window.clearTimeout(snapshotTimer);
        snapshotTimer = window.setTimeout(loadScheduleLocks, 2000);
      };
      snapshotTimer = window.setTimeout(retry, managerEditLockCheckTimeoutMs);

      void connection.invoke<ScheduleLockSnapshot>(getActiveScheduleEditLocksMethodName).then(snapshot => {
        if (isDisposed || snapshotRequest !== request ||
            connection.state !== HubConnectionState.Connected) return;
        if (!Number.isSafeInteger(snapshot?.sequence) || snapshot.sequence < 0 ||
            !Array.isArray(snapshot.states) || snapshot.states.some(state =>
              state?.resourceType !== managerEditResourceTypes.schedule ||
              !state.containerId || !state.graphId || !state.isLocked || state.sequence !== snapshot.sequence)) {
          retry();
          return;
        }

        window.clearTimeout(snapshotTimer);
        snapshotRequest = null;
        applyObservedScheduleLocks(snapshot.states, snapshot.sequence);
      }).catch(retry);
    }

    if (managerPcMode) {
      connection.on(presenceHubMethodName, (update: EmployeePresenceUpdate) => {
        applyPresenceUpdate(update);
      });

    }

    if (!managerPhoneMode) {
      connection.on(scheduleChangedMethodName, applyScheduleChanged);
      connection.on(managerDataChangedMethodName, applyManagerDataChanged);
      connection.on(shiftSwapsChangedMethodName, applyShiftSwapsChanged);
      if (session?.role === "manager" && session.isSystemManager === true)
        connection.on(workflowLogCreatedMethodName, applyWorkflowLogCreated);
      connection.on(scheduleEditLockChangedMethodName, applyScheduleEditLockChanged);
      connection.on(managerEditLockChangedMethodName, (update: ManagerEditLockState) => {
        if (isDisposed) return;
        if (managerPcMode && update.resourceType === managerEditResourceTypes.schedule &&
            !applyObservedScheduleLocks([update])) return;
        applyManagerEditLockChanged(update);
      });
    }

    connection.on(sessionRevokedMethodName, (update: EmployeeSessionRevokedUpdate) => {
      applySessionRevoked(update);
    });

    function refreshPresenceLists() {
      if (managerPcMode) {
        invalidateRealtimeQuery(queryClient, queryKeys.employees.all);
        invalidateRealtimeQuery(queryClient, queryKeys.managerProfile.list());
      }
    }
    if (managerPcMode) {
      const handleLostConnection = () => {
        if (!isDisposed) clearConnectionLocks();
      };
      connection.onreconnecting(handleLostConnection);
      connection.onclose(() => {
        handleLostConnection();
        if (!isDisposed) startTimer = window.setTimeout(startConnection, 2000);
      });
    }
    if (!managerPhoneMode) connection.onreconnected(() => {
      if (isDisposed) return;
      recordVisibleVisit();
      foreground.check();
      if (session?.role === "manager") invalidateRealtimeQuery(queryClient, queryKeys.managerNotepad.current());
      invalidateRealtimeBaselineQueries(queryClient);
      refreshPresenceLists();
      refreshManagerEditLocks();
      loadScheduleLocks();
    });

    async function startConnection() {
      try {
        await connection.start();
        recordVisibleVisit();
        foreground.check();
        if (!isDisposed && !managerPhoneMode) {
          refreshManagerEditLocks();
          refreshPresenceLists();
          loadScheduleLocks();
        }
      } catch (error) {
        if (isDev && !isDisposed) {
          console.warn("[Presence] SignalR connection failed.", error);
        }
        if (managerPcMode && !isDisposed) startTimer = window.setTimeout(startConnection, 2000);
      }
    }

    void startConnection();

    return () => {
      isDisposed = true;
      window.clearTimeout(startTimer);
      window.clearInterval(activityTimer);
      for (const type of interactions) window.removeEventListener(type, onInteraction, true);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      if (managerPcMode) clearConnectionLocks();
      connection.off(presenceHubMethodName);
      connection.off(scheduleChangedMethodName);
      connection.off(managerDataChangedMethodName);
      connection.off(shiftSwapsChangedMethodName);
      connection.off(workflowLogCreatedMethodName);
      connection.off(scheduleEditLockChangedMethodName);
      connection.off(managerEditLockChangedMethodName);
      connection.off(sessionRevokedMethodName);
      if (connectionRef.current === connection) {
        connectionRef.current = null;
      }
      void connection.stop();
    };
  }, [
    applyObservedScheduleLocks,
    queryClient,
    managerPcMode,
    managerPhoneMode,
    status,
    session,
  ]);


  return (
    <RealtimeContext.Provider value={realtimeContextValue}>
      {children}
    </RealtimeContext.Provider>
  );
}
