# Changelog

All notable changes to borescope are documented here.

The format is loosely based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `version` built-in: reports the version of the Pebble daemon the session
  is connected to, and borescope's own version, on labelled rows. Inside
  the shell a bare `version` reads as "which Pebble am I talking to?", so the
  Pebble row comes first; `borescope --version` outside the shell is
  unchanged. Over the Juju relay a third row reports the `pebble` binary
  being driven (the charm container's client, which can be older than the
  workload's daemon and is what shimmer's compatibility floor applies to);
  `--socket` / `--here` have no client to report. See
  [#120](https://github.com/tonyandrewmeyer/borescope/issues/120).

- `ps` built-in: a POSIX (XCU) `ps` implemented entirely over `/proc` via
  the Pebble files API, so it works in distroless rocks that ship neither a
  shell nor a `ps` binary. Supports `-e`/`-A`, `-a`, `-d`, `-f`, `-l`,
  `-o format` (POSIX field names, custom headers), and the `-p`/`-t`/`-u`/
  `-U`/`-g`/`-G` selectors. One deliberate divergence: with no selection
  options it lists every process (POSIX's default matches the invoker's
  euid and terminal, but borescope has no invoker inside the container);
  see `tests/spread/ps-default-selection-divergence`. Reads are lazy —
  each column/selector declares the `/proc` files it needs — so over the
  `juju ssh` relay (one round-trip per files-API call) the default listing
  costs one read per process, not three.

- `$?` special parameter (POSIX XCU 2.5.2): expands to the exit status of
  the previous command — or, for a pipe, its last stage — unquoted, in
  double quotes, or as `${?}`. With no `&&`/`||` in the v1 grammar, this is
  the only way to see a built-in's status from inside the shell.

### Fixed

- `mv` no longer deletes a file that is moved onto itself (`mv f f`, `mv f .`,
  or through a symlinked directory such as `/bin` and `/usr/bin`). Pebble has no
  rename, so `mv` copies and then removes the source, which was the only copy.
  `mv` and `cp` now report that the operands are the same file and exit 1.
- `mv` keeps the file's mode and ownership, and `cp` follows POSIX: a new file
  takes the source's mode, and an existing one keeps its own mode and owner.
  Previously both reset the destination's mode to a default (0644 over
  `--socket` / `--here`), which made private files world-readable and
  executables non-executable.
- `exit` with no operand now exits with the status of the last command
  executed (POSIX XCU `exit`), instead of always 0.
- `exit` in a script piped on stdin now stops the script: previously the
  remaining lines still ran and borescope exited with the status of the
  last line, discarding the `exit` code.
- `tail -n 0` printed the whole input instead of nothing.
- `head`, `tail` and `grep` split lines on `\r`, form feed, vertical tab and
  Unicode separators as well as newline, miscounting lines (and `grep -n`
  numbers); a line is now terminated by `\n` only, as in POSIX.

### Changed

- The documented Pebble floor for the `--via ssh` / `--via exec` transports
  moves from 1.31 to 1.32: `pebble version` only grew a `--format` flag in
  1.32, and borescope's start-up sanity check needs it. The spread suite's
  `PEBBLE_VERSION` pin moves to `v1.32.1` to match (that is also what the
  `pebble` snap's `latest/stable` now ships). `--socket` / `--here` talk to
  Pebble's HTTP API and are unaffected.

### Fixed

- Shell comments: an unquoted `#` at the start of a word now begins a comment
  to the end of the line (POSIX XCU 2.3), instead of being run as the command
  `#` (`command not found: #`). `#` inside a word or quotes stays literal.

- `push`, `pull`, `cp`, and `mv` over the default `juju ssh` relay
  (`JujuSshRunner`) no longer silently corrupt file contents. The runner
  stages transferred bytes with a `sh -c 'echo <b64> | base64 -d > path'`
  command, but built its argv without the same shell-quoting `wrap()`
  applies to every other command — and juju's k8s ssh re-joins the whole
  argv tail with spaces and re-parses it as one shell command, so the
  pipeline's own spaces/`|`/`>` were split apart by that outer re-parse
  before ever reaching the inner `sh -c`. In practice every `push` landed
  an empty file (`echo`'s `-c` argument was consumed as the command name,
  not its text), and `cp`/`mv` between remote paths (pull-then-push) were
  affected the same way. The quoting `wrap()` already applied for ordinary
  commands is now shared with the file-transfer helpers via a
  `_quote_tail()` hook. Pinned end-to-end by
  `tests/spread/file-transfer-over-juju-relay`, which drives real
  `push`/`pull`/`cp` over both relays against a `juju` stub that reproduces
  the k8s ssh join-and-reparse.
- When the reader of borescope's piped output exits early
  (`borescope … --command 'cat big' | head`), borescope now dies the way
  a SIGPIPE'd tool does — exit status 141, nothing on stderr — instead of
  spilling a `BrokenPipeError` traceback. See
  [#87](https://github.com/tonyandrewmeyer/borescope/issues/87).
- `notice <id>` renders the notice's data payload as indented YAML instead
  of a Python dict repr. The Data row interpolated the dict straight into
  an f-string, so `dict.__repr__` leaked into the output
  (`Data:        {'k': 'v'}`). It now matches `plan`'s YAML rendering, and
  `pebble notice`'s quoting. See
  [#37](https://github.com/tonyandrewmeyer/borescope/issues/37).
- `logs` and `--snapshot` no longer require a `pebble` binary on the host
  when running against a directly-reachable socket (`--socket`, `--here`).
  `ops.pebble.Client` has no log API, so these used to shell out to a real
  Pebble client, and `--socket` failed with
  `logs: [Errno 2] No such file or directory: 'pebble'` if none was
  installed. borescope now reads Pebble's `/v1/logs` endpoint over the
  socket itself, rendering entries identically to the Pebble CLI. See
  [#75](https://github.com/tonyandrewmeyer/borescope/issues/75).

## [1.0.2] — 2026-06-05

Snap release. Replaces 1.0.1, which was withdrawn from the store review
queue.

### Changed

- Snap now uses the auto-connecting `juju-client-observe` plug instead
  of a `personal-files` plug for ``$HOME/.local/share/juju``. The
  `personal-files` interface triggers manual store review on every
  revision until an auto-connect declaration is granted; falling back
  to `juju-client-observe` keeps releases ungated. The trade-off is
  read-only host access — to give the bundled juju a writable JUJU_DATA
  (it refreshes cookies/macaroons on the fly), borescope now copies
  the host directory into `$SNAP_USER_COMMON/juju` at startup and
  points `JUJU_DATA` at the copy. See
  [#31](https://github.com/tonyandrewmeyer/borescope/issues/31)
  for the plan to request the auto-connect declaration and drop the
  staging.

### Added

- `borescope.snap` module with `stage_juju_data()`, the startup hook
  that copies host JUJU_DATA into the snap's writable home.

### Limitations introduced by the staging

- `juju login` / `juju switch` done *inside* a borescope session do
  not propagate back to the host. Run them with the host's juju.
- Macaroon refreshes inside borescope are session-local; if a macaroon
  expires on the host, refresh it there.

## [1.0.1] — 2026-06-05

Snap-only release. PyPI and Snap Store contents are otherwise identical
to 1.0.0.

### Fixed

- **Snap was broken on every invocation in 1.0.0.** `bin/borescope`'s
  `#!/usr/bin/env python3.12` shebang resolved against the snap's PATH
  (`$SNAP/usr/sbin:$SNAP/usr/bin:...`) and picked the bare stage-package
  interpreter at `$SNAP/usr/bin/python3.12` instead of the venv'd one at
  `$SNAP/bin/python3.12`; the wrong interpreter never saw `pyvenv.cfg`
  and so couldn't find the `borescope` module. Fixed by prepending
  `$SNAP/bin` to the app's `PATH` so the venv interpreter wins.
- **Snap couldn't talk to Juju.** Under strict confinement, snap-to-snap
  exec of `/snap/bin/juju` is blocked, and the snap's mount namespace
  hides any non-snap juju binary on the host. Bundled Juju 4 inside the
  snap via `stage-snaps: [juju/4/stable]` (same pattern as
  [jhack](https://github.com/canonical/jhack)) so the relay transport
  execs an in-snap juju. Juju 4 clients talk to both 3.x and 4.x
  controllers, so this is forward- and backward-compatible.

### Added

- `network` and `network-bind` plugs (the bundled juju's k8s API proxy
  binds a local ephemeral port).
- `dot-local-share-juju` `personal-files` plug for write access to
  `$HOME/.local/share/juju` (JUJU_DATA). Needs a manual
  `sudo snap connect borescope:dot-local-share-juju` after install.
- Snap metadata fields previously only present on the store side:
  `title`, `contact`, `license`, `issues`, `source-code`, `website`.

### Removed

- `juju-client-observe` plug, superseded by `dot-local-share-juju` (the
  bundled juju needs write access to JUJU_DATA, not just read).

## [1.0.0] — 2026-06-05

First stable release. The public API surface (the `Transport` protocol,
`open_transport()`, `Shell`, `ShellContext`, and the CLI) is committed to
semantic-versioning compatibility from this release on; breaking changes
will require a 2.0.

### Added

- Initial Pebble-version compatibility reference under
  [`docs/src/reference-pebble.md`](docs/src/reference-pebble.md): the
  ssh/exec (shimmer) transports require Pebble ≥ 1.31; the direct socket
  path likely works against older Pebbles but is currently only tested
  against 1.31.0.

### Changed

- Bumped the `pebble-shimmer` floor to `>=1.0.0` (was `>=1.0.0b3`).
- PyPI classifier bumped to `Development Status :: 5 - Production/Stable`.
- Snap grade bumped to `stable`.
- Dropped the snap's `personal-files` plug. Shell history now lives in the
  snap-private `$HOME` (`~/snap/borescope/current/.local/state/borescope/`)
  rather than the real `~/.local/state/borescope/`. The trade-off is that
  history is per-installation: uninstalling the snap discards it, and snap
  vs pipx installs do not share a history file. In return, snap revisions
  no longer require Snap Store manual review.

## [0.1.0b2] — 2026-05-31

- First strict-confinement snap (`personal-files` for per-target shell
  history under `$HOME/.local/state/borescope`).

## [0.1.0b1] — 2026-05-31

- File transfer (`push`/`pull`) wired through the CLI relay.

## [0.1.0.dev1] — 2026-05-30

- Early development build.

## [0.1.0.dev0] — 2026-05-30

- Initial development build.
