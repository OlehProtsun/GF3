import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { filterShiftSwaps, type ShiftSwap } from "@entities/shift-swaps";
import { t } from "@shared/i18n";
import { useLanguageRevision } from "@shared/i18n/useLanguageRevision";
import { ArrowRightIcon, BackIcon, CloseIcon, EyeIcon, SearchIcon, SwapOffersIcon, TrashIcon } from "@shared/ui/icons";
import { ErrorBanner } from "@shared/ui/components/ErrorBanner";
import { ActivityDetailHeading, ActivityStatus, ActivitySwapShifts } from "./ScheduleActivityDetail";
import { activityCalendarDate, activityClock, activityDate, activityDayKey, getSwapActivityTimestamp, groupActivityTimeline, swapType, swapTypeLabel } from "./scheduleActivityRows";
import styles from "./ContainerGraphScheduleActivityDialog.module.css";
import swapsStyles from "./ContainerSwapsDialog.module.css";

type Props = {
  open: boolean;
  containerLabel?: string;
  swaps: ShiftSwap[];
  isLoading: boolean;
  isError: boolean;
  actionError: string | null;
  isActionPending: boolean;
  onRetry: () => void;
  onClose: () => void;
  onView: (swap: ShiftSwap) => void;
  onCancel: (swap: ShiftSwap) => void;
  onDelete: (swap: ShiftSwap) => void;
};

const tabLabels = { all: () => t("All"), open: () => t("Open status"), accepted: () => t("Accepted"), cancelled: () => t("Cancelled"), exchange: () => t("Exchange") } as const;
type TabKey = keyof typeof tabLabels;
const tabKeys = Object.keys(tabLabels) as TabKey[];
const smallScreen = "(max-width: 899px)";

function matchesTab(swap: ShiftSwap, tab: TabKey) {
  return tab === "all" || (tab === "exchange" ? swap.requestKind === "exchange" : swap.status === tab);
}

function statusLabel(status: ShiftSwap["status"]) {
  return status === "rejected" ? t("Rejected") : tabLabels[status]();
}

function recipientName(swap: ShiftSwap) {
  if (swap.status === "accepted") return swap.acceptedByEmployeeName || swap.targetEmployeeName || t("Employee");
  return swap.targetEmployeeName || t(swap.visibility === "private" || swap.requestKind === "exchange" ? "Unknown employee" : "Everyone");
}

function swapTitle(swap: ShiftSwap) {
  const from = swap.fromEmployeeName || t("Unknown employee");
  if (swap.requestKind === "exchange") return `${from} ⇄ ${recipientName(swap)}`;
  return `${from} → ${recipientName(swap)}`;
}

function OpenContainerSwapsDialog(props: Omit<Props, "open">) {
  const { containerLabel, swaps, isLoading, isError, actionError, isActionPending, onRetry, onClose, onView, onCancel, onDelete } = props;
  const id = useId();
  const rootRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const listContentRef = useRef<HTMLDivElement>(null);
  const language = useLanguageRevision();
  const detailRef = useRef<HTMLElement>(null);
  const backRef = useRef<HTMLButtonElement>(null);
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const keyboardHandlers = useRef({ onClose, back: (): boolean => false });
  const pendingFocus = useRef<"row" | "back" | null>(null);
  const [tab, setTab] = useState<TabKey>("all");
  const [search, setSearch] = useState("");
  const [selection, setSelection] = useState<Partial<Record<TabKey, number>>>({});
  const [mobileDetail, setMobileDetail] = useState(false);
  const [today, setToday] = useState(() => activityDayKey(Date.now()));
  useEffect(() => {
    const updateToday = () => setToday(activityDayKey(Date.now()));
    const interval = window.setInterval(updateToday, 60_000);
    window.addEventListener("focus", updateToday);
    return () => {
      window.clearInterval(interval);
      window.removeEventListener("focus", updateToday);
    };
  }, []);
  const timestamps = useMemo(() => new Map(swaps.map(swap => [swap.id, getSwapActivityTimestamp(swap)])), [swaps]);
  const shown = useMemo(() => {
    const match = filterShiftSwaps(swaps, search, swap => {
      const timestamp = timestamps.get(swap.id);
      if (timestamp == null) return [];
      return [activityCalendarDate(timestamp), activityDayKey(timestamp), activityClock(timestamp)];
    });
    return match.filter(swap => matchesTab(swap, tab))
      .sort((a, b) => (timestamps.get(b.id) ?? -Infinity) - (timestamps.get(a.id) ?? -Infinity));
    // Date search follows the chosen display language.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [swaps, search, tab, timestamps, language]);
  const selected = !isError && !isLoading ? shown.find(swap => swap.id === selection[tab]) ?? shown[0] : undefined;
  const showingMobileDetail = mobileDetail && selected?.id === selection[tab] && selected != null;

  function back() {
    if (!showingMobileDetail || !window.matchMedia(smallScreen).matches) return false;
    pendingFocus.current = "row";
    setMobileDetail(false);
    return true;
  }

  useLayoutEffect(() => { keyboardHandlers.current = { onClose, back }; });

  useLayoutEffect(() => {
    const root = rootRef.current!;
    const previousFocus = document.activeElement;
    const oldBodyOverflow = document.body.style.overflow;
    const oldRootOverflow = document.documentElement.style.overflow;
    const anotherModalOpen = () => Array.from(document.querySelectorAll<HTMLElement>('[aria-modal="true"]')).some(item => item !== root && !item.closest("[hidden], [inert], [aria-hidden='true']"));
    const onFocusIn = (event: FocusEvent) => {
      if (!anotherModalOpen() && event.target instanceof Node && !root.contains(event.target)) closeRef.current?.focus();
    };
    document.body.style.overflow = "hidden";
    document.documentElement.style.overflow = "hidden";
    closeRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (anotherModalOpen()) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        if (!keyboardHandlers.current.back()) keyboardHandlers.current.onClose();
      }
      if (event.key === "Tab") {
        const small = window.matchMedia(smallScreen).matches;
        const stops = Array.from(root.querySelectorAll<HTMLElement>('button, input, [tabindex="0"]')).filter(item =>
          item.tabIndex >= 0 && !item.matches(":disabled") && !item.closest("[hidden]") &&
          (!small || !item.closest(root.hasAttribute("data-mobile-detail") ? `.${styles.master}` : `.${styles.detail}`)));
        const index = stops.indexOf(document.activeElement as HTMLElement);
        if (!stops.length || (event.shiftKey ? index <= 0 : index === -1 || index === stops.length - 1)) {
          event.preventDefault();
          (event.shiftKey ? stops.at(-1) : stops[0])?.focus();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    document.addEventListener("focusin", onFocusIn);
    return () => {
      window.removeEventListener("keydown", onKeyDown, true);
      document.removeEventListener("focusin", onFocusIn);
      document.body.style.overflow = oldBodyOverflow;
      document.documentElement.style.overflow = oldRootOverflow;
      if (previousFocus instanceof HTMLElement && previousFocus.isConnected) previousFocus.focus({ preventScroll: true });
    };
  }, []);

  useLayoutEffect(() => {
    if (pendingFocus.current === "back") backRef.current?.focus();
    if (pendingFocus.current === "row")
      (listRef.current?.querySelector<HTMLElement>('[aria-pressed="true"]') ?? listRef.current)?.focus({ preventScroll: true });
    pendingFocus.current = null;
  }, [showingMobileDetail]);

  useLayoutEffect(() => {
    if (detailRef.current) detailRef.current.scrollTop = 0;
  }, [selected?.id]);

  useLayoutEffect(() => {
    if (!mobileDetail || showingMobileDetail || isLoading || isError) return;
    setMobileDetail(false);
    (listRef.current?.querySelector<HTMLElement>('[aria-pressed="true"]') ?? listRef.current)?.focus({ preventScroll: true });
  }, [mobileDetail, showingMobileDetail, isLoading, isError]);

  useLayoutEffect(() => {
    const list = listRef.current!;
    const fade = () => {
      const visible = list.clientHeight > 0;
      list.parentElement?.toggleAttribute("data-fade-start", visible && list.scrollTop > 1);
      list.parentElement?.toggleAttribute("data-fade-end", visible && list.scrollHeight - list.clientHeight - list.scrollTop > 1);
    };
    fade();
    const observer = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(fade);
    observer?.observe(list);
    if (listContentRef.current) observer?.observe(listContentRef.current);
    list.addEventListener("scroll", fade, { passive: true });
    return () => { observer?.disconnect(); list.removeEventListener("scroll", fade); };
  }, [shown.length, showingMobileDetail]);

  function selectTab(key: TabKey) {
    if (key === tab) return;
    if (listRef.current) listRef.current.scrollTop = 0;
    setMobileDetail(false);
    setTab(key);
  }

  function selectSwap(swap: ShiftSwap) {
    setSelection(current => ({ ...current, [tab]: swap.id }));
    if (window.matchMedia(smallScreen).matches) {
      pendingFocus.current = "back";
      setMobileDetail(true);
    }
  }

  function renderSwapRow(swap: ShiftSwap, timestamp: number | null) {
    const exchange = swap.requestKind === "exchange";
    const status = swap.status === "open" ? "pending" : swap.status;
    const date = activityDate(swap.year, swap.month, swap.dayOfMonth);
    const returnDate = exchange && swap.returnYear && swap.returnMonth && swap.returnDayOfMonth
      ? activityDate(swap.returnYear, swap.returnMonth, swap.returnDayOfMonth) : null;
    const dates = returnDate && returnDate !== date ? `${date} / ${returnDate}` : date;
    return <div key={swap.id} className={styles.timelineItem}>
      <button type="button" className={styles.row} aria-pressed={selected?.id === swap.id}
        onClick={() => selectSwap(swap)} onKeyDown={event => {
          if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
          const rows = Array.from(listRef.current?.querySelectorAll<HTMLButtonElement>("button[aria-pressed]") ?? []);
          const index = rows.indexOf(event.currentTarget);
          const step = event.key === "ArrowDown" ? 1 : -1;
          event.preventDefault();
          rows[(index + step + rows.length) % rows.length]?.focus();
        }}>
        <span className={`${styles.rowIcon} ${swapsStyles.rowIcon}`} data-kind={swapType(swap)} data-status={status} aria-hidden="true">
          {exchange ? <SwapOffersIcon size={24} /> : <ArrowRightIcon size={24} />}
        </span>
        <span className={styles.rowText}><strong title={swapTitle(swap)}>{swapTitle(swap)}</strong>
          <small>{swapTypeLabel(swap)}
            {timestamp !== null && <> · <time dateTime={new Date(timestamp).toISOString()}>{activityClock(timestamp)}</time></>}
          </small>
          <small>{dates} · {t(swap.visibility === "private" ? "Private" : "Public")}</small>
        </span>
        <span className={styles.rowMeta}><ActivityStatus status={status} label={statusLabel(swap.status)} /></span>
      </button></div>;
  }

  const searchLabel = t("Search by employee, date or schedule");
  const selectedStatus = selected?.status === "open" ? "pending" : selected?.status;
  const groups = groupActivityTimeline(shown.map(swap => ({ swap, timestamp: timestamps.get(swap.id) ?? null })), today);
  return createPortal(<div className={`${styles.overlay} ${styles.activityOverlay} ${swapsStyles.overlay}`} onMouseDown={event => {
    if (event.target === event.currentTarget && !Array.from(document.querySelectorAll('[aria-modal="true"]')).some(node => node !== rootRef.current)) onClose();
  }}>
    <div ref={rootRef} className={`${styles.dialog} ${styles.compactActivity} ${swapsStyles.dialog}`} role="dialog" aria-modal="true" aria-labelledby={`${id}-title`}
      data-mobile-detail={showingMobileDetail || undefined}>
      <header className={styles.header}>
        <span className={`${styles.icon} ${styles.activityIcon}`} aria-hidden="true"><SwapOffersIcon size={34} /></span>
        <div className={styles.headerText}>
          <h2 id={`${id}-title`}>{t("Container Swaps")}</h2>
          {containerLabel && <p title={containerLabel}>{containerLabel}</p>}
        </div>
        <button ref={closeRef} type="button" className={styles.iconButton} aria-label={t("Close")} onClick={onClose}><CloseIcon size={23} /></button>
      </header>
      <div className={`${styles.tabs} ${swapsStyles.tabs}`} role="tablist" aria-label={t("Swap filters")}>
        {tabKeys.map((key, index) => {
          const label = tabLabels[key]();
          const count = swaps.filter(swap => matchesTab(swap, key)).length;
          return <button key={key} ref={element => { tabRefs.current[index] = element; }} id={`${id}-tab-${key}`} type="button" role="tab" data-activity-tab={key}
            aria-label={`${label} ${count}`} aria-controls={`${id}-panel`} aria-selected={tab === key} tabIndex={tab === key ? 0 : -1}
            onClick={() => selectTab(key)} onKeyDown={event => {
              const next = event.key === "ArrowRight" ? (index + 1) % tabKeys.length : event.key === "ArrowLeft" ? (index + tabKeys.length - 1) % tabKeys.length : event.key === "Home" ? 0 : event.key === "End" ? tabKeys.length - 1 : -1;
              if (next < 0) return;
              event.preventDefault();
              selectTab(tabKeys[next]);
              tabRefs.current[next]?.focus();
            }}>{label}<span>{count}</span></button>;
        })}
      </div>
      <div id={`${id}-panel`} className={styles.split} role="tabpanel" aria-labelledby={`${id}-tab-${tab}`}>
        <div className={styles.master}>
          <div className={`${styles.toolbar} ${swapsStyles.toolbar}`}>
            <label className={styles.search}>
              <SearchIcon size={21} />
              <input type="search" value={search} placeholder={searchLabel} aria-label={t("Search swaps by giver, receiver, date or schedule")}
                onChange={event => {
                  if (listRef.current) listRef.current.scrollTop = 0;
                  setSearch(event.target.value);
                }} />
            </label>
          </div>
          <div className={styles.listFrame}>
            <div className={styles.list} ref={listRef} role="region" aria-label={t("Swaps")} tabIndex={0}>
              <div ref={listContentRef}>
                {isLoading ? <p className={styles.empty} role="status">{t("Loading swaps...")}</p> : isError
                  ? <div className={styles.loadError} role="alert">{t("Could not load swaps for this container.")} <button type="button" onClick={onRetry}>{t("Retry")}</button></div>
                  : !shown.length ? <p className={styles.empty} role="status">{t(swaps.length ? "No swaps match this search." : "No swaps in this container.")}</p>
                  : groups.map(group => {
                    const heading = `${id}-swap-day-${group.key}`;
                    return <section key={group.key} className={styles.dayGroup} aria-labelledby={heading}>
                      <h3 id={heading} className={styles.dayHeading}>{group.label}{group.date && <time dateTime={group.key}>{group.date}</time>}</h3>
                      <div>{group.rows.map(({ swap, timestamp }) => renderSwapRow(swap, timestamp))}</div>
                    </section>;
                  })}
              </div>
            </div>
          </div>
        </div>
        <section className={styles.detail} ref={detailRef} aria-label={t("Details")}>
          <button type="button" ref={backRef} className={styles.back} hidden={!showingMobileDetail} onClick={back}><BackIcon size={18} />{t("Back")}</button>
          {actionError && <ErrorBanner className={swapsStyles.error}>{actionError}</ErrorBanner>}
          {selected && <article className={styles.detailContent}>
            <ActivityDetailHeading title={swapTypeLabel(selected)} status={selectedStatus}
              statusLabel={statusLabel(selected.status)} timestamp={timestamps.get(selected.id) ?? null} />
            <ActivitySwapShifts swap={selected} recipient={recipientName(selected)} paired />
            <div className={swapsStyles.actions}>
              <button type="button" className={swapsStyles.primary} onClick={() => onView(selected)}><EyeIcon size={18} />{t(selected.requestKind === "exchange" ? "View Comparison" : "View")}</button>
              {selected.canCancel && selected.status === "open" && <button type="button" className={swapsStyles.danger}
                disabled={isActionPending} onClick={() => onCancel(selected)}><CloseIcon size={18} />{t("Cancel")}</button>}
              <button type="button" className={swapsStyles.danger} disabled={isActionPending} onClick={() => onDelete(selected)}><TrashIcon size={18} />{t("Delete")}</button>
            </div>
          </article>}
        </section>
      </div>
    </div>
  </div>, document.body);
}

export function ContainerSwapsDialog(props: Props) {
  return props.open ? <OpenContainerSwapsDialog {...props} /> : null;
}
