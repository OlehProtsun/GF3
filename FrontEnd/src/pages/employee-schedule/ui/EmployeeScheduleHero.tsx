import { useEffect, useRef, useState, type CSSProperties } from "react";
import type { EmployeeSchedule } from "@entities/employee-schedule";
import { dateTimeFormat, t } from "@shared/i18n";
import { getHeroShifts } from "./scheduleHeroShifts";
import { useLanguageRevision } from "@shared/i18n/useLanguageRevision";
import { getHeroTheme, type HeroTheme } from "../model/heroThemes";
import { useEmployeeHeroTheme } from "../model/useEmployeeHeroTheme";
import { getHeroMaterialArtwork } from "../model/heroMaterialArtwork";
import { HeroThemeDialog, PaletteGlyph } from "./HeroThemeDialog";
import { HeroFluidCanvas } from "./HeroFluidCanvas";
import styles from "./EmployeeScheduleHero.module.css";

type Props = {
  schedules: EmployeeSchedule[];
  employeeId: number | null;
  themeIdentity: string | null;
  displayName: string;
  isLoading: boolean;
  hasError: boolean;
};

export function EmployeeScheduleHero({ schedules, employeeId, themeIdentity, displayName, isLoading, hasError }: Props) {
  const language = useLanguageRevision();
  const preference = useEmployeeHeroTheme(themeIdentity);
  const theme = getHeroTheme(preference.activeThemeId, language);
  const [dialogOpen, setDialogOpen] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const refresh = () => setNow(new Date());
    const timer = window.setInterval(refresh, 1_000);
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, []);
  const shifts = getHeroShifts(schedules, employeeId, now);
  const firstName = displayName.split(/\s+/)[0];
  const countdown = (at: number, tomorrow: boolean) => {
    const minutes = Math.max(0, Math.ceil((at - now.getTime()) / 60_000));
    if (!tomorrow && minutes === 0) return t("Shift ended");
    const duration = t("{0}h {1}m", Math.floor(minutes / 60), minutes % 60);
    return tomorrow ? t("Starts in {0}", duration) : t("Ends in {0}", duration);
  };
  // The theme preview uses illustrative shifts; it never exposes or alters the actual schedule.
  const renderCard = (cardTheme: HeroTheme, preview = false) => {
    const Greeting = preview ? "p" : "h1";
    const DayTitle = preview ? "p" : "h2";
    const artwork = getHeroMaterialArtwork(cardTheme);
    const cardStyle = artwork ? {
      ...cardTheme.style,
      "--hero-artwork-plate": `url("${artwork.src}")`,
      "--hero-artwork-position": artwork.position,
      "--hero-artwork-tint-strength": `${artwork.tintOpacity * 100}%`,
    } as CSSProperties : cardTheme.style;
    return (
    <section className={[styles.hero, cardTheme.id !== "default" && styles.personalized, preview && styles.previewHero].filter(Boolean).join(" ")}
      data-hero-theme={preview ? undefined : cardTheme.id} data-hero-preview-card={preview ? "" : undefined}
      data-hero-motion-paused={!preview && dialogOpen ? "" : undefined}
      data-hero-material={cardTheme.material} data-hero-artwork={artwork?.src}
      data-hero-tone={cardTheme.tone} style={cardStyle} data-employee-motion={preview ? undefined : "from-top"}
      aria-hidden={preview || undefined} aria-label={preview ? undefined : t("Your upcoming shifts")}>
      <div className={styles.material} aria-hidden="true">
        {cardTheme.id !== "default" && (preview || !dialogOpen)
          && <HeroFluidCanvas theme={cardTheme} artwork={artwork} />}
        <div className={styles.iridescence} data-hero-color-motion="body" data-hero-reflection={preview ? undefined : "color"} />
        <div className={styles.sheen} data-hero-color-motion="sheen" data-hero-reflection={preview ? undefined : "sheen"} />
      </div>
      <div className={styles.heading}>
        <div className={styles.greeting}>
          <time dateTime={now.toISOString()}>{dateTimeFormat("en-GB", { weekday: "long", month: "long", day: "numeric" }).format(now)}</time>
          <Greeting className={styles.greetingTitle}>{t("Hey, {0}", firstName)}</Greeting>
        </div>
        <div className={styles.clockTools}>
          {preview ? <span className={styles.palette}><PaletteGlyph/></span> : themeIdentity && <button type="button" ref={opener} className={styles.palette} data-hero-theme-trigger=""
            aria-label={t("Schedule theme")} title={t("Schedule theme")} aria-haspopup="dialog" aria-expanded={dialogOpen}
            onClick={() => setDialogOpen(true)}><PaletteGlyph/></button>}
          <time className={styles.clock} dateTime={now.toISOString()}>
            {dateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" }).format(now)}
          </time>
        </div>
      </div>
      <div className={styles.shifts}>
        {(["now", "tomorrow"] as const).map(day => (
          <div key={day} className={styles.day}>
            <DayTitle className={styles.dayTitle}>{day === "now" ? t("Now") : t("Tomorrow")}</DayTitle>
            {preview ? (
              <div className={styles.shift}>
                <strong>F31</strong>
                <span className={styles.range}>{day === "now" ? "09:00 - 15:00" : "15:00 - 22:00"}</span>
                <span className={styles.countdown}>{day === "now" ? t("Ends in {0}", t("{0}h {1}m", 2, 30)) : t("Starts in {0}", t("{0}h {1}m", 18, 30))}</span>
              </div>
            ) : isLoading || hasError ? <p className={styles.status}>{isLoading ? t("Loading schedules...") : t("Could not load published schedules.")}</p>
              : shifts[day].length === 0 ? <p className={styles.dayOff}>{t("Day off")}</p>
              : shifts[day].map(shift => (
                <div key={shift.key} className={styles.shift}>
                  <strong>{shift.name}</strong>
                  <span className={styles.range}>{shift.fromTime} – {shift.toTime}</span>
                  <span className={styles.countdown}>{countdown(day === "now" ? shift.end : shift.start, day === "tomorrow")}</span>
                </div>
              ))}
          </div>
        ))}
      </div>
    </section>
    );
  };
  return <>
      {renderCard(theme)}
      {themeIdentity && dialogOpen && <HeroThemeDialog opener={opener} savedId={preference.themeId} autoThemeId={preference.autoThemeId} renderPreview={candidate => renderCard(candidate, true)}
        isLoading={preference.isLoading} isLoadError={preference.isLoadError} isSaving={preference.isSaving}
        saveTheme={preference.saveTheme} refetch={preference.refetch} onClose={() => setDialogOpen(false)}
        onApplied={() => setDialogOpen(false)}/>}
    </>;
}
