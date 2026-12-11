# CLAUDE.md

Tools and documentation for a PHY6252 BLE voice remote, model BT-MI02 (PCB DF-5338B): UART flash backup/write through the
ROM bootloader without TM/RESET, firmware analysis, and a patch that makes NVIDIA Shield list it.

## Commands

- Fix a remote: `python tools/patch/fix_remote.py all COM3`
- Rebuild the patched image: `python tools/patch/build_shield_patch.py firmware/original-dump.bin out.bin`
- Test the hook (needs unicorn): `python tools/patch/test_hook_emulated.py firmware/shield-fix.bin`
- Layout check: `python .githooks/layout_check.py`

Never write to the chip without a backup or the known-firmware check (`fix_remote.py` does both).
Firmware offsets and facts live in `docs/firmware-analysis.md`; keep it the single source.

## Repo layout (keep it organised)

Checked by `.githooks/layout_check.py` (settings in `.layout.json`), run by `.githooks/pre-commit` on
every commit (turn on once per clone: `git config core.hooksPath .githooks`). A failure is fixed by
moving or documenting the file, never by loosening the check or committing with `--no-verify`
without the owner's say-so.

- **Root** holds only the files in `.layout.json` `rootFiles`. Everything else goes in a folder.
- **Folders:** each has one job, written in README, Repo map. A new top-level folder only when none
  fits, added to the map in the same commit.
- **Docs:** `README.md` stays a short overview, a Repo map and a Docs index; detail goes in `docs/`,
  one doc per area, each with a row in README, Docs. Rule docs UPPER-CASE, the rest lower-case kebab.
  Research in docs/research/, finished trackers and task lists in docs/archive/. Write about a
  topic in the doc that owns it; link, do not repeat.
- **Open work** lives in one tracker (`TODO.md` or the issue tracker); a one-off task list is
  archived when done.
- **Scripts and tests:** scripts in their group folder (`tools/uart`, `tools/patch`, `tools/ble`,
  `tools/re`), never loose; each named in the code map `docs/tools.md`. Tests named and placed as `.layout.json` `tests`
  says, every one run by the test command; helpers and fixtures in their subfolders.
- **Firmware images** live in `firmware/` only: the original dump and the published fix. Users' own
  dumps go to `backups/` (git-ignored).
- **Generated output and scratch** never go in git; add them to `.gitignore`. Temp files go outside
  the repo.
- **Moving things:** allowed when it makes the layout clearer. In the same commit: update every
  mention (`git grep` the old path; the check fails on a backticked path that no longer exists) and
  add old → new rows to `docs/moves.md`, with what else changes outside the repo. Other repos,
  servers and LLM sessions use that log to fix their paths. A path in another repo is written with
  its repo name (`other-repo/docs/...`).
- **Keep stable across moves:** anything that is an id or a URL rather than just a file (public
  URLs, API paths, ids stored in data, package or module names other code imports, deploy entry
  points). Move the file, keep the id or URL, or add a redirect and a `docs/moves.md` row.
