# Changelog

## 0.1.2

- Recovers by itself from "Hub unreachable: [org.bluez.Error.InProgress]
  Operation already in progress". The bridge now resets its D-Bus session to
  BlueZ and retries, which clears a discovery session that bluetoothd left
  stuck; before, only restarting the add-on helped. If Bluetooth stays busy
  through 10 resets in a row, the add-on exits so the Supervisor watchdog can
  restart it (turn on **Watchdog** on the add-on's Info page).
- Scans for the hub only when BlueZ no longer knows it, instead of before
  every read (every 30 s by default), which makes the stuck state much rarer.
- Requires bleak 3.1 or later, which also recovers from a rejected
  StopDiscovery (hbldh/bleak#2021).

## 0.1.1

- Handles a missing hub software revision gracefully.
- Builds the add-on locally instead of pulling a prebuilt image.

## 0.1.0

First public release.

- Pairs with the Weber Connect Smart Grilling Hub directly over Bluetooth —
  fully local, no Weber cloud or account required. When the hub beeps during
  pairing, press the button on the hub to confirm.
- Built-in web panel (ingress) with one-tap **Find My Hub** pairing, live hub
  and probe status, **Use with Phone** handoff with automatic reconnect, and
  **Forget This Hub**.
- Publishes probe temperature and state sensors through MQTT discovery; a
  battery sensor is added automatically for wireless probes. Empty probe
  slots read "No probe".
- Implements the hub's BLE protocol natively: session-slot claim, protocol
  version negotiation, frame encoding/decoding, and pairing key exchange
  with a P-256 keypair stored with owner-only permissions.
- Installs from prebuilt images (aarch64, amd64) published to GitHub
  Container Registry — installs and updates complete in seconds.
