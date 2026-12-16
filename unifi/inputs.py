"""Discover camera inputs and load only the one requested on the command line."""

import argparse
from importlib.metadata import EntryPoint, entry_points

INPUT_GROUP = "protect_camera_bridge.inputs"
BUNDLED_INPUTS = {
    "eufy": "unifi.cams.eufy:EufyCam",
    "frigate": "unifi.cams.frigate:FrigateCam",
}


class CameraInputParser(argparse.ArgumentParser):
    input_entry: EntryPoint | None = None

    def parse_known_args(self, args=None, namespace=None):
        entry = self.input_entry
        if entry is not None:
            try:
                camera = entry.load()
            except ImportError as error:
                self.error(f"Could not load the {entry.name} camera input: {error}")
            camera.add_parser(self)
            self.set_defaults(camera_input=camera)
            self.input_entry = None
        return super().parse_known_args(args, namespace)


def add_input_parsers(parser):
    inputs = {
        name: EntryPoint(name, target, INPUT_GROUP)
        for name, target in BUNDLED_INPUTS.items()
    }
    for entry in entry_points(group=INPUT_GROUP):
        if entry.name in inputs:
            parser.error(f"Multiple camera inputs registered as {entry.name!r}")
        inputs[entry.name] = entry

    subparsers = parser.add_subparsers(
        help="Installed camera inputs",
        dest="impl",
        required=True,
        parser_class=CameraInputParser,
    )
    for name, entry in sorted(inputs.items()):
        subparsers.add_parser(name).input_entry = entry
