"""Optional interactive client. Core and standard CLI do not import Textual."""
def _require_plain_terminal():
    # Keep framework development integrations (remote console, recording, scripted
    # keystrokes, custom drivers) out of the operational and isolated demo clients.
    import os
    switches=("TEXTUAL","TEXTUAL_DRIVER","TEXTUAL_DEVTOOLS_HOST","TEXTUAL_DEVTOOLS_PORT",
              "TEXTUAL_SCREENSHOT","TEXTUAL_SCREENSHOT_LOCATION","TEXTUAL_SCREENSHOT_FILENAME",
              "TEXTUAL_LOG","TEXTUAL_PRESS","TEXTUAL_DEBUG")
    if any(os.getenv(name) for name in switches):
        raise ValueError("use a plain terminal environment; framework developer integrations are disabled")


def run_demo():
    _require_plain_terminal()
    from .app import GFConsole
    from .model import DemoAdapter
    app = GFConsole(DemoAdapter())
    app.run(mouse=app.mouse_enabled)
    return 0


def run_dashboard(snapshot_provider=None, *, operations=None, service=None):
    """Select an explicit installed socket, fixture, or genuinely read-only provider; never fall back."""
    _require_plain_terminal()
    from .app import GFConsole
    from .lab import LabAdapter
    if service is not None:
        if operations is not None: raise ValueError("ambiguous service/fixture selection")
        from .installed import InstalledConsoleAdapter
        adapter=InstalledConsoleAdapter(service)
    elif operations is not None:
        from .fixture import FixtureConsoleAdapter
        adapter = FixtureConsoleAdapter(snapshot_provider, operations)
    else:
        adapter = LabAdapter(snapshot_provider)
    app = GFConsole(adapter)
    app.run(mouse=app.mouse_enabled)
    return 0
