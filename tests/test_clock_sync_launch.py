import argparse
import logging
import shlex
import sys
from unittest.mock import AsyncMock, Mock

import pytest
from protect_camera_input_eufy import EufyCam

from unifi.cams.rtsp import RTSPCam


async def test_recording_launches_clock_sync_with_unbuffered_output(monkeypatch):
    camera = RTSPCam.__new__(RTSPCam)
    camera.args = argparse.Namespace(rtsp_transport="tcp")
    camera.logger = logging.getLogger("clock-sync-test")
    camera._ffmpeg_handles = {}
    camera._stream_meta = {}
    camera._needs_flv_timestamps = True
    camera.get_stream_source = AsyncMock(return_value="rtsp://camera/main")
    camera.get_base_ffmpeg_args = Mock(return_value="")
    camera.get_extra_ffmpeg_args = Mock(return_value="-c:v copy")
    camera._emits_h265 = Mock(return_value=False)
    spawn = Mock()
    monkeypatch.setattr("unifi.cams.base.subprocess.Popen", spawn)

    await camera.start_video_stream("video1", "fixture", ("192.0.2.1", 7550))

    _, clock_sync, _ = spawn.call_args.args[0].split("|")
    assert shlex.split(clock_sync) == [
        sys.executable,
        "-u",
        "-m",
        "unifi.clock_sync",
        "--write-timestamps",
    ]


@pytest.mark.parametrize("tier", ["video1", "video2", "video3"])
async def test_eufy_relays_share_source_clock_and_high_publishes_timing(
    monkeypatch, tier
):
    camera = EufyCam.__new__(EufyCam)
    camera.args = argparse.Namespace(
        rtsp_transport="tcp", recording_timing_port=18800, bind_source=False
    )
    camera.logger = logging.getLogger("clock-sync-test")
    camera._ffmpeg_handles = {}
    camera._stream_meta = {}
    camera._needs_flv_timestamps = True
    camera.get_stream_source = AsyncMock(return_value="rtsp://127.0.0.1/high")
    camera.get_base_ffmpeg_args = Mock(return_value="")
    camera.get_extra_ffmpeg_args = Mock(return_value="-c:v copy -c:a copy")
    camera._emits_h265 = Mock(return_value=False)
    spawn = Mock()
    monkeypatch.setattr("unifi.cams.base.subprocess.Popen", spawn)

    await camera.start_video_stream(tier, "fixture", ("192.0.2.1", 7550))

    command = shlex.split(spawn.call_args.args[0].split("|")[0])
    assert command[:4] == [sys.executable, "-u", "-m", "unifi.clock_sync"]
    assert "--source-recording-clock" in command
    if tier == "video1":
        assert command[command.index("--recording-timing-port") + 1] == "18800"
    else:
        assert "--recording-timing-port" not in command
