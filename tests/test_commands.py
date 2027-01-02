# Copyright 2026 Tony Meyer
# SPDX-License-Identifier: Apache-2.0

"""Built-in command behaviour against the in-memory fake transport."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest
from ops import pebble

from borescope.shell.commands.base import build_registry
from borescope.shell.context import ShellContext
from conftest import FakeTransport

if TYPE_CHECKING:
    from borescope.transport import Transport


@pytest.fixture
def registry():
    return build_registry()


def run(registry, ctx, name, *args, stdin=None):
    return registry[name].run(ctx, list(args), stdin)


# -- listing / reading -------------------------------------------------------
def test_ls(registry, ctx):
    result = run(registry, ctx, 'ls', '/etc')
    assert set(result.output.split('\n')) == {'hostname', 'passwd'}
    assert result.code == 0


def test_ls_long_format(registry, ctx):
    result = run(registry, ctx, 'ls', '-l', '/etc')
    assert 'hostname' in result.output
    assert result.output.startswith('-')  # file type char


def test_ls_missing_path_errors(registry, ctx):
    result = run(registry, ctx, 'ls', '/nope')
    assert result.code == 1
    assert 'ls:' in result.error


def test_ls_defangs_hostile_filename(registry, ctx, transport):
    transport.add_file('/etc/\x1b[2Jevil', 'x')
    result = run(registry, ctx, 'ls', '/etc')
    assert '\x1b' not in result.output
    assert '\\x1b[2Jevil' in result.output.split('\n')


def test_cat(registry, ctx):
    assert run(registry, ctx, 'cat', '/etc/hostname').output == 'borescope\n'


def test_cat_stdin_passthrough(registry, ctx):
    assert run(registry, ctx, 'cat', stdin='piped').output == 'piped'


def test_head(registry, ctx):
    out = run(registry, ctx, 'head', '-n', '2', '/var/log/app/error.log').output
    assert out == 'line1\nline2\n'


def test_tail(registry, ctx):
    out = run(registry, ctx, 'tail', '-n', '2', '/var/log/app/error.log').output
    assert out == 'ERROR boom\nline4\n'


def test_head_preserves_crlf_and_no_trailing_newline(registry, ctx, transport):
    transport.add_file('/crlf.txt', 'a\r\nb\r\nc')  # no trailing newline on last line
    assert run(registry, ctx, 'head', '-n', '2', '/crlf.txt').output == 'a\r\nb\r\n'
    # Taking the final, unterminated line keeps it unterminated.
    assert run(registry, ctx, 'tail', '-n', '1', '/crlf.txt').output == 'c'


def test_head_invalid_count_errors(registry, ctx):
    result = run(registry, ctx, 'head', '-n', 'abc', '/etc/hostname')
    assert result.code == 1
    assert 'invalid line count' in result.error


def test_tail_follow_delta_appends():
    from borescope.shell.commands.filesystem import Tail

    assert Tail._delta(3, b'abcdef') == ('def', 6)


def test_tail_follow_delta_no_change():
    from borescope.shell.commands.filesystem import Tail

    assert Tail._delta(6, b'abcdef') == ('', 6)


def test_tail_follow_delta_resets_on_truncation():
    from borescope.shell.commands.filesystem import Tail

    # File shrank (rotated/truncated): re-emit from the start, don't wait for it
    # to grow past the old offset.
    assert Tail._delta(10, b'new') == ('new', 3)


def test_grep_file(registry, ctx):
    result = run(registry, ctx, 'grep', 'ERROR', '/var/log/app/error.log')
    assert result.output == 'ERROR boom'
    assert result.code == 0


def test_grep_no_match_exit_1(registry, ctx):
    result = run(registry, ctx, 'grep', 'zzz', '/var/log/app/error.log')
    assert result.output == ''
    assert result.code == 1


def test_grep_stdin_with_line_numbers(registry, ctx):
    result = run(registry, ctx, 'grep', '-n', 'b', stdin='a\nb\nbb\n')
    assert result.output == '2:b\n3:bb'


def test_find_by_name(registry, ctx):
    result = run(registry, ctx, 'find', '/var', '-name', '*.log')
    assert result.output == '/var/log/app/error.log'


def test_find_by_type_dir(registry, ctx):
    result = run(registry, ctx, 'find', '/var', '-type', 'd')
    assert '/var/log' in result.output
    assert '/var/log/app' in result.output


def test_find_maxdepth_limits_descent(registry, ctx):
    result = run(registry, ctx, 'find', '/var', '-type', 'd', '-maxdepth', '1')
    lines = result.output.split('\n')
    assert '/var/log' in lines
    assert '/var/log/app' not in lines


def test_find_invalid_maxdepth_errors(registry, ctx):
    result = run(registry, ctx, 'find', '/var', '-maxdepth', 'deep')
    assert result.code == 1
    assert 'invalid -maxdepth' in result.error


def test_stat(registry, ctx):
    result = run(registry, ctx, 'stat', '/etc/hostname')
    assert 'File: /etc/hostname' in result.output


# -- write operations --------------------------------------------------------
def test_mkdir_touch_cp_mv_rm(registry, ctx, transport):
    assert run(registry, ctx, 'mkdir', '-p', '/work/sub').code == 0
    assert '/work/sub' in transport.dirs

    assert run(registry, ctx, 'touch', '/work/a.txt').code == 0
    assert '/work/a.txt' in transport.files

    assert run(registry, ctx, 'cp', '/etc/hostname', '/work/h.txt').code == 0
    assert transport.files['/work/h.txt'] == b'borescope\n'

    assert run(registry, ctx, 'mv', '/work/h.txt', '/work/sub/h2.txt').code == 0
    assert '/work/h.txt' not in transport.files
    assert transport.files['/work/sub/h2.txt'] == b'borescope\n'

    assert run(registry, ctx, 'rm', '-r', '/work').code == 0
    assert '/work' not in transport.dirs


@pytest.mark.parametrize('dst', ['/etc/hostname', '/etc', '/etc/../etc/hostname'])
@pytest.mark.parametrize('name', ['cp', 'mv'])
def test_cp_mv_onto_itself_is_refused(registry, ctx, transport, name, dst):
    result = run(registry, ctx, name, '/etc/hostname', dst)
    assert result.code == 1
    assert 'are the same file' in result.error
    assert transport.files['/etc/hostname'] == b'borescope\n'


class SymlinkedDirTransport(FakeTransport):
    """A filesystem where ``/alias`` is a symlink to ``/etc``, followed like Pebble does."""

    @staticmethod
    def _real(path):
        return '/etc' + path[len('/alias') :] if path.startswith('/alias') else path

    def list_files(self, path, **kwargs):
        return super().list_files(self._real(path), **kwargs)

    def pull(self, path, **kwargs):
        return super().pull(self._real(path), **kwargs)

    def push(self, path, source, **kwargs):
        super().push(self._real(path), source, **kwargs)


@pytest.mark.parametrize('dst', ['/alias', '/alias/f'])
def test_mv_onto_itself_through_symlinked_dir_keeps_file(registry, target, dst):
    transport = SymlinkedDirTransport()
    transport.add_file('/etc/f', 'precious')
    ctx = ShellContext(transport=cast('Transport', transport), target=target)
    result = run(registry, ctx, 'mv', '/etc/f', dst)
    assert result.code == 1
    assert 'are the same file' in result.error
    assert transport.files['/etc/f'] == b'precious'


def test_mv_replaces_same_named_file_with_different_content(registry, ctx, transport):
    # Same basename, size, mode and mtime: only the content tells them apart.
    transport.add_file('/a/f', 'new')
    transport.add_file('/b/f', 'old')
    assert run(registry, ctx, 'mv', '/a/f', '/b').code == 0
    assert transport.files['/b/f'] == b'new'
    assert '/a/f' not in transport.files


def test_mv_keeps_source_when_destination_cannot_be_checked(registry, ctx, transport, monkeypatch):
    real = transport.list_files

    def flaky(path, **kwargs):
        if path == '/var/log':
            raise TimeoutError('relay dropped')
        return real(path, **kwargs)

    monkeypatch.setattr(transport, 'list_files', flaky)
    result = run(registry, ctx, 'mv', '/etc/hostname', '/var/log')
    assert result.code == 1
    assert 'relay dropped' in result.error
    assert '/etc/hostname' in transport.files


def test_mv_preserves_mode_and_ownership(registry, ctx, transport):
    transport.add_file('/work/old', 'x')
    for dst in ('/work/new', '/work/old'):
        transport.add_file('/etc/secret', 'k')
        transport.attrs['/etc/secret'] = (0o600, 7, 8)
        assert run(registry, ctx, 'mv', '/etc/secret', dst).code == 0
        assert transport.attrs[dst] == (0o600, 7, 8)


def test_cp_new_file_takes_source_mode_only(registry, ctx, transport):
    transport.attrs['/etc/hostname'] = (0o750, 7, 8)
    assert run(registry, ctx, 'cp', '/etc/hostname', '/work').code == 0
    assert transport.attrs['/work'] == (0o750, 0, 0)


def test_cp_over_existing_file_keeps_its_mode_and_ownership(registry, ctx, transport):
    transport.add_file('/work/secret', 'old')
    transport.attrs['/work/secret'] = (0o600, 7, 8)
    assert run(registry, ctx, 'cp', '/etc/hostname', '/work/secret').code == 0
    assert transport.files['/work/secret'] == b'borescope\n'
    assert transport.attrs['/work/secret'] == (0o600, 7, 8)


def test_mv_warns_when_ownership_cannot_be_set(registry, ctx, transport, monkeypatch):
    transport.attrs['/etc/hostname'] = (0o600, 7, 8)
    real = transport.push

    def unprivileged(path, source, *, user_id=None, **kwargs):
        if user_id is not None:
            raise pebble.PathError('permission-denied', 'chown: operation not permitted')
        real(path, source, **{k: v for k, v in kwargs.items() if k != 'group_id'})

    monkeypatch.setattr(transport, 'push', unprivileged)
    result = run(registry, ctx, 'mv', '/etc/hostname', '/etc/moved')
    assert result.code == 0
    assert 'ownership not preserved' in result.error
    assert transport.attrs['/etc/moved'] == (0o600, 0, 0)
    assert '/etc/hostname' not in transport.files


def test_rm_missing_without_force_errors(registry, ctx):
    result = run(registry, ctx, 'rm', '/nope')
    assert result.code == 1


def test_rm_missing_with_force_ok(registry, ctx):
    result = run(registry, ctx, 'rm', '-f', '/nope')
    assert result.code == 0


# -- pull / push (cross the local filesystem) --------------------------------
def test_pull_writes_local_file(registry, ctx, tmp_path):
    dest = tmp_path / 'hostname'
    result = run(registry, ctx, 'pull', '/etc/hostname', str(dest))
    assert result.code == 0
    assert dest.read_bytes() == b'borescope\n'


def test_pull_missing_remote_errors(registry, ctx, tmp_path):
    result = run(registry, ctx, 'pull', '/nope', str(tmp_path / 'x'))
    assert result.code == 1
    assert 'pull:' in result.error


def test_push_reads_local_file(registry, ctx, transport, tmp_path):
    src = tmp_path / 'local.txt'
    src.write_bytes(b'hello\n')
    result = run(registry, ctx, 'push', str(src), '/work/pushed.txt')
    assert result.code == 0
    assert transport.files['/work/pushed.txt'] == b'hello\n'


# -- shell state -------------------------------------------------------------
def test_cd_changes_cwd(registry, ctx):
    run(registry, ctx, 'cd', '/var/log/app')
    assert ctx.cwd == '/var/log/app'
    assert run(registry, ctx, 'pwd').output == '/var/log/app'


def test_cd_into_file_errors(registry, ctx):
    result = run(registry, ctx, 'cd', '/etc/hostname')
    assert result.code == 1
    assert ctx.cwd == '/'


def test_cd_relative(registry, ctx):
    run(registry, ctx, 'cd', '/var')
    run(registry, ctx, 'cd', 'log/app')
    assert ctx.cwd == '/var/log/app'


def test_cd_into_symlink_succeeds(registry, ctx, transport):
    # A symlink may point at a directory; cd should not reject it outright.
    transport.add_symlink('/data', '/var/log/app')
    result = run(registry, ctx, 'cd', '/data')
    assert result.code == 0
    assert ctx.cwd == '/data'


def test_echo(registry, ctx):
    assert run(registry, ctx, 'echo', 'hello', 'world').output == 'hello world'


def test_exec_echo(registry, ctx):
    assert run(registry, ctx, 'exec', 'echo', 'hi').output == 'hi\n'


def test_service_action_past_tense_strings():
    # Naive "verb + 'ed'" produced "Stoped" (one p); each subclass now declares
    # its past-tense form explicitly. Lock that in.
    from borescope.shell.commands.pebble import Restart, Start, Stop

    assert Start.past == 'Started'
    assert Stop.past == 'Stopped'
    assert Restart.past == 'Restarted'


def test_clear_emits_nothing_when_not_a_tty(registry, ctx):
    # pytest captures stdout via a non-TTY pipe, so `clear` should produce
    # zero output rather than literal escape codes.
    result = run(registry, ctx, 'clear')
    assert result.output == ''
    assert result.code == 0


def test_clear_emits_nothing_when_no_color_set(registry, ctx, monkeypatch):
    monkeypatch.setenv('NO_COLOR', '1')
    assert run(registry, ctx, 'clear').output == ''


def test_tail_zero_prints_nothing(registry, ctx, transport):
    transport.add_file('/five.txt', '1\n2\n3\n4\n5\n')
    assert run(registry, ctx, 'tail', '-n', '0', '/five.txt').output == ''
    assert run(registry, ctx, 'tail', '-n', '0', stdin='1\n2\n').output == ''


def test_head_tail_split_on_newline_only(registry, ctx, transport):
    # \f, \v and lone \r are not line terminators in POSIX.
    transport.add_file('/odd.txt', 'a\fb\x0bc\rd\ne\nf\n')
    assert run(registry, ctx, 'head', '-n', '1', '/odd.txt').output == 'a\fb\x0bc\rd\n'
    assert run(registry, ctx, 'tail', '-n', '2', '/odd.txt').output == 'e\nf\n'


def test_grep_line_numbers_count_newlines_only(registry, ctx):
    out = run(registry, ctx, 'grep', '-n', 'target', stdin='a\fb\ntarget\n').output
    assert out == '2:target'
