"""Run the office and switch it between Classic and Workspace while it runs (#210).

The two UIs are separate Textual apps. When u + Enter picks the other one, the app exits
with a `UiSwitch`, the choice is saved to the user settings, and the other app opens at
once on the same reader, world, timeline and Needs Attention items: no restart, nothing
read again. The live reader starts again in the new app and picks up where it stopped.
"""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path

from tomville.core.settings import OfficeSettings, config_path, read_toml, write_config_value
from tomville.tui import app as classic
from tomville.tui.app import TomvilleApp
from tomville.tui.chooser import UI_NAMES, UiSwitch


def app_class(ui: str) -> type[TomvilleApp]:
    """The app for `ui`, looked up when it opens (so tests can put a fake in its place)."""
    if ui == "workspace":
        from tomville.tui import workspace
        return workspace.WorkspaceApp
    return classic.TomvilleApp


def save_ui(ui: str, project: Path, config: Path | None = None) -> str:
    """Remember the choice in the user settings; the notice the new UI shows."""
    name = UI_NAMES.get(ui, ui)
    try:
        write_config_value(config_path(config), "ui", ui)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as error:
        return f"{name} for now; could not save it: {error}"
    pinned = read_toml(project / ".tomville/ville.toml").get("ui")
    if pinned is not None and pinned != ui:
        return f"{name} for now; this ville's .tomville/ville.toml opens {pinned!r} at the next start"
    return f"{name}, saved for the next start"


def switched_app(app: TomvilleApp, ui: str, notice: str = "") -> TomvilleApp:
    """The other UI's app on this app's data and pets."""
    settings: OfficeSettings = copy.copy(app.settings)
    settings.ui, settings.ui_notice = ui, notice
    return app_class(ui)(project=app.project, ville=app.ville, settings=settings, live=app.live,
                         state=app.office_state())


def run_office(project: Path, settings: OfficeSettings, *, live: bool, config: Path | None = None) -> None:
    """Open the office in the chosen UI; u + Enter in either UI switches to the other."""
    app = app_class(settings.ui)(project=project, settings=settings, live=live)
    while isinstance(result := app.run(), UiSwitch):
        app = switched_app(app, result.ui, save_ui(result.ui, project, config))
