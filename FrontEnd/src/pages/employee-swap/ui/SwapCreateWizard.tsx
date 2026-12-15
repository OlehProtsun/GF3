import type { ShiftSwapPreviewDay } from "@entities/shift-swaps/model/types";
import { useEffect, useId, useMemo, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { useQueryClient } from "@tanstack/react-query";
import type { EmployeeSchedule } from "@entities/employee-schedule";
import { useShiftSwapPreviewQuery, useShiftSwapReturnCandidatesQuery, type ShiftSwap, type ShiftSwapEmployee, type ShiftSwapOfferPreview, type SwapWizardRequest } from "@entities/shift-swaps";
import { queryKeys } from "@shared/api/queryKeys";
import { getErrorMessage } from "@shared/api/httpClient";
import { dateTimeFormat, getLocale, translateServerMessage, t } from "@shared/i18n";
import { ArrowRightIcon, ChevronLeftIcon, InfoIcon, ScheduleIcon, ShopIcon } from "@shared/ui/icons";
import { SwapSelectionContext } from "./SwapSelectionContext";
import { ErrorBanner } from "@shared/ui/components/ErrorBanner";
import { SwapShiftPickerDialog, swapMinutes, type SwapShiftSelection } from "./SwapShiftPickerDialog";
import { SwapRequestTypeDialog } from "./SwapRequestTypeDialog";
import { SwapResultPanel } from "./SwapResultPanel";
import { SwapScrollRegion } from "./SwapScrollRegion";
import { useSwapModalEnvironment } from "./useSwapModalEnvironment";
import { getSwapSlotWindows } from "../model/swapReservedWindows";
import { reviewShiftDate, type ReviewShift } from "../model/swapReview";
import styles from "./SwapCreateWizard.module.css";
type Recipient = { mode: "everyone" } | { mode: "specific"; employee: ShiftSwapEmployee; kind: "give" }
  | { mode: "specific"; employee: ShiftSwapEmployee; kind: "exchange"; selection: SwapShiftSelection };
type View = "wizard" | "source" | "type" | "returnSchedule" | "return";
const transferDate = dateTimeFormat("en-GB", { dateStyle: "medium", timeZone: "UTC" });
export function SwapCreateWizard({ schedules, employees, employeeId, employeeName, swaps, busy, error, confirmation, onClose, onSubmit, onRequestException, restrictToEightHours = false, requirePickupApproval = false, returnFocusRef }: {
  schedules: EmployeeSchedule[]; employees: ShiftSwapEmployee[]; employeeId: number; employeeName: string; swaps: ShiftSwap[];
  requirePickupApproval?: boolean;
  restrictToEightHours?: boolean; onRequestException?: (payload: SwapWizardRequest) => void;
  busy: boolean; error?: string | null; onClose: () => void; onSubmit: (payload: SwapWizardRequest) => void;
  confirmation?: "acceptance" | "manager";
  returnFocusRef?: RefObject<HTMLElement | null>;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const schedulesRef = useRef<HTMLDivElement>(null);
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [view, setView] = useState<View>("wizard");
  const [sourceScheduleId, setSourceScheduleId] = useState<number | null>(null);
  const [source, setSource] = useState<SwapShiftSelection | null>(null);
  const [recipientMode, setRecipientMode] = useState<"everyone" | "specific">("everyone");
  const [recipient, setRecipient] = useState<Recipient>({ mode: "everyone" });
  const [typeEmployee, setTypeEmployee] = useState<ShiftSwapEmployee | null>(null);
  const [allowPartialAcceptance, setAllowPartialAcceptance] = useState(false);
  const acceptanceId = useId();
  const [requestKind, setRequestKind] = useState<"give" | "exchange">("give");
  const [returnSelection, setReturnSelection] = useState<SwapShiftSelection | null>(null);
  const [search, setSearch] = useState("");
  const [returnScheduleId, setReturnScheduleId] = useState<number | null>(null);
  const [submitPreviewError, setSubmitPreviewError] = useState<string | null>(null);
  const submitGuard = useRef<AbortController | null>(null);
  const client = useQueryClient();
  const back = () => {
    if (busy) return;
    if (view === "return") setView("returnSchedule");
    else if (view === "returnSchedule") setView("type");
    else if (view !== "wizard") setView("wizard");
    else if (step > 1) setStep((step - 1) as 1 | 2);
    else onClose();
  };
  useSwapModalEnvironment(dialogRef, returnFocusRef);
  useEffect(() => {
    if (bodyRef.current) bodyRef.current.scrollTop = 0;
    dialogRef.current?.querySelector<HTMLElement>("[data-subview-heading]")?.focus({ preventScroll: true });
  }, [view, step, confirmation]);
  useEffect(() => { if (!busy) submitGuard.current = null; }, [busy, error]);
  useEffect(() => {
    if (view === "wizard" && step === 1 && source) {
      const list = schedulesRef.current;
      const selected = list?.querySelector<HTMLElement>("[data-selected='true']");
      if (list && selected) {
        const top = selected.getBoundingClientRect().top - list.getBoundingClientRect().top + list.scrollTop;
        const bottom = top + selected.offsetHeight;
        const next = top < list.scrollTop ? top : bottom > list.scrollTop + list.clientHeight ? bottom - list.clientHeight : list.scrollTop;
        list.scrollTop = Math.max(0, Math.min(next, list.scrollHeight - list.clientHeight));
      }
    }
  }, [view, step, source]);
  const wholeShiftOnly = restrictToEightHours || (recipient.mode === "specific" && recipient.employee.requiresWholeEightHourShifts === true);
  const payload = useMemo<SwapWizardRequest | null>(() => {
    if (!source || (recipientMode === "specific" && recipient.mode !== "specific")) return null;
    const base = { scheduleId: source.shift.scheduleId, scheduleSlotId: source.shift.slotId,
      fromTime: source.period.fromTime, toTime: source.period.toTime, allowPartialAcceptance: !wholeShiftOnly && recipientMode === "everyone" && allowPartialAcceptance };
    if (recipientMode === "specific" && recipient.mode === "specific") {
      if (recipient.kind === "exchange") return { ...base, allowPartialAcceptance: false, requestKind: "exchange", targetEmployeeId: recipient.employee.id,
        returnScheduleId: recipient.selection.shift.scheduleId, returnScheduleSlotId: recipient.selection.shift.slotId,
        returnFromTime: recipient.selection.period.fromTime, returnToTime: recipient.selection.period.toTime };
      return { ...base, requestKind: "give", targetEmployeeId: recipient.employee.id };
    }
    return { ...base, requestKind: "give", targetEmployeeId: null };
  }, [source, recipient, recipientMode, allowPartialAcceptance, wholeShiftOnly]);
  const previewQuery = useShiftSwapPreviewQuery(!confirmation && step === 3 && view === "wizard" ? payload : null, !busy);
  useEffect(() => () => {
    submitGuard.current?.abort();
    submitGuard.current = null;
  }, [payload, step, view]);
  const candidatesQuery = useShiftSwapReturnCandidatesQuery((view === "return" || view === "returnSchedule") && source && typeEmployee ? {
    sourceScheduleId: source.shift.scheduleId, sourceSlotId: source.shift.slotId,
    fromTime: source.period.fromTime, toTime: source.period.toTime, targetEmployeeId: typeEmployee.id,
  } : null);
  const candidates = candidatesQuery.data?.items ?? [];
  const returnSchedules = [...new Map(candidates.map(item => [item.scheduleId, item])).values()];
  const schedule = schedules.find(item => item.id === sourceScheduleId);
  const ownShifts = schedule?.slots.filter(slot => slot.employeeId === employeeId && slot.status === "ASSIGNED")
    .sort((a, b) => a.dayOfMonth - b.dayOfMonth || a.fromTime.localeCompare(b.fromTime) || a.id - b.id).map(slot => {
      const { reserved, available } = getSwapSlotWindows(slot, swaps);
      const durationMinutes = swapMinutes(slot.toTime) - swapMinutes(slot.fromTime);
      return { scheduleId: schedule.id, scheduleName: schedule.name, shopName: schedule.shopName,
        year: schedule.year, month: schedule.month, dayOfMonth: slot.dayOfMonth, slotId: slot.id,
        fromTime: slot.fromTime, toTime: slot.toTime, durationMinutes,
        requiresWholeShift: wholeShiftOnly, reservedWindows: reserved, eligibleWindows: available,
        canSelect: !slot.hasPendingCorrection && available.length > 0 && (!wholeShiftOnly || (reserved.length === 0 && durationMinutes === 480)),
        unavailableReason: slot.hasPendingCorrection ? "Resolve the pending correction first."
          : wholeShiftOnly ? "Employment contract requires a whole shift of exactly eight hours." : null };
    }) ?? [];
  const selectEmployee = (employee: ShiftSwapEmployee) => {
    setTypeEmployee(employee);
    const selected = recipient.mode === "specific" && recipient.employee.id === employee.id ? recipient : null;
    setRequestKind(selected?.kind ?? "give");
    setReturnSelection(selected?.kind === "exchange" ? selected.selection : null);
    setReturnScheduleId(selected?.kind === "exchange" ? selected.selection.shift.scheduleId : null);
    setView("type");
  };
  const preview = previewQuery.data;
  const matchesPayload = (value: ShiftSwapOfferPreview | undefined) => Boolean(value && payload && value.source.scheduleId === payload.scheduleId &&
    value.source.slotId === payload.scheduleSlotId && value.source.fromTime === payload.fromTime && value.source.toTime === payload.toTime &&
    (value.allowPartialAcceptance ?? false) === Boolean(payload.allowPartialAcceptance) &&
    value.targetEmployeeId === payload.targetEmployeeId && value.requestKind === payload.requestKind &&
    (payload.requestKind === "give" || (value.return?.slotId === payload.returnScheduleSlotId &&
      value.return?.scheduleId === payload.returnScheduleId && value.return?.fromTime === payload.returnFromTime && value.return?.toTime === payload.returnToTime)));
  const previewMatches = matchesPayload(preview);
  const submit = async (exception: boolean) => {
    if (busy || confirmation || !payload || submitGuard.current) return;
    const controller = new AbortController();
    submitGuard.current = controller;
    setSubmitPreviewError(null);
    try {
      const refreshed = await previewQuery.refetchWithSignal(controller.signal);
      if (controller.signal.aborted) return;
      const matches = matchesPayload(refreshed);
      const invalidPreview = !refreshed.isValid || !matches;
      if (invalidPreview || Boolean(refreshed.requiresManagerException) !== exception) {
        if (submitGuard.current === controller) submitGuard.current = null;
        if (invalidPreview)
          setSubmitPreviewError(matches && refreshed.unavailableReason
            ? translateServerMessage(refreshed.unavailableReason) : t("Could not preview this request."));
        return;
      }
      if (exception) onRequestException?.(payload);
      else onSubmit(payload);
    } catch (reason) {
      if (submitGuard.current === controller) submitGuard.current = null;
      if (!controller.signal.aborted) setSubmitPreviewError(getErrorMessage(reason, t("Could not preview this request.")));
    }
  };
  const displayError = error || ((view === "return" || view === "returnSchedule") && candidatesQuery.error ? getErrorMessage(candidatesQuery.error, t("Could not load return shifts.")) : null)
    || (step === 3 && (submitPreviewError || (previewQuery.error ? getErrorMessage(previewQuery.error, t("Could not preview this request.")) : null)));
  const enterReview = () => {
    if (!payload) return;
    setSubmitPreviewError(null);
    void client.invalidateQueries({ queryKey: queryKeys.shiftSwaps.preview(payload) });
    setStep(3);
  };
  const isRecipientStep = view === "wizard" && step === 2;
  return createPortal(<dialog id="create-swap-panel" ref={dialogRef} className={`${styles.dialog} ${view === "wizard" ? `${styles.scheduleDialog} ${step === 2 ? styles.recipientDialog : step === 3 ? styles.reviewDialog : ""}` : view === "source" || view === "return" ? styles.pickerDialog : view === "type" ? styles.typeDialog : ""}`} aria-label={t("Create a swap offer")}
    data-recipient-step={isRecipientStep ? "" : undefined}
    onCancel={event => { event.preventDefault(); if (!busy && !confirmation) { if (view === "wizard") onClose(); else back(); } }}
    onClick={event => { if (event.target === event.currentTarget && !busy && !confirmation) onClose(); }}>
    <div className={styles.shell}>
      <header className={styles.header}>
        {(view === "source" || view === "return") && <span className={styles.pickerHandle} aria-hidden="true" />}
        {!confirmation && view === "wizard" && step > 1 && <button type="button" className={styles.previousStep} disabled={busy} onClick={back} aria-label={t("Back")}>‹</button>}
        {view === "wizard" && <ol className={styles.steps} aria-label={t("Request progress")}>{(["Schedule", "Recipient", "Review"] as const).map((label, index) => {
          const complete = Boolean(confirmation) || step > index + 1;
          return <li key={label} aria-current={!confirmation && step === index + 1 ? "step" : undefined} data-complete={complete}>
            {!confirmation && step === 3 && index < 2
              ? <button type="button" disabled={busy} aria-label={index === 0 ? t("Edit schedule") : t("Edit recipient")} onClick={() => setStep(index === 0 ? 1 : 2)}><span>✓</span>{t(label)}</button>
              : <><span>{complete ? "✓" : index + 1}</span>{t(label)}</>}
          </li>;
        })}</ol>}
        {!confirmation && <button type="button" aria-label={t(view === "wizard" ? "Close" : "Back")} disabled={busy} onClick={() => view !== "wizard" ? back() : onClose()}>{view === "wizard" ? "×" : <ChevronLeftIcon size={22} />}</button>}
      </header>
      {confirmation ? <SwapResultPanel title={t("Swap request sent successfully!")}
        message={t(confirmation === "manager" ? "Your swap request has been sent to your manager for approval."
          : "Your swap request has been created and is waiting for acceptance.")}
        status={t(confirmation === "manager" ? "Pending manager approval" : "Pending acceptance")} onDone={onClose} />
        : <SwapScrollRegion layout="compact" scrollRef={bodyRef} className={styles.body}>
        {wholeShiftOnly ? <p>{t("Employment contract requires a whole shift of exactly eight hours.")}</p> : null}
        {displayError && <ErrorBanner dismissible={false}>{displayError}</ErrorBanner>}
        {view === "source" && <SwapShiftPickerDialog wholeShiftOnly={wholeShiftOnly} key={sourceScheduleId} employeeName={employeeName} shifts={ownShifts} selection={source?.shift.scheduleId === sourceScheduleId ? source : null}
          onBack={() => setView("wizard")} onConfirm={selection => {
            const changed = source?.shift.slotId !== selection.shift.slotId || source?.period.fromTime !== selection.period.fromTime || source?.period.toTime !== selection.period.toTime;
            setSource(selection);
            if (changed && recipient.mode === "specific" && recipient.kind === "exchange") setRecipient({ mode: "everyone" });
            setReturnSelection(null); setReturnScheduleId(null); setView("wizard");
          }} />}
        {view === "type" && typeEmployee && <SwapRequestTypeDialog employee={typeEmployee} kind={requestKind} selection={returnSelection}
          onKindChange={setRequestKind}
          onChooseShift={() => { void client.invalidateQueries({ queryKey: ["shiftSwaps", "returnCandidates"] }); setView("returnSchedule"); }}
          onBack={() => setView("wizard")} onSave={() => {
            if (requestKind === "exchange" && returnSelection) setRecipient({ mode: "specific", employee: typeEmployee, kind: "exchange", selection: returnSelection });
            else if (requestKind === "give") setRecipient({ mode: "specific", employee: typeEmployee, kind: "give" });
            setView("wizard");
          }} />}
        {view === "returnSchedule" && <>
          <h2 className={styles.heading} tabIndex={-1} data-subview-heading>{t("Choose their schedule")}</h2>
          <p className={styles.description}><SwapSelectionContext message="Select a schedule for {0}." employeeName={typeEmployee?.displayName ?? ""} /></p>
          <SwapScrollRegion className={styles.cards} role="region" aria-label={t("Schedules")}>
            {candidatesQuery.isFetching && <p role="status">{t("Loading...")}</p>}
            {!candidatesQuery.isFetching && returnSchedules.length === 0 && <p>{t("No shifts available.")}</p>}
            {returnSchedules.map(item => <div key={item.scheduleId} className={styles.card} data-selected={returnScheduleId === item.scheduleId}>
              <button type="button" className={styles.schedule} aria-pressed={returnScheduleId === item.scheduleId} disabled={candidatesQuery.isFetching} onClick={() => {
                if (returnScheduleId !== item.scheduleId) setReturnSelection(null);
                setReturnScheduleId(item.scheduleId); setView("return");
              }}>
                <span className={styles.month}>{new Intl.DateTimeFormat(getLocale(), { month: "short" }).format(new Date(item.year, item.month - 1, 1))}<small>{item.year}</small></span>
                <span className={styles.scheduleInfo}><strong>{item.scheduleName}</strong><small>{item.shopName}</small></span>
                <span className={styles.selectionMark} aria-hidden="true">{returnScheduleId === item.scheduleId ? "✓" : ""}</span>
              </button>
            </div>)}
          </SwapScrollRegion>
        </>}
        {view === "return" && source && typeEmployee && <SwapShiftPickerDialog key={returnScheduleId} shifts={candidates.filter(item => item.scheduleId === returnScheduleId)} selection={returnSelection}
          returnMode wholeShiftOnly={wholeShiftOnly || typeEmployee.requiresWholeEightHourShifts === true} employeeName={typeEmployee.displayName} outgoing={source}
          loading={candidatesQuery.isFetching}
          onBack={() => setView("returnSchedule")} onConfirm={selection => { setReturnSelection(selection); setView("type"); }} />}
        {view === "wizard" && <>

          {step !== 2 && <h2 className={styles.heading} tabIndex={-1} data-subview-heading>{step === 1 ? t("Choose a schedule") : t("Review & confirm")}</h2>}
          {step === 1 && <p className={styles.description}><SwapSelectionContext message="Select a schedule for {0}." employeeName={employeeName} own /></p>}
          {step === 1 && <SwapScrollRegion key="schedules" scrollRef={schedulesRef} className={styles.cards} tabIndex={0} role="region" aria-label={t("Schedules")}>
            {schedules.filter(item => item.publicationStatus === "public" && item.allowSwap !== false).map(item => <div key={item.id} className={styles.card} data-selected={source?.shift.scheduleId === item.id}>
              <button type="button" className={styles.schedule} aria-pressed={source?.shift.scheduleId === item.id} onClick={() => { setSourceScheduleId(item.id); setView("source"); }}>
                <span className={styles.month}>{new Intl.DateTimeFormat(getLocale(), { month: "short" }).format(new Date(item.year, item.month - 1, 1))}<small>{item.year}</small></span>
                <span className={styles.scheduleInfo}><strong>{item.name}</strong><small>{item.containerName || item.shopName}</small></span>
                <span className={styles.selectionMark} aria-hidden="true">{source?.shift.scheduleId === item.id ? "✓" : ""}</span>
              </button>
              {source?.shift.scheduleId === item.id && <div className={styles.nested}><span>{t("Selected shift")}</span><strong>{new Intl.DateTimeFormat(getLocale(), { weekday: "short", day: "2-digit", month: "short" }).format(new Date(source.shift.year, source.shift.month - 1, source.shift.dayOfMonth))} · {source.period.fromTime}–{source.period.toTime}</strong>
                <small>{source.period.fromTime === source.shift.fromTime && source.period.toTime === source.shift.toTime ? t("Full shift") : t("Custom period")}</small>
                <button type="button" onClick={() => { setSourceScheduleId(item.id); setView("source"); }}>{t("Change shift")}</button></div>}
              {source?.shift.scheduleId !== item.id && <span className={styles.chooseHint}>{t("Choose a shift")}</span>}
            </div>)}
            {schedules.filter(s => s.publicationStatus === "public" && s.allowSwap !== false).length === 0 && <p>{t("No published schedules are available for swap.")}</p>}
          </SwapScrollRegion>}
          {step === 2 && <SwapScrollRegion key="recipient" className={styles.recipientContent}>
            <h2 className={styles.heading} tabIndex={-1} data-subview-heading>{t("Give to whom?")}</h2>
            <p className={styles.description}>{t("Choose who can take this shift.")}</p>
            <div className={styles.recipientModes}>
              <div className={styles.recipientCard} data-selected={recipientMode === "everyone"}>
                <button type="button" aria-pressed={recipientMode === "everyone"} aria-expanded={recipientMode === "everyone"} aria-controls={acceptanceId} onClick={() => { setRecipientMode("everyone"); setRecipient({ mode: "everyone" }); setReturnSelection(null); }} aria-label={t("Everyone")}><span className={styles.optionIcon} aria-hidden="true"><PeopleIcon group /></span><span className={styles.optionCopy}><strong>{t("Everyone")}</strong><small>{t("All employees can see and take this shift.")}</small></span><span className={styles.radioMark} aria-hidden="true" /></button>
                <div id={acceptanceId} className={styles.acceptanceExpansion} data-expanded={recipientMode === "everyone"} aria-hidden={recipientMode !== "everyone"} inert={recipientMode !== "everyone"}>
                  <div className={styles.acceptanceInner}>
                    <div className={styles.acceptancePanel}>
                    <fieldset className={styles.acceptanceMode} disabled={recipientMode !== "everyone"}>
                      <legend>{t("Acceptance mode")}</legend>
                      <label><input type="radio" name="acceptance-mode" checked={!allowPartialAcceptance} onChange={() => setAllowPartialAcceptance(false)} />{t("Only the exact shift")}</label>
                      <label><input type="radio" name="acceptance-mode" checked={allowPartialAcceptance && !wholeShiftOnly} disabled={wholeShiftOnly} onChange={() => setAllowPartialAcceptance(true)} />{t("Allow custom time")}</label>
                      {allowPartialAcceptance && <p>{t("Unclaimed time will remain available as a new offer.")}</p>}
                    </fieldset>
                    </div>
                  </div>
                </div>
              </div>
              <button type="button" aria-pressed={recipientMode === "specific"} onClick={() => setRecipientMode("specific")} aria-label={t("Specific employee")}><span className={styles.optionIcon} aria-hidden="true"><PeopleIcon /></span><span className={styles.optionCopy}><strong>{t("Specific employee")}</strong><small>{t("Choose one employee to give this shift to.")}</small></span><span className={styles.radioMark} aria-hidden="true" /></button>
            </div>
            {recipientMode === "specific" && <>
              <div className={styles.search}><input type="search" aria-label={t("Search employee...")} placeholder={t("Search employee...")} value={search} onChange={event => setSearch(event.target.value)} />
                {search && <button type="button" aria-label={t("Clear search")} onClick={() => setSearch("")}>×</button>}</div>
              <div className={styles.employees} role="group" aria-label={t("Employees")}>
                {employees.filter(employee => employee.id !== employeeId && employee.displayName.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()))
                  .sort((a, b) => (recipient.mode === "specific" ? Number(b.id === recipient.employee.id) - Number(a.id === recipient.employee.id) : 0) || a.displayName.localeCompare(b.displayName)).map(employee => <button key={employee.id} type="button"
                    aria-pressed={recipient.mode === "specific" && recipient.employee.id === employee.id} onClick={() => selectEmployee(employee)}>
                    <span className={styles.avatar} aria-hidden="true">{employee.firstName[0]}{employee.lastName[0]}</span><span>{employee.displayName}
                      {recipient.mode === "specific" && recipient.employee.id === employee.id && <small>{recipient.kind === "exchange" ? t("Swap shifts") : t("Give shift")}</small>}</span><span className={styles.radioMark} aria-hidden="true" />
                  </button>)}
              </div>
            </>}
          </SwapScrollRegion>}
          {step === 3 && <><p className={styles.description}>{t("Check all details before sending the request.")}</p>
            <SwapScrollRegion key="review" className={styles.reviewContent} tabIndex={0} role="region" aria-label={t("Review details")}>
            {previewQuery.isFetching && <p role="status">{t("Loading...")}</p>}
            {preview && previewMatches && !previewQuery.error && <>
              <SwapReview preview={preview} employeeId={employeeId} employeeName={preview.shiftChanges?.[0]?.currentOwner.name || employeeName}
                requirePickupApproval={requirePickupApproval} source={source}
                returned={recipient.mode === "specific" && recipient.kind === "exchange" ? recipient.selection : null} />
            </>}
            </SwapScrollRegion>
          </>}
          <footer className={styles.footer}>
            {step < 3 ? <button type="button" className={styles.primary} disabled={step === 1 ? !source : !payload}
              onClick={() => step === 1 ? setStep(2) : enterReview()}>{t("Continue")}{step < 3 && <span aria-hidden="true" className={styles.arrow}>→</span>}</button>
              : <button type="button" className={styles.primary} disabled={busy || Boolean(preview?.requiresManagerException) || !payload || !previewMatches || !preview?.isValid || previewQuery.isFetching || Boolean(previewQuery.error)} onClick={() => void submit(false)}>{busy ? t("Sending...") : t("Send request")}<span className={styles.arrow} aria-hidden="true">→</span></button>}
            {step === 3 && preview?.requiresManagerException ? <button type="button" className={styles.primary}
              disabled={busy || !payload || !previewMatches || !preview.isValid || previewQuery.isFetching || !onRequestException}
              onClick={() => void submit(true)}>{busy ? t("Sending...") : t("Request exception")}</button> : null}
          </footer>
        </>}
      </SwapScrollRegion>}
    </div>
  </dialog>, document.body);
}
function ExchangeIcon() {
  return <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M4 8h16m-5-5 5 5-5 5M20 16H4m5-5-5 5 5 5" /></svg>;
}

export type SwapReviewParty = {
  id: number | null; name: string; give?: ReviewShift | null; receive?: ReviewShift | null;
  custom?: boolean; receivedCustom?: boolean; label?: string; isCurrent?: boolean;
};
export type SwapReviewDay = Omit<ShiftSwapPreviewDay, "after"> & {
  after: ShiftSwapPreviewDay["after"] | null;
  beforeIncomplete?: boolean;
  afterIncomplete?: boolean;
};
type DayInterval = ShiftSwapPreviewDay["after"][number];

function SwapReview({ preview, employeeId, employeeName, requirePickupApproval, source, returned }: {
  preview: ShiftSwapOfferPreview; employeeId: number; employeeName: string; requirePickupApproval: boolean;
  source: SwapShiftSelection | null; returned: SwapShiftSelection | null;
}) {
  const exchange = preview.requestKind === "exchange";
  const recipientName = preview.targetEmployeeId ? preview.targetEmployeeName : t("Whoever accepts");
  const initials = preview.targetEmployeeId ? recipientName.trim().split(/\s+/).slice(0, 2).map(word => Array.from(word)[0]).join("") : "";
  const returnShift = exchange ? preview.return : null;
  const dailyChanges = preview.isValid ? preview.dailyChanges ?? [] : [];
  const parties = [
    { name: employeeName, give: preview.source, receive: returnShift, custom: isCustomPeriod(source), receivedCustom: isCustomPeriod(returned), id: employeeId },
    { name: recipientName, give: returnShift, receive: preview.source, custom: isCustomPeriod(returned), receivedCustom: isCustomPeriod(source), id: preview.targetEmployeeId ?? null },
  ];

  return <div className={styles.reviewLayout}>
    <SwapReviewSections parties={parties} initials={initials}
      dailyChanges={parties.map(party => dailyChanges.filter(day => day.employeeId === party.id))} />

    <div className={styles.reviewInfo}>
      <InfoIcon size={20} />
      <div>
        <p>{exchange ? t("Both shifts will transfer only after {0} accepts the request.", recipientName)
          : preview.targetEmployeeId ? t("After sending, {0} will receive a request and must confirm it.", recipientName)
          : t("After sending, eligible employees will be able to view and accept your offer.")}</p>
        {!exchange && <p>{t(preview.allowPartialAcceptance ? "The recipient may accept a shorter interval." : "Only the exact shift")}</p>}
        {requirePickupApproval && <p role="note">{t("Manager approval is required when the shift owner or recipient has an employment contract.")}</p>}
        {preview.requiresManagerException && <div role="status">
          <strong>{t("Manager exception required")}</strong>
          <p>{translateServerMessage(preview.managerExceptionReason ?? "Monthly minimum exception required.")}</p>
          <p>{t("Monthly minimum: {0} h; after transfer: {1} h.", preview.minimumMinutes == null ? t("Not configured") : preview.minimumMinutes / 60, (preview.projectedMinutes ?? 0) / 60)}</p>
          <p>{t("Approval publishes this offer; hours change only when it is accepted.")}</p>
        </div>}
      </div>
    </div>
  </div>;
}

export function SwapReviewSections({ parties, initials, dailyChanges, historical = false }: {
  parties: SwapReviewParty[]; initials: string; dailyChanges: SwapReviewDay[][]; historical?: boolean;
}) {
  const beforeLabel = t(historical ? "Before" : "Before (current)");
  const afterLabel = t(historical ? "After" : "After acceptance");
  const hasComparisons = dailyChanges.some(days => days.length > 0);
  return <>
    <section className={styles.reviewSection}>
      <h3>{t("Swap summary")}</h3>
      <div className={styles.reviewParties}>
        {parties.map((party, index) => <div data-recipient={index === 1 || undefined} className={styles.reviewParty} key={index}
          role="region" aria-label={party.label ?? t(index === 0 ? "Your shift (you give)" : party.give ? "Employee shift (they give)" : "Recipient")}>
          <div className={styles.reviewPerson}>
            <span className={styles.reviewAvatar} aria-hidden="true">{index === 1 && initials ? initials : <PeopleIcon />}</span>
            <div>{(party.isCurrent ?? index === 0) && <strong>{t("You")}</strong>}<span>{party.name}</span></div>
          </div>
          {party.give && <ReviewTransfer shift={party.give} custom={party.custom} />}
          {party.receive && <ReviewTransfer shift={party.receive} custom={party.receivedCustom} receive />}
        </div>)}
        <span className={styles.reviewConnector} aria-hidden="true"><ExchangeIcon /></span>
      </div>
    </section>

    {(hasComparisons || historical) && <section className={styles.reviewSection}>
      <h3>{t("Schedule changes")}</h3>
      {!historical && <small>{t("Published schedules")}</small>}
      {hasComparisons ? <div className={styles.reviewComparison}>
        {parties.map((party, index) => <div data-recipient={index === 1 || undefined} key={index}>
          <div className={styles.reviewPerson}>
            <span className={styles.reviewAvatar} aria-hidden="true">{index === 1 && initials ? initials : <PeopleIcon />}</span>
            <div>{(party.isCurrent ?? index === 0) && <strong>{t("You")}</strong>}<span>{party.name}</span></div>
          </div>
          <div className={styles.reviewDayColumns}>
            <strong>{beforeLabel}</strong>
            <strong>{afterLabel}</strong>
          </div>
          {dailyChanges[index]?.map(day => <ReviewDay key={day.date} day={day} beforeLabel={beforeLabel} afterLabel={afterLabel} />)}
        </div>)}
      </div> : <p>{t("Schedule unavailable")}</p>}
    </section>}
  </>;
}

function isCustomPeriod(selection: SwapShiftSelection | null) {
  return Boolean(selection && (selection.period.fromTime !== selection.shift.fromTime || selection.period.toTime !== selection.shift.toTime));
}

function ReviewTransfer({ shift, custom, receive = false }: { shift: ReviewShift; custom?: boolean; receive?: boolean }) {
  const date = reviewShiftDate(shift);
  return <div className={styles.reviewTransfer}>
    <span className={styles.reviewDirection} data-receive={receive || undefined}>{t(receive ? "Receive" : "Give")}</span>
    <div>
      <ReviewShiftDetails date={date ? transferDate.format(new Date(`${date}T00:00:00Z`)) : t("Not available")}
        scheduleName={shift.scheduleName || t("Not available")} shopName={shift.shopName}
        periods={[{ fromTime: shift.fromTime || t("Not available"), toTime: shift.toTime || t("Not available") }]} />
      {shift.durationMinutes !== null && <small>{t("{0}h", new Intl.NumberFormat(getLocale(), { maximumFractionDigits: 2 }).format(shift.durationMinutes / 60))}{custom !== undefined && ` · ${t(custom ? "Custom period" : "Full shift")}`}</small>}
    </div>
  </div>;
}

function ReviewDay({ day, beforeLabel, afterLabel }: { day: SwapReviewDay; beforeLabel: string; afterLabel: string }) {
  const intervals = [...(day.before ?? []), ...(day.after ?? [])];
  const first = intervals[0];
  const sharedSchedule = first && intervals.every(interval => interval.scheduleId === first.scheduleId) ? first : null;
  const afterSchedules = new Set(day.after?.map(interval => interval.scheduleId));
  const removedSchedules = new Map((day.afterIncomplete ? [] : day.before ?? [])
    .filter(interval => !afterSchedules.has(interval.scheduleId)).map(interval => [interval.scheduleId, interval]));
  return <div className={styles.reviewDay}>
    <div className={styles.reviewDayDate}>
      <ScheduleIcon size={13} />{transferDate.format(new Date(`${day.date}T00:00:00Z`))}
      {sharedSchedule && <ReviewShop scheduleName={sharedSchedule.scheduleName} shopName={sharedSchedule.shopName} />}
    </div>
    <div className={styles.reviewDayColumns}>
      <div className={styles.reviewBefore} aria-label={beforeLabel}>
        <ReviewDayIntervals intervals={day.before} sharedSchedule={Boolean(sharedSchedule)} incomplete={day.beforeIncomplete} />
      </div>
      <span className={styles.reviewTransition} aria-hidden="true"><ArrowRightIcon size={16} /></span>
      <div className={styles.reviewAfter} aria-label={afterLabel}>
        <ReviewDayIntervals intervals={day.after} sharedSchedule={Boolean(sharedSchedule)} incomplete={day.afterIncomplete} />
        {day.after && day.after.length > 0 && [...removedSchedules.values()].map(schedule =>
          <div className={styles.reviewDayEmpty} key={schedule.scheduleId}>
            <ReviewShop scheduleName={schedule.scheduleName} shopName={schedule.shopName} /><span>{t("No shift")}</span>
          </div>)}
      </div>
    </div>
  </div>;
}

function ReviewDayIntervals({ intervals, sharedSchedule, incomplete }: { intervals: DayInterval[] | null; sharedSchedule: boolean; incomplete?: boolean }) {
  if (!intervals?.length) return <span className={styles.reviewDayEmpty}>{t(intervals && !incomplete ? "Day off" : "Schedule unavailable")}</span>;
  return <>{intervals.map((interval, index) => <div className={styles.reviewDayInterval} data-kind={interval.kind}
    key={`${interval.scheduleId}:${interval.fromTime}:${interval.toTime}:${index}`}>
    <strong>{interval.fromTime} – {interval.toTime}</strong>
    {!sharedSchedule && <ReviewShop scheduleName={interval.scheduleName} shopName={interval.shopName} />}
  </div>)}{incomplete && <span className={styles.reviewDayEmpty}>{t("Schedule unavailable")}</span>}</>;
}

function ReviewShop({ scheduleName, shopName }: { scheduleName: string; shopName: string }) {
  return <span className={styles.reviewShop}><ShopIcon className={styles.uprightShop} size={13} />
    {scheduleName}{shopName ? ` · ${shopName}` : ""}</span>;
}

function ReviewShiftDetails({ date, scheduleName, shopName, periods }: {
  date: string; scheduleName: string; shopName: string; periods: Pick<DayInterval, "fromTime" | "toTime">[];
}) {
  return <div className={styles.reviewShift}>
    <span><ScheduleIcon size={13} />{date}</span>
    {periods.map(period => <strong key={`${period.fromTime}:${period.toTime}`}>{period.fromTime} – {period.toTime}</strong>)}
    <ReviewShop scheduleName={scheduleName} shopName={shopName} />
  </div>;
}

function PeopleIcon({ group = false }: { group?: boolean }) {
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><circle cx="12" cy="7" r="3" /><path d="M6 21v-3a6 6 0 0 1 12 0v3Z" />{group && <><path d="M5 5a3 3 0 0 0 0 6M19 5a3 3 0 0 1 0 6M2 20v-3a5 5 0 0 1 3-4M22 20v-3a5 5 0 0 0-3-4" /></>}</svg>;
}
