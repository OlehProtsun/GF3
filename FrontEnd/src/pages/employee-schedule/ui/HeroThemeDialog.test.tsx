import { useRef, useState, type ComponentProps } from "react";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "@shared/i18n";
import { getHeroThemes } from "../model/heroThemes";
import { HeroThemeDialog } from "./HeroThemeDialog";

const theme = getHeroThemes("en")[22];
type Args = Pick<ComponentProps<typeof HeroThemeDialog>, "saveTheme" | "refetch" | "isLoading" | "isLoadError">;
function Harness({ savedId = "default", ...props }: Partial<Args> & { savedId?: string }) {
  const [open, setOpen] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  return <><button ref={opener} onClick={() => setOpen(true)}>Palette</button>
    {open && <HeroThemeDialog opener={opener} savedId={savedId} isLoading={false} isLoadError={false} isSaving={false}
      refetch={() => Promise.resolve()} saveTheme={() => Promise.resolve()} {...props}
      onClose={() => setOpen(false)} onApplied={() => setOpen(false)}/>}</>;
}
beforeEach(() => setLanguage("en"));
async function open() {
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Palette" }));
  return user;
}
describe("employee schedule theme picker", () => {
  it("shows all 100 atlas themes plus GF blue; changes are preview-only until explicitly applied", async () => {
    const save = vi.fn(async () => {});
    render(<Harness saveTheme={save}/>);
    const user = await open();
    const sheet = screen.getByRole("dialog", { name: "Schedule theme" });
    expect(within(sheet).getAllByRole("radio")).toHaveLength(101);
    expect(screen.getByRole("radio", { name: "GF blue" })).toBeChecked();
    expect(screen.getByRole("button", { name: "Apply theme" })).toBeDisabled();
    await user.click(screen.getByRole("radio", { name: theme.name }));
    expect(screen.getByTestId("hero-theme-preview")).toHaveAttribute("data-theme-preview", theme.id);
    expect(save).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "Palette" })).toHaveFocus();
    expect(save).not.toHaveBeenCalled();
  });

  it("can narrow to a ten-theme collection, search by original atlas number, and recover from no hits", async () => {
    render(<Harness/>);
    const user = await open();
    const collection = screen.getByRole("combobox", { name: "Theme collection" });
    await user.selectOptions(collection, theme.group);
    expect(screen.getAllByRole("radio")).toHaveLength(10);
    const search = screen.getByRole("searchbox", { name: "Search themes" });
    await user.type(search, "#022");
    expect(screen.getAllByRole("radio")).toHaveLength(1);
    expect(screen.getByRole("radio", { name: theme.name })).toBeVisible();
    await user.type(search, "zz");
    expect(screen.getByText("No matching themes.")).toBeVisible();
    await user.clear(search);
    expect(screen.getAllByRole("radio")).toHaveLength(10);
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
    await user.click(screen.getByRole("button", { name: "Default theme" }));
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

  it.each([["uk", "Тема графіка"], ["pl", "Motyw grafiku"]] as const)("localizes the title, theme names and filters in %s", async (language, title) => {
    setLanguage(language);
    render(<Harness/>);
    await open();
    const sheet = screen.getByRole("dialog", { name: title });
    expect(within(sheet).getByRole("radio", { name: getHeroThemes(language)[22].name })).toBeVisible();
    expect(screen.queryByRole("combobox", { name: "Theme collection" })).toBeNull();
  });
});
