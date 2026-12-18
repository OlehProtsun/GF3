import { ManagerPhonePage } from "@pages/manager-phone/ui/ManagerPhonePage";
import { useAuth } from "@app/providers/AuthProvider";
import { getLocale, t, translateServerMessage } from "@shared/i18n";
import { useCallback, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useEmployeesListQuery } from "@entities/employees/api/queries";
import { useManagerListQuery } from "@features/manager-profile/api/queries";
import {
  useBulkDeleteWorkflowLogsMutation,
  useDeleteWorkflowLogMutation,
  useUpdateWorkflowLogSettingsMutation,
  useWorkflowLogSettingsQuery,
  useWorkflowLogsQuery,
  type WorkflowLog,
  type WorkflowLogAudience,
  type WorkflowLogBulkDeleteRequest,
} from "@entities/workflow-logs";
import { AvailabilityDateTimeField } from "@entities/availability-groups";
import { getErrorMessage } from "@shared/api/httpClient";
import { queryKeys } from "@shared/api/queryKeys";
import { ConfirmDialog } from "@shared/ui/ConfirmDialog";
import { PageHeader } from "@shared/ui/PageHeader";
import { PresenceBadge } from "@shared/ui/components/PresenceBadge";
import { CloseIcon, GroupIcon, InformationIcon, MonitorIcon, SearchIcon, SmartphoneIcon } from "@shared/ui/icons";
import {
  formatWorkflowLogTime,
  getRoleLabel,
  getWorkflowLogDayBounds,
  getWorkflowLogRangeBounds,
  groupWorkflowLogsByDay,
} from "../model/workflowLogDays";
import { InformationAnalytics } from "./InformationAnalytics";
import styles from "./InformationPage.module.css";

const emptyLogs: WorkflowLog[] = [];
const audienceOptions: Array<{ value: WorkflowLogAudience; label: string }> = [
  { value: "all", get label() { return t("Everyone"); } },
  { value: "managers", get label() { return t("Managers"); } },
  { value: "employees", get label() { return t("Employees"); } },
];

type DeleteIntent =
  | { kind: "entry"; id: number; title: string; message: string; confirmText: string }
  | { kind: "bulk"; payload: WorkflowLogBulkDeleteRequest; title: string; message: string; confirmText: string };

export function InformationPage() {
  const { session } = useAuth();
  if (session?.role !== "manager") return null;
  const system = session.isSystemManager === true;
  const identity = JSON.stringify([session.userName, system, session.workspaceMode]);
  return <ManagerInformation key={identity} identity={identity} system={system} readOnly={session.workspaceMode==="phone"}/>;
}

function ManagerInformation({identity,system,readOnly}:{identity:string;system:boolean;readOnly:boolean}) {
  const [serverAllowsAudit,setServerAllowsAudit]=useState(false);
  const {refreshSession}=useAuth();
  const checkedStaleClaim=useRef(false);
  const onAuditAccess=useCallback((granted:boolean,staleClaim=false)=>{
    setServerAllowsAudit(granted);
    if(granted) checkedStaleClaim.current=false;
    if(staleClaim && !checkedStaleClaim.current) {
      checkedStaleClaim.current=true;
      void refreshSession().catch(()=>{ /* Still fail closed if offline. */ });
    }
  },[refreshSession]);
  const panels=<div className={styles.informationWorkspace}>
    <InformationAnalytics identity={identity} system={system} onAuditAccess={onAuditAccess} />
    {system && serverAllowsAudit && <AdminInformationPanels key={identity} readOnly={readOnly}/>}
  </div>;
  if(readOnly)return <ManagerPhonePage title={t("Information")} backTo="/more">{panels}</ManagerPhonePage>;
  return <div className={styles.page}>
    <PageHeader title={t("Information")} subtitle={t("Employee and manager workflow activity")} backTo={-1} maxWidth="1450px"/>
    {panels}
  </div>;
}

function AdminInformationPanels({ readOnly }: { readOnly: boolean }) {
  const onlineTitleId = useId();
  const historyTitleId = useId();
  const selectedDayTitleId = useId();
  const timelineListRef = useRef<HTMLDivElement>(null);
  const client = useQueryClient();
  const employees = useEmployeesListQuery();
  const managers = useManagerListQuery();
  const employeesLoaded = employees.data !== undefined && !employees.isLoading && !employees.error;
  const managersLoaded = managers.data !== undefined && !managers.isLoading && !managers.error;
  const presenceLoaded = employeesLoaded && managersLoaded;
  const onlineUsers = [
    ...(employeesLoaded ? employees.data ?? [] : []).filter(employee => employee.isOnline === true)
      .map(employee => ({ id: employee.id, name: `${employee.firstName} ${employee.lastName}`.trim(), role: "employee" })),
    ...(managersLoaded ? managers.data ?? [] : []).filter(manager => manager.isOnline === true)
      .map(manager => ({ id: manager.id, name: manager.displayName?.trim() || manager.userName, role: "manager" })),
  ].sort((a, b) => a.name.localeCompare(b.name, getLocale(), { sensitivity: "base" }) ||
    a.role.localeCompare(b.role) || a.id - b.id);
  const logsQuery = useWorkflowLogsQuery();
  const settingsQuery = useWorkflowLogSettingsQuery();
  const updateSettingsMutation = useUpdateWorkflowLogSettingsMutation();
  const deleteLogMutation = useDeleteWorkflowLogMutation();
  const bulkDeleteMutation = useBulkDeleteWorkflowLogsMutation();
  const logs = logsQuery.data ?? emptyLogs;
  const settings = settingsQuery.data;
  const [selectedDayKey, setSelectedDayKey] = useState<string | null>(null);
  const [rangeFrom, setRangeFrom] = useState("");
  const [rangeTo, setRangeTo] = useState("");
  const [logSearch, setLogSearch] = useState("");
  const [deleteIntent, setDeleteIntent] = useState<DeleteIntent | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const logDays = useMemo(() => groupWorkflowLogsByDay(logs), [logs]);
  const selectedDay = logDays.find(day => day.key === selectedDayKey) ?? logDays[0] ?? null;
  useLayoutEffect(() => {
    if (timelineListRef.current) timelineListRef.current.scrollTop = 0;
  }, [selectedDay?.key]);
  const filteredSelectedDayLogs = useMemo(() => {
    const query = logSearch.trim().toLocaleLowerCase();
    if (!query) {
      return selectedDay?.logs ?? [];
    }

    const compactQuery = query.replace(/\s|:/g, "");
    return (selectedDay?.logs ?? []).filter(log => {
      const time = formatWorkflowLogTime(log.occurredAtUtc).toLocaleLowerCase();
      return log.actorName.toLocaleLowerCase().includes(query) || time.includes(query) || time.replace(/\s|:/g, "").includes(compactQuery);
    });
  }, [logSearch, selectedDay]);
  const deletePending = deleteLogMutation.isPending || bulkDeleteMutation.isPending;

  const updateSettings = (isEnabled: boolean, audience: WorkflowLogAudience) => {
    if (readOnly) return;
    setActionError(null);
    updateSettingsMutation.mutate(
      { isEnabled, audience },
      { onError: error => setActionError(getErrorMessage(error, t("Could not update logging settings."))) },
    );
  };

  const requestDeleteDay = () => {
    if (!selectedDay) {
      return;
    }

    const bounds = getWorkflowLogDayBounds(selectedDay.key);
    if (!bounds) {
      setActionError(t("This day cannot be deleted because its date is unknown."));
      return;
    }

    setActionError(null);
    setDeleteIntent({
      kind: "bulk",
      payload: { deleteAll: false, ...bounds },
      title: t("Delete this day"),
      message: t("Delete all {0} log entries from {1}?", selectedDay.logs.length, selectedDay.fullLabel),
      confirmText: t("Delete day"),
    });
  };

  const requestDeleteRange = () => {
    const bounds = getWorkflowLogRangeBounds(rangeFrom, rangeTo);
    if (!bounds) {
      setActionError(t("Choose a valid From and Through date."));
      return;
    }

    setActionError(null);
    setDeleteIntent({
      kind: "bulk",
      payload: { deleteAll: false, ...bounds },
      title: t("Delete date range"),
      message: t("Delete all workflow logs from {0} through {1}, inclusive?", rangeFrom, rangeTo),
      confirmText: t("Delete range"),
    });
  };

  const confirmDelete = () => {
    if (readOnly || !deleteIntent) {
      return;
    }

    setActionError(null);
    const options = {
      onSuccess: () => setDeleteIntent(null),
      onError: (error: unknown) => {
        setActionError(getErrorMessage(error, t("Could not delete workflow logs.")));
        setDeleteIntent(null);
      },
    };

    if (deleteIntent.kind === "entry") {
      deleteLogMutation.mutate(deleteIntent.id, options);
      return;
    }

    bulkDeleteMutation.mutate(deleteIntent.payload, options);
  };

  return (
    <>
        <div className={styles.informationPanels}>
          <section className={`${styles.panel} ${styles.onlinePanel}`} aria-labelledby={onlineTitleId}>
            <div className={styles.panelHeader}>
              <div className={styles.panelTitle}>
                <span className={styles.panelIcon} aria-hidden="true"><GroupIcon size={22} /></span>
                <div>
                  <h2 id={onlineTitleId}>{t("Online users")}</h2>
                  <span className={styles.panelDescription}>{t("People using the app right now")}</span>
                </div>
              </div>
              {presenceLoaded && <span className={styles.countPill} aria-label={t("{0} online users", onlineUsers.length)}>{onlineUsers.length}</span>}
            </div>
            {(employees.isLoading || managers.isLoading) && <p className={styles.stateText} role="status">{t("Loading online users...")}</p>}
            {employees.error && <div className={styles.onlineError}>
              <span role="alert">{t("Employees")} · {getErrorMessage(employees.error, t("Could not load employee presence."))}</span>
              <button type="button" className={styles.audienceButton} onClick={() => client.invalidateQueries({ queryKey: queryKeys.employees.list() })}>{t("Retry")}</button>
            </div>}
            {managers.error && <div className={styles.onlineError}>
              <span role="alert">{t("Managers")} · {getErrorMessage(managers.error, t("Could not load manager presence."))}</span>
              <button type="button" className={styles.audienceButton} onClick={() => client.invalidateQueries({ queryKey: queryKeys.managerProfile.list() })}>{t("Retry")}</button>
            </div>}
            {onlineUsers.length > 0 && <div className={styles.onlineTableWrapper}>
              <table className={styles.onlineTable} aria-labelledby={onlineTitleId}>
                <thead><tr><th scope="col">{t("Name")}</th><th scope="col">{t("Role")}</th><th scope="col">{t("Status")}</th></tr></thead>
                <tbody>{onlineUsers.map(user => <tr key={`${user.role}:${user.id}`}>
                  <td>{user.name}</td><td>{getRoleLabel(user.role)}</td><td><PresenceBadge tone="online" size="sm" label={t("Online")} /></td>
                </tr>)}</tbody>
              </table>
            </div>}
            {presenceLoaded && onlineUsers.length === 0 && <p className={styles.stateText}>{t("No users online.")}</p>}
          </section>

          <section className={`${styles.panel} ${styles.historyPanel}`} aria-labelledby={historyTitleId}>
            <div className={styles.panelHeader}>
              <div className={styles.panelTitle}>
                <span className={styles.panelIcon} aria-hidden="true">
                  <InformationIcon size={18} />
                </span>
                <div>
                  <h2 id={historyTitleId}>{t("History")}</h2>
                  <span className={styles.panelDescription}>{t("Workflow logs")}</span>
                </div>
              </div>

              <div className={styles.headerPills}>
                <span className={settings?.isEnabled === false ? styles.pausedPill : styles.livePill}>
                  {logsQuery.isFetching ? t("Syncing") : settings?.isEnabled === false ? t("Paused") : t("Live")}
                </span>
                <span className={styles.countPill}>{logs.length}</span>
              </div>
              {selectedDay && !logsQuery.error && <label className={styles.logSearch}>
                <SearchIcon size={17} />
                <input
                  type="search"
                  value={logSearch}
                  placeholder={t("Search by name or time")}
                  aria-label={t("Search logs by actor name or time")}
                  onChange={event => setLogSearch(event.target.value)}
                />
              </label>}
            </div>

            {actionError ? <div className={styles.errorText}>{actionError}</div> : null}
            {settingsQuery.error ? (
              <div className={styles.errorText}>{getErrorMessage(settingsQuery.error, t("Could not load logging settings."))}</div>
            ) : null}

            {logsQuery.isLoading ? (
              <div className={styles.stateText}>{t("Loading logs...")}</div>
            ) : logsQuery.error ? (
              <div className={styles.stateText}>{getErrorMessage(logsQuery.error, t("Could not load workflow logs."))}</div>
            ) : logs.length === 0 ? (
              <div className={styles.stateText}>{t("No workflow activity yet.")}</div>
            ) : (
              <div className={styles.activityLayout}>
                <div className={styles.dayRailShell}>
                  <div className={styles.dayRail} role="region" aria-label={t("Workflow log days")} tabIndex={0}>
                    {logDays.map(day => {
                      const isSelected = day.key === selectedDay?.key;

                      return (
                        <button
                          key={day.key}
                          type="button"
                          className={[styles.dayButton, isSelected ? styles.dayButtonActive : ""].filter(Boolean).join(" ")}
                          aria-pressed={isSelected}
                          onClick={() => setSelectedDayKey(day.key)}
                        >
                          <span>{day.label}</span>
                          <strong>{day.logs.length}</strong>
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div className={styles.timelinePanel}>
                  <div className={styles.timelineHeader}>
                    <div>
                      <span className={styles.eyebrow}>{t("Selected day")}</span>
                      <strong id={selectedDayTitleId}>{selectedDay?.fullLabel ?? t("No day selected")}</strong>
                    </div>
                    <div className={styles.timelineHeaderActions}>
                      <span className={styles.countPill}>{filteredSelectedDayLogs.length}</span>
                      <button type="button" className={styles.dangerButton} disabled={readOnly || !selectedDay || deletePending} onClick={requestDeleteDay}>
                        {t("Delete day")}</button>
                    </div>
                  </div>

                  <div ref={timelineListRef} className={styles.timelineList} role="region" aria-labelledby={selectedDayTitleId} tabIndex={0}>
                    {filteredSelectedDayLogs.map(log => {
                      const legacyPwaLaunch = log.action === "Opened platform via PWA";
                      const legacyBrowserLaunch = log.action === "Opened platform via browser";
                      const launchMode = log.launchMode ?? (legacyPwaLaunch ? "pwa" : legacyBrowserLaunch ? "browser" : null);
                      const LaunchIcon = launchMode === "pwa" ? SmartphoneIcon : MonitorIcon;

                      return (
                        <article key={log.id} className={styles.timelineItem}>
                          <time className={styles.timelineTime} dateTime={log.occurredAtUtc}>
                            {formatWorkflowLogTime(log.occurredAtUtc)}
                          </time>
                          <span className={styles.timelineDot} aria-hidden="true" />
                          <div className={styles.timelineContent}>
                            <div className={styles.actorLine}>
                              <strong>{log.actorName}</strong>
                              <span
                                className={[
                                  styles.badge,
                                  log.actorRole.toLowerCase() === "employee" ? styles.roleBadgeEmployee : styles.roleBadgeManager,
                                ].filter(Boolean).join(" ")}
                              >
                                {getRoleLabel(log.actorRole)}
                              </span>
                              {launchMode && (
                                <span className={[styles.badge, launchMode === "pwa" ? styles.launchBadgePwa : styles.launchBadgeBrowser].join(" ")}>
                                  <LaunchIcon size={13} />
                                  {launchMode === "pwa" ? t("PWA") : t("Browser")}
                                </span>
                              )}
                            </div>
                            <p>{legacyPwaLaunch || legacyBrowserLaunch ? t("Opened platform") : translateServerMessage(log.action)}</p>
                          </div>
                          <button
                            type="button"
                            className={styles.logDeleteButton}
                            disabled={readOnly || deletePending}
                            aria-label={t("Delete log from {0} at {1}", log.actorName, formatWorkflowLogTime(log.occurredAtUtc))}
                            onClick={() => {
                              setActionError(null);
                              setDeleteIntent({
                                kind: "entry",
                                id: log.id,
                                title: t("Delete log entry"),
                                message: t("Delete this {0} log from {1}?", getRoleLabel(log.actorRole).toLowerCase(), log.actorName),
                                confirmText: t("Delete entry"),
                              });
                            }}
                          >
                            <CloseIcon size={15} />
                          </button>
                        </article>
                      );
                    })}
                    {selectedDay && filteredSelectedDayLogs.length === 0 ? (
                      <div className={styles.emptySearch}>{t("No logs match this search.")}</div>
                    ) : null}
                  </div>
                </div>
              </div>
            )}
            {readOnly && <p className={styles.managementHint}>{t("Switch to PC mode to manage history and logging.")}</p>}
            <div className={styles.managementGrid}>
              <div className={styles.managementCard}>
                <div className={styles.managementHeading}>
                  <div>
                    <span className={styles.eyebrow}>{t("Recording")}</span>
                    <strong>{t("Logging control")}</strong>
                  </div>
                  <button
                    type="button"
                    className={[styles.toggleButton, settings?.isEnabled ? styles.toggleButtonActive : ""].filter(Boolean).join(" ")}
                    aria-pressed={settings?.isEnabled ?? false}
                    disabled={readOnly || !settings || updateSettingsMutation.isPending}
                    onClick={() => settings && updateSettings(!settings.isEnabled, settings.audience)}
                  >
                    {settings?.isEnabled ? t("Logging on") : t("Logging off")}
                  </button>
                </div>

                <div className={styles.audienceGroup} role="group" aria-label={t("Choose who is logged")}>
                  {audienceOptions.map(option => (
                    <button
                      key={option.value}
                      type="button"
                      className={settings?.audience === option.value ? styles.audienceButtonActive : styles.audienceButton}
                      aria-pressed={settings?.audience === option.value}
                      disabled={readOnly || !settings || updateSettingsMutation.isPending}
                      onClick={() => settings && updateSettings(settings.isEnabled, option.value)}
                    >
                      {option.label}
                    </button>
                  ))}
                </div>
                <p className={styles.managementHint}>
                  {t("Turning logging off keeps existing history. Audience changes apply only to new activity.")}</p>
              </div>

              <div className={styles.managementCard}>
                <div className={styles.managementHeading}>
                  <div>
                    <span className={styles.eyebrow}>{t("History")}</span>
                    <strong>{t("Delete by date")}</strong>
                  </div>
                  <button
                    type="button"
                    className={styles.dangerButton}
                    disabled={readOnly || logs.length === 0 || deletePending}
                    onClick={() => {
                      setActionError(null);
                      setDeleteIntent({
                        kind: "bulk",
                        payload: { deleteAll: true },
                        title: t("Delete all history"),
                        message: t("Delete every workflow log entry? This cannot be undone."),
                        confirmText: t("Delete all"),
                      });
                    }}
                  >
                    {t("Delete all")}</button>
                </div>

                <div className={styles.rangeControls}>
                  <AvailabilityDateTimeField
                    id="workflow-log-range-from"
                    label={t("From")}
                    value={rangeFrom}
                    defaultTime="00:00"
                    dateOnly
                    onChange={setRangeFrom}
                  />
                  <AvailabilityDateTimeField
                    id="workflow-log-range-through"
                    label={t("Through")}
                    value={rangeTo}
                    defaultTime="00:00"
                    dateOnly
                    onChange={setRangeTo}
                  />
                  <button type="button" className={styles.rangeDeleteButton} disabled={readOnly || deletePending} onClick={requestDeleteRange}>
                    {t("Delete range")}</button>
                </div>
                <p className={styles.managementHint}>{t("Dates use your local timezone and include the entire Through day.")}</p>
              </div>
            </div>
          </section>
        </div>

      <ConfirmDialog
        open={deleteIntent !== null}
        title={deleteIntent?.title ?? t("Delete workflow logs")}
        message={deleteIntent?.message ?? t("Delete the selected workflow logs?")}
        confirmText={deletePending ? t("Deleting...") : deleteIntent?.confirmText ?? t("Delete")}
        confirmDisabled={deletePending}
        cancelDisabled={deletePending}
        onCancel={() => setDeleteIntent(null)}
        onConfirm={confirmDelete}
      />
    </>
  );
}

