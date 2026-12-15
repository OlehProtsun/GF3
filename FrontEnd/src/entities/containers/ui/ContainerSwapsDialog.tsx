import { useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { filterShiftSwaps, type ShiftSwap } from "@entities/shift-swaps";
import { numberFormat, t } from "@shared/i18n";
import { CheckIcon, ClockIcon, CloseIcon, EyeIcon, ScheduleIcon, SearchIcon, StatisticsIcon, SwapOffersIcon, TrashIcon } from "@shared/ui/icons";
import { ErrorBanner } from "@shared/ui/components/ErrorBanner";
import { formatHistoryDate, formatHistoryPeriod, getSwapHistoryShifts, type SwapHistoryShift } from "./shiftSwapHistoryPresentation";
import styles from "./ContainerSwapsDialog.module.css";

type TabKey = "all" | "open" | "accepted" | "cancelled" | "exchange";
type Props = {
  open: boolean;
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

const tabKeys: TabKey[] = ["all", "open", "accepted", "cancelled", "exchange"];
const schedule = (shift: SwapHistoryShift) => {
  const name = shift.scheduleName?.trim();
  const shop = shift.shopName?.trim();
  return [name, shop?.toLocaleLowerCase() === name?.toLocaleLowerCase() ? null : shop].filter(Boolean).join(" · ") || t("Not available");
};
function filterForTab(items: ShiftSwap[], tab: TabKey) {
  if (tab === "all") return items;
  if (tab === "exchange") return items.filter(item => item.requestKind === "exchange");
  return items.filter(item => item.status === tab);
}

function ShiftDetails({ shift }: { shift: SwapHistoryShift }) {
  const duration = shift.hours != null && Number.isFinite(shift.hours)
    ? t("{0}h", numberFormat("en-GB", { maximumFractionDigits: 1 }).format(shift.hours))
    : null;
  return <div className={styles.shiftDetails}>
    <span className={styles.schedule}>{schedule(shift)}</span>
    <span className={styles.shiftDate}><ScheduleIcon size={15} />{formatHistoryDate(shift)}</span>
    <strong className={styles.shiftTime}>{formatHistoryPeriod(shift)}</strong>
    {duration && <span className={styles.duration}>{duration}</span>}
  </div>;
}

function ExchangeSide({ shift, recipient }: { shift: SwapHistoryShift; recipient: string }) {
  const name = shift.employeeName || t("Unknown employee");
  return <div className={styles.exchangeSide} role="group" aria-label={name}>
    <strong className={styles.employee}>{name}</strong>
    <div className={styles.caption}>{t("Gives to")} {recipient || t("Unknown employee")}</div>
    <ShiftDetails shift={shift} />
  </div>;
}

const badgePaths = {
  open: "M12 7v5l3 2 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z",
  accepted: "m8 12 3 3 5-6 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z",
  cancelled: "m9 9 6 6m0-6-6 6 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z",
  public: "M2 12h20 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z M16 12c0 5.5-1.8 10-4 10s-4-4.5-4-10 1.8-10 4-10 4 4.5 4 10Z",
  private: "M7 10V7a5 5 0 0 1 10 0v3 M6 10h12a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2Z",
  exchange: "M3 7h17m-4-4 4 4-4 4 M21 17H4m4-4-4 4 4 4",
};

function SwapBadge({ kind, label, tone }: { kind: keyof typeof badgePaths; label: string; tone: string }) {
  return <span className={`${styles.status} ${tone}`}>
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={badgePaths[kind]} />
    </svg>
    {label}
  </span>;
}

function GiveawayIcon() {
  return <svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <rect x="3" y="8" width="18" height="5" rx="1.5" />
    <path d="M5 13v7a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-7M12 8v13M12 8H8.5A2.5 2.5 0 1 1 11 5.5L12 8Zm0 0h3.5A2.5 2.5 0 1 0 13 5.5L12 8Z" />
  </svg>;
}

function OpenContainerSwapsDialog(props: Omit<Props, "open">) {
  const { swaps, isLoading, isError, actionError, isActionPending, onRetry, onClose, onView, onCancel, onDelete } = props;
  const id = useId();
  const rootRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const onCloseRef = useRef(onClose);
  const [tab, setTab] = useState<TabKey>("all");
  const [search, setSearch] = useState("");
  const searched = useMemo(() => filterShiftSwaps(swaps, search), [swaps, search]);
  const shown = useMemo(() => filterForTab(searched, tab), [searched, tab]);
  const counts: Record<TabKey, number> = {
    all: swaps.length,
    open: swaps.filter(item => item.status === "open").length,
    accepted: swaps.filter(item => item.status === "accepted").length,
    cancelled: swaps.filter(item => item.status === "cancelled").length,
    exchange: swaps.filter(item => item.requestKind === "exchange").length,
  };
  const metrics = [
    [t("Total swaps"), swaps.length, StatisticsIcon, styles.neutral],
    [t("Open status"), counts.open, ClockIcon, styles.pending],
    [t("Accepted"), counts.accepted, CheckIcon, styles.success],
    [t("Cancelled"), counts.cancelled, CloseIcon, styles.danger],
    [t("Exchange"), counts.exchange, SwapOffersIcon, styles.info],
  ] as const;

  useLayoutEffect(() => { onCloseRef.current = onClose; }, [onClose]);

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
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); onCloseRef.current(); }
      if (event.key === "Tab") {
        const stops = Array.from(root.querySelectorAll<HTMLElement>('button, input, [tabindex="0"]')).filter(item => item.tabIndex >= 0 && !item.matches(":disabled"));
        const index = stops.indexOf(document.activeElement as HTMLElement);
        if (!stops.length || (event.shiftKey ? index <= 0 : index === stops.length - 1)) {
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
      if (previousFocus instanceof HTMLElement && previousFocus.isConnected) previousFocus.focus();
    };
  }, []);

  const tabLabels: Record<TabKey, string> = {
    all: t("All"), open: t("Open status"), accepted: t("Accepted"), cancelled: t("Cancelled"), exchange: t("Exchange"),
  };

  return createPortal(<div className={styles.overlay} onMouseDown={event => {
    if (event.target === event.currentTarget && !Array.from(document.querySelectorAll('[aria-modal="true"]')).some(node => node !== rootRef.current)) onClose();
  }}>
    <div ref={rootRef} className={styles.dialog} role="dialog" aria-modal="true" aria-labelledby={`${id}-title`} aria-describedby={`${id}-description`}>
      <header className={styles.header}>
        <span className={styles.icon}><SwapOffersIcon size={23} /></span>
        <div className={styles.heading}><h2 id={`${id}-title`}>{t("Container Swaps")}</h2><p id={`${id}-description`}>{t("Review and manage all schedule swaps in this container.")}</p></div>
        <button ref={closeRef} type="button" className={styles.close} aria-label={t("Close")} onClick={onClose}><CloseIcon size={18} /></button>
      </header>
      <div className={styles.tabs} role="tablist" aria-label={t("Swap filters")}>
        {tabKeys.map((key, index) => <button key={key} ref={element => { tabRefs.current[index] = element; }} id={`${id}-tab-${key}`} type="button" role="tab" aria-label={`${tabLabels[key]} ${counts[key]}`} aria-controls={`${id}-panel`} aria-selected={tab === key} tabIndex={tab === key ? 0 : -1} onClick={() => setTab(key)} onKeyDown={event => {
          const next = event.key === "ArrowRight" ? (index + 1) % tabKeys.length : event.key === "ArrowLeft" ? (index + tabKeys.length - 1) % tabKeys.length : event.key === "Home" ? 0 : event.key === "End" ? tabKeys.length - 1 : -1;
          if (next < 0) return;
          event.preventDefault();
          setTab(tabKeys[next]);
          tabRefs.current[next]?.focus();
        }}>
          {tabLabels[key]}<span>{counts[key]}</span>
        </button>)}
      </div>
      <dl className={styles.metrics}>{metrics.map(([label, count, Icon, tone]) => <div key={label} className={`${styles.metric} ${tone}`}>
        <dt><span className={styles.metricIcon}><Icon size={16} /></span>{label}</dt><dd>{count}</dd>
      </div>)}</dl>
      <label className={styles.search}><SearchIcon size={17} /><input type="search" value={search} onChange={event => setSearch(event.target.value)} placeholder={t("Search by employee, date or schedule")} aria-label={t("Search swaps by giver, receiver, date or schedule")} /></label>
      <div id={`${id}-panel`} className={styles.listViewport} role="tabpanel" aria-labelledby={`${id}-tab-${tab}`} tabIndex={0}>
        {actionError ? <ErrorBanner className={styles.error}>{actionError}</ErrorBanner> : null}
        {isLoading ? <p className={styles.state}>{t("Loading swaps...")}</p> : isError ? <div className={styles.state}>{t("Could not load swaps for this container.")} <button type="button" onClick={onRetry}>{t("Retry")}</button></div> : shown.length === 0 ? <p className={styles.state}>{swaps.length === 0 ? t("No swaps in this container.") : t("No swaps match this search.")}</p> : (
          <div className={styles.list}>{shown.map(swap => {
            const { source, returned } = getSwapHistoryShifts(swap);
            const exchange = swap.requestKind === "exchange";
            const isPrivate = swap.visibility === "private";
            const recipient = swap.status === "accepted" ? swap.acceptedByEmployeeName ?? t("Employee") : swap.targetEmployeeName ?? t("Everyone");
            const statusTone = swap.status === "open" ? styles.statusOpen : swap.status === "accepted" ? styles.statusAccepted : styles.statusCancelled;
            const status = t(swap.status === "open" ? "Open status" : swap.status === "accepted" ? "Accepted" : swap.status === "rejected" ? "Rejected swap" : "Cancelled");
            return <article key={swap.id} className={`${styles.swapCard} ${exchange ? styles.exchangeCard : styles.regularCard}`}>
              <span className={styles.cardIcon} aria-hidden="true">{exchange ? <SwapOffersIcon size={24} /> : <GiveawayIcon />}</span>
              {exchange ? <div className={styles.exchange}>
                <ExchangeSide shift={source} recipient={returned.employeeName ?? ""} />
                <span className={styles.exchangeArrow} aria-hidden="true"><SwapOffersIcon size={20} /></span>
                <ExchangeSide shift={returned} recipient={source.employeeName} />
              </div> : <>
                <div className={styles.cardTitle}>
                  <strong className={styles.employee}>
                    {swap.fromEmployeeName}{isPrivate && <> <span className={styles.transferArrow}>→</span> {recipient}</>}
                  </strong>
                  <div className={styles.caption}>{isPrivate ? t("Private giveaway") : t("Giveaway to {0}", recipient)}</div>
                </div>
                <ShiftDetails shift={source} />
              </>}
              <div className={styles.cardFooter}>
                <div className={styles.badges}>
                  <SwapBadge kind={swap.status === "rejected" ? "cancelled" : swap.status} label={status} tone={statusTone} />
                  <SwapBadge
                    kind={exchange ? "exchange" : swap.visibility}
                    label={t(exchange ? "Exchange" : isPrivate ? "Private" : "Public")}
                    tone={exchange ? styles.statusExchange : styles.statusVisibility}
                  />
                </div>
                <div className={styles.actions}>
                  <button type="button" onClick={() => onView(swap)}><EyeIcon size={15} />{exchange ? t("View Comparison") : t("View")}</button>
                  {swap.canCancel && swap.status === "open" && <button type="button" className={styles.cancel} disabled={isActionPending} onClick={() => onCancel(swap)}><CloseIcon size={15} />{t("Cancel")}</button>}
                  <button type="button" className={styles.delete} disabled={isActionPending} onClick={() => onDelete(swap)}><TrashIcon size={15} />{t("Delete")}</button>
                </div>
              </div>
            </article>;
          })}</div>
        )}
      </div>
    </div>
  </div>, document.body);
}

export function ContainerSwapsDialog(props: Props) {
  return props.open ? <OpenContainerSwapsDialog {...props} /> : null;
}
