import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { setLanguage } from "@shared/i18n";
import { AvailabilityPublicationCard } from "./AvailabilityPublicationCard";

test("availability shows the draft audience and status alongside its visibility window", () => {
  setLanguage("en");
  const onStatusChange = vi.fn();
  const props = {
    visibleFrom: "",
    visibleTo: "",
    onPublicationStatusChange: onStatusChange,
    onVisibleFromChange: vi.fn(),
    onVisibleToChange: vi.fn(),
    savedPublicationStatus: "private" as const,
  };
  const view = render(
    <AvailabilityPublicationCard {...props} publicationStatus="private" hasUnsavedChanges={false} employeeIds={[]} />,
  );
  const radios = within(screen.getByRole("radiogroup", { name: "Publication status" }));
  expect(radios.getByRole("radio", { name: "Private" })).toBeChecked();
  expect(screen.getByText("0 employees")).toBeVisible();
  fireEvent.click(radios.getByRole("radio", { name: "Public" }));
  expect(onStatusChange).toHaveBeenCalledExactlyOnceWith("public");

  view.rerender(
    <AvailabilityPublicationCard
      {...props}
      publicationStatus="public"
      hasUnsavedChanges
      employeeIds={[1, 1, 2]}
      errors={{ visibleFrom: "Publication start is required." }}
    />,
  );
  expect(radios.getByRole("radio", { name: "Public" })).toBeChecked();
  expect(screen.getByText("2 employees")).toBeVisible();
  expect(screen.getByText("Unsaved changes")).toBeVisible();
  expect(screen.getByText("Saved as Private. The selected status takes effect after saving.")).toBeVisible();
  expect(screen.getByText("Visible From")).toBeVisible();
  expect(screen.getByText("Visible To")).toBeVisible();
  expect(screen.getByText("Publication start is required.")).toBeVisible();
});
