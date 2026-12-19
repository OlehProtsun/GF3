import { useRef, useState, type ComponentProps } from "react";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "@shared/i18n";
import { getHeroThemes } from "../model/heroThemes";
import { HeroThemeDialog } from "./HeroThemeDialog";

const theme = getHeroThemes("en")[22];
type Args = Pick<ComponentProps<typeof HeroThemeDialog>, "saveTheme" | "refetch" | "isLoading" | "isLoadError">;
function Harness({ savedId = "default", autoThemeId = "012", ...props }: Partial<Args> & { savedId?: string; autoThemeId?: string | null }) {
  const [open, setOpen] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  return <><button ref={opener} onClick={() => setOpen(true)}>Palette</button>
    {open && <HeroThemeDialog opener={opener} savedId={savedId} autoThemeId={autoThemeId ?? undefined} isLoading={false} isLoadError={false} isSaving={false}
      refetch={() => Promise.resolve()} saveTheme={() => Promise.resolve()}
      renderPreview={choice => <span>{choice.name} card</span>} {...props}
      onClose={() => setOpen(false)} onApplied={() => setOpen(false)}/>}</>;
}
beforeEach(() => setLanguage("en"));
async function open() {
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Palette" }));
  return user;
}
describe("employee schedule theme picker", () => {
  it("shows the complete atlas plus GF blue; changes are preview-only until explicitly applied", async () => {
    const save = vi.fn(async () => {});
    render(<Harness saveTheme={save}/>);
    const user = await open();
    const sheet = screen.getByRole("dialog", { name: "Schedule theme" });
    expect(within(sheet).getAllByRole("radio")).toHaveLength(getHeroThemes('en').length);
    expect(screen.getByRole("radio", { name: "GF blue" })).toBeChecked();
    expect(screen.getByRole("button", { name: "Apply theme" })).toBeDisabled();
    await user.click(screen.getByRole("radio", { name: theme.name }));
    expect(screen.getByTestId("hero-theme-preview")).toHaveAttribute("data-theme-preview", theme.id);
    expect(screen.getByTestId("hero-theme-preview")).toHaveTextContent(theme.name + " card");
    expect(save).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Close", exact: true }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "Palette" })).toHaveFocus();
    expect(save).not.toHaveBeenCalled();
  });


  it("shows a lazy photo over the original gradient only for the new material themes", async () => {
    render(<Harness/>);
    const user = await open();
    const tile = screen.getByRole("radio", { name: "Silver mercury" }).closest("label");
    const swatch = tile?.querySelector<HTMLSpanElement>("input + span");
    const artwork = swatch?.querySelector("img");
    expect(artwork).toHaveAttribute("src", "/hero-materials/mercury-0.webp");
    expect(artwork).toHaveAttribute("loading", "lazy");
    expect(artwork).toHaveAttribute("decoding", "async");
    expect(artwork).toHaveAttribute("alt", "");
    expect(swatch?.style.backgroundImage).toContain("radial-gradient");
    expect(artwork).not.toHaveAttribute("data-ready");
    fireEvent.error(artwork!);
    expect(artwork).not.toHaveAttribute("data-ready");
    fireEvent.load(artwork!);
    expect(artwork).toHaveAttribute("data-ready");
    expect(screen.getByRole("radio", { name: "GF blue" }).closest("label")?.querySelector("img")).toBeNull();
    await user.click(screen.getByRole("radio", { name: "Silver mercury" }));
    expect(screen.getByTestId("hero-theme-preview")).toHaveAttribute("data-theme-preview", "133");
  });

  it("keeps all themes in atlas order, without search or sorting, while only clipped edges fade", async () => {
    render(<Harness/>);
    await open();
    expect(screen.queryByRole("searchbox")).toBeNull();
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Search themes" })).toBeNull();
    expect(screen.getAllByRole("radio").map(radio => (radio as HTMLInputElement).value)).toEqual(getHeroThemes("en").map(item => item.id));
    const viewport = screen.getByRole("dialog").querySelector<HTMLElement>("[data-hero-theme-scroll]")!;
    const frame = viewport.parentElement!;
    Object.defineProperties(viewport, { clientHeight: { value: 100 }, scrollHeight: { value: 400 } });
    fireEvent.scroll(viewport);
    expect(frame).not.toHaveAttribute("data-fade-top");
    expect(frame).toHaveAttribute("data-fade-bottom");
    viewport.scrollTop = 120;
    fireEvent.scroll(viewport);
    expect(frame).toHaveAttribute("data-fade-top");
    expect(frame).toHaveAttribute("data-fade-bottom");
    viewport.scrollTop = 300;
    fireEvent.scroll(viewport);
    expect(frame).not.toHaveAttribute("data-fade-bottom");
  });

  it("previews today's Auto pick, does not save before Apply, and persists the mode rather than the concrete color", async () => {
    const save = vi.fn(async () => {});
    render(<Harness saveTheme={save} savedId="003"/>);
    const user = await open();
    const auto = screen.getByRole("button", { name: "Auto" });
    expect(screen.queryByText("Auto mode")).not.toBeInTheDocument();
    await user.click(auto);
    expect(screen.getByText("Auto mode")).toBeVisible();
    expect(auto).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("hero-theme-preview")).toHaveAttribute("data-theme-preview", "012");
    expect(screen.getAllByRole("radio").every(radio => !(radio as HTMLInputElement).checked)).toBe(true);
    await user.click(auto);
    expect(auto).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByText("Auto mode")).not.toBeInTheDocument();
    expect(screen.getByTestId("hero-theme-preview")).toHaveAttribute("data-theme-preview", "003");
    expect(screen.getByRole("button", { name: "Apply theme" })).toBeDisabled();
    await user.click(auto);
    expect(save).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Apply theme" }));
    expect(save).toHaveBeenCalledExactlyOnceWith("auto");
    expect(screen.queryByRole("dialog")).toBeNull();
    const trigger = screen.getByRole("button", { name: "Palette" });
    expect(trigger).toHaveAttribute("data-hero-pointer-restored");
    fireEvent.keyDown(trigger, { key: "Tab" });
    expect(trigger).not.toHaveAttribute("data-hero-pointer-restored");
  });

  it("reopens in Auto and switches back to a manually selected swatch", async () => {
    const save = vi.fn(async () => {});
    const { rerender } = render(<Harness saveTheme={save} savedId="auto" autoThemeId="032"/>);
    const user = await open();
    expect(screen.getByRole("button", { name: "Auto" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("hero-theme-preview")).toHaveAttribute("data-theme-preview", "032");
    expect(screen.getByText("Auto mode")).toBeVisible();
    expect(screen.getByRole("button", { name: "Apply theme" })).toBeDisabled();
    rerender(<Harness saveTheme={save} savedId="auto" autoThemeId="033"/>);
    expect(screen.getByTestId("hero-theme-preview")).toHaveAttribute("data-theme-preview", "033");
    await user.click(screen.getByRole("radio", { name: theme.name }));
    expect(screen.getByRole("button", { name: "Auto" })).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByText("Auto mode")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Apply theme" }));
    expect(save).toHaveBeenCalledExactlyOnceWith(theme.id);
  });

  it("does not advertise a daily pick on older responses without an Auto candidate", async () => {
    render(<Harness autoThemeId={null} savedId="003"/>);
    const user = await open();
    expect(screen.getByRole("button", { name: "Auto" })).toBeDisabled();
    expect(screen.queryByText("Auto mode")).not.toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: theme.name }));
    expect(screen.getByRole("button", { name: "Apply theme" })).toBeEnabled();
  });

  it("loads the account selection, prevents overwrites while unavailable, and retries a failed read", async () => {
    const refetch = vi.fn();
    const { rerender } = render(<Harness isLoading refetch={refetch}/>);
    const user = await open();
    expect(screen.getByRole("status")).toHaveTextContent("Loading");
    expect(screen.getByRole("button", { name: "Apply theme" })).toBeDisabled();
    rerender(<Harness isLoadError refetch={refetch}/>);
    expect(screen.getByRole("alert")).toHaveTextContent("Could not load");
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalledOnce();
    rerender(<Harness savedId={theme.id}/>);
    expect(screen.getByRole("radio", { name: theme.name })).toBeChecked();
    expect(screen.getByRole("button", { name: "Apply theme" })).toBeDisabled();
  });

  it("does not claim success or lose the draft after a failed write; retries and restores focus on confirmed save", async () => {
    let finish!: () => void;
    const save = vi.fn().mockRejectedValueOnce(new Error("network")).mockImplementationOnce(() => new Promise<void>(resolve => { finish = resolve; }));
    render(<Harness savedId={theme.id} saveTheme={save}/>);
    const user = await open();
    await user.click(screen.getByRole("radio", { name: "GF blue" }));
    expect(screen.getByRole("radio", { name: "GF blue" })).toBeChecked();
    expect(save).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Apply theme" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Theme was not saved.");
    expect(screen.getByRole("radio", { name: "GF blue" })).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Apply theme" }));
    const wait = screen.getByRole("button", { name: "Saving..." });
    expect(wait).toBeDisabled();
    fireEvent.click(wait);
    expect(save.mock.calls).toEqual([["default"], ["default"]]);
    await act(async () => finish());
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "Palette" })).toHaveFocus();
  });

  it("supports arrow-key selection and the native dialog cancel event without saving", async () => {
    const save = vi.fn();
    render(<Harness saveTheme={save}/>);
    const user = await open();
    const blue = screen.getByRole("radio", { name: "GF blue" });
    blue.focus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("radio", { name: getHeroThemes("en")[1].name })).toBeChecked();
    const sheet = screen.getByRole("dialog");
    fireEvent(sheet, new Event("cancel", { cancelable: true }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(save).not.toHaveBeenCalled();
  });

  it.each([["uk", "Тема графіка", "Режим Авто"], ["pl", "Motyw grafiku", "Tryb Auto"]] as const)("localizes the title, theme names and gallery in %s", async (language, title, mode) => {
    setLanguage(language);
    render(<Harness savedId="auto"/>);
    await open();
    const sheet = screen.getByRole("dialog", { name: title });
    expect(within(sheet).getByRole("radio", { name: getHeroThemes(language)[22].name })).toBeVisible();
    expect(within(sheet).getByText(mode)).toBeVisible();
    expect(screen.queryByRole("combobox", { name: "Theme collection" })).toBeNull();
  });
});
