# BeeCam: student setup guide

This builds a working BeeCam (Pi Zero 2 W + Raspberry Pi AI Camera + Witty Pi 4 Mini + DS3231 RTC).
The OLED display is optional: everything runs the same without it.

## 1. Image the SD card

In Raspberry Pi Imager:

- **Device:** Raspberry Pi Zero 2 W
- **OS:** Raspberry Pi OS (other) → **Raspberry Pi OS (Legacy, 64-bit) Lite** (Debian Bookworm, no desktop)
- **Settings (the gear / "Edit settings"):**
  - Hostname: your camera's name, e.g. `cam-12`
  - Username **`pi`** (keep this exact name) and a password you'll remember
  - WiFi: leave blank (we connect by Ethernet). Set the WiFi country anyway.
  - Services tab: **Enable SSH** (password authentication)

Write the card, put it in the Pi and power it up. First boot takes 1–2 minutes.

## 2. Connect

Plug the Pi's USB Ethernet adapter into either a wired network with internet, or
straight into your laptop. **The install needs internet on the Pi.** With a direct
cable, share the laptop's internet (WiFi) to the cable:

- GNOME Settings → Network → Wired → gear → IPv4 → **Shared to other computers**, then
  turn the wired connection off and on; or
- `nmcli con modify "Wired connection 1" ipv4.method shared && nmcli con up "Wired connection 1"`
  (`nmcli con show` lists your connection's exact name).

From your Linux laptop:

```bash
ssh pi@cam-12.local
```

(use your hostname; answer `yes` the first time, then type the password)

## 3. Install (one command)

```bash
curl -sSL https://raw.githubusercontent.com/newgend2/beecam_2026/student-install/bootstrap.sh | bash
```

It installs the camera software, the insect model, Witty Pi and the settings, takes about
15–25 minutes, then **reboots by itself**. Your ssh session closes; that's expected.

## 4. Check it

Wait a minute, reconnect, then:

```bash
ssh pi@cam-12.local
beecam-status
```

Everything should say **OK** (the OLED line is optional). If the time is wrong, wait a couple
of minutes for the network clock, then run `beecam-apply`.

## 5. Watch the live view

On your **laptop**, open a second terminal and run:

```bash
ssh -L 8080:localhost:8080 pi@cam-12.local
```

Leave it open and go to **http://localhost:8080** in your browser. Resize the window as you like.

- **Blue square:** the part of the image the model looks at (centre 3040 x 3040).
- **Green box + number:** a new insect detection and its confidence (0–1). These are saved.
- **Orange box "STALE":** something that has sat still too long (a flower, a resting insect).
  It is ignored and not saved until it moves.

### Browse the saved crops

Click **saved crops** at the top of the live view (it opens in a new tab), or go to
**http://localhost:8080/gallery**. New crops appear on their own, newest first.

- Click a crop to open it. Scroll wheel zooms, drag pans, double-click zooms in or back to fit.
- Left/right arrow keys step through crops; `+` `-` zoom, `0` fits, `1` shows actual pixels, `Esc` closes.
- Use **Day** to pick another date and **Min confidence** to hide weak detections.

## 6. Change settings

All settings live in `~/data/configs/` on the camera:

| File | What it controls |
| --- | --- |
| `camera_config_final.ini` | model confidence threshold, inference region, what gets saved (crops or full frames), stale filtering, live view, exposure |
| `schedule.conf` | when the Witty Pi turns the camera on and off each day, and the time zone |

Edit, then apply:

```bash
nano ~/data/configs/camera_config_final.ini     # Ctrl+O, Enter to save; Ctrl+X to quit
beecam-apply
```

Common changes:

- Save whole frames too: in `[saving]` set `save_mode = both` (or `full`).
- More or fewer detections: in `[model]` change `threshold` (lower finds more, with more false alarms).
- Daily on/off times: in `schedule.conf` set `FIXED_STARTUP` and `FIXED_SHUTDOWN` (24-hour `HH:MM`).
  Outside those hours the camera powers off a few minutes after it boots.

## 7. Where the pictures go

`~/data/images_and_labels/<date>/crops/` holds one JPEG per detected insect, named
`<camera>_<date>_<time>_d00_insect_87.jpg` (87 = confidence). `detections.csv` in the same date
folder lists every detection's box in full-resolution pixels.

Copy them to your laptop with:

```bash
scp -r pi@cam-12.local:data/images_and_labels ./cam-12_images
```

## Useful commands

| Command | What it does |
| --- | --- |
| `beecam-status` | health check |
| `beecam-apply` | apply config changes and restart the camera |
| `journalctl -u beecam.service -f` | live camera log (Ctrl+C to stop) |
| `sudo systemctl stop beecam.service` | stop capturing |
| `sudo systemctl start beecam.service` | start capturing |
| `sudo shutdown now` | power down safely |
