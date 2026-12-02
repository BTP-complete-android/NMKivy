# NMKivy — BrainTrainerPlus Touch Network Manager

`NMKivy` is the standalone Kivy touch application (`/usr/local/share/nmkivy/main-nm.py`, launched via `/usr/local/bin/nmkivy.sh`) used on Gen-5 BTP OS kiosks to scan, connect, disconnect, and forget Wi-Fi and Ethernet connections via NetworkManager (`nmcli`), verify reachability of the regional BTP provisioner, and optionally launch `UpdaterV3`.

---

## Key Capabilities & Design

1. **Keyboard-Free Touch + Hardware Keyboard Support (`systemanddock`):**
   - `utils.resolve_keyboard_config()` configures Kivy with `keyboard_mode = 'systemanddock'` and registers `BTPKeyboard` (`size_hint = (0.8, 0.3)` docked at the bottom while `InputDialog` sits at `center_y = 0.7`).
   - Both on-screen touch input and physical USB keyboards (including hot-plugged keyboards) work simultaneously; composite USB HID touchscreens or mouse dongles never suppress the virtual keyboard.
   - Touch-optimized keyboard layouts ship in `patches/data/keyboards/` for both `en_US.json` and `es_ES.json`, each including `normal`, `shift`, and `#+=` (`special`) character layers for Wi-Fi passwords.

2. **Non-Blocking First-Connect Verification & DNS Cache Flush:**
   - All `nmcli` and network verification operations run on daemon worker threads in `Controller` (`main-nm.py`) with monotonic operation IDs (`_op_seq`) and marshal UI updates onto Kivy's main thread via `Clock.schedule_once`.
   - After either **first-time password entry** (`_get_wifi_pass`) or **saved profile activation** (`on_connect_button_clicked`), `NMKivy`:
     1. Flushes in-process glibc resolver state (`__res_init` / `res_init`), `/data/tools/btp_network_recover --dns-only` (invalidating `nscd` hosts cache), and `resolvectl flush-caches`.
     2. Polls `get_current_connections()` + `check_provisioner()` up to 4 times (`1.5s` apart) so DHCP address assignment and `systemd-resolved` DNS updates can settle without flashing false-alarm error banners.
     3. Ignores loopback (`127.0.0.0/8`, `::1`) and early IPv6 link-local (`fe80::`) addresses until a routable IPv4 or global IPv6 address is assigned.
   - If `nmcli.device.wifi_connect()` fails during first-time password entry (e.g. mistyped password), `connect_wifi()` deletes the half-created NetworkManager profile immediately so tapping `Connect` again prompts for the password right away.

3. **Authentic Regional Provisioner Check (Captive-Portal Safe):**
   - `utils.resolve_provisioner_url()` resolves the regional provisioner from `BTP_PROVISIONER_URL` (optional override), `/opt/App/UpdaterV3/country_info.py`, and device locale (`updater.shelve` / `LANG`).
   - `utils.check_provisioner()` sends a bounded (`3.0s` connect/read timeout, `retries=False`, `redirect=False`) XML-RPC `giveMeTime()` request to `<PROVISIONER>/xmlrpc/call/xmlrpc`, rejecting Guest Wi-Fi HTML captive portals, 5xx errors, and blackholed routes quickly without freezing the UI.

---

## Running Tests

```bash
# Pure-Python unit tests (locale resolution, provisioner XML-RPC & captive-portal rejection,
# dual-stack IPv4/IPv6 connection parsing, DNS cache flush, failed-profile cleanup, keyboard layouts)
python3 test_device_locale.py -v
python3 test_wifi_setup_and_connectivity.py -v

# Full Kivy 2.3.1 headless GUI + Controller state-machine tests inside the Gen-5 container
docker run --rm --platform linux/amd64 \
  -v "$PWD:/workspace/nmkivy" \
  --entrypoint /bin/bash btp-kivy:gen5 -lc '
    xvfb-run -a -s "-screen 0 1920x1080x24" /opt/venv/bin/python -m unittest discover -s /workspace/nmkivy -p "test_*.py" -v
  '
```

---

## Building & Packaging

`NMKivy` is packaged into `nm_kivy_<VERSION>.tar.gz.gpg` via the `ci-build-nmkivy.yml` GitHub Actions workflow in `BTP-complete-android/btp-kivy` (which runs `./make_release.sh` here and packages `dist/` via `Builder/BtpOs/nmkivy/make_package_ci.sh`).
