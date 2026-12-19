import { useEffect, useRef, useState } from "react";
import type { EmployeeSchedule } from "@entities/employee-schedule";
import { dateTimeFormat, t } from "@shared/i18n";
import { getHeroShifts } from "./scheduleHeroShifts";
import { useLanguageRevision } from "@shared/i18n/useLanguageRevision";
import { getHeroTheme } from "../model/heroThemes";
import { useEmployeeHeroTheme } from "../model/useEmployeeHeroTheme";
import { HeroThemeDialog, PaletteGlyph } from "./HeroThemeDialog";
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
  const theme = getHeroTheme(preference.themeId, language);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [applied, setApplied] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!applied) return;
    const timeout = window.setTimeout(() => setApplied(false), 3500);
    return () => window.clearTimeout(timeout);
  }, [applied]);
  const heroRef = useRef<HTMLElement>(null);
  useEffect(() => {
    const hero = heroRef.current;
    if (!hero) return;
    const root = document.documentElement;
    const update = () => {
      const bounds = hero.getBoundingClientRect();
      root.style.setProperty("--schedule-hero-width", `${bounds.width}px`);
      const extension = getComputedStyle(hero, "::before").backgroundImage;
      root.style.setProperty("--schedule-hero-background", extension && extension !== "none" ? extension : getComputedStyle(hero).backgroundImage);
    };
    const observer = new ResizeObserver(update);
    observer.observe(hero);
    update();
    return () => {
      observer.disconnect();
      root.style.removeProperty("--schedule-hero-width");
      root.style.removeProperty("--schedule-hero-background");
    };
  }, [theme.id]);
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
  return (
    <section ref={heroRef} className={theme.id === "default" ? styles.hero : `${styles.hero} ${styles.personalized}`}
      data-hero-theme={theme.id} style={theme.style} data-employee-motion="from-top" aria-label={t("Your upcoming shifts")}>
      <div className={styles.material} aria-hidden="true">
        <div className={styles.iridescence} data-hero-reflection="color" />
        <div className={styles.sheen} data-hero-reflection="sheen" />
      </div>
      <div className={styles.heading}>
        <div className={styles.greeting}>
          <time dateTime={now.toISOString()}>{dateTimeFormat("en-GB", { weekday: "long", month: "long", day: "numeric" }).format(now)}</time>
          <h1>{t("Hey, {0}", firstName)}</h1>
        </div>
        <div className={styles.clockTools}>
          {themeIdentity && <button type="button" ref={opener} className={styles.palette} data-hero-theme-trigger=""
            aria-label={t("Schedule theme")} title={t("Schedule theme")} aria-haspopup="dialog" aria-expanded={dialogOpen}
            onClick={() => { setApplied(false); setDialogOpen(true); }}><PaletteGlyph/></button>}
          <time className={styles.clock} dateTime={now.toISOString()}>
            {dateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" }).format(now)}
          </time>
          {applied && <span className={styles.feedback} role="status">{t("Theme saved")}</span>}
        </div>
      </div>
      <div className={styles.shifts}>
        {(["now", "tomorrow"] as const).map(day => (
          <div key={day} className={styles.day}>
            <h2>{day === "now" ? t("Now") : t("Tomorrow")}</h2>
            {isLoading || hasError ? <p className={styles.status}>{isLoading ? t("Loading schedules...") : t("Could not load published schedules.")}</p>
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
      {themeIdentity && dialogOpen && <HeroThemeDialog opener={opener} savedId={theme.id}
        isLoading={preference.isLoading} isLoadError={preference.isLoadError} isSaving={preference.isSaving}
        saveTheme={preference.saveTheme} refetch={preference.refetch} onClose={() => setDialogOpen(false)}
        onApplied={() => { setDialogOpen(false); setApplied(true); }}/>}
    </section>
  );
}
