# Pairing buttons and which hosts are affected

Two open questions from the Shield work: which physical buttons start pairing, and whether the
advertisement problem is Shield-specific. Firmware facts are in [../firmware-analysis.md](../firmware-analysis.md); the fix is in
[../shield-pairing-fix.md](../shield-pairing-fix.md).

## Q1. Which buttons start pairing?

**Answer: hold Home + Menu (the three-line / "menu" key) for about 5 s.** Confidence: high that firmware id 5 is Home;
medium-high that id 7 is the Menu key (inferred, not pressed on a labelled unit).

### Key-id to HID usage table (from the firmware)

The code logging `key_id:%d ble press` (string 0x26288, referenced at 0x1102618A in the key handler) passes the key id to the
report sender at 0x11025EB4. That sender searches a table of 18 entries x 8 bytes at flash 0x32634
(`id, type, 0, 0, pointer`); the pointer leads to a 16-bit usage in an array at flash 0x32610. Type is 0 for every
entry, so every key goes out as a Consumer report (id 0x01). Decoded:

| Key id | Usage | Meaning | Physical button |
|---|---|---|---|
| 12 | 0x030 | Power | Power |
| 16 | 0x0CF | Voice command | Assistant / microphone |
| 4 / 13 / 11 / 1 | 0x042 / 0x043 / 0x044 / 0x045 | Menu up / down / left / right | D-pad up / down / left / right |
| 8 | 0x041 | Menu select | OK |
| **7** | **0x1A2** | AL Select Task/Application | **Menu (inferred)** |
| 9 | 0x224 | AC Back | Back |
| **5** | **0x223** | AC Home | **Home** |
| 14 / 2 | 0x0E9 / 0x0EA | Volume up / down | Vol+ / Vol- |
| 15, 6 | 0x06C (both) | Yellow | extra keys, not on every shell |
| 10 | 0x06A | Green | extra key |
| 3 | 0x1B8 | AL Video | extra key |
| 17 | 0x08A | (media select) | extra key |

Why id 7 is Menu: the table has no usage 0x040 (Menu) at all, and the remote needs a Menu key because Xiaomi's own
instructions say "Home + Menu". The only unexplained key left in the main cluster is 0x1A2. Linux maps 0x1A2 to
KEY_APPSELECT; how Android treats it was not found (no `Vendor_2717_Product_32b9.kl` published). To close this: press the
Menu key on a unit with `adb shell getevent -l` or `evtest` and see whether 0x1A2 appears.

Whether the "long:7 5 0" ids use the same id space as "ble press" was not traced all the way through the combo code
(0x1102D330 only prints three bytes then calls a callback), but both come from the same key scan and 5 = Home matches
the known Home+Menu convention, so this is very likely.

### Other combos (from [hardware-and-flashing.md](../hardware-and-flashing.md))

- **11 + 1** = D-pad Left + Right: logs a long press, does not pair.
- **9 + 5** = Back + Home: logs a long press, does not pair in this firmware.

### Web check

- Xiaomi's support FAQ for Bluetooth remotes: hold **Home + Menu**, within about 10 cm of the box/TV
  ([mi.com KA-06361](https://www.mi.com/global/support/faq/details/KA-06361/), via search snippet; the page itself returned 403 to the fetcher).
- Generic replacement XMRM-006 manual (Mi Box S / Mi TV Stick): **Home + Back** for 5-10 s
  ([manuals.plus](https://manuals.plus/asin/B0BFDJBN7Y)). That is a different remote; this firmware does not pair on Home + Back.
- Replacement-remote listing: "Hold Home/Pairing buttons for 5 seconds" (Flipkart listing, low quality).

Agreement: Home + Menu matches the firmware. Home + Back does not, so if a user's unit is this BT-MI02 and Home + Back fails,
that is expected. Tell users: "hold Home and Menu together for 5 seconds".

## Q2. Is the Shield problem Shield-specific?

**Answer: very likely not. Any Android TV / Google TV box that lists accessories through the stock TvSettings "Add accessory"
screen should hide the original firmware, because the filter is Android's, not NVIDIA's. Only the Shield was tested.**

### Evidence

1. **LE devices get a class only from Appearance or a complete HID UUID list.** In AOSP, `btm_ble_get_appearance_as_cod`
   (system/stack/btm/btm_ble_gap.cc) reads AD Appearance and maps it to a class; otherwise it looks for HID
   (UUID_SERVCLASS_LE_HID) in the *complete* 16-bit UUID list (type 0x03) and returns major class Peripheral; otherwise unclassified.
   It is called from `btm_ble_update_inq_result` for any non-empty advertisement and is not gated on Flags or on limited vs general
   discoverable. The AD "Class of Device" (0x0D) is never read. The original advert had neither, so class 0.
   Source: [btm_ble_gap.cc](https://android.googlesource.com/platform/packages/modules/Bluetooth/+/refs/heads/main/system/stack/btm/btm_ble_gap.cc).
2. **`btif_dm` keeps class 0 for such devices.** `btif_dm_search_devices_evt` uses the class the inquiry result carries
   and falls back to unclassified ([btif_dm.cc](https://android.googlesource.com/platform/packages/modules/Bluetooth/+/refs/heads/main/system/btif/src/btif_dm.cc)).
3. **TvSettings filters on class.** `InputDeviceCriteria.isInputDevice` accepts only major class PERIPHERAL with a pointing,
   joystick, gamepad, keyboard or remote minor bit; class 0 fails both checks
   ([InputDeviceCriteria.java](https://android.googlesource.com/platform/packages/apps/TvSettings/+/refs/heads/main/Settings/src/com/android/tv/settings/accessories/InputDeviceCriteria.java)).
   `BluetoothDevicePairer` builds that criterion for every device ("Input is supported by all devices") and its visible-list
   code only logs the class ([BluetoothDevicePairer.java](https://android.googlesource.com/platform/packages/apps/TvSettings/+/refs/heads/main/Settings/src/com/android/tv/settings/accessories/BluetoothDevicePairer.java)).
   The scanner that applies the criteria (`BluetoothScanner`) could not be fetched; the filter location is inferred from the criteria class.
4. **Shield log** showing `cod is 0x000000` then `0x00050c` after the fix: [../shield-pairing-fix.md](../shield-pairing-fix.md) (tested).

Correction to the root-cause doc: item 1 shows limited-discoverable Flags do not change the class. The Appearance (or complete
UUID list) is what mattered; the flags edit is harmless but probably not needed.

### Hosts

| Host | Expected | Basis |
|---|---|---|
| NVIDIA Shield (Android TV 11) | Affected | Tested |
| Other Android TV / Google TV with stock TvSettings (Chromecast with Google TV, Mi Box S, onn, Sony/TCL/Philips TVs) | Likely affected | Same AOSP stack and TvSettings code; not tested. OEM Settings forks may differ. |
| Amazon Fire TV (Fire OS) | Unknown | Android-based, different Settings UI ("Controllers and Bluetooth Devices"); filter behaviour not found |
| Android phones/tablets | Not affected | Their Bluetooth screen lists every device regardless of class; README reports successful pairing (not tested with this firmware by me beyond that) |
| Windows, Linux (BlueZ), macOS | Not expected | They do not use CoD for LE; they list LE devices by name/address. README says PCs paired. |

Unverified: which TvSettings versions apply the filter in the scanner vs elsewhere; Google TV builds that replaced TvSettings
pairing code; Fire OS. A single test on a Chromecast with Google TV or Mi Box S (check `adb logcat | grep "cod is"` on the
original firmware) would settle the Android TV claim.

## Sources

- [AOSP btm_ble_gap.cc](https://android.googlesource.com/platform/packages/modules/Bluetooth/+/refs/heads/main/system/stack/btm/btm_ble_gap.cc)
- [AOSP btif_dm.cc](https://android.googlesource.com/platform/packages/modules/Bluetooth/+/refs/heads/main/system/btif/src/btif_dm.cc)
- [TvSettings BluetoothDevicePairer.java](https://android.googlesource.com/platform/packages/apps/TvSettings/+/refs/heads/main/Settings/src/com/android/tv/settings/accessories/BluetoothDevicePairer.java)
- [TvSettings InputDeviceCriteria.java](https://android.googlesource.com/platform/packages/apps/TvSettings/+/refs/heads/main/Settings/src/com/android/tv/settings/accessories/InputDeviceCriteria.java)
- [Xiaomi support: Bluetooth remote cannot pair](https://www.mi.com/global/support/faq/details/KA-06361/)
- [XMRM-006 replacement remote manual](https://manuals.plus/asin/B0BFDJBN7Y)
- [LibreELEC: Xiaomi RC (2717:32b9) OK key is usage 0x41](https://forum.libreelec.tv/thread/26261-fix-for-xiaomi-bluetooth-remote-with-nonworking-button)
