# Original NVIDIA SHIELD remote (2019) firmware: where it lives

Goal: compare the real remote's wake behaviour with the BT-MI02's, so the BT-MI02 can wake a sleeping Shield.

## Result

- 2019 SHIELD remote codename: **Friday** (`FirmwareType.FRIDAY`; 2015 remote = Thunderstrike, 2017 remote = Pepper,
  controllers = Blake / Jarvis). Shield TV 2019 tube = `darcy`.
- Firmware ships inside the Shield's vendor partition: `/vendor/oem/firmware/friday.blkz` (137061 bytes,
  sha256 `34a05697200362af43c12ef9e0d081f5adf34f7e323b1f5af0f883fdf3612533`, SHIELD Experience 9.2.4,
  build 13961458_4387.0822).
- `.blkz` here is a plain zip (not the `Salted__` AES variant the downloader also supports): `friday.g2` (136172 B),
  `friday.g2.sig`, `manifest.xml`, `manifest.xml.sig`. Manifest version `010F`,
  fingerprint `nvidia/friday/friday:001/shield/00001_001.1500`.
- `friday.g2` is unencrypted code for a **Telink** BLE SoC (magic `CJB\x02`, `KNLT` at 0x20, strings
  `Telink Remote`, `NVIDIA SHIELD Remote`, `NVIDIA Corp.`, `setAdvParam failed`, `IR bad addr`). Signed, so it
  cannot be modified for the real remote, but it can be disassembled (TC32 / Telink ISA).

## How it was obtained

1. ADB over the network can list `/vendor/oem/firmware` but SELinux blocks reading it.
2. The accessory app (`com.nvidia.blakepairing`, `/vendor/app/NvAccessories/NvAccessories.apk`) downloads
   updates from `https://ota.nvidia.com/ota/availableRom.php?boardName=<b>&ota_level=<n>&f=<fingerprint>`;
   that endpoint now returns no accessory firmware (`branch 0`) for friday/pepper/thunderstrike/blake.
3. The same endpoint, asked with `boardName=darcy` and the 9.1 fingerprint
   `NVIDIA/darcy/darcy:11/RQ1A.210105.003/7825230_3062.3935:user/release-keys`, returns the full 9.2.4 OTA:
   `https://ota-downloads.nvidia.com/ota/productionBL-droid-signed-darcy-full_ota-13961458_4387.0822_76B4A5.zip`
   (1067694046 B, md5 `65dc61d4c38b048b5c162436252fa9fd`).
4. `vendor.new.dat.br` → `brotli -d` → sdat2img with `vendor.transfer.list` → ext4 image →
   `debugfs -R "dump /oem/firmware/friday.blkz friday.blkz"`.

Local copies (git-ignored, not published: NVIDIA's code): `backups/shield-remote-fw/` (friday, Pepper,
Thunderstrike, Blake blobs; `friday/` unpacked), `backups/shield-apks/` (accessory and Bluetooth manager APKs; decompile with jadx).
The OTA zip is re-downloadable from the URL above.

## Friday advertising templates (plain bytes in `friday.g2`, two copies at 0xFC78 and 0x20668)

| Flags | Rest | Likely use |
|---|---|---|
| `02 01 04` (not discoverable) | Appearance 0x0180, incomplete 16-bit UUIDs 1812/180F/180A, name `NVIDIA SHIELD Remote` | reconnect |
| `02 01 06` (general discoverable) | same appearance and UUIDs | pairing |
| `02 01 05` (limited discoverable) | same appearance and UUIDs | bundled-remote pairing |

## Why the stock BT-MI02 cannot wake a sleeping Shield

Not a wake packet. It is NVIDIA's Bluetooth manager (`com.nvidia.bluetooth.ShieldBluetoothManager`,
`/system/app/ShieldBluetoothManager`), `ShieldBluetoothHandler`:

- On `SCREEN_OFF`, if `persist.sys.bt_hid_disconnect` is true (default; it is true on this Shield), `disconnectHid()`
  sends NVIDIA custom command 15 (disconnect) to **every connected HID device that is not an NVIDIA device**.
- "NVIDIA device" is decided by name only (`ShieldBluetoothUtils.isNvLEDevice`): LE device whose name equals
  `NVIDIA SHIELD Remote` (Friday) or `SHIELD Remote` (Pepper). NVIDIA remotes therefore stay connected while asleep.
- Android wakes on any key-down from a connected external device (`WAKE_REASON_WAKE_KEY`; the Shield remote's
  `Vendor_0955_Product_7213.idc/.kl` carry no special wake flags). So the Shield remote wakes it only because it is
  still connected; the BT-MI02 (`Xiaomi RC`) has been disconnected and its directed advertising is not acted on.
- Turning the policy off needs `setprop persist.sys.bt_hid_disconnect false`, which ADB shell cannot do (needs root).

Fix options for the remote: advertise and report (GAP Device Name 0x2A00) the name `SHIELD Remote` or
`NVIDIA SHIELD Remote`. Side effect: the Shield's manager then treats it as a Pepper/Friday remote (IR writes,
accessory firmware update checks), which fail on the BT-MI02's services and need testing. 31-byte advert
budget: flags 3 + appearance 4 + UUID 0x1812 4 + `SHIELD Remote` 15 = 26 fits; `NVIDIA SHIELD Remote` (22) needs the
scan response.

## Wake fix (works on hardware)

`tools/patch/build_wake_patch.py firmware/shield-fix.bin OUT.bin` renames the remote `SHIELD Remote` (Pepper's
name, which fits the 31-byte advert): constant advert `02 01 06 | 03 19 80 01 | 0E 09 "SHIELD Remote" | 03 03 12 18 |
04 0D 0C 05 00` (TX power field dropped), scan response `0E 09 "SHIELD Remote"`, and the 21-byte GAP Device Name
constant at 0x11032554. `GAPRole_SetParameter` clears and copies both into its own 31-byte buffers
(0x11022C94 / 0x11022CC0), so the hooks pass pointers to flash constants. Region sha256
`ed1dce343ea01154b32f9d41fa1997e3e28bf06af42896aeaeb0b85aae64ef4d`.

Checked: `tools/patch/test_wake_emulated.py` (all six call sites, data, name, CRCs); OTA stream built with
`tools/ota/build_ota_image.py OUT.bin STREAM.bin` (17 entries) installs from both the original and the
pairing-fix firmware in the `test_ota_emulated.py` emulator, and the result equals the image byte for byte.

Expected side effects on the Shield, from the decompiled manager: it opens GATT looking for NVIDIA's service
`00002000/2001-b89b-11e5-9912-ba0be0483c18`, logs "Failed to get Rsp" and leaves it; IR writes are refused the
same way. While unpaired and in pairing mode, the Shield's own scan (name + HOGP) may auto-bond it.

Hardware result (2026-12-19): after the rename and re-pairing, the remote wakes a sleeping Shield.

The phone page offers it as an option (manifest image `wake`, file `web/firmware/wake-ota.bin`);
`tools/ota/ota_flash.py flash ADDR wake` does the same from a PC.

To install: flash, unpair `Xiaomi RC` on the Shield, pair again (the name is cached at bonding). Then put the
Shield to sleep and press a key to wake it.
