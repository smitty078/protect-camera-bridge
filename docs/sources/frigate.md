---
sidebar_position: 2
---

# Frigate

From the checkout, run `python -m pip install . ./inputs/frigate`. This input
provides the `frigate` command and includes its own MQTT dependencies. Install
the Reolink input alongside it if you use Reolink-specific options.

If your camera model is not listed specifically below, try the following:

- [x] Supports full time recording
- [ ] Supports motion events
- [x] Supports smart detection

```sh
unifi-cam-proxy --mac '{unique MAC}' -H {NVR IP} -i {camera IP} -c /client.pem -t {Adoption token} \
    frigate \
    -s {rtsp source} \
    --mqtt-host {mqtt host} \
    --frigate-camera {Name of camera in frigate}
```

## Options

```text
optional arguments:
  --ffmpeg-args FFMPEG_ARGS, -f FFMPEG_ARGS
                        Transcoding args for `ffmpeg -i <src> <args> <dst>`
  --rtsp-transport {tcp,udp,http,udp_multicast}
                        RTSP transport protocol used by stream
  --source SOURCE, -s SOURCE
                        Stream source
  --http-api HTTP_API   Specify a port number to enable the HTTP API (default: disabled)
  --snapshot-url SNAPSHOT_URL, -i SNAPSHOT_URL
                        HTTP endpoint to fetch snapshot image from
  --mqtt-host MQTT_HOST
                        MQTT server
  --mqtt-port MQTT_PORT
                        MQTT server
  --mqtt-prefix MQTT_PREFIX
                        Topic prefix
  --frigate-camera FRIGATE_CAMERA
                        Name of camera in frigate
```
