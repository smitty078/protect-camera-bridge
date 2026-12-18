"""The Python proxy receives only compressed packets from the combined Swift worker."""
import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
import struct
import time
from fractions import Fraction

import av

from . import CLOCK, MediaFrame, QualityStreams, RtspServer, Track, video_track


def avcc_units(data):
    position = 0
    while position + 4 <= len(data):
        length = struct.unpack_from(">I", data, position)[0]
        position += 4
        if not length or position + length > len(data):
            raise ValueError("Invalid AVC length-prefixed access unit")
        yield data[position:position + length]
        position += length
    if position != len(data):
        raise ValueError("Incomplete AVC access unit")


@dataclass(frozen=True)
class PublishedFrame(MediaFrame):
    compressed: bytes | None = None


class UnifiedPublisher(QualityStreams):
    def __init__(self, capture_dir=None, live=False):
        self.capture_dir = capture_dir
        self.live = live
        self.audio_decoder = None
        self.audio_encoder = None
        self.audio_resampler = None
        self.audio_config = None
        self.audio_next_stamp = None
        self.low_ticks = []
        self.low_output = None
        super().__init__(())
        self.media_port = None
        self.connection = None
        self.tracks = {"/high": None, "/low": None}
        self.codec = "h264"
        self.fps = 15
        self.sizes = ((1920, 1080), (640, 360))
        self.audio = Track("MPEG4-GENERIC", 32000,
                           "streamtype=5;profile-level-id=1;mode=AAC-hbr;"
                           "config=1288;sizelength=13;indexlength=3;indexdeltalength=3", 1)

    async def receive(self, reader, writer):
        self.connection = asyncio.current_task()
        self.ready.set()
        try:
            while True:
                header = await reader.readexactly(14)
                kind, key, pts, length = struct.unpack(">BBqI", header)
                data = await reader.readexactly(length)
                if kind == 4:
                    if len(data) != 8 or self.capture_reference is not None:
                        raise ValueError("Invalid live capture anchor")
                    self.capture_reference = pts, struct.unpack(">q", data)[0]
                    continue
                if kind == 5:
                    self.configure_audio(data)
                    continue
                if kind == 3:
                    for stamp, audio in self.convert_audio(pts, data):
                        self.broadcast(None, MediaFrame(1, stamp, (audio,)))
                    continue
                path = {1: "/high", 2: "/low"}[kind]
                units = tuple(avcc_units(data))
                if path == "/low" and self.low_output:
                    for unit in units:
                        self.low_output.write(b"\x00\x00\x00\x01" + unit)
                    self.low_ticks.append(pts)
                if kind == 1 and self.capture_reference is None:
                    self.capture_reference = pts, time.time_ns()
                if key:
                    self.tracks[path] = video_track(units, self.codec)
                if (self.capture_reference is not None and pts - self.capture_reference[0] >= 2 * CLOCK
                        and all(self.tracks.values()) and (not self.live or self.audio_config is not None)):
                    self.configured.set()
                self.broadcast(path, PublishedFrame(0, pts, units, bool(key), data))
        except asyncio.IncompleteReadError:
            pass
        finally:
            if not self.run.done():
                self.run.set_result(None)
            self.configured.set()
            self.broadcast(None, None)
            writer.close()
            await writer.wait_closed()

    def configure_audio(self, config):
        if config == bytes.fromhex("1288"):
            self.audio_config = config
            return
        self.audio_decoder = av.CodecContext.create("aac", "r")
        self.audio_decoder.extradata = config
        self.audio_decoder.open()
        self.audio_encoder = av.CodecContext.create("aac", "w")
        self.audio_encoder.sample_rate = 32000
        self.audio_encoder.layout = "mono"
        self.audio_encoder.format = "fltp"
        self.audio_encoder.bit_rate = 32000
        self.audio_encoder.time_base = Fraction(1, 32000)
        self.audio_encoder.open()
        self.audio_resampler = av.AudioResampler(format="fltp", layout="mono", rate=32000, frame_size=1024)
        self.audio_config = config

    def convert_audio(self, pts, data):
        if self.audio_decoder is None:
            if self.live and self.audio_config is None:
                raise ValueError("Live AAC configuration missing")
            yield pts, data
            return
        packet = av.Packet(data)
        packet.pts = packet.dts = pts
        packet.time_base = Fraction(1, CLOCK)
        for frame in self.audio_decoder.decode(packet):
            for converted in self.audio_resampler.resample(frame):
                for output in self.audio_encoder.encode(converted):
                    stamp = round(output.pts * output.time_base * CLOCK)
                    duration = round((output.duration or 1024) * output.time_base * CLOCK)
                    # The camera can adjust its AAC timestamps as the SDK
                    # delivery buffer changes. Preserve the encoded sample
                    # cadence, and preserve genuine forward gaps without
                    # generating backward DTS on any recording connection.
                    if self.audio_next_stamp is None or stamp > self.audio_next_stamp + duration:
                        self.audio_next_stamp = stamp
                    yield self.audio_next_stamp, bytes(output)
                    self.audio_next_stamp += duration

    @asynccontextmanager
    async def serve(self, port=0):
        self.run = asyncio.get_running_loop().create_future()
        if self.capture_dir:
            self.low_output = (self.capture_dir / "low.h264").open("wb")
        media = await asyncio.start_server(self.receive, "127.0.0.1", 0)
        self.media_port = media.sockets[0].getsockname()[1]
        rtsp = RtspServer(self.open_feed, self.capture_time)
        await rtsp.start(port)
        try:
            yield rtsp.port
        finally:
            media.close()
            await media.wait_closed()
            if self.connection and not self.connection.done():
                self.connection.cancel()
                await asyncio.gather(self.connection, return_exceptions=True)
            if not self.run.done():
                self.run.set_result(None)
            await rtsp.close()
            if self.low_output:
                self.low_output.close()
                (self.capture_dir / "low-timestamps.json").write_text(json.dumps(self.low_ticks))
