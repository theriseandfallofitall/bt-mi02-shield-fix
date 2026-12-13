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
Thunderstrike, Blake blobs; `friday/` unpacked), `backups/shield-apks/` (accessory APKs), `backups/shield-ota/ota.zip`.

## Next

Disassemble `friday.g2` for its advertising when the host is asleep (look near `setAdvParam` and the
directed/undirected advertising setup, manufacturer data, any wake payload) and compare with the BT-MI02's
directed advertising ([firmware-analysis.md](../firmware-analysis.md)).
