# Agent Note: Sync the SukiSU Nova Manager instead of the Ultra dropdown

Status: implemented

## Problem

Upstream renamed SukiSU Ultra to SukiSU Nova on 2026-11-15. The old
`SukiSU-Ultra/SukiSU-Ultra` API path now redirects to `SukiSU-Nova/SukiSU-Nova`,
whose latest stable release is Nova v3.0.0 / 35000. The daily
[Ultra dropdown sync](2026-10-16-sukisu-version-dropdown.md) correctly refused to
write a Nova versionCode into the archived Ultra lane, so every scheduled run
failed (first seen in run 50464017052 on 2026-12-19).

## Decision

`sync-sukisu-versions.yml` now tracks Nova. The script reads the latest stable
Nova release, requires an `arm64-v8a` Manager APK and one versionCode across
ABIs, and checks the Manager tag's `uapi/supercall.h` and `uapi/extension.h`
against `kernel/include/uapi/` at the pinned `SUKISU_SETUP_REF`. Both
`sukisu_ref` defaults must equal that pin. On a match it rewrites only the
`NOVA_MANAGER_TAG` / `NOVA_MANAGER_VERSION` env lines in
`Build_SukiSU_Nova.yml` and pushes when they changed. A UAPI mismatch or a
missing version-spoof extension fails the run and leaves the workflow alone.

Nova's Manager does not gate on KSU_VERSION, so there is no version choice to
publish. The kernel source pin is never bumped automatically: the selinux-hide
verified pair and SUSFS pairing need a full CI link first. When the upstream
`builtin` branch moves past the pin, the run adds a notice and a summary line.

The Nova build summary now states the paired Manager, or that a custom or
unknown SukiSU commit was not checked. The Ultra dropdown stays frozen at
41150 and its description says so. `release_version()` is kept unchanged for
`verify_sukisu_uapi.py`'s archived Ultra lookups.

## Alternatives considered

- Disabling the sync removes the alert when a new Nova Manager changes UAPI.
- Auto-bumping `sukisu_ref` to the `builtin` head skips the verified-pair
  build that every pin so far has required.

## Consequences

`SUKISU_VERSION_SYNC_TOKEN` still needs Contents and Workflows write access,
because the bot edits a workflow file. A new Nova Manager with the same UAPI
produces one automatic commit; an incompatible one turns the run red until
the pins are updated.

## Verification

All 48 script tests pass locally, including the new Nova parsing, pin,
contract, write-back, and main-path cases. A live `--check` against the real
API reports v3.0.0 / 35000, UAPI 6 = 6, extension API 2 = 2, and `builtin`
equal to the pin. A live write on a copy with v2.9.9 restores v3.0.0 / 35000
and matches the committed file. actionlint passes; yamllint passes on LF
copies with only pre-existing blank-line warnings. The summary block passes
`bash -n` and prints the right text for the pinned, missing, and custom
commit cases. No kernel build was dispatched.
