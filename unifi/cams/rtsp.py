import argparse
import logging
import shlex
import subprocess
import tempfile
from importlib.metadata import entry_points
from pathlib import Path

from unifi.cams.base import UnifiCamBase


def rtsp_camera_class():
    """Select the installed extension for RTSP-backed inputs."""
    extensions = entry_points(group="protect_camera_bridge.rtsp")
    if len(extensions) > 1:
        raise ImportError("Multiple camera extensions registered for RTSP")
    return next(iter(extensions)).load() if extensions else RTSPCam


class RTSPCam(UnifiCamBase):
    def __init__(self, args: argparse.Namespace, logger: logging.Logger) -> None:
        super().__init__(args, logger)
        self.args = args
        self.event_id = 0
        self.snapshot_dir = tempfile.mkdtemp()
        self.snapshot_stream = None
        self.stream_source = dict()
        for i, stream_index in enumerate(["video1", "video2", "video3"]):
            if not i < len(self.args.source):
                i = -1
            self.stream_source[stream_index] = self.args.source[i]
        if not self._http_snapshots():
            self.start_snapshot_stream()

    @classmethod
    def add_parser(cls, parser: argparse.ArgumentParser) -> None:
        super().add_parser(parser)
        parser.add_argument(
            "--source",
            "-s",
            nargs="+",
            required=True,
            help="Source(s) for up to three streams in order of descending quality",
        )
        parser.add_argument(
            "--snapshot-url",
            "-i",
            default=None,
            type=str,
            required=False,
            help="HTTP endpoint to fetch snapshot image from",
        )
        parser.add_argument(
            "--doorbell",
            action="store_true",
            help="Advertise the camera as a doorbell (featureFlags.doorbell)",
        )
        parser.add_argument(
            "--ptz",
            action="store_true",
            help="Advertise a pan/tilt/zoom camera so Protect shows its PTZ controls",
        )
        parser.add_argument(
            "--speaker",
            action="store_true",
            help="Advertise hasSpeaker and log Protect's talkback audio (experiment)",
        )

    def start_snapshot_stream(self) -> None:
        if not self.snapshot_stream or self.snapshot_stream.poll() is not None:
            self._stop_snapshot_stream()
            cmd = (
                f"ffmpeg -nostdin -y -re -rtsp_transport {self.args.rtsp_transport} "
                f"-i {shlex.quote(self.args.source[-1])} "
                "-r 1 "
                f"-update 1 {self.snapshot_dir}/screen.jpg"
            )
            # Keep credential-bearing shell commands out of startup logs.
            self.logger.info("Spawning stream for snapshots")
            self.snapshot_stream = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=True,
                start_new_session=True,
            )

    def _http_snapshots(self) -> bool:
        return bool(getattr(self.args, "snapshot_url", None))

    async def _fetch_snapshot(self, dst: Path) -> bool:
        return await self.fetch_to_file(self.args.snapshot_url, dst)

    async def get_snapshot(self) -> Path:
        img_file = Path(self.snapshot_dir, "screen.jpg")
        if self._http_snapshots():
            await self._fetch_snapshot(img_file)
        else:
            self.start_snapshot_stream()
        return img_file

    async def _make_object_crop(self, tracker_id: int, kind: str, coord: list) -> None:
        """Square crop around one detection, from a fresh camera snapshot.

        Announced via smartDetectSnapshots at event stop; Protect fetches
        it by filename and shows it as the event's zoomed thumbnail. The
        crop is square (Protect's isRealCropped requires it) and padded
        around the box so the subject has context.
        """
        fetched = Path(self.snapshot_dir, f"crop_src_{tracker_id}.jpg")
        try:
            if self._http_snapshots():
                if not await self._fetch_snapshot(fetched):
                    return
                src = fetched
            else:
                snap = await self.get_snapshot()
                if not snap.exists():
                    return
                src = snap
            await self._save_object_crop(src, tracker_id, kind, coord)
        except Exception:
            self.logger.exception("Failed to build object crop")
        finally:
            # The fetched full frame is only an ffmpeg input; the crop is
            # what Protect asks for. Never touches screen.jpg, which the
            # snapshot-stream path uses as its source instead.
            fetched.unlink(missing_ok=True)

    def _stop_snapshot_stream(self):
        if self.snapshot_stream:
            self.stop_process_group(self.snapshot_stream)
            self.snapshot_stream = None

    async def _close_camera_controls(self) -> None:
        return

    async def close(self) -> None:
        self._stop_snapshot_stream()
        await super().close()
        await self._close_camera_controls()

        # Empty (not remove) the scratch dir: Core reuses this instance
        # across websocket reconnects and run() writes here again.
        for path in Path(self.snapshot_dir).iterdir():
            if path.is_file():
                path.unlink(missing_ok=True)

    async def get_stream_source(self, stream_index: str) -> str:
        return self.stream_source[stream_index]
