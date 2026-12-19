import { t } from "@shared/i18n";
import { useLanguageRevision } from "@shared/i18n/useLanguageRevision";
import { useEffect, useMemo, useRef, useState, type PropsWithChildren } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { NavLink, useLocation } from "react-router-dom";
import { useAuth } from "@app/providers/AuthProvider";
import { useRealtime } from "@app/providers/PresenceProvider";
import { EmployeePwaInstallDialog } from "./EmployeePwaInstallDialog";
import { EmployeeCommunicationDialog } from "@entities/communications/ui";
import { EmployeePushInvitation } from "@entities/employee-push/ui/EmployeePushInvitation";
import { useEmployeeShiftSwapsQuery, type ShiftSwap } from "@entities/shift-swaps";
import { useEmployeeScheduleListQuery, type EmployeeSchedule } from "@entities/employee-schedule";
import { employeeUiStateApi, useEmployeeUiStateQuery } from "@entities/employee-ui-state";
import { useEmployeeCorrectionDecisionsQuery } from "@entities/shift-corrections";
import { queryKeys } from "@shared/api/queryKeys";
import { updatePwaAppBadge } from "@shared/lib/pwaAppBadge";
import { useSystemNewsQuery } from "@entities/system-news";
import {
  useEmployeeAvailabilityListQuery,
  type EmployeeAvailabilityGroup,
} from "@entities/employee-availability";
import {
  employeeNotificationReadStateEventName,
  getEmployeeNotificationReadStorageKeys,
  readEmployeeNotificationIdsForAccount,
  writeEmployeeNotificationIdsForAccount,
} from "@shared/lib/employeeNotificationReadState";
import {
  buildEmployeeNotificationItems,
  countUnreadEmployeeNotifications,
  countUnreadNews,
  employeeNotificationRetentionMs,
  getUnreadEmployeeNotificationTargets,
  type EmployeeNavNotificationTarget,
} from "@pages/employee-notifications/model/notifications";
import { AvailabilityIcon, BackIcon, EmployeeIcon, NoteIcon, ScheduleIcon } from "@shared/ui/icons";
import styles from "./EmployeeWorkspaceLayout.module.css";
import { useEmployeeMotion } from "./useEmployeeMotion";
import { useScheduleHeroPull } from "./useScheduleHeroPull";

type EmployeeNavItem = {
  to: string;
  label: string;
  mobileLabel?: string;
  description: string;
  icon: React.ReactNode;
  iconClassName?: string;
  notificationTarget?: EmployeeNavNotificationTarget;
};

const employeeNavItems: readonly EmployeeNavItem[] = [
  {
    to: "/",
    get label() { return t("Notifications"); },
    get mobileLabel() { return t("Alerts"); },
    get description() { return t("Live schedule, swap and manager updates."); },
    icon: <NoteIcon size={18} />,
    notificationTarget: "alerts",
  },
  {
    to: "/availability",
    get label() { return t("Availability"); },
    get mobileLabel() { return t("Avail."); },
    get description() { return t("Share available time when your manager opens access."); },
    icon: <AvailabilityIcon size={18} />,
    notificationTarget: "availability",
  },
  {
    to: "/schedule",
    get label() { return t("Schedule"); },
    get mobileLabel() { return t("Shifts"); },
    get description() { return t("See published shifts and ready-made plans."); },
    icon: <ScheduleIcon size={18} />,
    notificationTarget: "schedule",
  },
  {
    to: "/swap",
    get label() { return t("Swap"); },
    get mobileLabel() { return t("Swap"); },
    get description() { return t("Give away shifts or accept open swaps."); },
    icon: <NoteIcon size={18} />,
    notificationTarget: "swap",
  },
  {
    to: "/profile",
    get label() { return t("Profile"); },
    get description() { return t("Review your account and contact details."); },
    icon: <EmployeeIcon size={18} />,
  },
] as const;

const emptySwaps: ShiftSwap[] = [];
const emptySchedules: EmployeeSchedule[] = [];
const emptyAvailabilityGroups: EmployeeAvailabilityGroup[] = [];

export function EmployeeWorkspaceLayout({ children }: PropsWithChildren) {
  useLanguageRevision();
  const [isMobileTabsCollapsed, setIsMobileTabsCollapsed] = useState(false);
  const mobileOpenTabRef = useRef<HTMLButtonElement>(null);
  const mobileNavRef = useRef<HTMLElement>(null);
  const previousTabsCollapsed = useRef(isMobileTabsCollapsed);
  useEffect(() => {
    if (previousTabsCollapsed.current === isMobileTabsCollapsed) return;
    previousTabsCollapsed.current = isMobileTabsCollapsed;
    if (isMobileTabsCollapsed) mobileOpenTabRef.current?.focus({ preventScroll: true });
    else mobileNavRef.current?.querySelector<HTMLAnchorElement>('[aria-current="page"]')?.focus({ preventScroll: true });
  }, [isMobileTabsCollapsed]);
  const { status, session } = useAuth();
  const employeeId = status === "authenticated" && session?.role === "employee" ? (session.employeeId ?? null) : null;
  const queryClient = useQueryClient();
  const { notifications } = useRealtime();
  const swapsQuery = useEmployeeShiftSwapsQuery();
  const schedulesQuery = useEmployeeScheduleListQuery();
  const availabilityQuery = useEmployeeAvailabilityListQuery();
  const { data: uiState, refetch: refetchUiState } = useEmployeeUiStateQuery(Boolean(session?.employeeId));
  const newsQuery = useSystemNewsQuery(Boolean(employeeId));
  const decisionsQuery = useEmployeeCorrectionDecisionsQuery(employeeId, employeeNotificationRetentionMs);
  const swaps = swapsQuery.data ?? emptySwaps;
  const schedules = schedulesQuery.data ?? emptySchedules;
  const availabilityGroups = availabilityQuery.data ?? emptyAvailabilityGroups;
  const { pathname } = useLocation();
  const motionScope = useRef<HTMLDivElement>(null);
  useEmployeeMotion(motionScope, pathname);
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const refresh = () => setNowMs(Date.now());
    const timer = window.setInterval(refresh, 30_000);
    window.addEventListener("focus", refresh);
    return () => { window.clearInterval(timer); window.removeEventListener("focus", refresh); };
  }, []);
  useEffect(() => {
    if (!employeeId) return;
    const refreshVisibleSources = () => {
      if (document.visibilityState !== "visible") return;
      setNowMs(Date.now());
      const keys = [
        queryKeys.shiftSwaps.employee(),
        queryKeys.shiftSwaps.employeeCorrectionHistory(),
        queryKeys.employeeSchedules.list(),
        queryKeys.employeeAvailability.list(),
        queryKeys.employeeUiState.current(),
        queryKeys.systemNews.visible(),
      ];
      keys.forEach(queryKey => queryClient.invalidateQueries({ queryKey }));
    };
    document.addEventListener("visibilitychange", refreshVisibleSources);
    return () => document.removeEventListener("visibilitychange", refreshVisibleSources);
  }, [employeeId, queryClient]);

  const [localReadIds, setLocalReadIds] = useState(() =>
    readEmployeeNotificationIdsForAccount(session?.userName, session?.employeeId),
  );
  const readNotificationIds = useMemo(
    () => new Set([...localReadIds, ...(uiState?.readNotificationIds ?? [])]),
    [localReadIds, uiState],
  );
  const isProfileRoute = pathname === "/profile";
  const isAvailabilityRoute = pathname === "/availability";
  const isScheduleRoute = pathname === "/schedule";
  useScheduleHeroPull(motionScope, isScheduleRoute);
  const isSwapRoute = pathname === "/swap";
  useEffect(() => {
    const layout = motionScope.current;
    if (!isSwapRoute || !layout) return;
    const viewport = window.visualViewport;
    const updateViewport = () => {
      layout.style.setProperty("--employee-visual-height", `${viewport?.height ?? window.innerHeight}px`);
      layout.style.setProperty("--employee-visual-top", `${viewport?.offsetTop ?? 0}px`);
    };
    updateViewport();
    viewport?.addEventListener("resize", updateViewport);
    viewport?.addEventListener("scroll", updateViewport);
    window.addEventListener("resize", updateViewport);
    return () => {
      viewport?.removeEventListener("resize", updateViewport);
      viewport?.removeEventListener("scroll", updateViewport);
      window.removeEventListener("resize", updateViewport);
      layout.style.removeProperty("--employee-visual-height");
      layout.style.removeProperty("--employee-visual-top");
    };
  }, [isSwapRoute]);
  const layoutClassName = [
    styles.layout,
    isProfileRoute ? styles.layoutProfile : "",
    isAvailabilityRoute ? styles.layoutAvailability : "",
    isScheduleRoute ? styles.layoutSchedule : "",
    isSwapRoute ? styles.layoutSwap : "",
  ]
    .filter(Boolean)
    .join(" ");
  const shellClassName = [
    styles.shell,
    isProfileRoute ? styles.shellProfile : "",
    isMobileTabsCollapsed ? styles.shellTabsCollapsed : "",
  ]
    .filter(Boolean)
    .join(" ");
  const topBarClassName = [
    styles.topBar,
    isProfileRoute ? styles.topBarProfile : "",
  ]
    .filter(Boolean)
    .join(" ");
  const mobileTabsClassName = [
    styles.mobileTabs,
    isMobileTabsCollapsed ? styles.mobileTabsCollapsed : styles.mobileTabsExpanded,
  ]
    .filter(Boolean)
    .join(" ");
  const mobileOpenTabClassName = [
    styles.mobileOpenTab,
    isMobileTabsCollapsed ? styles.mobileOpenTabVisible : styles.mobileOpenTabHidden,
  ]
    .filter(Boolean)
    .join(" ");
  const unreadNotificationTargets = useMemo(
    () => getUnreadEmployeeNotificationTargets(
      notifications,
      swaps,
      schedules,
      availabilityGroups,
      readNotificationIds,
      nowMs,
    ),
    [availabilityGroups, notifications, readNotificationIds, schedules, swaps, nowMs],
  );

  useEffect(() => {
    const storageKeys = getEmployeeNotificationReadStorageKeys(session?.userName, session?.employeeId);
    const refreshReadState = () => {
      setLocalReadIds(readEmployeeNotificationIdsForAccount(session?.userName, session?.employeeId));
    };

    refreshReadState();

    const handleStorage = (event: StorageEvent) => {
      if (!event.key || storageKeys.includes(event.key)) {
        refreshReadState();
      }
    };

    window.addEventListener("storage", handleStorage);
    window.addEventListener(employeeNotificationReadStateEventName, refreshReadState);

    return () => {
      window.removeEventListener("storage", handleStorage);
      window.removeEventListener(employeeNotificationReadStateEventName, refreshReadState);
    };
  }, [session?.employeeId, session?.userName]);
  useEffect(() => {
    if (!uiState) {
      return;
    }

    const localReadIds = readEmployeeNotificationIdsForAccount(session?.userName, session?.employeeId);
    const serverReadIds = new Set(uiState.readNotificationIds ?? []);
    const mergedReadIds = new Set([...localReadIds, ...serverReadIds]);
    if ([...serverReadIds].some(id => !localReadIds.has(id))) {
      writeEmployeeNotificationIdsForAccount(session?.userName, session?.employeeId, mergedReadIds);
    }

    const localOnlyIds = [...localReadIds].filter(id => !serverReadIds.has(id));
    if (localOnlyIds.length > 0) {
      void employeeUiStateApi.markNotificationsRead(localOnlyIds)
        .then(() => refetchUiState())
        .catch(() => undefined);
    }
  }, [session?.employeeId, session?.userName, uiState, refetchUiState]);

  const corrections = decisionsQuery.data;
  const newsItems = newsQuery.data;
  const badgeCount = useMemo(() => {
    // Preserve the last badge until all account queries have data, including empty results.
    if (!employeeId || !swapsQuery.data || !schedulesQuery.data || !availabilityQuery.data ||
        !uiState || !corrections || !newsItems) return undefined;
    const inbox = buildEmployeeNotificationItems(notifications, swaps, schedules, availabilityGroups, nowMs, corrections, employeeId);
    return countUnreadEmployeeNotifications(inbox, readNotificationIds) + countUnreadNews(newsItems);
  }, [
    employeeId, swapsQuery.data, schedulesQuery.data, availabilityQuery.data, uiState, corrections, newsItems,
    notifications, swaps, schedules, availabilityGroups, nowMs, readNotificationIds,
  ]);

  useEffect(() => {
    if (badgeCount !== undefined) updatePwaAppBadge(badgeCount);
  }, [badgeCount]);

  const hasUnreadNavigationDot = (item: EmployeeNavItem) =>
    item.notificationTarget ? unreadNotificationTargets[item.notificationTarget] ||
      (item.notificationTarget === "alerts" && (newsQuery.data ?? []).some(message => !message.isRead)) : false;

  return (
    <div ref={motionScope} className={layoutClassName}>
      <button
        ref={mobileOpenTabRef}
        type="button"
        className={mobileOpenTabClassName}
        onClick={() => setIsMobileTabsCollapsed(false)}
        aria-label={t("Open navigation")}
        inert={!isMobileTabsCollapsed}
      >
        <span className={[styles.controlIcon, styles.controlIconExpand].join(" ")}>
          <BackIcon size={14} />
        </span>
      </button>

      <div className={shellClassName}>
        <header className={topBarClassName}>
          <nav data-employee-nav className={styles.desktopTabs} aria-label={t("Employee sections")}>
            <span data-employee-nav-indicator className={styles.navIndicator} aria-hidden="true" />
            {employeeNavItems.map((item) => {
              const hasUnreadDot = hasUnreadNavigationDot(item);

              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  aria-current={pathname === item.to ? "page" : undefined}
                  aria-label={hasUnreadDot ? t("{0}, new updates", item.label) : item.label}
                  className={({ isActive }) =>
                    [styles.desktopTab, isActive ? styles.desktopTabActive : ""].filter(Boolean).join(" ")
                  }
                >
                  <span className={[styles.tabIcon, item.iconClassName ?? ""].filter(Boolean).join(" ")}>
                    {item.icon}
                    {hasUnreadDot ? <span className={styles.navUnreadDot} aria-hidden="true" /> : null}
                  </span>
                  <span>{item.label}</span>
                </NavLink>
              );
            })}
          </nav>
        </header>

        <main data-employee-content className={styles.content}>{children}</main>
        {isProfileRoute && <nav className={styles.legalLinks} aria-label={t("Legal documents")}>
            <a href="/legal/index.html">{t("Legal documents")}</a>
            <a href="/legal/regulamin.html">{t("Terms")}</a>
            <a href="/legal/polityka-prywatnosci.html">{t("Privacy policy")}</a>
          </nav>}
      </div>

      <nav ref={mobileNavRef} data-employee-nav className={mobileTabsClassName} aria-label={t("Employee sections")} inert={isMobileTabsCollapsed}>
        {employeeNavItems.map((item) => {
          const hasUnreadDot = hasUnreadNavigationDot(item);

          return (
            <NavLink
              key={item.to}
              to={item.to}
              aria-current={pathname === item.to ? "page" : undefined}
              aria-label={hasUnreadDot ? t("{0}, new updates", item.mobileLabel ?? item.label) : item.mobileLabel ?? item.label}
              className={({ isActive }) =>
                [styles.mobileTab, isActive ? styles.mobileTabActive : ""].filter(Boolean).join(" ")
              }
            >
              <span className={[styles.tabIcon, item.iconClassName ?? ""].filter(Boolean).join(" ")}>
                {item.icon}
                {hasUnreadDot ? <span className={styles.navUnreadDot} aria-hidden="true" /> : null}
              </span>
              <span className={styles.mobileTabLabel} aria-hidden="true">{item.mobileLabel ?? item.label}</span>
            </NavLink>
          );
        })}

        <button
          type="button"
          className={styles.mobileToggleButton}
          onClick={() => setIsMobileTabsCollapsed(true)}
          aria-label={t("Collapse navigation")}
        >
          <span className={styles.controlIcon}>
            <BackIcon size={14} />
          </span>
        </button>
      </nav>

      <EmployeeCommunicationDialog employeeId={session?.employeeId ?? null} />
      {pathname !== "/install" && <EmployeePwaInstallDialog />}
      <EmployeePushInvitation />
    </div>
  );
}
