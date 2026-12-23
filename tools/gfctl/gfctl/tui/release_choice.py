"""One display-only confirmation. No controller, environment lookup or effect lives here."""
from __future__ import annotations

import re

from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static


class ReleaseChoice(ModalScreen[bool]):
    """Show an exact release; return the operator's choice to the *originating* caller."""
    BINDINGS = [("escape", "cancel", "Скасувати")]
    CSS = """
    ReleaseChoice { align: center middle; }
    #release-box { width: 78; max-width: 100%; height: auto;
        padding: 1 2; border: solid cyan; background: $surface; }
    #release-buttons { height: auto; }
    #release-buttons Button { width: auto; min-width: 16; }
    """

    def __init__(self, *, title: str, target: str, request: str,
                 evidence: str, instruction: str, continue_label: str):
        super().__init__()
        if not (re.fullmatch(r"[a-f0-9]{40}", target) and re.fullmatch(r"[a-f0-9]{32}", request)):
            raise ValueError("An exact release and request are required")
        self._summary = (f"{title}\n\nПовний SHA: {target}\n{evidence}\nЗапит: {request}\n\n"
                         f"{instruction}")
        self._continue_label = continue_label

    def compose(self):
        with Vertical(id="release-box"):
            yield Static(self._summary, id="release-summary", markup=False)
            with Horizontal(id="release-buttons"):
                yield Button("Скасувати", id="release-cancel")
                yield Button(self._continue_label, id="release-continue", variant="warning")

    def on_mount(self):
        # Enter after opening a plan (or a stray key from an SSH terminal) is not consent.
        self.query_one("#release-cancel", Button).focus()

    def action_cancel(self):
        self.dismiss(False)

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "release-continue":
            self.dismiss(True)
        elif event.button.id == "release-cancel":
            self.action_cancel()
