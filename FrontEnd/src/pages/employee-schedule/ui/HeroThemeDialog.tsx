import { useId, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { t } from "@shared/i18n";
import { useLanguageRevision } from "@shared/i18n/useLanguageRevision";
import { CheckIcon, CloseIcon, SearchIcon } from "@shared/ui/icons";
import { getHeroThemes } from "../model/heroThemes";
import styles from "./HeroThemeDialog.module.css";

type Props = {
  savedId: string;
  isLoading: boolean;
  isSaving: boolean;
  isLoadError: boolean;
  refetch: () => unknown;
  saveTheme: (id: string) => Promise<void>;
  onClose: () => void;
  onApplied: () => void;
  opener: RefObject<HTMLButtonElement | null>;
};

/** The artwork is a silhouette, so it remains legible on every theme. */
export function PaletteGlyph({ size = 21 }: { size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
    <path d="M12 3.25a8.75 8.75 0 1 0 0 17.5h.85a2.1 2.1 0 0 0 1.48-3.59l-.28-.28a1.65 1.65 0 0 1 1.17-2.82h1.71a3.84 3.84 0 0 0 3.82-3.82C20.75 6.43 16.8 3.25 12 3.25Z"/>
    <g fill="currentColor" stroke="none"><circle cx="7.5" cy="12.2" r="1.18"/><circle cx="8.7" cy="8.3" r="1.18"/><circle cx="12.6" cy="6.8" r="1.18"/><circle cx="16.5" cy="8.7" r="1.18"/></g>
  </svg>;
}

export function HeroThemeDialog({ savedId, isLoading, isSaving, isLoadError, refetch, saveTheme, onClose, onApplied, opener }: Props) {
  const language = useLanguageRevision();
  const themes = useMemo(() => getHeroThemes(language), [language]);
  const groups = useMemo(() => [...new Set(themes.filter(theme => theme.id !== "default").map(theme => theme.group))], [themes]);
  const [draft, setDraft] = useState<string | null>(null);
  const [group, setGroup] = useState("");
  const [query, setQuery] = useState("");
  const [failed, setFailed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const busy = useRef(false);
  const mounted = useRef(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const scrollBody = useRef<HTMLDivElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const titleId = useId(), descriptionId = useId(), radioGroup = useId();
  const filterGroup = groups.includes(group) ? group : "";
  const needle = query.trim().toLocaleLowerCase(language);
  const visible = useMemo(() => themes.filter(theme =>
    (!filterGroup || theme.group === filterGroup) &&
    (!needle || [theme.name, theme.group, theme.texture, theme.id, "#" + theme.id].some(value => value.toLocaleLowerCase(language).includes(needle)))),
  [filterGroup, language, needle, themes]);
  const selected = themes.find(theme => theme.id === (draft ?? savedId)) ?? themes[0];
  const pending = submitting || isSaving;
  const canSave = !isLoading && !isLoadError && !pending && selected.id !== savedId;

  // Keep the 101 tiles stable when the background clock ticks every second.
  const swatches = useMemo(() => visible.map(theme => {
    const saved = theme.id === savedId && !isLoading && !isLoadError;
    return <label key={theme.id} className={styles.option}>
      <input type="radio" name={radioGroup} checked={selected.id === theme.id} aria-label={theme.name}
        aria-description={saved ? t("Saved theme") : undefined}
        value={theme.id} onChange={() => { setDraft(theme.id); setFailed(false); }}/>
      <span className={styles.swatch} style={{ backgroundImage: theme.preview }}>
        {saved && <span className={styles.current} title={t("Saved theme")}><CheckIcon size={13}/></span>}
      </span>
      <span className={styles.optionName}>{theme.name}</span>
    </label>;
  }), [visible, savedId, isLoading, isLoadError, radioGroup, selected.id]);

  useLayoutEffect(() => {
    const node = dialog.current;
    const trigger = opener.current;
    if (!node) return;
    mounted.current = true;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    node.showModal();
    titleRef.current?.focus({ preventScroll: true });
    return () => {
      mounted.current = false;
      node.close();
      document.body.style.overflow = previousOverflow;
      if (trigger?.isConnected) trigger.focus({ preventScroll: true });
    };
  }, [opener]);

  function resetPosition() {
    if (scrollBody.current) scrollBody.current.scrollTop = 0;
  }
  async function apply() {
    if (!canSave || busy.current) return;
    busy.current = true;
    setSubmitting(true);
    setFailed(false);
    try {
      await saveTheme(selected.id);
      if (mounted.current) onApplied();
    } catch {
      if (mounted.current) setFailed(true);
    } finally {
      busy.current = false;
      if (mounted.current) setSubmitting(false);
    }
  }

  return createPortal(<dialog className={styles.dialog} ref={dialog} aria-labelledby={titleId} aria-describedby={descriptionId}
    onCancel={event => { event.preventDefault(); onClose(); }}
    onClick={event => { if (event.target === event.currentTarget) onClose(); }}>
    <div className={styles.sheet}>
      <header className={styles.header}>
        <span className={styles.brandIcon}><PaletteGlyph size={24}/></span>
        <div><h2 id={titleId} ref={titleRef} tabIndex={-1}>{t("Schedule theme")}</h2>
          <p id={descriptionId}>{t("Your background follows your account across devices.")}</p></div>
        <button type="button" className={styles.close} aria-label={t("Close")} onClick={onClose}><CloseIcon size={18}/></button>
      </header>
      <div className={styles.preview} data-testid="hero-theme-preview" data-theme-preview={selected.id} style={{ ...selected.style, backgroundImage: selected.preview }}>
        <div className={styles.previewPlate}><span>{t("Preview")}{selected.id !== "default" && ` · #${selected.id} · ${selected.texture}`}</span><strong>{selected.name}</strong></div>
      </div>
      <div className={styles.filters}>
        <label className={styles.searchBox}><SearchIcon size={16}/><input type="search" aria-label={t("Search themes")}
          placeholder={t("Search themes")} value={query} onChange={event => { setQuery(event.target.value); resetPosition(); }}/></label>
        <select aria-label={t("Theme collection")} value={filterGroup} onChange={event => { setGroup(event.target.value); resetPosition(); }}>
          <option value="">{t("All collections")}</option>{groups.map(value => <option key={value} value={value}>{value}</option>)}
        </select>
      </div>
      <div className={styles.scrollBody} ref={scrollBody}>
        {visible.length ? <fieldset className={styles.grid} disabled={pending}>
          <legend className={styles.sr}>{t("Choose a schedule background")}</legend>
          {swatches}
        </fieldset> : <p className={styles.empty}>{t("No matching themes.")}</p>}
      </div>
      <footer className={styles.footer}>
        {isLoadError ? <div className={styles.warning} role="alert">{t("Could not load your saved theme.")} <button type="button" onClick={() => void refetch()}>{t("Try again")}</button></div>
          : failed ? <p className={styles.warning} role="alert">{t("Theme was not saved. Please try again.")}</p>
          : isLoading ? <p className={styles.notice} role="status">{t("Loading your theme...")}</p> : null}
        <div className={styles.actions}>
          {selected.id !== "default" && <button type="button" className={styles.reset} disabled={pending} onClick={() => {
            setDraft("default"); setGroup(""); setQuery(""); setFailed(false); resetPosition();
          }}>{t("Default theme")}</button>}
          <button type="button" className={styles.secondary} onClick={onClose}>{pending ? t("Close") : t("Cancel")}</button>
          <button type="button" data-hero-theme-apply="" className={styles.primary} disabled={!canSave} onClick={() => void apply()}>{pending ? t("Saving...") : t("Apply theme")}</button>
        </div>
      </footer>
    </div>
  </dialog>, document.body);
}
