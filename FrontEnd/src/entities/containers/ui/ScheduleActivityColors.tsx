import { useId, useLayoutEffect, useRef, useState } from "react";
import { getErrorMessage } from "@shared/api/httpClient";
import { t } from "@shared/i18n";
import { CheckIcon, ChevronRightIcon, ScheduleIcon, SwapOffersIcon } from "@shared/ui/icons";
import { ContainerGraphHighlightColorDialog } from "./ContainerGraphHighlightColorDialog";
import styles from "./ContainerGraphScheduleActivityDialog.module.css";
import { activityColorDefaults } from "./scheduleActivityRows";

const colorKinds = ["correction", "manual", "swap"] as const;
type ColorKind = typeof colorKinds[number];
export type ActivityColors = Record<ColorKind, {
  value?: string; loading: boolean; error?: unknown;
  save: (color: string, callbacks: { onSuccess: () => void; onError: (error: unknown) => void }) => void;
}>;

const labels = {
  correction: ["Approved corrections", "Choose approval color", "Approval highlight hex color", "Could not save the correction highlight color."],
  manual: ["Manual shifts", "Choose accepted shift color", "Accepted manual shift highlight hex color", "Could not save the accepted manual shift highlight color."],
  swap: ["Accepted swaps", "Choose accepted swap color", "Accepted swap highlight hex color", "Could not save the accepted swap highlight color."],
} as const;
const icons = { correction: CheckIcon, manual: ScheduleIcon, swap: SwapOffersIcon };
const palette = [
  ["Rose", "#FECDD3"], ["Peach", "#FED7AA"], ["Amber", "#FDE68A"],
  ["Mint", "#BBF7D0"], ["Sky", "#BAE6FD"], ["Lavender", "#DDD6FE"],
] as const;

export function ScheduleActivityColors({ id, colors, onClose, onSaving }: {
  id: string; colors: ActivityColors; onClose: () => void; onSaving: (value: boolean) => void;
}) {
  const titleId = useId();
  const [active, setActive] = useState<ColorKind | null>(null);
  const [custom, setCustom] = useState<ColorKind | null>(null);
  const [draft, setDraft] = useState<Partial<Record<ColorKind, string>>>({});
  const [errors, setErrors] = useState<Partial<Record<ColorKind, string>>>({});
  const [saving, setSaving] = useState(false);
  const inFlight = useRef(false);
  const customButton = useRef<HTMLButtonElement>(null);
  const restoreCustomFocus = useRef(false);
  const value = (kind: ColorKind) => draft[kind] ?? colors[kind].value ?? activityColorDefaults[kind];
  const setValue = (kind: ColorKind, color: string) => {
    setDraft(current => ({ ...current, [kind]: color }));
    setErrors(current => ({ ...current, [kind]: undefined }));
  };

  function closeCustom() {
    restoreCustomFocus.current = true;
    setCustom(null);
  }

  useLayoutEffect(() => {
    if (!custom && restoreCustomFocus.current) {
      restoreCustomFocus.current = false;
      customButton.current?.focus();
    }
  }, [custom]);

  function save() {
    if (inFlight.current) return;
    const pending = colorKinds.filter(kind => draft[kind] && draft[kind] !== (colors[kind].value ?? activityColorDefaults[kind]));
    if (!pending.length) { onClose(); return; }
    inFlight.current = true;
    setSaving(true);
    onSaving(true);
    setErrors({});
    const results = pending.map(kind => new Promise<[ColorKind, string | undefined]>(resolve => {
      colors[kind].save(draft[kind]!, {
        onSuccess: () => {
          setDraft(current => ({ ...current, [kind]: undefined }));
          resolve([kind, undefined]);
        },
        onError: error => resolve([kind, getErrorMessage(error, t(labels[kind][3]))]),
      });
    }));
    void Promise.all(results).then(outcomes => {
      inFlight.current = false;
      setSaving(false);
      onSaving(false);
      const failures = outcomes.filter(([, error]) => error);
      if (failures.length) {
        setErrors(Object.fromEntries(failures));
        setActive(failures[0][0]);
      } else onClose();
    });
  }

  return <section id={id} className={`${styles.popover} ${styles.colors}`} aria-labelledby={titleId} aria-busy={saving}>
    <h3 id={titleId}>{t("Highlight colors")}</h3>
    <p>{t("Choose cell colors for the schedule.")}</p>
    {colorKinds.map(kind => {
      const Icon = icons[kind];
      return <div key={kind} className={styles.colorGroup}>
        <button type="button" className={styles.colorRow} aria-expanded={active === kind}
          disabled={saving || colors[kind].loading} onClick={() => setActive(current => current === kind ? null : kind)}>
          <span className={styles.colorIcon} data-color={kind}><Icon size={20} /></span>
          <span>{t(labels[kind][0])}</span>
          <span className={styles.swatch} style={{ backgroundColor: value(kind) }} />
          <ChevronRightIcon size={17} className={styles.chevron} />
        </button>
        {active === kind && <div className={styles.palette}>
          {palette.map(([label, color]) => <button key={color} type="button" aria-label={t(label)}
            aria-pressed={value(kind).toUpperCase() === color} style={{ backgroundColor: color }}
            disabled={saving} onClick={() => setValue(kind, color)}>{value(kind).toUpperCase() === color && <CheckIcon size={20} />}</button>)}
          <button ref={customButton} className={styles.hex} type="button" disabled={saving} onClick={() => setCustom(kind)}>{t("Custom HEX")}</button>
        </div>}
        {errors[kind] && <p className={styles.error} role="alert">{errors[kind]}</p>}
        {!!colors[kind].error && <p className={styles.error} role="alert">{t("Could not load highlight color.")}</p>}
      </div>;
    })}
    <footer>
      <button type="button" disabled={!active || saving} onClick={() => active && setValue(active, activityColorDefaults[active])}>{t("Reset")}</button>
      <button type="button" disabled={saving} onClick={save}>{t(saving ? "Saving..." : "Done")}</button>
    </footer>
    {custom && <ContainerGraphHighlightColorDialog open value={value(custom)} eyebrow={t("Highlight colors")}
      title={t(labels[custom][1])} inputLabel={t(labels[custom][2])} isSaving={false} focusOnOpen
      onCancel={closeCustom} onSave={color => { setValue(custom, color); closeCustom(); }} />}
  </section>;
}
