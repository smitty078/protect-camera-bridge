from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from protect_camera_input_reolink.rtsp import RTSPCam as ReolinkRTSPCam

from unifi import inputs
from unifi.main import parse_args


class FixtureCamera:
    @staticmethod
    def add_parser(parser):
        parser.add_argument("--fixture-url", required=True)


def test_camera_options_load_only_the_selected_input(monkeypatch):
    selected = SimpleNamespace(name="fixture", load=Mock(return_value=FixtureCamera))
    other = SimpleNamespace(name="other", load=Mock())
    monkeypatch.setattr(inputs, "entry_points", lambda **_: [selected, other])

    args = parse_args(
        [
            "--host",
            "127.0.0.1",
            "--cert",
            "client.pem",
            "fixture",
            "--fixture-url",
            "rtsp://127.0.0.1/live",
        ]
    )

    assert args.impl == "fixture"
    assert args.camera_input is FixtureCamera
    assert args.fixture_url == "rtsp://127.0.0.1/live"
    selected.load.assert_called_once_with()
    other.load.assert_not_called()


def test_help_lists_inputs_without_importing_them(monkeypatch, capsys):
    entry = SimpleNamespace(name="fixture", load=Mock())
    monkeypatch.setattr(inputs, "entry_points", lambda **_: [entry])

    with pytest.raises(SystemExit) as error:
        parse_args(["--help"])

    assert error.value.code == 0
    assert "fixture" in capsys.readouterr().out
    entry.load.assert_not_called()


def test_duplicate_input_names_are_rejected(monkeypatch, capsys):
    entry = SimpleNamespace(name="eufy", load=Mock())
    duplicate = SimpleNamespace(name="eufy", load=Mock())
    monkeypatch.setattr(inputs, "entry_points", lambda **_: [entry, duplicate])

    with pytest.raises(SystemExit, match="2"):
        parse_args(["--help"])

    assert "Multiple camera inputs registered as 'eufy'" in capsys.readouterr().err
    entry.load.assert_not_called()


@pytest.mark.parametrize("command", ["rtsp", "frigate"])
def test_rtsp_backed_commands_keep_reolink_flags(command):
    command_args = (
        ["--mqtt-host", "127.0.0.1", "--frigate-camera", "porch"]
        if command == "frigate"
        else []
    )
    args = parse_args(
        [
            "-H",
            "127.0.0.1",
            "-c",
            "client.pem",
            command,
            "-s",
            "rtsp://127.0.0.1/main",
            "--reolink-ai-host",
            "192.0.2.10",
            "--reolink-push-ai",
            "--reolink-snapshot",
            *command_args,
        ]
    )

    assert args.source == ["rtsp://127.0.0.1/main"]
    assert args.reolink_ai_host == "192.0.2.10"
    assert args.reolink_push_ai and args.reolink_snapshot
    assert args.reolink_scheme == "https"
    assert issubclass(args.camera_input, ReolinkRTSPCam)
