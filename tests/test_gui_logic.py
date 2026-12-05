import json
import os

from core.snapshot_history import SnapshotHistory
from gui.app_project_io import _write_config_file
from gui.preferences import PREVIEW_FONT_SIZE_DEFAULT
from gui.qt.main_window import QtMainWindow
from gui.settings import GuiSettings, RecentFiles


def test_extract_quoted_name_from_validation_messages():
    assert QtMainWindow._extract_quoted_name("'A' depends on non-existent rail: 'B'") == "A"
    assert QtMainWindow._extract_quoted_name("Circular dependency: 'A'(Hi) -> 'B'(Hi)") == "A"
    assert QtMainWindow._extract_quoted_name("Rail with empty name exists") is None


def test_json_write_roundtrip(tmp_path):
    from core.config_models import PowerRail, PowerSeqConfig

    path = tmp_path / "out.json"
    _write_config_file(PowerSeqConfig(rails=[PowerRail("A", seq_type="input")]), str(path))

    assert json.loads(path.read_text(encoding="utf-8"))["rails"][0]["name"] == "A"


def test_snapshot_history_undo_redo_and_limit():
    history = SnapshotHistory(limit=2)
    history.push("oldest")
    history.push("middle")
    history.push("latest")

    assert history.undo("current") == "latest"
    assert history.undo("latest") == "middle"
    assert history.undo("middle") is None
    assert history.redo("middle") == "latest"
    history.clear()
    assert not history.can_undo
    assert not history.can_redo


def test_gui_settings_persist_theme_and_preview_font(tmp_path):
    settings = GuiSettings(base_dir=str(tmp_path))
    assert settings.get_preview_font_size() == PREVIEW_FONT_SIZE_DEFAULT
    settings.set_preview_font_size(16)
    settings.set_theme("Dark")

    reloaded = GuiSettings(base_dir=str(tmp_path))
    assert reloaded.get_preview_font_size() == 16
    assert reloaded.get_theme() == "Dark"
    reloaded.set_theme("Light")
    reloaded.set_preview_font_size(9999)
    assert GuiSettings(base_dir=str(tmp_path)).get_theme() == "Light"
    assert GuiSettings(base_dir=str(tmp_path)).get_preview_font_size() == 16


def test_recent_files_deduplicate_cap_and_reload_existing(tmp_path):
    paths = []
    for index in range(RecentFiles.MAX + 3):
        path = tmp_path / f"project-{index}.json"
        path.write_text("{}", encoding="utf-8")
        paths.append(str(path))

    recent = RecentFiles(base_dir=str(tmp_path / "settings"))
    for path in paths:
        recent.add(path)
    recent.add(paths[-2])

    assert recent.list()[0] == os.path.abspath(paths[-2])
    assert len(recent.list()) == RecentFiles.MAX
    assert RecentFiles(base_dir=str(tmp_path / "settings")).list() == recent.list()
