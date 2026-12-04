"""Native process birth/ownership facts, no provider or pane input. Blastworks.ai; MIT.

Uses existing OS interfaces only: Linux procfs, macOS libproc's public
proc_bsdinfo ABI, and Windows Toolhelp/GetProcessTimes/token APIs.
No third-party module or OS header implementation is bundled.
"""
import ctypes
import errno
import os
from pathlib import Path
import struct
import sys


class ProcessEnded(ValueError):
    """The requested PID no longer names the same live process."""
    terminal = True


def _darwin_bsd_info(pid):
    # Public libproc ABI, PROC_PIDTBSDINFO, from XNU bsd/sys/proc_info.h.
    lib = ctypes.CDLL('/usr/lib/libproc.dylib', use_errno=True)
    lib.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
    lib.proc_pidinfo.restype = ctypes.c_int
    buffer = ctypes.create_string_buffer(136)
    if lib.proc_pidinfo(pid, 3, 0, buffer, len(buffer)) != len(buffer):
        error = ctypes.get_errno()
        if error == errno.ESRCH:
            raise ProcessEnded('process has ended')
        raise OSError(error or errno.EIO, 'cannot read native process identity')
    return lib, buffer.raw


def process(pid):
    pid = int(pid)
    if pid <= 0:
        raise ValueError('invalid process id')
    if sys.platform.startswith('linux'):
        folder = Path('/proc') / str(pid)
        try:
            text = (folder/'stat').read_text()
        except FileNotFoundError:
            raise ProcessEnded('process has ended') from None
        rest = text[text.rfind(')')+2:].split()
        if rest[0] == 'Z':
            raise ProcessEnded('process has ended')
        try:
            uid = folder.stat().st_uid
        except FileNotFoundError:
            raise ProcessEnded('process has ended') from None
        boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        return {'pid': pid, 'ppid': int(rest[1]), 'owner': str(uid),
                'birth': 'linux:'+boot+':'+rest[19], 'name': text[text.find('(')+1:text.rfind(')')]}
    if sys.platform == 'darwin':
        _, record = _darwin_bsd_info(pid)
        fields = struct.unpack_from('=12I', record)
        if fields[3] != pid or fields[1] == 5:
            raise ProcessEnded('process has ended or changed')
        sec, usec = struct.unpack_from('=QQ', record, 120)
        return {'pid': pid, 'ppid': fields[4], 'owner': str(fields[5]),
                'birth': 'darwin:'+str(sec)+':'+str(usec),
                'name': record[48:64].split(b'\0', 1)[0].decode('utf-8', 'replace')}
    if os.name == 'nt':
        return _windows_process(pid)
    raise ValueError('native process identity is unsupported on this OS')


def _windows_snapshot_parent(kernel, entry_type, pid):
    kernel.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(entry_type)]
    kernel.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(entry_type)]
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    parent = None
    complete = False
    enumeration_error = None
    try:
        entry = entry_type(); entry.size = ctypes.sizeof(entry)
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        if not more:
            error = ctypes.get_last_error()
            if error == 18: complete = True
            else: enumeration_error = error
        while more:
            if entry.pid == pid:
                parent = entry.parent
                break
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
            if not more:
                error = ctypes.get_last_error()
                if error == 18: complete = True
                else: enumeration_error = error
    finally:
        kernel.CloseHandle(snapshot)
    return parent, complete, enumeration_error


def _windows_open_error(parent, complete, enumeration_error, open_error):
    if enumeration_error is not None:
        raise ctypes.WinError(enumeration_error)
    if open_error == 87 and (parent is not None or complete):
        raise ProcessEnded('process has ended')
    if open_error is not None:
        raise ctypes.WinError(open_error)
    raise OSError('native process is present but its parent snapshot is inaccessible')


def _windows_image(kernel, handle):
    from ctypes import wintypes as w

    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    image = ctypes.create_unicode_buffer(32768)
    length = w.DWORD(len(image))
    if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(length)):
        raise ctypes.WinError(ctypes.get_last_error())
    return Path(image.value)


def _windows_process(pid):
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.GetProcessTimes.argtypes = [w.HANDLE]+[ctypes.POINTER(w.FILETIME)]*4
    advapi.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    advapi.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.LPWSTR)]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    class Entry(ctypes.Structure):
        _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD),
                    ('heap', ctypes.c_size_t), ('module', w.DWORD), ('threads', w.DWORD),
                    ('parent', w.DWORD), ('priority', w.LONG), ('flags', w.DWORD), ('exe', w.WCHAR*260)]
    parent, complete, enumeration_error = _windows_snapshot_parent(kernel, Entry, pid)
    handle = kernel.OpenProcess(0x1000, False, pid)
    error = ctypes.get_last_error() if not handle else None
    if not handle:
        _windows_open_error(parent, complete, enumeration_error, error)
    token = w.HANDLE()
    try:
        times = [w.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            raise ctypes.WinError(ctypes.get_last_error())
        # An exited process can remain open while Toolhelp no longer lists it.
        # Its handle-bound exit time is definitive; missing parent data is not.
        if times[1].dwLowDateTime or times[1].dwHighDateTime:
            raise ProcessEnded('process has ended')
        if enumeration_error is not None or parent is None:
            _windows_open_error(parent, complete, enumeration_error, None)
        image = _windows_image(kernel, handle)
        if not advapi.OpenProcessToken(handle, 8, ctypes.byref(token)):
            raise ctypes.WinError(ctypes.get_last_error())
        needed = w.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))
        data = ctypes.create_string_buffer(needed.value)
        if not advapi.GetTokenInformation(token, 1, data, needed, ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        sid = ctypes.cast(data, ctypes.POINTER(ctypes.c_void_p))[0]
        result = w.LPWSTR()
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(result)):
            raise ctypes.WinError(ctypes.get_last_error())
        try: owner = result.value
        finally: kernel.LocalFree(ctypes.cast(result, ctypes.c_void_p))
        born = times[0].dwLowDateTime | (times[0].dwHighDateTime << 32)
        return {'pid': pid, 'ppid': parent, 'owner': owner, 'birth': 'windows:'+str(born), 'name': image.name}
    finally:
        if token: kernel.CloseHandle(token)
        kernel.CloseHandle(handle)


class NotSupportedOS(Exception):
    """The process-tree walk exists on Linux only."""


class TreeLimitExceeded(ValueError):
    """The descendant tree is larger or deeper than the walk's bounds."""


MAX_TREE_PROCESSES = 512
MAX_TREE_DEPTH = 64
_CMDLINE_LIMIT = 64 * 1024


def _parse_stat(text):
    """Parse a /proc/<pid>/stat line; comm may hold spaces and ')'."""
    left, right = text.find('('), text.rfind(')')
    if left < 0 or right < left:
        raise ValueError('unparseable process status line')
    rest = text[right+2:].split()
    if len(rest) < 20:
        raise ValueError('unparseable process status line')
    return {'comm': text[left+1:right], 'state': rest[0], 'ppid': int(rest[1]),
            'pgrp': int(rest[2]), 'tty_nr': int(rest[4]), 'tpgid': int(rest[5]),
            'start_ticks': int(rest[19])}


def _read_stat(pid):
    try:
        return _parse_stat((Path('/proc') / str(pid) / 'stat').read_text())
    except (FileNotFoundError, ProcessLookupError):
        raise ProcessEnded('process has ended') from None


def _read_argv(pid):
    try:
        with (Path('/proc') / str(pid) / 'cmdline').open('rb') as stream:
            raw = stream.read(_CMDLINE_LIMIT + 1)
    except OSError:
        return []
    parts = raw.split(b'\0')
    if len(raw) > _CMDLINE_LIMIT:
        parts = parts[:-1]  # the last word was cut by the read bound
    while parts and parts[-1] == b'':
        parts.pop()
    return [os.fsdecode(part) for part in parts]


def _children(pid):
    found = set()
    try:
        tasks = list((Path('/proc') / str(pid) / 'task').iterdir())
    except (FileNotFoundError, ProcessLookupError):
        raise ProcessEnded('process has ended') from None
    for task in tasks:
        try:
            text = (task / 'children').read_text()
        except (FileNotFoundError, ProcessLookupError):
            continue  # the thread ended between listing and reading
        found.update(int(word) for word in text.split())
    return sorted(found)


def _tree_record(pid, depth):
    """One birth-checked process record; ProcessEnded when it is gone or reused."""
    base = process(pid)
    status = _read_stat(pid)
    if 'linux:' + base['birth'].split(':', 2)[1] + ':' + str(status['start_ticks']) != base['birth']:
        raise ProcessEnded('process id was reused during the walk')
    argv = _read_argv(pid)
    after = _read_stat(pid)  # the argv must belong to the process just checked
    if after['start_ticks'] != status['start_ticks'] or after['state'] == 'Z':
        raise ProcessEnded('process ended during the walk')
    return {'pid': pid, 'ppid': status['ppid'], 'owner': base['owner'], 'birth': base['birth'],
            'comm': status['comm'], 'argv': argv, 'start_ticks': status['start_ticks'],
            'pgrp': status['pgrp'], 'tpgid': status['tpgid'], 'tty_nr': status['tty_nr'],
            'parent_chain_depth': depth}


def descendants(pid, max_processes=MAX_TREE_PROCESSES, max_depth=MAX_TREE_DEPTH):
    """Return pid and every descendant as process records, parents before children.

    Linux only (/proc/<pid>/task/*/children). The root comes first with
    parent_chain_depth 0; each child carries its parent's pid as ppid and
    depth+1. A descendant that ends or is reused mid-walk is skipped with its
    subtree; the root ending raises ProcessEnded. A tree beyond the bounds
    raises TreeLimitExceeded instead of returning a partial walk.
    """
    if not sys.platform.startswith('linux'):
        raise NotSupportedOS('the process-tree walk is available on Linux only')
    pid = int(pid)
    if pid <= 0:
        raise ValueError('invalid process id')
    records = [_tree_record(pid, 0)]
    seen = {pid}
    index = 0
    while index < len(records):
        parent = records[index]
        index += 1
        try:
            children = _children(parent['pid'])
        except ProcessEnded:
            continue
        for child in children:
            if child in seen:
                continue
            if parent['parent_chain_depth'] + 1 > max_depth:
                raise TreeLimitExceeded('process tree is deeper than the walk allows')
            if len(records) >= max_processes:
                raise TreeLimitExceeded('process tree is larger than the walk allows')
            try:
                record = _tree_record(child, parent['parent_chain_depth'] + 1)
            except ProcessEnded:
                continue
            if record['ppid'] != parent['pid']:
                continue  # reparented or reused since the children list was read
            seen.add(child)
            records.append(record)
    return records
