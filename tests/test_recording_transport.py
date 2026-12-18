"""Recording transport tests use synthetic codec headers and local frame clocks."""
import asyncio
import struct
import unittest
from fractions import Fraction

from protect_camera_input_eufy import MediaFrame
from protect_camera_input_eufy.unified_publisher import UnifiedPublisher
from unifi.recording_transport import (
    CompressedFLV,
    ProtectClock,
    FLV_HEADER,
    avcc_config,
    ordered_frames,
    tags,
)


class RecordingTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_interleaves_compressed_tracks_by_source_timestamp(self):
        first = MediaFrame(0, 1000, (b'video',), True)
        frames = [MediaFrame(0, 2000, (b'v',)), MediaFrame(1, 1100, (b'a',)),
                  MediaFrame(1, 1800, (b'b',)), MediaFrame(0, 3000, (b'w',)),
                  MediaFrame(1, 2900, (b'c',))]

        async def source():
            for frame in frames:
                yield frame

        received = [frame async for frame in ordered_frames(source(), first)]
        self.assertEqual(received, sorted([first, *frames], key=lambda frame: frame.pts))

    def test_mux_templates_do_not_open_codecs(self):
        sps = bytes.fromhex('6764002aad84010c20086100430802184010c200842b503c0113f2cdc040404080')
        pps = bytes.fromhex('68ee3cb0')
        first = MediaFrame(0, 90000, (sps, pps), True)
        self.assertEqual(avcc_config(first.units)[:6], bytes.fromhex('0164002affe1'))
        mux = CompressedFLV(first, 1920, 1080, 'fixture')
        clock = ProtectClock(1_800_000_000_000_000_000)
        try:
            self.assertFalse(mux.video.codec_context.is_open)
            self.assertFalse(mux.audio.codec_context.is_open)
            header = mux.header()
            self.assertEqual([tag[0] for tag in tags(header)], [18, 9, 8])
            wire, pictures = clock.convert(header, initial=True)
            self.assertEqual(wire[:13], FLV_HEADER[:4] + b'\x07' + FLV_HEADER[5:])
            self.assertEqual(pictures, [])
            position = 13
            kinds = []
            while position < len(wire):
                size = int.from_bytes(wire[position+1:position+4], 'big')
                end = position + 15 + size
                self.assertEqual(struct.unpack('>I', wire[end-4:end])[0], size+11)
                self.assertEqual(len(wire[end:end+16]), 16)
                kinds.append(wire[position])
                position = end + 16
            self.assertEqual(kinds, [18, 18, 18, 9, 8])
        finally:
            clock.close()
            mux.close()

    def test_aac_encoder_timestamp_backsteps_keep_sample_cadence(self):
        class Encoder:
            def __init__(self):
                self.pts = iter((0, 1024, 1000, 3072, 8192))

            def encode(self, frame):
                return [Packet(next(self.pts))]

        class Packet:
            time_base = Fraction(1, 32000)
            duration = 1024

            def __init__(self, pts):
                self.pts = pts

            def __bytes__(self):
                return b'aac'

        class Decoder:
            def decode(self, packet):
                return [packet]

        class Resampler:
            def resample(self, frame):
                return [frame]

        publisher = UnifiedPublisher(live=True)
        publisher.audio_decoder = Decoder()
        publisher.audio_resampler = Resampler()
        publisher.audio_encoder = Encoder()
        stamps = [stamp for i in range(5) for stamp, _ in publisher.convert_audio(i*2880, b'aac')]
        self.assertEqual(stamps, [0, 2880, 5760, 8640, 23040])
