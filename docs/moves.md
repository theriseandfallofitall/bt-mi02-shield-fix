# Moves log

Every file or folder that moved or was renamed in this repo, newest first. It is for anything outside
this repo that names one of its paths: other repos, servers, synced folders, memory files and other
LLM sessions. To fix your side: find the old path in the table, replace it with the new one, and
check the "What else changes" column.

Rules (`CLAUDE.md`, Repo layout): a move gets its rows here in the same commit, with every mention
inside this repo already updated. Old paths in `docs/archive/` stay as written: that is history.

## 2026-12-11: working folder turned into this repo

| Old path | New path | What else changes |
|---|---|---|
| fw_backup.bin | `firmware/original-dump.bin` | |
| fw_patched3.bin | `firmware/shield-fix.bin` | Built by `tools/patch/build_shield_patch.py` |
| fw_patched.bin, fw_patched2.bin, firmware.bin | (deleted) | Failed intermediate patches and an empty 2 KB read |
| firmware_analysis.md | `docs/firmware-analysis.md`, `docs/shield-pairing-fix.md` | Split in two |
| README_UART.txt | `docs/uart-wrapper.md` | |
| rdwr_phy62x2.py, uart_phy62x2.py, THB2-LICENSE.txt | `tools/uart/` | |
| dump_phy6252.py | `tools/uart/dump_phy6252.py` | Rewritten on `tools/uart/phy6252_boot.py` |
| flash_sectors_phy6252.py | `tools/uart/flash_sectors_phy6252.py` | Same |
