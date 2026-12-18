# Eufy input

The Eufy input requires `protect-camera-input-eufy`, FFmpeg, Node.js
24.5.0 or newer, and [eufy-sdk](https://github.com/mega-yfue/eufy-sdk) from the
`beta-0.7.0` branch. Use a published `0.7.0-beta.*` build of the SDK. Install
it into a directory you control and pass the SDK entry point to both
authentication and the proxy.

From the Protect Camera Bridge checkout:

```sh
python -m pip install . ./inputs/eufy
npm install --prefix "$HOME/.local/share/protect-camera-bridge/eufy-sdk" @mega-yfue/eufy-sdk@0.7.0-beta.18
```

If you have the bridge and Eufy wheels for 1.0 beta 2 or later in `wheels/`,
run `python -m pip install --find-links ./wheels protect-camera-input-eufy`
in place of the source install above.

Use the resulting SDK entry point,
`$HOME/.local/share/protect-camera-bridge/eufy-sdk/node_modules/@mega-yfue/eufy-sdk/dist/index.js`,
for `--sdk-module` and `--eufy-sdk` in the examples below.

## Authenticate

Run this command from a terminal as the same user that will run the proxy.

```sh
unifi-eufy-auth --state-dir /path/to/eufy-state \
  --sdk-module /path/to/eufy-sdk/dist/index.js --country US
```

Enter your Eufy account email and password when prompted. The password is
entered without echo and stays in memory. If Eufy asks for a CAPTCHA, the
command gives you a temporary image path to open. If it sends a verification
code, enter it in the terminal. Select the camera by number, or pass
`--camera-id SERIAL` to select it explicitly.

The command writes the authenticated session and camera ID with owner-only
file permissions. Start the proxy with the same state directory. If Eufy
rejects the saved session later, stop the proxy, run the authentication
command again, and restart it. The command reuses the saved device ID and
keeps the current camera selection if it is still available.

```sh
unifi-cam-proxy --host PROTECT_HOST --cert client.pem --token TOKEN \
  eufy --eufy-state-dir /path/to/eufy-state \
  --eufy-sdk /path/to/eufy-sdk/dist/index.js --eufy-min-width 1920
```

The proxy uses the saved camera ID to select a device on the authenticated
account. Use the same state directory for authentication and streaming.
The SDK session is separate from the Protect adoption token and certificate.

Native RTSP and SDK P2P support H.264 and HEVC video. The High feed keeps
the input codec. Low is resized and encoded in the same codec using
VideoToolbox on macOS or the corresponding FFmpeg software encoder
(`libx264` or `libx265`). The adaptor reads the encoded dimensions and
measures frame rate from video timestamps before advertising the streams
to Protect. P2P requires
camera timestamps in milliseconds and video delivered in presentation order.

The adaptor prefers the camera's native RTSP input when the SDK
reports RTSP publishing is enabled and the stream reaches the minimum
width. It copies High video and encodes Low as two loopback RTSP feeds.
Protect's Medium and Low tiers both use the same Low feed. If native RTSP is
unavailable or drops, the adaptor falls back to SDK P2P at the same URLs.
Existing RTSP clients reconnect after the switch. The adaptor stays on P2P
until the proxy restarts. For P2P, it packages the SDK's encoded frames and
camera timestamps into a local NUT pipe to FFmpeg. All three tiers use
the same video timestamps.

The published RTSP tiers send RTCP Sender Reports against one reference
clock so separate clients can correlate the capture time of a frame.

`--eufy-port` selects the loopback health and snapshot port. Set
`--eufy-rtsp-port PORT` to keep the `/high` and `/low` URLs stable across
proxy restarts.

## Spotlight and paired floodlight

When the SDK exposes both `light.on()` and `light.off()`, the input advertises
the camera's timed spotlight action. Manual live-view control also requires
the proxy's virtual floodlight support (`unifi.floodlight`). The camera and
virtual light share one SDK connection, write queue and timer. A manual ON
cancels a timed shutoff. The input reports app-side changes to Protect
when the SDK supplies the state.

For manual control in live view, set the global `--ip` to a reachable local
IPv4 address and keep the camera's existing credentials. Add these options
after the `eufy` subcommand.

```sh
--eufy-floodlight-cert /path/to/light.pem --eufy-floodlight-click-to-adopt
```

Use a dedicated certificate and key for the light. For a self-signed CloudKey
device endpoint, add `--eufy-floodlight-controller-cert /path/to/controller.crt`
with the verified controller certificate. Adopt the new light in Protect and
pair it with the camera. Keep the flags, light PEM and `--eufy-state-dir`
across restarts. Omitting the light options leaves timed camera actions enabled.

## Unified macOS worker integration

The optional unified-worker integration used by the separate Eufy Camera
package receives the SDK's compressed H.264/AAC socket directly into the
Swift detector. VideoToolbox decodes once, supplies the original High frame
and the scaled Low frame to detection, and encodes Low in hardware. The
proxy receives only compressed packets. `UnifiedPublisher` exposes those
packets both to existing local RTSP consumers and to `RecordingHandle`,
which uses packet-copy PyAV FLV streams and the existing Protect clock
protocol over asynchronous TCP connections. The two Low transports reuse
the same encoded Low packets. This retains exact source timestamps for
matching the recording to on-demand detection thumbnails.

The ordinary Eufy input command and other camera inputs retain their
existing streaming behavior. The unified worker is selected by the
separate package launcher, which also supervises its lifecycle.
