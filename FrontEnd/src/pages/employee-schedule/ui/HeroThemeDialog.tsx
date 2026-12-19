import { useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { t } from "@shared/i18n";
import { useLanguageRevision } from "@shared/i18n/useLanguageRevision";
import { CheckIcon, CloseIcon } from "@shared/ui/icons";
import { getHeroMaterialArtwork } from "../model/heroMaterialArtwork";
import { getHeroThemes, type HeroTheme } from "../model/heroThemes";
import styles from "./HeroThemeDialog.module.css";

type Props = {
  savedId: string;
  autoThemeId?: string;
  renderPreview: (theme: HeroTheme) => ReactNode;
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

function ShuffleGlyph() {
  return <svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
    <path d="M3 6.5h2.1c4.8 0 7.1 11 12.1 11H21m-3.5-3.4 3.5 3.4-3.5 3.4M3 17.5h2.1c1.9 0 3.5-1.6 5-3.8m3.7-5c1.1-1.4 2.2-2.2 3.4-2.2H21m-3.5-3.4L21 6.5l-3.5 3.4"/>
  </svg>;
}

export function HeroThemeDialog({ renderPreview, savedId, autoThemeId, isLoading, isSaving, isLoadError, refetch, saveTheme, onClose, onApplied, opener }: Props) {
  const language = useLanguageRevision();
  const themes = useMemo(() => getHeroThemes(language), [language]);
  const [draft, setDraft] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const busy = useRef(false);
  const mounted = useRef(false);
  const pointerReturn = useRef(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const scrollBody = useRef<HTMLDivElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const lastManual = useRef<string | null>(null);
  const titleId = useId(), descriptionId = useId(), radioGroup = useId(), autoHelp = useId();
  const candidate = draft ?? savedId;
  const auto = candidate === "auto";
  const autoTheme = themes.find(theme => theme.id === autoThemeId);
  const selected = (auto ? autoTheme : themes.find(theme => theme.id === candidate)) ?? themes[0];
  const pending = submitting || isSaving;
  const autoDisabled = pending || isLoading || isLoadError || (!auto && !autoTheme);
  const canSave = !isLoading && !isLoadError && !pending && candidate !== savedId && (!auto || !!autoTheme);

  // Keep the gallery stable as the live preview clock advances.
  const swatches = useMemo(() => themes.map(theme => {
    const artwork = getHeroMaterialArtwork(theme);
    const saved = theme.id === savedId && !isLoading && !isLoadError;
    return <label key={theme.id} className={styles.option}>
      <input type="radio" name={radioGroup} checked={candidate === theme.id} aria-label={theme.name}
        aria-description={saved ? t("Saved theme") : undefined}
        value={theme.id} onChange={() => { lastManual.current = theme.id; setDraft(theme.id); setFailed(false); }}/>
      <span className={styles.swatch} style={{ backgroundImage: theme.preview }}>
        {artwork && <span className={styles.swatchArtwork} style={theme.style} aria-hidden="true">
          <img alt="" src={artwork.src} decoding="async" loading="lazy" draggable={false}
            style={{ objectPosition: artwork.position }} onLoad={event => { event.currentTarget.dataset.ready = ""; }}/>
          <span className={styles.swatchTint} style={{ opacity: artwork.tintOpacity }}/>
        </span>}
        {theme.id === candidate && <span className={styles.current} aria-hidden="true"><CheckIcon size={13}/></span>}
      </span>
      <span className={styles.optionName}>{theme.name}</span>
    </label>;
  }), [themes, savedId, isLoading, isLoadError, radioGroup, candidate]);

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
      if (trigger?.isConnected) {
        if (pointerReturn.current) {
          trigger.setAttribute("data-hero-pointer-restored", "");
          const clear = () => {
            trigger.removeAttribute("data-hero-pointer-restored");
            trigger.removeEventListener("blur", clear);
            trigger.removeEventListener("keydown", clear);
          };
          trigger.addEventListener("blur", clear);
          trigger.addEventListener("keydown", clear);
        }
        trigger.focus({ preventScroll: true });
      }
    };
  }, [opener]);

  useLayoutEffect(() => {
    const node = scrollBody.current, frame = node?.parentElement;
    if (!node || !frame) return;
    // Keep the first / last fully visible row crisp. No React renders while swiping.
    const update = () => {
      frame.toggleAttribute("data-fade-top", node.scrollTop > 1);
      frame.toggleAttribute("data-fade-bottom", node.scrollHeight - node.clientHeight - node.scrollTop > 1);
    };
    update();
    node.addEventListener("scroll", update, { passive: true });
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(update);
    observer?.observe(node);
    if (node.firstElementChild) observer?.observe(node.firstElementChild);
    window.addEventListener("resize", update);
    return () => { node.removeEventListener("scroll", update); observer?.disconnect(); window.removeEventListener("resize", update); };
  }, [language]);

  function toggleAuto() {
    if (autoDisabled) return;
    if (!auto) lastManual.current = selected.id;
    setDraft(auto ? lastManual.current ?? selected.id : "auto");
    setFailed(false);
  }
  async function apply() {
    if (!canSave || busy.current) return;
    busy.current = true;
    setSubmitting(true);
    setFailed(false);
    try {
      await saveTheme(candidate);
      if (mounted.current) onApplied();
    } catch {
      if (mounted.current) setFailed(true);
    } finally {
      busy.current = false;
      if (mounted.current) setSubmitting(false);
    }
  }

  return createPortal(<dialog className={styles.dialog} ref={dialog} aria-labelledby={titleId} aria-describedby={descriptionId}
    onPointerDownCapture={() => { pointerReturn.current = true; }}
    onKeyDownCapture={() => { pointerReturn.current = false; }}
    onCancel={event => { event.preventDefault(); onClose(); }}
    onClick={event => { if (event.target === event.currentTarget) onClose(); }}>
    <div className={styles.sheet}>
      <header className={styles.header}>
        <span className={styles.handle} aria-hidden="true"/>
        <h2 id={titleId} ref={titleRef} tabIndex={-1}>{t("Schedule theme")}</h2>
        <p id={descriptionId} className={styles.sr}>{t("Your background follows your account across devices.")}</p>
        <button type="button" className={styles.close} aria-label={t("Close")} onClick={onClose}><CloseIcon size={18}/></button>
      </header>
      <div className={styles.content}>
        <div className={styles.previewGroup}>
          <div className={styles.eyebrow}>
            <span>{t("Preview")}</span>
            <div className={styles.previewChoice}>
              <span className={styles.choiceName}>{selected.name}</span>
              {auto && <span className={styles.modeBadge} data-hero-auto-badge="">{t("Auto mode")}</span>}
            </div>
          </div>
          <div className={styles.preview} data-testid="hero-theme-preview" data-theme-preview={selected.id}>{renderPreview(selected)}</div>
        </div>
        <section className={styles.gallery}>
          <div className={styles.libraryHead}><h3>{t("Theme library")}</h3><span>{themes.length}</span></div>
          <div className={styles.scrollFrame}>
            <div className={styles.scrollBody} ref={scrollBody} data-hero-theme-scroll="">
              <fieldset className={styles.grid} disabled={pending}>
                <legend className={styles.sr}>{t("Choose a schedule background")}</legend>
                {swatches}
              </fieldset>
            </div>
          </div>
        </section>
      </div>
      <footer className={styles.footer}>
        {isLoadError ? <div className={styles.warning} role="alert">{t("Could not load your saved theme.")} <button type="button" onClick={() => void refetch()}>{t("Try again")}</button></div>
          : failed ? <p className={styles.warning} role="alert">{t("Theme was not saved. Please try again.")}</p>
          : isLoading ? <p className={styles.notice} role="status">{t("Loading your theme...")}</p> : null}
        <div className={styles.actions}>
          <button type="button" data-hero-theme-auto="" aria-pressed={auto} aria-label={t("Auto")} aria-describedby={autoHelp}
            disabled={autoDisabled} className={styles.auto} onClick={toggleAuto}>
            {auto ? <span className={styles.autoCheck} aria-hidden="true"><CheckIcon size={13}/></span> : <ShuffleGlyph/>}
            <span className={styles.autoLabel}><strong>{t("Auto")}</strong><small>{t("Daily rotation")}</small></span>
          </button>
          <span className={styles.sr} id={autoHelp}>{t("A different theme every day, on all your devices.")}</span>
          <button type="button" data-hero-theme-apply="" className={styles.primary} disabled={!canSave} onClick={() => void apply()}>{pending ? t("Saving...") : t("Apply theme")}</button>
        </div>
      </footer>
    </div>
  </dialog>, document.body);
}
