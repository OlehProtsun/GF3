import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { createPortal } from "react-dom";
import type { ShiftCorrectionRequest } from "@entities/shift-corrections";
import type { ContractShiftApproval } from "@entities/shift-swap-approvals";
import type { ShiftSwap } from "@entities/shift-swaps";
import { formatHoursMinutes } from "@entities/containers/model/statistics";
import { dateTimeFormat, getLocale, t } from "@shared/i18n";
import { useLanguageRevision } from "@shared/i18n/useLanguageRevision";
import { ArrowRightIcon, BackIcon, CheckIcon, ChevronRightIcon, ClockIcon, CloseIcon, PencilIcon, RequestReviewIcon,
  ScheduleIcon, SearchIcon, SwapOffersIcon } from "@shared/ui/icons";
import { createIcon } from "@shared/ui/icons/createIcon";
import selectStyles from "@shared/ui/components/SearchableSelect/SearchableSelect.module.css";
import { ContainerGraphShiftCorrectionsCard } from "./ContainerGraphShiftCorrectionsCard";
import { ContainerGraphContractApprovalsCard } from "./ContainerGraphContractApprovalsCard";
import { ContainerGraphManualColumnsCard, type ScheduleActivityManualProps } from "./ContainerGraphManualColumnsCard";
import { activityClock, activityColorDefaults, activityDayKey, activityPeriodMinutes, activityTabMatches, buildActivityRows, getManualShiftOptions,
  groupActivityTimeline, matchesActivitySearch,
  statusIcons, statusLabels, swapType, type ActivityRow, type ActivityTab } from "./scheduleActivityRows";
import { ActivityCalendarIcon, ActivityStatus, ScheduleActivitySwapDetail } from "./ScheduleActivityDetail";
import { ScheduleActivityColors, type ActivityColors } from "./ScheduleActivityColors";
import styles from "./ContainerGraphScheduleActivityDialog.module.css";

type Source = { loading: boolean; error?: unknown; retry: () => void };
type DialogProps = {
  open: boolean; targetSwapId?: number | null; targetCorrectionId?: number | null; onClose: () => void; containerId: number | null; graphId: number | null;
  corrections: readonly ShiftCorrectionRequest[]; contracts: ContractShiftApproval[]; swaps: ShiftSwap[];
  correctionSource: Source; contractSource: Source; swapSource: Source;
  manual: ScheduleActivityManualProps; schedule: string; shop: string;
  disabled: boolean; hasUnsavedChanges: boolean; hasUnsavedCorrectionChanges?: boolean; onApproved: () => void; onCompare: (item: ShiftSwap) => void; colors: ActivityColors;
};

const tabs = { all: () => t("All"), corrections: () => t("Shift Corrections"), manual: () => t("Manual shifts"), swaps: () => t("Swap log") } as const;
const tabKeys = Object.keys(tabs) as ActivityTab[];
const searchLabels = { all: () => t("Search activity"), corrections: () => t("Search requests"), manual: () => t("Search shifts"), swaps: () => t("Search swaps") } as const;
const allFilter = { all: () => t("All statuses"), corrections: () => t("All statuses"), manual: () => t("All shifts"), swaps: () => t("All types") } as const;
const swapFilters = { transfer: () => t("Shift transfer"), exchange: () => t("Shift exchange") } as const;
const statuses = ["pending", "approved", "accepted", "rejected", "offered", "cancelled", "expired"] as const;
type Filter = "all" | ActivityRow["status"] | keyof typeof swapFilters;
type Layer = "filter" | "colors" | null;
const smallScreen = "(max-width: 899px)";
const tabStopSelector = "button, a[href], input, select, textarea, [tabindex], [contenteditable='true']";
const openSelectSelector = '[aria-haspopup="listbox"][aria-expanded="true"]';
const noOffers: NonNullable<ScheduleActivityManualProps["publishedShifts"]> = [];
const noPublishes: NonNullable<ScheduleActivityManualProps["pendingPublishedShifts"]> = [];
const PaletteIcon = createIcon("M12 3a9 9 0 1 0 0 18h1.1c1.4 0 2.3-1.6 1.5-2.7-.5-.8.1-1.8 1.1-1.8H17a4 4 0 0 0 4-4.1A9.1 9.1 0 0 0 12 3Zm-4.6 7.1h.1m3.3-3.1h.1m4.7.7h.1m2 3.9h.1");
const SlidersIcon = createIcon("M3 5h11m4 0h3m-7 0a2 2 0 1 0 4 0 2 2 0 1 0-4 0ZM3 12h3m4 0h11m-15 0a2 2 0 1 0 4 0 2 2 0 1 0-4 0ZM3 19h8m4 0h6m-10 0a2 2 0 1 0 4 0 2 2 0 1 0-4 0Z");

function getOtherModal(root: HTMLElement) {
  return Array.from(document.querySelectorAll<HTMLElement>('[aria-modal="true"]')).reverse().find(element =>
    element !== root && !element.closest("[hidden], [inert], [aria-hidden='true']"),
  );
}

function getTabStops(root: HTMLElement) {
  return Array.from(root.querySelectorAll<HTMLElement>(tabStopSelector)).filter(element =>
    element.tabIndex >= 0 && !element.matches(":disabled, input[type='hidden']") &&
    !element.closest("[hidden], [inert], [aria-hidden='true']") &&
    getComputedStyle(element).visibility !== "hidden" &&
    Array.from(ancestors(element, root)).every(parent => getComputedStyle(parent).display !== "none"),
  );
}

function* ancestors(element: HTMLElement, root: HTMLElement) {
  for (let parent: HTMLElement | null = element; parent && parent !== root; parent = parent.parentElement) yield parent;
}

function filterMatches(row: ActivityRow, filter: Filter, tab: ActivityTab) {
  if (filter === "all") return true;
  if (filter === "transfer" || filter === "exchange")
    return row.kind === "swap" && (row.item.requestKind === "exchange" ? "exchange" : "transfer") === filter;
  if (tab === "manual" && filter === "offered") return row.kind === "offer" || row.kind === "publish";
  return row.status === filter;
}

function filterLabel(filter: Filter, tab: ActivityTab) {
  if (filter === "all") return allFilter[tab]();
  if (filter === "transfer" || filter === "exchange") return swapFilters[filter]();
  return statusLabels[filter]();
}

function rowIcon(row: ActivityRow) {
  switch (row.kind) {
    case "correction": return ClockIcon;
    case "contract": return RequestReviewIcon;
    case "available": return ScheduleIcon;
    case "offer": case "publish": return PencilIcon;
    case "swap": return row.item.requestKind === "exchange" ? SwapOffersIcon : ArrowRightIcon;
  }
}

function moveFocus(event: ReactKeyboardEvent, elements: HTMLElement[], keys: [string, string]) {
  const index = elements.indexOf(event.currentTarget as HTMLElement);
  let next: number;
  switch (event.key) {
    case keys[0]: next = (index + elements.length - 1) % elements.length; break;
    case keys[1]: next = (index + 1) % elements.length; break;
    case "Home": next = 0; break;
    case "End": next = elements.length - 1; break;
    default: return;
  }
  event.preventDefault();
  elements[next]?.focus();
  return next;
}

function OpenScheduleActivityDialog({
  onClose, targetSwapId, targetCorrectionId, containerId, graphId, corrections, contracts, swaps, correctionSource, contractSource, swapSource,
  manual, schedule, shop, disabled, hasUnsavedChanges, hasUnsavedCorrectionChanges = hasUnsavedChanges, onApproved, onCompare, colors,
}: Omit<DialogProps, "open">) {
  const language = useLanguageRevision();
  const id = useId();
  const targetTab = targetCorrectionId != null ? "corrections" : targetSwapId != null ? "swaps" : null;
  const targetKey = targetCorrectionId != null ? `correction:${targetCorrectionId}` : targetSwapId != null ? `swap:${targetSwapId}` : null;
  const [tab, setTab] = useState<ActivityTab>(targetTab ?? "all");
  const [search, setSearch] = useState("");
  const [filters, setFilters] = useState<Partial<Record<ActivityTab, Filter>>>({});
  const [selection, setSelection] = useState<Partial<Record<ActivityTab, string>>>(() =>
    targetTab && targetKey ? { [targetTab]: targetKey } : {});
  const [mobileDetail, setMobileDetail] = useState(() => targetKey != null && window.matchMedia(smallScreen).matches);
  const [offeredExpanded, setOfferedExpanded] = useState(true);
  const [layer, setLayer] = useState<Layer>(null);
  const [today, setToday] = useState(() => activityDayKey(Date.now()));
  useEffect(() => {
    const checkDay = () => setToday(activityDayKey(Date.now()));
    const timer = window.setInterval(checkDay, 60_000);
    window.addEventListener("focus", checkDay);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", checkDay);
    };
  }, []);
  const busy = useRef({ correction: false, contract: false, colors: false });
  const dialogRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const colorsRef = useRef<HTMLDivElement>(null);
  const colorsButton = useRef<HTMLButtonElement>(null);
  const filterRef = useRef<HTMLDivElement>(null);
  const filterButton = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const listContentRef = useRef<HTMLDivElement>(null);
  const detailRef = useRef<HTMLElement>(null);
  const backRef = useRef<HTMLButtonElement>(null);
  const listFocus = useRef<"row" | "back" | null>(null);
  const scrollByTab = useRef<Partial<Record<ActivityTab, number>>>({});
  const keyboardHandlers = useRef<{ close: () => void; dismissLayer: () => boolean; back: () => boolean }>(
    { close: onClose, dismissLayer: () => false, back: () => false },
  );

  const offers = manual.publishedShifts ?? noOffers;
  const publishes = manual.pendingPublishedShifts ?? noPublishes;
  const { year, month, columns, employees } = manual;
  const { rows, available } = useMemo(() => buildActivityRows({
    corrections, contracts, swaps, offers, publishes, options: getManualShiftOptions(columns, year, month, offers, publishes),
    year, month, employeeNames: new Map(employees.map(employee => [employee.id, `${employee.firstName} ${employee.lastName}`.trim()])),
    shop, schedule,
  // The formatters and row labels follow the account language.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [corrections, contracts, swaps, offers, publishes, columns, year, month, employees, shop, schedule, language]);
  const previousPublishes = useRef(new Set(publishes.map(item => item.clientId)));
  useLayoutEffect(() => {
    if (publishes.some(item => !previousPublishes.current.has(item.clientId))) setOfferedExpanded(true);
    previousPublishes.current = new Set(publishes.map(item => item.clientId));
  }, [publishes]);
  const tabRows = rows.filter(row => activityTabMatches(row, tab));
  const tabCounts = tabKeys.map(key => rows.filter(row => activityTabMatches(row, key)).length);
  const searchable = (tab === "manual" ? [...available, ...tabRows] : tabRows).filter(row => matchesActivitySearch(row, search));
  const filter: Filter = filters[tab] ?? "all";
  const period = Number.isInteger(year) && year > 0 && month >= 1 && month <= 12
    ? dateTimeFormat("en-GB", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(year, month - 1, 1))) : "";
  const scheduleContext = [shop.trim() || schedule.trim(), period && period[0].toLocaleUpperCase(getLocale()) + period.slice(1)]
    .filter(Boolean).join(" · ");
  const filterKeys: Filter[] = tab === "manual" ? ["all", "available", "offered"] : tab === "swaps" ? ["all", "transfer", "exchange"]
    : ["all", ...statuses.filter(status => tabRows.some(row => row.status === status) || filter === status)];
  const filtered = searchable.filter(row => filterMatches(row, filter, tab));
  const offeredVisible = offeredExpanded || filter === "offered" || !!search.trim();
  const visible = tab === "manual" && !offeredVisible ? filtered.filter(row => row.kind === "available") : filtered;
  const exactTarget = targetTab === tab && selection[tab] === targetKey && !search.trim() && filter === "all";
  const selected = visible.find(row => row.key === selection[tab]) ?? (exactTarget ? undefined : visible[0]);
  const manualRow = selected?.kind === "available" || selected?.kind === "offer" || selected?.kind === "publish" ? selected : null;
  const sources = tab === "all" ? [correctionSource, contractSource, swapSource] : tab === "corrections" ? [correctionSource, contractSource] : [swapSource];
  const isLoading = sources.some(source => source.loading);
  const errors = sources.filter(source => source.error);

  function close() {
    if (!Object.values(busy.current).some(Boolean)) onClose();
  }

  function dismissLayer(restoreFocus: boolean) {
    if (!layer) return false;
    if (layer === "colors" && busy.current.colors) return true;
    setLayer(null);
    if (restoreFocus) (layer === "colors" ? colorsButton : filterButton).current?.focus();
    return true;
  }

  function back() {
    if (!mobileDetail || !window.matchMedia(smallScreen).matches) return false;
    listFocus.current = "row";
    setMobileDetail(false);
    return true;
  }

  useLayoutEffect(() => {
    keyboardHandlers.current = { close, dismissLayer: () => dismissLayer(true), back };
  });

  useLayoutEffect(() => {
    const root = dialogRef.current!;
    const previousFocus = document.activeElement;
    const previousOverflow = document.body.style.overflow;
    const previousRootOverflow = document.documentElement.style.overflow;
    document.body.style.overflow = "hidden";
    document.documentElement.style.overflow = "hidden";
    closeRef.current?.focus();

    const getOpenSelect = () => root.querySelector<HTMLElement>(openSelectSelector);
    const getSelectPortal = (trigger: HTMLElement | null) => trigger && Array.from(
      document.querySelectorAll<HTMLElement>(`.${selectStyles.dropdownPortal}`),
    ).find(element =>
      element.querySelector('[role="listbox"]')?.getAttribute("aria-label") === trigger.getAttribute("aria-label"),
    );
    const handleFocus = (event: FocusEvent) => {
      if (getOtherModal(root) || !(event.target instanceof Node)) return;
      if (!root.contains(event.target) && !getSelectPortal(getOpenSelect())?.contains(event.target)) {
        closeRef.current?.focus();
      }
    };
    const handleKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" && event.key !== "Tab") return;
      const child = getOtherModal(root);
      const select = getOpenSelect();
      if (event.key === "Escape") {
        if (child) return;
        if (select) { select.focus(); return; }
        event.preventDefault();
        event.stopPropagation();
        const handlers = keyboardHandlers.current;
        if (!handlers.dismissLayer() && !handlers.back()) handlers.close();
        return;
      }
      const portal = child ? null : getSelectPortal(select);
      const stops = getTabStops(child ?? root);
      if (select && portal) stops.splice(stops.indexOf(select) + 1, 0, ...getTabStops(portal));
      const index = stops.indexOf(document.activeElement as HTMLElement);
      const step = event.shiftKey ? -1 : 1;
      if (portal || index === -1 || !stops[index + step]) {
        event.preventDefault();
        const next = index === -1 ? (event.shiftKey ? stops.at(-1) : stops[0]) : stops.at((index + step) % stops.length);
        (next ?? closeRef.current)?.focus();
      }
    };
    window.addEventListener("keydown", handleKey, true);
    document.addEventListener("focusin", handleFocus);
    return () => {
      window.removeEventListener("keydown", handleKey, true);
      document.removeEventListener("focusin", handleFocus);
      document.body.style.overflow = previousOverflow;
      document.documentElement.style.overflow = previousRootOverflow;
      if (previousFocus instanceof HTMLElement && previousFocus.isConnected) previousFocus.focus({ preventScroll: true });
    };
  }, []);

  useLayoutEffect(() => {
    if (!layer) return;
    const boundary = layer === "colors" ? colorsRef.current : filterRef.current;
    const handlePointer = (event: PointerEvent) => {
      if (event.target instanceof Node && dialogRef.current?.contains(event.target)
        && !getOtherModal(dialogRef.current) && !boundary?.contains(event.target)) dismissLayer(false);
    };
    document.addEventListener("pointerdown", handlePointer);
    return () => document.removeEventListener("pointerdown", handlePointer);
  });

  useLayoutEffect(() => {
    const list = listRef.current!;
    if (!mobileDetail || !window.matchMedia(smallScreen).matches) list.scrollTop = scrollByTab.current[tab] ?? 0;
    if (listFocus.current === "back" && window.matchMedia(smallScreen).matches) backRef.current?.focus();
    if (listFocus.current === "row")
      (list.querySelector<HTMLElement>('[aria-pressed="true"]') ?? list)?.focus({ preventScroll: true });
    listFocus.current = null;
  }, [tab, mobileDetail]);

  useLayoutEffect(() => {
    const list = listRef.current!;
    function updateFades() {
      const room = list.scrollHeight - list.clientHeight;
      list.parentElement?.toggleAttribute("data-fade-start", list.clientHeight > 0 && list.scrollTop > 1);
      list.parentElement?.toggleAttribute("data-fade-end", list.clientHeight > 0 && room - list.scrollTop > 1);
    }
    function onScroll() {
      if (list.clientHeight > 0) scrollByTab.current[tab] = list.scrollTop;
      updateFades();
    }
    updateFades();
    const observer = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(updateFades);
    observer?.observe(list);
    if (listContentRef.current) observer?.observe(listContentRef.current);
    list.addEventListener("scroll", onScroll, { passive: true });
    return () => { observer?.disconnect(); list.removeEventListener("scroll", onScroll); };
  }, [tab, mobileDetail, visible.length]);

  useLayoutEffect(() => { if (detailRef.current) detailRef.current.scrollTop = 0; }, [selected?.key]);

  const selectedKey = selected?.key;
  const revealedTarget = useRef(false);
  useLayoutEffect(() => {
    if (revealedTarget.current || !targetKey || tab !== targetTab || isLoading ||
      (mobileDetail && window.matchMedia(smallScreen).matches) || selectedKey !== targetKey) return;
    const list = listRef.current;
    const row = list?.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (!list || !row) return;
    row.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    scrollByTab.current[tab] = list.scrollTop;
    revealedTarget.current = true;
  }, [targetKey, targetTab, tab, isLoading, mobileDetail, selectedKey]);
  const preferredKey = selection[tab];
  const selectionRemoved = !exactTarget && !!preferredKey && !rows.some(row => row.key === preferredKey)
    && !available.some(row => row.key === preferredKey);
  useLayoutEffect(() => {
    if (!selectionRemoved) return;
    setSelection(current => ({ ...current, [tab]: selectedKey }));
    if (mobileDetail && window.matchMedia(smallScreen).matches) {
      listFocus.current = "row";
      setMobileDetail(false);
    }
  }, [selectionRemoved, selectedKey, tab, mobileDetail]);

  useLayoutEffect(() => {
    if (layer === "filter")
      filterRef.current?.querySelector<HTMLElement>('[aria-checked="true"]')?.focus({ preventScroll: true });
  }, [layer]);

  function selectTab(key: ActivityTab) {
    if (key === tab || busy.current.colors) return;
    dialogRef.current?.querySelector<HTMLButtonElement>(openSelectSelector)?.click();
    setLayer(null);
    setMobileDetail(false);
    setTab(key);
  }

  function selectRow(row: ActivityRow) {
    dismissLayer(false);
    setSelection(current => ({ ...current, [tab]: row.key }));
    if (window.matchMedia(smallScreen).matches) {
      listFocus.current = "back";
      setMobileDetail(true);
    }
  }

  function changeSearch(value: string) {
    scrollByTab.current[tab] = 0;
    if (listRef.current) listRef.current.scrollTop = 0;
    setSearch(value);
  }

  function renderRow(row: ActivityRow) {
    const Icon = rowIcon(row);
    const type = row.kind === "swap" ? swapType(row.item) : row.kind;
    return <button key={row.key} type="button" className={styles.row} data-activity-key={row.key} aria-pressed={selected?.key === row.key}
      onClick={() => selectRow(row)} onKeyDown={event => moveFocus(event,
        Array.from(listRef.current?.querySelectorAll<HTMLButtonElement>(`.${styles.row}`) ?? []), ["ArrowUp", "ArrowDown"])}>
      <span className={styles.rowIcon} data-kind={type} data-status={row.status} aria-hidden="true"><Icon size={24} /></span>
      <span className={styles.rowText}><strong title={row.title}>{row.title}</strong><small>
        {tab === "all" && (row.kind === "offer" || row.kind === "publish") ? `${t("Manual shift")} · ` : ""}{row.subtitle}
        {row.timestamp !== null && <> · <time dateTime={new Date(row.timestamp).toISOString()}>{activityClock(row.timestamp)}</time></>}
      </small></span>
      <span className={styles.rowMeta}>
        {row.kind === "available" ? <span className={styles.rowAux}>{formatHoursMinutes(activityPeriodMinutes(row.item.fromTime, row.item.toTime))}</span>
          : tab === "manual" && row.kind === "offer" ? <span className={styles.rowAux}>{t(row.item.visibility === "private" ? "Private" : "Public")}</span>
          : <ActivityStatus status={row.status} label={row.kind === "publish" ? t("Pending save") : undefined} />}
      </span>
    </button>;
  }

  function renderTimeline(events: ActivityRow[]) {
    return groupActivityTimeline(events, today).map(group => {
      const heading = `${id}-day-${group.key}`;
      return <section key={group.key} className={styles.dayGroup} aria-labelledby={heading}>
        <h3 id={heading} className={styles.dayHeading}>{group.label}
          {group.date && <time dateTime={group.key}>{group.date}</time>}
        </h3>
        <div>
          {group.rows.map(row => <div key={row.key} className={styles.timelineItem}>{renderRow(row)}</div>)}
        </div>
      </section>;
    });
  }

  const activateLayer = (next: Exclude<Layer, null>) => {
    if (busy.current.colors) return;
    dialogRef.current?.querySelector<HTMLButtonElement>(openSelectSelector)?.click();
    setLayer(current => current === next ? null : next);
  };

  return createPortal(
    <div className={`${styles.overlay} ${styles.activityOverlay}`} onClick={event => {
      if (event.target === event.currentTarget && !getOtherModal(dialogRef.current!)) {
        if (!dismissLayer(false)) close();
      }
    }}>
      <div ref={dialogRef} className={`${styles.dialog} ${styles.compactActivity}`} role="dialog" aria-modal="true" aria-labelledby={`${id}-title`}
        data-mobile-detail={mobileDetail || undefined}>
        <header className={styles.header}>
          <span className={`${styles.icon} ${styles.activityIcon}`} aria-hidden="true"><ActivityCalendarIcon size={42} /></span>
          <div className={styles.headerText}>
            <h2 id={`${id}-title`}>{t("Schedule Activity")}</h2>
            {scheduleContext && <p title={scheduleContext}>{scheduleContext}</p>}
          </div>
          <div className={styles.settingsAnchor} ref={colorsRef}>
            <button type="button" ref={colorsButton} className={styles.iconButton} aria-label={t("Highlight colors")}
              aria-expanded={layer === "colors"} aria-controls={layer === "colors" ? `${id}-colors` : undefined}
              disabled={!containerId || !graphId} onClick={() => activateLayer("colors")}><PaletteIcon size={28} fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" /></button>
            {layer === "colors" && <ScheduleActivityColors id={`${id}-colors`} colors={colors}
              onSaving={value => { busy.current.colors = value; }} onClose={() => dismissLayer(true)} />}
          </div>
          <button ref={closeRef} type="button" className={styles.iconButton} aria-label={t("Close")} onClick={close}><CloseIcon size={23} /></button>
        </header>
        <div role="tablist" aria-labelledby={`${id}-title`} className={styles.tabs}>
          {tabKeys.map((key, index) => <button key={key} type="button" role="tab" data-activity-tab={key} id={`${id}-tab-${key}`}
            aria-label={`${tabs[key]()} ${tabCounts[index]}`}
            aria-controls={`${id}-panel`} aria-selected={tab === key} tabIndex={tab === key ? 0 : -1}
            onClick={() => selectTab(key)} onKeyDown={event => {
              const next = moveFocus(event, Array.from(event.currentTarget.parentElement!.querySelectorAll("button")), ["ArrowLeft", "ArrowRight"]);
              if (next !== undefined) selectTab(tabKeys[next]);
            }}>
            {key === "corrections" ? t("Activity corrections tab") : key === "swaps" ? t("Activity swaps tab") : tabs[key]()}<span>{tabCounts[index]}</span>
          </button>)}
        </div>
        <div className={styles.split} id={`${id}-panel`} role="tabpanel" aria-labelledby={`${id}-tab-${tab}`}>
          <div className={styles.master}>
            <div className={styles.toolbar}>
              <label className={styles.search}>
                <SearchIcon size={21} />
                <input type="search" value={search} aria-label={searchLabels[tab]()}
                  placeholder={searchLabels[tab]()} onChange={event => changeSearch(event.target.value)} />
              </label>
              <div className={styles.filterAnchor} ref={filterRef}>
                <button type="button" ref={filterButton} className={styles.filterButton} aria-haspopup="menu"
                  aria-label={filterLabel(filter, tab)}
                  aria-expanded={layer === "filter"} aria-controls={layer === "filter" ? `${id}-filter` : undefined}
                  onClick={() => activateLayer("filter")} onKeyDown={event => {
                    if (event.key === "ArrowDown" && layer !== "filter") { event.preventDefault(); activateLayer("filter"); }
                  }}><SlidersIcon className={styles.statusFilterIcon} size={28} fill="none" stroke="currentColor" strokeWidth="1.6" />
                  <span>{filter === "all" && (tab === "all" || tab === "corrections") ? t("Status") : filterLabel(filter, tab)}</span>
                  <ChevronRightIcon className={styles.chevron} size={19} /></button>
                {layer === "filter" && <div className={`${styles.popover} ${styles.filterMenu}`} id={`${id}-filter`} role="menu" aria-label={allFilter[tab]()}>
                  {filterKeys.map(key => {
                    const Icon = key === "all" ? CheckIcon : key === "transfer" ? ArrowRightIcon : key === "exchange" ? SwapOffersIcon : statusIcons[key];
                    const count = searchable.filter(row => filterMatches(row, key, tab)).length;
                    return <button key={key} type="button" role="menuitemradio" aria-checked={key === filter}
                      aria-label={`${filterLabel(key, tab)} ${count}`} onClick={() => {
                      setFilters(current => ({ ...current, [tab]: key }));
                      if (listRef.current) listRef.current.scrollTop = 0;
                      dismissLayer(true);
                    }} onKeyDown={event => moveFocus(event, Array.from(event.currentTarget.parentElement!.querySelectorAll("button")), ["ArrowUp", "ArrowDown"])}>
                      <span className={styles.status} data-status={key}><Icon size={19} /></span>
                      <span>{filterLabel(key, tab)}</span>
                      {key === filter && key !== "all" && <CheckIcon size={14} />}
                      <span>{count}</span>
                    </button>;
                  })}
                </div>}
              </div>
            </div>
            <div className={styles.listFrame}>
              <div className={styles.list} ref={listRef} role="region" aria-label={t("Activity list")} tabIndex={0}>
                <div ref={listContentRef}>
                  {isLoading && <p className={styles.empty} role="status">{t("Loading activity...")}</p>}
                  {errors.length > 0 && <div className={styles.loadError} role="alert">
                    <span>{t("Could not load schedule activity.")}</span>
                    <button type="button" onClick={() => errors.forEach(source => source.retry())}>{t("Retry")}</button>
                  </div>}
                  {tab === "manual" ? <>
                    {filter !== "offered" && <><h3 className={styles.groupTitle}>{t("Available shifts")}</h3>
                      {filtered.filter(row => row.kind === "available").map(renderRow)}
                      {!available.length && !isLoading && !errors.length && <p className={styles.empty}>{t("No available shifts. Enter a time range in the matrix.")}</p>}
                    </>}
                    {filter !== "available" && <>
                      <button type="button" className={styles.groupTitle} aria-expanded={offeredVisible} disabled={filter === "offered" || !!search.trim()}
                        onClick={() => setOfferedExpanded(value => !value)}>{t("Offered")} ({tabRows.length})<ChevronRightIcon className={styles.chevron} size={18} /></button>
                      {offeredVisible && renderTimeline(filtered.filter(row => row.kind !== "available"))}
                      {offeredVisible && !tabRows.length && !isLoading && !errors.length && <p className={styles.empty}>{t("No offered shifts.")}</p>}
                    </>}
                  </> : renderTimeline(filtered)}
                  {!isLoading && !errors.length && !filtered.length && (search.trim() || filter !== "all" || tab !== "manual") &&
                    <p className={styles.empty} role="status">{t(search.trim() || filter !== "all" ? "No activity matches your filters." : "No schedule activity yet.")}</p>}
                </div>
              </div>
            </div>
          </div>
          <section className={styles.detail} ref={detailRef} aria-label={t("Activity details")}>
            <button type="button" ref={backRef} className={styles.back} hidden={!mobileDetail} onClick={back}><BackIcon size={18} />{t("Back")}</button>
            <ContainerGraphShiftCorrectionsCard containerId={containerId} graphId={graphId}
              disabled={disabled || !!correctionSource.error} hasUnsavedChanges={hasUnsavedCorrectionChanges} onApproved={onApproved}
              onReviewBusyChange={value => { busy.current.correction = value; }}
              activitySelection={{ request: selected?.kind === "correction" ? selected.item : null, timestamp: selected?.timestamp, highlightColor: colors.correction.value ?? activityColorDefaults.correction }} />
            <ContainerGraphContractApprovalsCard containerId={containerId} graphId={graphId}
              disabled={disabled || !!contractSource.error} hasUnsavedChanges={hasUnsavedChanges} onApproved={onApproved}
              onReviewBusyChange={value => { busy.current.contract = value; }}
              activitySelection={{ request: selected?.kind === "contract" ? selected.item : null, timestamp: selected?.timestamp, requests: contracts }} />
            <ContainerGraphManualColumnsCard {...manual} activitySelection={{ row: manualRow, timestamp: manualRow?.timestamp, location: shop || schedule,
              actionsUnavailable: swapSource.loading || !!swapSource.error, requiresSave: !graphId }} />
            {tab === "manual" && !manualRow && manual.publishError && <p className={styles.error} role="alert">{manual.publishError}</p>}
            {selected?.kind === "swap" && <ScheduleActivitySwapDetail swap={selected.item} timestamp={selected.timestamp} onCompare={onCompare} />}
            {!selected && exactTarget && !isLoading && !errors.length && <p className={styles.empty} role="status">{t("This request is no longer available.")}</p>}
            {!selected && !exactTarget && !mobileDetail && <p className={styles.empty}>{t("Select activity to see its details.")}</p>}
          </section>
        </div>
      </div>
    </div>, document.body,
  );
}

export function ContainerGraphScheduleActivityDialog({ open, ...props }: DialogProps) {
  return open ? <OpenScheduleActivityDialog {...props} /> : null;
}
