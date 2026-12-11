# NVIDIA Shield pairing fix

## The problem

The remote paired with phones, tablets and PCs. On an NVIDIA SHIELD Android TV (Android 11), *Settings → Remotes & Accessories → Add accessory* never listed it, though the
remote was advertising in pairing mode a metre away.

## How it was traced

1. **The remote's UART log** during a Shield attempt showed `app_start_pair` → `[ble]-advertising`,
   then nothing. No `[ble]-connect`, so the Shield never even tried to connect.
2. **An over-the-air scan** (`tools/ble/ble_scan.py`) showed the advertisement in
   [firmware-analysis.md](firmware-analysis.md#advertising-original-as-received-over-the-air). Three
   things stood out: limited-discoverable flags, class of device *joystick*, and no Appearance.
3. **The Shield's own log** (network ADB, `adb logcat`) settled it. For the remote's address the
   Bluetooth stack logged:

   ```
   btif_dm_search_devices_evt ... cod is 0x000000
   ```

   *Add accessory* (`BluetoothDevicePairer` in TvSettings) leaves out devices whose class is 0.

## Root cause

For an LE-only device, Android does **not** use the class-of-device field (AD type 0x0D) in the
advertisement. The Bluetooth stack (`btif_dm`) only gives an LE device a class in two cases:

- it sends an **Appearance** (AD 0x19), which is mapped to a class (0x0180 remote control → 0x00050C), or
- it sends a **complete** 16-bit service UUID list (AD 0x03) that contains 0x1812 (HID).

The remote sent neither. Its UUID list is the *incomplete* type 0x02, and it has no Appearance. So
the Shield saw class 0 and hid the remote. Phones list every device they find, so they never noticed.

## The fix

The changes are small and checked against the original bytes. `tools/patch/build_shield_patch.py`
makes them all.

### 1. Advertising-data hook (88 bytes at 0x11032D30)

The three calls that pass advertising data to `GAPRole_SetParameter` (0x11024936, 0x1102EC92,
0x1102EDC4) are redirected to a small routine. It walks the AD structures in the buffer, edits them
in place, then jumps to the real `GAPRole_SetParameter` with r0–r2 unchanged.

There's no spare room in the buffer: it is 26 of 31 bytes, and the RAM after it is in use. So the
Appearance goes into the space of the empty manufacturer field, which has the same length (4 bytes).

| Field | Before | After |
|---|---|---|
| Flags | `02 01 05` | `02 01 06` (general discoverable) |
| Manufacturer | `03 FF 00 00` | `03 19 80 01` (Appearance 0x0180 remote control) |
| UUID list | `03 02 12 18` | `03 03 12 18` (complete list: HID) |
| Class of device | `04 0D 04 05 00` | `04 0D 0C 05 00` (peripheral / remote control) |

Source (Thumb, Cortex-M0; r1 = length, r2 = buffer):

```asm
hook:   push {r4, r5, r6, lr}
        movs r3, #0                 ; offset of the current AD structure
loop:   cmp  r3, r1
        bhs  done
        ldrb r4, [r2, r3]           ; r4 = AD length
        cmp  r4, #0
        beq  done
        adds r5, r3, #1
        ldrb r6, [r2, r5]           ; r6 = AD type
        cmp  r6, #0x01              ; flags -> 0x06
        bne  t_cod
        movs r6, #6
        adds r5, #1
        strb r6, [r2, r5]
        b    next
t_cod:  cmp  r6, #0x0D              ; class of device: minor 0x04 -> 0x0C
        bne  t_uuid
        movs r6, #0x0C
        adds r5, #1
        strb r6, [r2, r5]
        b    next
t_uuid: cmp  r6, #0x02              ; incomplete UUID16 list -> complete
        bne  t_mfr
        movs r6, #3
        strb r6, [r2, r5]
        b    next
t_mfr:  cmp  r6, #0xFF              ; 3-byte-long manufacturer field -> Appearance 0x0180
        bne  next
        cmp  r4, #3
        bne  next
        movs r6, #0x19
        strb r6, [r2, r5]
        adds r5, #1
        movs r6, #0x80
        strb r6, [r2, r5]
        adds r5, #1
        movs r6, #0x01
        strb r6, [r2, r5]
next:   adds r3, r3, r4
        adds r3, #1
        b    loop
done:   bl   0x11022BC4             ; GAPRole_SetParameter(r0, r1, r2)
        pop  {r4, r5, r6, pc}
```

The edits are idempotent, so applying them twice changes nothing. Only bytes inside the stated length
are written. `tools/patch/test_hook_emulated.py` checks both in an emulator, along with the exact
output.

### 2. Call sites

| Address | Before | After |
|---|---|---|
| 0x11024936 | `bl 0x11022BC4` | `bl 0x11032D30` |
| 0x1102EC92 | `bl 0x11022BC4` | `bl 0x11032D30` |
| 0x1102EDC4 | `bl 0x11022BC4` | `bl 0x11032D30` |

### 3. GATT Appearance characteristic

0x03C4 (gamepad) → 0x0180 (remote control):

| Address | Before | After |
|---|---|---|
| 0x11024984 | `c4 21` `movs r1,#0xC4` | `80 21` `movs r1,#0x80` |
| 0x1102498C | `45 72` `strb r5,[r0,#9]` (r5 = 3) | `46 72` `strb r6,[r0,#9]` (r6 = 1) |

### 4. Boot CRCs

Segments 0x11024000 and 0x1102C000 changed, so their CRC-16/ARC values in the table at flash 0x3000
are recomputed: 0x15D4 → 0xCB86 and 0xE9D4 → 0xBCBF. The hook lies just past the last checksummed
segment (it ends at 0x11032D2C), so it doesn't change any CRC. See
[firmware-analysis.md](firmware-analysis.md#app-partition-table-and-boot-crcs).

### Changed bytes, all of them

| Flash offset | Original | Patched |
|---|---|---|
| 0x0302C | `d4 15` | `86 cb` |
| 0x0304C | `d4 e9` | `bf bc` |
| 0x24936 | `fe f7 45 f9` | `0e f0 fb f9` |
| 0x24984 | `c4` | `80` |
| 0x2498C | `45` | `46` |
| 0x2EC92 | `f3 f7 97 ff` | `04 f0 4d f8` |
| 0x2EDC4 | `f3 f7 fe fe` | `03 f0 b4 ff` |
| 0x32D30–0x32D87 | `ff` × 88 | hook |

## Result

The advertisement after the fix (from a scan):
`02 01 06 | 03 19 80 01 | 06 08 "MI RC" | 03 03 12 18 | 04 0d 0c 05 00 | 02 0a 00`.

On the Shield:

```
btif_dm_search_devices_evt ... cod is 0x00050c
BluetoothDevicePairer: Added device to visible list. Name = Xiaomi RC , class = 1292
... createBond → SMP pairing (Just Works) → BOND_BONDED
bta_hh: HID connected, descriptor 122 bytes, vendor 0x2717, product 0x32b9
bta_hh_co_write: UHID write ...       (key reports arriving)
```

The remote appears in *Add accessory* as **Xiaomi RC**, bonds, and sends key reports. It still works
with phones and PCs: they see the same services, plus an Appearance.

## Earlier ideas, now ruled out

Before the Shield log was available, these were considered. They're kept for anyone with a
different host:

- **A stale bond on the host.** Android leaves bonded devices out of *Add accessory*. Forget the
  remote on the host first.
- **Legacy-only Just Works pairing (no LE Secure Connections).** Accepted by the Shield.
- **12.5 ms interval with latency 99 and a 15 s timeout.** Legal; the Shield accepted it.
- **The spoofed Xiaomi identity and ATV Voice 0.4.** Did not stop pairing. Voice search on the
  Shield was not tested.

## Not tested

- Voice search (ATV Voice service) on the Shield.
- Reconnecting to the Shield after the remote has slept for a long time (directed advertising).
