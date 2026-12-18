import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AvailabilityDateTimeField } from "@entities/availability-groups";
import { t } from "@shared/i18n";
import { AvailabilityIcon, CloseIcon } from "@shared/ui/icons";
import { validActivityRange, warsawActivityDate } from "../model/informationAnalytics";
import styles from "./InformationAnalytics.module.css";

type DateRangeProps = {
  initialFrom:string;
  initialTo:string;
  onClose:()=>void;
  onApply:(from:string,to:string)=>void;
};
export function ActivityDateRangeDialog({initialFrom,initialTo,onClose,onApply}:DateRangeProps) {
  const id=useId();
  const dialog=useRef<HTMLDialogElement>(null);
  const [from,setFrom]=useState(initialFrom),[to,setTo]=useState(initialTo);
  const today=warsawActivityDate();
  const valid=validActivityRange(from,to,today);
  useEffect(()=>{
    const node=dialog.current;
    if(!node)return;
    if(!node.open)node.showModal();
    return ()=>{if(node.open)node.close();};
  },[]);
  const close=()=>{dialog.current?.close();onClose();};
  return createPortal(<dialog ref={dialog} className={styles.activityDateDialog} aria-labelledby={id+"-title"}
    aria-describedby={id+"-hint"} onCancel={e=>{e.preventDefault();close();}} onClick={e=>{if(e.target===e.currentTarget)close();}}>
    <form className={styles.activityDateForm} onSubmit={e=>{e.preventDefault();if(valid){dialog.current?.close();onApply(from,to);}}}>
      <div className={styles.activityDateHeader}>
        <span aria-hidden="true"><AvailabilityIcon size={20}/></span>
        <h2 id={id+"-title"}>{t("Date range")}</h2>
        <button type="button" className={styles.dateDialogClose} aria-label={t("Close")} onClick={close}><CloseIcon size={16}/></button>
      </div>
      <p className={styles.dateDialogHint} id={id+"-hint"}>{t("The start and end dates are included (Europe/Warsaw).")}</p>
      <AvailabilityDateTimeField id={id+"-from"} defaultTime="00:00" dateOnly inlineDatePicker label={t("From")} value={from} onChange={setFrom}/>
      <AvailabilityDateTimeField id={id+"-to"} defaultTime="00:00" dateOnly inlineDatePicker label={t("Through")} value={to} onChange={setTo}/>
      {from&&to&&!valid&&<p role="status" className={styles.dateDialogError}>{t("Select 1–366 calendar days up to today.")}</p>}
      <div className={styles.dateDialogFooter}>
        <button type="button" onClick={close}>{t("Cancel")}</button>
        <button type="submit" className={styles.dateDialogApply} disabled={!valid}>{t("Apply")}</button>
      </div>
    </form>
  </dialog>,document.body);
}
