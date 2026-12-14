# Keeping up with ADB Central and Shell Central

NikShBridge contains the engines, pages and tests of [ADB Central](https://github.com/nvnkennedy/adbcentral) and
[Shell Central](https://github.com/nvnkennedy/shellcentral). As long as these two get releases of their own, GitHub takes the changes over
(`.github/workflows/upstream.yml`): plain scripts, every day.

1. **See it.** `tools/upstream_job.py` asks GitHub for the newest release of either tool (`tools/upstream_watch.py` lists what is open, for a person).
2. **Take it over.** `tools/takeover.py update` merges each changed file into the same file here: the old tool's version then, its version now, and
   ours. The map in `docs/upstream.json` says where a file lives here; the first pattern that fits counts, `null` means NikShBridge has its own.
3. **Test it** in the same run on Windows, Linux and macOS.
4. **Everything went in and is green:** it goes into main. Publishing a release stays a person's decision.
5. **Something does not fit, or is red:** main stays as it is, and one issue says which files and which tests.

## What this asks of the code

- The engines (`nikshbridge/adb/*.py`, `nikshbridge/ssh/engine/`) are the old tools' files with their names and inner structure. What NikShBridge
  needs differently goes around them, not into them.
- Pages and window files may be changed; what does not fit there any more is the issue's business.
- ADB Central's device tab (`gui/device_tab.py`) has its place in `nikshbridge/adb/gui/device.py`, the same functions in the same order without
  its terminals and its own split view; a change there is carried over by hand. What ties the pages to NikShBridge is listed at the top of
  `nikshbridge/adb/gui/__init__.py`.
- The old tools' tests (`tests/adbcentral`, `tests/shellcentral`) stay as they are. They say `adbcentral` and `shellcentral`; an alias
  (`tests/alias.py`) answers with the module's place here. `not_here.txt` beside them names the tests that cannot hold, with the reason.
- New files of the old tools come in by their folder's pattern in the map.

## Rules of the job

- Its commits carry the maintainer's name and private GitHub address.
- It gets only the rights it needs, and its actions are pinned to a commit. No text from an issue, a title or a release is run as a command.
- GitHub turns timed jobs off in a repository without activity for 60 days; the job says so in its issue in time.
- It ends when the two old packages are thin ones around NikShBridge: then there is one code.
