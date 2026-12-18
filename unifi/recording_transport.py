"""Protect FLV and source clock transport for the unified compressed publisher."""
import asyncio
from contextlib import suppress
from collections import deque
from fractions import Fraction
import heapq
import io
import secrets
import socket
import struct

import av
from flvlib3.astypes import FLVObject
from flvlib3.tags import create_script_tag
from unifi.clock_sync import FRAME, SYNC_INTERVAL_MS

CLOCK = 90_000


FLV_HEADER = b'FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00'
TIME_BASE = Fraction(1, CLOCK)


def avcc_config(units):
    sps = next(unit for unit in units if unit[0] & 31 == 7)
    pps = next(unit for unit in units if unit[0] & 31 == 8)
    return b'\x01' + sps[1:4] + b'\xff\xe1' + struct.pack('>H', len(sps)) + sps + b'\x01' + struct.pack('>H', len(pps)) + pps


def flv_tag(kind, payload):
    return bytes([kind]) + len(payload).to_bytes(3, 'big') + bytes(7) + payload + struct.pack('>I', 11 + len(payload))


class PacketOutput:
    """AVIO sink that retains only bytes produced by the current mux operation."""
    def __init__(self):
        self.parts = []

    def write(self, data):
        self.parts.append(data)
        return len(data)

    def take(self):
        data = b''.join(self.parts)
        self.parts.clear()
        return data

    def writable(self):
        return True

    def seekable(self):
        return False


def tags(data):
    position = 0
    while position < len(data):
        if position + 15 > len(data):
            raise ValueError('Incomplete FLV tag')
        h = data[position:position + 11]
        size = int.from_bytes(h[1:4], 'big')
        end = position + 15 + size
        if end > len(data) or int.from_bytes(data[end - 4:end], 'big') != size + 11:
            raise ValueError('Invalid FLV tag length')
        stamp = int.from_bytes(h[7:8] + h[4:7], 'big')
        yield h[0], stamp, data[position + 11:end - 4], data[position:end]
        position = end


class CompressedFLV:
    def __init__(self, first, width, height, stream_name, fps=15):
        self.output = PacketOutput()
        # Only configuration records are demuxed to create codec parameters.
        # No picture or audio samples enter a decoder, and the output streams
        # are opaque packet-copy templates rather than encoders.
        template = FLV_HEADER + flv_tag(9, b'\x17\x00\x00\x00\x00' + avcc_config(first.units)) + flv_tag(8, b'\xaf\x00\x12\x88')
        self.container = av.open(self.output, 'w', format='flv', options={'flvflags':'no_duration_filesize', 'flush_packets':'1'})
        try:
            with av.open(io.BytesIO(template), format='flv', options={'analyzeduration':'0', 'probesize':'32'}) as source:
                self.video = self.container.add_stream_from_template(source.streams.video[0], opaque=True)
                self.audio = self.container.add_stream_from_template(source.streams.audio[0], opaque=True)
            self.video.codec_context.width = width
            self.video.codec_context.height = height
            self.video.codec_context.framerate = Fraction(fps)
            self.video.time_base = TIME_BASE
            self.audio.codec_context.sample_rate = 32000
            self.audio.codec_context.layout = 'mono'
            self.audio.time_base = TIME_BASE
            self.container.metadata['streamName'] = stream_name
            self.container.start_encoding()
            if self.video.codec_context.is_open or self.audio.codec_context.is_open:
                raise RuntimeError('Recording transport unexpectedly opened a codec')
            self.origin = first.pts
        except BaseException:
            self.container.close()
            raise

    def header(self):
        header = self.output.take()
        if header[:13] != FLV_HEADER:
            raise ValueError('Unexpected FLV header')
        return header[13:]

    def mux(self, frame):
        if frame.track == 0:
            payload = getattr(frame, 'compressed', None)
            if payload is None:
                payload = b''.join(struct.pack('>I', len(unit)) + unit for unit in frame.units)
            stream = self.video
        else:
            payload = frame.units[0]
            stream = self.audio
        packet = av.Packet(payload)
        packet.stream = stream
        packet.pts = packet.dts = frame.pts - self.origin
        packet.time_base = TIME_BASE
        packet.is_keyframe = frame.keyframe
        self.container.mux_one(packet)
        return self.output.take()

    def close(self):
        self.container.close()


def trailer(kind, stamp_ms):
    rate = 90000 if kind == 9 else 11025
    return b'\x00' + rate.to_bytes(3, 'big') + bytes(8) + struct.pack('>I', stamp_ms * rate // 1000 & 0xffffffff)


def mpma():
    data = FLVObject()
    for field in ('cs', 'm', 'sp'):
        values = FLVObject()
        for key in ('cur', 'max', 'min'):
            values[key] = 1500000
        data[field] = values
    data['r'] = 0
    data['t'] = 75000.0
    return create_script_tag('onMpma', data, 0)


MPMA = mpma()


class ProtectClock:
    def __init__(self, capture_ns, timing_port=None):
        self.base_ms = capture_ns // 1_000_000
        self.last_sync = None
        self.session = secrets.token_bytes(16)
        self.timing_port = timing_port
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) if timing_port else None
        if self.socket:
            self.socket.setblocking(False)

    def marker(self, stamp):
        data = FLVObject()
        data['streamClock'] = stamp
        data['streamClockBase'] = 0
        data['wallClock'] = self.base_ms + stamp
        return create_script_tag('onClockSync', data, stamp) + trailer(18, stamp) + MPMA + trailer(18, stamp)

    def convert(self, data, initial=False):
        wire = []
        if initial:
            wire.append(FLV_HEADER[:4] + b'\x07' + FLV_HEADER[5:])
        video_stamps = []
        for kind, stamp, payload, raw in tags(data):
            if initial and kind == 18 and payload.startswith(b'\x02\x00\x0aonMetaData'):
                wire.extend((raw, trailer(kind, 0)))
                continue
            if self.last_sync is None or stamp - self.last_sync >= SYNC_INTERVAL_MS:
                wire.append(self.marker(stamp))
                self.last_sync = stamp
            wire.extend((raw, trailer(kind, stamp)))
            if kind == 9 and len(payload) >= 5 and payload[0] & 15 == 7 and payload[1] == 1:
                if int.from_bytes(payload[2:5], 'big', signed=True) != 0:
                    raise ValueError('Unexpected H.264 composition offset')
                video_stamps.append(stamp)
        return b''.join(wire), video_stamps

    def publish(self, capture_ns, stamp):
        if self.socket:
            with suppress(OSError):
                self.socket.sendto(FRAME.pack(self.session, capture_ns // 1000, self.base_ms + stamp), ('127.0.0.1', self.timing_port))

    def close(self):
        if self.socket:
            self.socket.close()


async def ordered_frames(frames, first):
    """Merge two monotonic compressed tracks without adding a fixed delay."""
    pending = [(first.pts, 0, first)]
    newest = {0:first.pts}
    sequence = 0
    async for frame in frames:
        if frame.pts < newest.get(frame.track, first.pts):
            raise ValueError('Recording input timestamp moved backward')
        newest[frame.track] = frame.pts
        sequence += 1
        heapq.heappush(pending, (frame.pts, sequence, frame))
        if len(pending) > 128:
            raise OSError('Recording audio/video tracks stopped advancing together')
        if len(newest) == 2:
            limit = min(newest.values())
            while pending and pending[0][0] <= limit:
                yield heapq.heappop(pending)[2]
    while pending:
        yield heapq.heappop(pending)[2]


class RecordingHandle:
    """Task-backed handle compatible with the existing stream watchdog."""
    def __init__(self, publisher, path, width, height, stream_name, destination, source_ip, timing_port, logger):
        self.bytes_sent = 0
        self.returncode = None
        self.writer = None
        self.logger = logger
        self.task = asyncio.create_task(self.run(publisher, path, width, height, stream_name, destination, source_ip, timing_port))

    def poll(self):
        return self.returncode if self.task.done() else None

    def stop(self):
        if self.writer:
            self.writer.close()
        self.task.cancel()

    async def send(self, data):
        if not data:
            return
        self.writer.write(data)
        async with asyncio.timeout(5):
            await self.writer.drain()
        self.bytes_sent += len(data)

    async def run(self, publisher, path, width, height, stream_name, destination, source_ip, timing_port):
        mux = clock = None
        try:
            async with publisher.open_feed(path) as feed:
                frames = feed.frames.__aiter__()
                first = await anext(frames)
                mux = CompressedFLV(first, width, height, stream_name, publisher.fps)
                clock = ProtectClock(publisher.capture_time(first.pts), timing_port)
                async with asyncio.timeout(5):
                    _, self.writer = await asyncio.open_connection(*destination, local_addr=(source_ip, 0) if source_ip else None)
                wire, _ = clock.convert(mux.header(), initial=True)
                await self.send(wire)
                pending_video = deque()
                async for frame in ordered_frames(frames, first):
                    if frame.track == 0:
                        pending_video.append(frame.pts)
                    wire, stamped = clock.convert(mux.mux(frame))
                    await self.send(wire)
                    for stamp in stamped:
                        if not pending_video:
                            raise ValueError('FLV muxer emitted an unexpected picture')
                        pts = pending_video.popleft()
                        if abs(stamp * 90 - (pts - first.pts)) > 90:
                            raise ValueError('FLV muxer changed the picture timestamp')
                        clock.publish(publisher.capture_time(pts), stamp)
                    if len(pending_video) > 64:
                        raise OSError('FLV muxer is not emitting video')
            self.returncode = 0
        except asyncio.CancelledError:
            self.returncode = 0
            raise
        except Exception as error:
            self.returncode = 1
            self.logger.warning('Recording transport %s ended: %s', stream_name, error)
        finally:
            if mux:
                with suppress(Exception):
                    mux.close()
            if clock:
                clock.close()
            if self.writer:
                self.writer.close()
                with suppress(OSError, TimeoutError):
                    async with asyncio.timeout(2):
                        await self.writer.wait_closed()
                self.writer = None
