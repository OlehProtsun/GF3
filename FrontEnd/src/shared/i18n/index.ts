import pl from "./pl.json";
import uk from "./uk.json";

export type Language = "en" | "pl" | "uk";
export const languageNames: Record<Language, string> = { pl: "Polski", en: "English", uk: "Українська" };
const dictionaries: Record<Exclude<Language, "en">, Record<string, string>> = { pl, uk };
const englishLabels: Record<string, string> = {
  "App activity": "App Activity",
  "Automatic modifications label": "Automatic",
  "Activity corrections tab": "Shift Corrections", "Activity swaps tab": "Swap log",
  "Activity current shift": "Current shift", "Activity requested shift": "Requested shift",
  "Holiday short": "Hol.", "Open status": "Open", "Rejected swap": "Rejected", "Back from swap rejection": "Back",
};
let language: Language = "pl";
const listeners = new Set<() => void>();

export function getLanguage(): Language { return language; }
export function getLocale() { return language === "uk" ? "uk-UA" : language === "pl" ? "pl-PL" : "en-GB"; }
export function subscribeLanguage(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
export function setLanguage(value: Language) {
  document.documentElement.lang = value;
  if (language === value) return;
  language = value;
  listeners.forEach(listener => listener());
}

/** Only application-owned messages belong here; never translate user content. */
export function t(message: string, ...values: unknown[]): string {
  return translate(language, message, ...values);
}

export function translate(targetLanguage: Language, message: string, ...values: unknown[]): string {
  const translated = targetLanguage === "en" ? englishLabels[message] ?? message : dictionaries[targetLanguage][message] ?? message;
  return translated.replace(/\{(\d+)\}/g, (match, index: string) => Number(index) < values.length ? String(values[Number(index)]) : match);
}

export function dateTimeFormat(englishLocale?: Intl.LocalesArgument, options?: Intl.DateTimeFormatOptions) {
  return {
    format: (value?: Date | number) => new Intl.DateTimeFormat(language === "en" ? englishLocale : getLocale(), options).format(value),
    formatToParts: (value?: Date | number) => new Intl.DateTimeFormat(language === "en" ? englishLocale : getLocale(), options).formatToParts(value),
  };
}
export function numberFormat(englishLocale?: Intl.LocalesArgument, options?: Intl.NumberFormatOptions) {
  return { format: (value: number | bigint) => new Intl.NumberFormat(language === "en" ? englishLocale : getLocale(), options).format(value) };
}
import serverMessages from "./serverMessages.json";

const serverPatterns = serverMessages.map(message => {
  const indexes: number[] = [];
  const parts = message.split(/(\{\d+\})/g).map(part => {
    const parameter = /^\{(\d+)\}$/.exec(part);
    if (parameter) { indexes.push(Number(parameter[1])); return "(.*?)"; }
    return part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  });
  return { message, indexes, pattern: new RegExp(`^${parts.join("")}$`) };
});

/** Translate only known server messages, preserving all interpolated account and record data. */
export function translateServerMessage(message: string): string {
  if (language === "en") return message;
  const exact = dictionaries[language][message];
  if (exact !== undefined) return exact;
  for (const entry of serverPatterns) {
    const match = entry.pattern.exec(message);
    if (!match) continue;
    const values: string[] = [];
    entry.indexes.forEach((index, position) => { values[index] = match[position + 1]; });
    return t(entry.message, ...values);
  }
  return message;
}
