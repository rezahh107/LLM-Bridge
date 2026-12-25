"""Handle-bound filesystem primitives for durable Candidate state.

This module deliberately exposes create-only publication and no automatic
cleanup primitive.  An ambiguous identity or incomplete publication is kept
for recovery review rather than being removed by guessing from a pathname.
"""
from __future__ import annotations

import ctypes
import errno
import functools
import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
import uuid
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable


class FilesystemError(RuntimeError):
    """Base class for fail-closed filesystem errors."""


class FilesystemCapabilityError(FilesystemError):
    """A required native filesystem primitive is unavailable."""


class FilesystemIdentityError(FilesystemError):
    """The open object cannot be tied to the recorded filesystem identity."""


class FilesystemConflict(FilesystemError):
    """A create-only or no-replace operation found an existing object."""


class FilesystemIntegrityError(FilesystemError):
    """A filesystem object is linked, redirected, special, or otherwise invalid."""


class IncompletePublication(FilesystemError):
    """A publication stopped before durable verification; its artifacts are preserved."""


class StorageDurability(Enum):
    """Storage a caller accepts for Candidate state."""

    DURABLE = "durable"
    # Explicit opt-in for tests; its results are never durability evidence.
    VOLATILE_TEST_ONLY = "volatile-test-only"


# overlayfs is absent on purpose: fstatfs cannot show whether its upper layer is
# itself volatile, so persistence there cannot be proven.
DURABLE_FILESYSTEMS = frozenset({"ext4", "xfs", "btrfs", "NTFS"})


@dataclass(frozen=True)
class FileIdentity:
    platform: str
    volume_id: str
    file_id: str
    generation: str
    kind: str
    size: int
    change_time_ns: int

    def same_object(self, other: "FileIdentity") -> bool:
        return (
            isinstance(other, FileIdentity)
            and self.platform == other.platform
            and self.volume_id == other.volume_id
            and self.file_id == other.file_id
            and self.generation == other.generation
            and self.kind == other.kind
        )

    def same_durable_object(self, other: "FileIdentity") -> bool:
        """Compare a recorded identity with a live one, also after a restart.

        A Linux mount ID is valid only until the filesystem is mounted again, so
        durable evidence binds the device, inode and birth time instead. Live
        handle comparisons keep using the stricter same_object().
        """
        def volume(identity: "FileIdentity") -> str:
            parts = identity.volume_id.split(":")
            return ":".join(parts[:2]) if identity.platform == "linux" and len(parts) == 3 else identity.volume_id

        return (
            self.platform == other.platform and self.kind == other.kind
            and volume(self) == volume(other) and self.file_id == other.file_id
            and self.generation == other.generation
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "platform": self.platform,
            "volume_id": self.volume_id,
            "file_id": self.file_id,
            "generation": self.generation,
            "kind": self.kind,
            "size": self.size,
            "change_time_ns": self.change_time_ns,
        }

    @classmethod
    def from_dict(cls, value: object) -> "FileIdentity":
        required = {
            "platform", "volume_id", "file_id", "generation",
            "kind", "size", "change_time_ns",
        }
        if not isinstance(value, dict) or set(value) != required:
            raise FilesystemIdentityError("Malformed serialized file identity.")
        if any(not isinstance(value[key], str) or not value[key] for key in
               ("platform", "volume_id", "file_id", "generation", "kind")):
            raise FilesystemIdentityError("File identity fields must be non-empty strings.")
        if type(value["size"]) is not int or value["size"] < 0:
            raise FilesystemIdentityError("Invalid file identity size.")
        if type(value["change_time_ns"]) is not int or value["change_time_ns"] < 0:
            raise FilesystemIdentityError("Invalid file identity change time.")
        file_id = value["file_id"]
        generation = value["generation"]
        # Older Windows records used the full FILE_ID_128 as file_id and
        # CreationTime as generation. Normalize them to the NTFS file
        # reference so persisted Candidate identities remain comparable.
        if value["platform"] == "windows" and len(file_id) == 32:
            try:
                raw_file_id = bytes.fromhex(file_id)
            except ValueError as error:
                raise FilesystemIdentityError("Invalid legacy Windows NTFS file identifier.") from error
            file_id, generation = _ntfs_file_identity_parts(raw_file_id)
        return cls(
            platform=value["platform"], volume_id=value["volume_id"],
            file_id=file_id, generation=generation,
            kind=value["kind"], size=value["size"],
            change_time_ns=value["change_time_ns"],
        )


def _ntfs_file_identity_parts(raw_file_id: bytes) -> tuple[str, str]:
    """Return the MFT entry index and full NTFS file-reference token."""
    if len(raw_file_id) != 16:
        raise FilesystemIdentityError("NTFS requires a 128-bit file identifier.")
    file_reference = int.from_bytes(raw_file_id, "little")
    # MS-FSA defines NTFS FileId128 as a 48-bit MFT index, a 16-bit
    # sequence number, and 64 reserved high bits that must be zero.
    if file_reference == 0 or file_reference >> 64:
        raise FilesystemIdentityError("NTFS returned an invalid 128-bit file reference.")
    mft_index = file_reference & ((1 << 48) - 1)
    generation = file_reference & ((1 << 64) - 1)
    return f"{mft_index:012x}", f"{generation:016x}"


def validate_component(name: str) -> str:
    """Validate one ordinary path component; never accept a path fragment."""
    if not isinstance(name, str) or not name or name in {".", ".."}:
        raise FilesystemIntegrityError("A single non-empty path component is required.")
    if any(ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF for ch in name):
        raise FilesystemIntegrityError("Control characters and surrogate code points are unsupported.")
    if "/" in name or "\\" in name or "\x00" in name or ":" in name:
        raise FilesystemIntegrityError("Path separators, NUL, and alternate data stream syntax are forbidden.")
    if unicodedata.normalize("NFC", name) != name:
        raise FilesystemIntegrityError("Non-canonical Unicode path component.")
    if name.endswith((" ", ".")):
        raise FilesystemIntegrityError("Trailing spaces and dots are unsupported.")
    if sys.platform == "win32":
        stem = name.split(".", 1)[0].upper()
        reserved = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
        reserved.update(f"COM{i}" for i in range(1, 10))
        reserved.update(f"LPT{i}" for i in range(1, 10))
        if stem in reserved:
            raise FilesystemIntegrityError("Reserved Windows device name.")
        if len(name.encode("utf-16-le")) > 510:
            raise FilesystemIntegrityError("Windows path component exceeds the supported length.")
    return name


def _linux_statx(fd: int) -> tuple[str, str, int]:
    """Return volume identity, file identity and birth-time generation from statx."""
    if not sys.platform.startswith("linux"):
        raise FilesystemCapabilityError("This filesystem backend supports Linux and Windows only.")

    class _Timestamp(ctypes.Structure):
        _fields_ = [
            ("tv_sec", ctypes.c_int64),
            ("tv_nsec", ctypes.c_uint32),
            ("reserved", ctypes.c_int32),
        ]

    class _Statx(ctypes.Structure):
        _fields_ = [
            ("mask", ctypes.c_uint32),
            ("blksize", ctypes.c_uint32),
            ("attributes", ctypes.c_uint64),
            ("nlink", ctypes.c_uint32),
            ("uid", ctypes.c_uint32),
            ("gid", ctypes.c_uint32),
            ("mode", ctypes.c_uint16),
            ("spare0", ctypes.c_uint16),
            ("ino", ctypes.c_uint64),
            ("size", ctypes.c_uint64),
            ("blocks", ctypes.c_uint64),
            ("attributes_mask", ctypes.c_uint64),
            ("atime", _Timestamp),
            ("btime", _Timestamp),
            ("ctime", _Timestamp),
            ("mtime", _Timestamp),
            ("rdev_major", ctypes.c_uint32),
            ("rdev_minor", ctypes.c_uint32),
            ("dev_major", ctypes.c_uint32),
            ("dev_minor", ctypes.c_uint32),
            ("mnt_id", ctypes.c_uint64),
            ("dio_mem_align", ctypes.c_uint32),
            ("dio_offset_align", ctypes.c_uint32),
            ("spare3", ctypes.c_uint64 * 12),
        ]

    libc = ctypes.CDLL(None, use_errno=True)
    statx = getattr(libc, "statx", None)
    if statx is None:
        raise FilesystemCapabilityError("Linux statx is required for non-reusable file identity.")
    statx.argtypes = [
        ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint,
        ctypes.POINTER(_Statx),
    ]
    statx.restype = ctypes.c_int
    result = _Statx()
    # AT_EMPTY_PATH | AT_STATX_SYNC_AS_STAT; request basic fields, btime and mount ID.
    rc = statx(fd, b"", 0x1000, 0x7FF | 0x800 | 0x1000, ctypes.byref(result))
    if rc != 0:
        code = ctypes.get_errno()
        raise FilesystemCapabilityError(
            f"statx identity query failed with errno={code}."
        )
    required = 0x800 | 0x1000
    if result.mask & required != required or not result.btime.tv_sec and not result.btime.tv_nsec:
        raise FilesystemCapabilityError(
            "The filesystem does not expose birth time and mount identity; durable identity cannot be proven."
        )
    # Device identity remains part of the durable object identity. Mount-only
    # equivalence is handled separately by same_filesystem_mount(); a copy-up
    # that changes backing-device identity therefore cannot compare as same_object.
    volume = f"{result.dev_major}:{result.dev_minor}:{result.mnt_id}"
    generation_ns = result.btime.tv_sec * 1_000_000_000 + result.btime.tv_nsec
    return volume, str(result.ino), generation_ns


def same_filesystem_mount(left: FileIdentity, right: FileIdentity) -> bool:
    """Compare mount boundaries without weakening native object identity.

    Linux volume_id retains device major/minor plus statx mnt_id. The mount ID
    is the namespace boundary for handle-relative operations; device numbers
    remain in FileIdentity.same_object() so overlayfs copy-up cannot silently
    turn a different backing-layer object into the previously pinned object.
    """
    if left.platform != right.platform:
        return False
    if left.platform == "linux":
        left_parts = left.volume_id.split(":")
        right_parts = right.volume_id.split(":")
        if len(left_parts) != 3 or len(right_parts) != 3:
            return left.volume_id == right.volume_id
        return left_parts[2] == right_parts[2]
    return left.volume_id == right.volume_id


def _linux_directory_has_extended_acl(directory_fd: int) -> bool:
    """Fail closed when extended access/default ACLs cannot be ruled out."""
    getxattr = getattr(os, "getxattr", None)
    if not callable(getxattr):
        return True
    unsupported = {
        getattr(errno, "ENODATA", -1),
        getattr(errno, "ENOTSUP", -1),
        getattr(errno, "EOPNOTSUPP", -1),
        getattr(errno, "ENOSYS", -1),
    }
    for attribute in ("system.posix_acl_access", "system.posix_acl_default"):
        try:
            value = getxattr(directory_fd, attribute)
        except OSError as error:
            if error.errno in unsupported:
                continue
            return True
        except (TypeError, ValueError):
            return True
        if value:
            return True
    return False


def _linux_group_is_private_to_user(gid: int, directory_fd: int) -> bool:
    """Return true only when group membership and ACLs are private to euid."""
    if _linux_directory_has_extended_acl(directory_fd):
        return False
    try:
        import grp
        import pwd

        owner = pwd.getpwuid(os.geteuid())
        group = grp.getgrgid(gid)
        if gid not in os.getgrouplist(owner.pw_name, owner.pw_gid):
            return False
        members = set(group.gr_mem)
        for account in pwd.getpwall():
            try:
                account_groups = os.getgrouplist(account.pw_name, account.pw_gid)
            except (OSError, KeyError):
                return False
            if gid in account_groups:
                members.add(account.pw_name)
        return members <= {owner.pw_name}
    except (ImportError, KeyError, OSError, AttributeError):
        return False


def _linux_identity(fd: int) -> FileIdentity:
    info = os.fstat(fd)
    if stat.S_ISDIR(info.st_mode):
        kind = "directory"
    elif stat.S_ISREG(info.st_mode):
        if info.st_nlink != 1:
            raise FilesystemIntegrityError("Hard-linked regular files are unsupported.")
        kind = "file"
    else:
        raise FilesystemIntegrityError("Symlinks and special filesystem objects are unsupported.")
    volume, file_id, generation_ns = _linux_statx(fd)
    return FileIdentity(
        platform="linux", volume_id=volume, file_id=file_id,
        generation=str(generation_ns), kind=kind, size=info.st_size,
        change_time_ns=info.st_ctime_ns,
    )


@functools.lru_cache(maxsize=1)
def _win_api():
    if sys.platform != "win32":
        raise FilesystemCapabilityError("Windows APIs are unavailable on this platform.")
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll", use_last_error=True)

    class _FileTime(ctypes.Structure):
        _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]

    class _ByHandle(ctypes.Structure):
        _fields_ = [
            ("attributes", wintypes.DWORD),
            ("creation", _FileTime),
            ("access", _FileTime),
            ("write", _FileTime),
            ("volume_serial", wintypes.DWORD),
            ("size_high", wintypes.DWORD),
            ("size_low", wintypes.DWORD),
            ("links", wintypes.DWORD),
            ("index_high", wintypes.DWORD),
            ("index_low", wintypes.DWORD),
        ]

    class _AttributeTag(ctypes.Structure):
        _fields_ = [("attributes", wintypes.DWORD), ("reparse_tag", wintypes.DWORD)]

    class _FileIdInfo(ctypes.Structure):
        _fields_ = [("volume_serial", ctypes.c_ulonglong), ("file_id", ctypes.c_ubyte * 16)]

    class _UnicodeString(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.USHORT),
            ("MaximumLength", wintypes.USHORT),
            ("Buffer", ctypes.POINTER(wintypes.WCHAR)),
        ]

    class _ObjectAttributes(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.ULONG),
            ("RootDirectory", wintypes.HANDLE),
            ("ObjectName", ctypes.POINTER(_UnicodeString)),
            ("Attributes", wintypes.ULONG),
            ("SecurityDescriptor", wintypes.LPVOID),
            ("SecurityQualityOfService", wintypes.LPVOID),
        ]

    class _IoStatusBlock(ctypes.Structure):
        _fields_ = [("Status", ctypes.c_void_p), ("Information", ctypes.c_size_t)]

    class _RenameInfo(ctypes.Structure):
        _fields_ = [
            ("ReplaceIfExists", wintypes.BOOLEAN),
            ("RootDirectory", wintypes.HANDLE),
            ("FileNameLength", wintypes.DWORD),
            ("FileName", wintypes.WCHAR * 1),
        ]

    class _DispositionInfo(ctypes.Structure):
        _fields_ = [("DeleteFile", wintypes.BOOLEAN)]

    class _FileIdBothDirectoryInfo(ctypes.Structure):
        _fields_ = [
            ("NextEntryOffset", wintypes.DWORD),
            ("FileIndex", wintypes.DWORD),
            ("CreationTime", ctypes.c_longlong),
            ("LastAccessTime", ctypes.c_longlong),
            ("LastWriteTime", ctypes.c_longlong),
            ("ChangeTime", ctypes.c_longlong),
            ("EndOfFile", ctypes.c_longlong),
            ("AllocationSize", ctypes.c_longlong),
            ("FileAttributes", wintypes.DWORD),
            ("FileNameLength", wintypes.DWORD),
            ("EaSize", wintypes.DWORD),
            ("ShortNameLength", ctypes.c_byte),
            ("ShortName", wintypes.WCHAR * 12),
            ("FileId", ctypes.c_longlong),
            ("FileName", wintypes.WCHAR * 1),
        ]

    class _FileStreamInfo(ctypes.Structure):
        _fields_ = [
            ("NextEntryOffset", wintypes.DWORD),
            ("StreamNameLength", wintypes.DWORD),
            ("StreamSize", ctypes.c_longlong),
            ("StreamAllocationSize", ctypes.c_longlong),
            ("StreamName", wintypes.WCHAR * 1),
        ]

    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ByHandle)]
    kernel.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel.GetFileInformationByHandleEx.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
    ]
    kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
    kernel.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    kernel.FlushFileBuffers.restype = wintypes.BOOL
    kernel.WriteFile.argtypes = [
        wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
    ]
    kernel.WriteFile.restype = wintypes.BOOL
    kernel.ReadFile.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
    ]
    kernel.ReadFile.restype = wintypes.BOOL
    kernel.SetFilePointerEx.argtypes = [
        wintypes.HANDLE, ctypes.c_longlong, ctypes.POINTER(ctypes.c_longlong), wintypes.DWORD,
    ]
    kernel.SetFilePointerEx.restype = wintypes.BOOL
    kernel.SetFileInformationByHandle.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
    ]
    kernel.SetFileInformationByHandle.restype = wintypes.BOOL
    kernel.GetFinalPathNameByHandleW.argtypes = [
        wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
    ]
    kernel.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    kernel.GetVolumePathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetVolumePathNameW.restype = wintypes.BOOL
    kernel.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    kernel.GetDriveTypeW.restype = wintypes.UINT
    kernel.GetVolumeInformationW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD,
    ]
    kernel.GetVolumeInformationW.restype = wintypes.BOOL
    ntdll.NtCreateFile.argtypes = [
        ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD,
        ctypes.POINTER(_ObjectAttributes), ctypes.POINTER(_IoStatusBlock),
        ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG, wintypes.ULONG,
        wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
    ]
    ntdll.NtCreateFile.restype = ctypes.c_long
    ntdll.NtSetInformationFile.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_IoStatusBlock), wintypes.LPVOID,
        wintypes.ULONG, wintypes.ULONG,
    ]
    ntdll.NtSetInformationFile.restype = ctypes.c_long
    ntdll.RtlNtStatusToDosError.argtypes = [ctypes.c_long]
    ntdll.RtlNtStatusToDosError.restype = wintypes.ULONG

    return {
        "kernel": kernel, "ntdll": ntdll, "ByHandle": _ByHandle,
        "AttributeTag": _AttributeTag, "FileIdInfo": _FileIdInfo,
        "UnicodeString": _UnicodeString, "ObjectAttributes": _ObjectAttributes,
        "IoStatusBlock": _IoStatusBlock, "RenameInfo": _RenameInfo,
        "DispositionInfo": _DispositionInfo,
        "FileIdBothDirectoryInfo": _FileIdBothDirectoryInfo,
        "FileStreamInfo": _FileStreamInfo,
        "wintypes": wintypes,
    }


def _win_last_error(operation: str) -> OSError:
    code = ctypes.get_last_error()
    return OSError(code, f"{operation} failed (WinError {code}).")


def _win_nt_create_relative(parent_handle: int, name: str, *,
                            directory: bool, create: bool,
                            read_write: bool = False,
                            delete: bool = False) -> int:
    api = _win_api()
    wt = api["wintypes"]
    name = validate_component(name)
    backing = ctypes.create_unicode_buffer(name)
    unicode_name = api["UnicodeString"](
        len(name) * 2, len(name) * 2, ctypes.cast(backing, ctypes.POINTER(wt.WCHAR))
    )
    attributes = api["ObjectAttributes"](
        ctypes.sizeof(api["ObjectAttributes"]), wt.HANDLE(parent_handle),
        ctypes.pointer(unicode_name), 0x40, None, None,  # OBJ_CASE_INSENSITIVE
    )
    iosb = api["IoStatusBlock"]()
    desired = 0x0080 | 0x00100000  # FILE_READ_ATTRIBUTES | SYNCHRONIZE
    if directory:
        # Directory handles used as RootDirectory for relative rename need
        # TRAVERSE | READ_ATTRIBUTES; listing remains explicit.
        desired |= 0x0001 | 0x0020  # FILE_LIST_DIRECTORY | FILE_TRAVERSE
        if delete:
            desired |= 0x00010000  # DELETE is valid for a directory rename handle
    elif create:
        desired |= 0x40000000 | 0x00010000  # GENERIC_WRITE | DELETE (flush + rename by handle)
    elif read_write:
        desired |= 0xC0000000  # GENERIC_READ | GENERIC_WRITE (LockFileEx + readback)
    else:
        desired |= 0x0001  # FILE_READ_DATA
    if delete and not directory:
        desired |= 0x00010000  # DELETE is required to publish an existing file by handle
    # FILE_WRITE_THROUGH is essential for NTFS namespace durability. NTFS
    # flushes metadata changes (including create/rename) before the operation
    # completes when the affected object handle is opened with this option.
    options = 0x00200000 | 0x00000002 | 0x00000020 | (0x00000001 if directory else 0x00000040)
    disposition = 2 if create else 1  # FILE_CREATE / FILE_OPEN
    handle = wt.HANDLE()
    status = api["ntdll"].NtCreateFile(
        ctypes.byref(handle), desired, ctypes.byref(attributes), ctypes.byref(iosb),
        None, 0, 0x7, disposition, options, None, 0,
    )
    if status < 0:
        win_error = int(api["ntdll"].RtlNtStatusToDosError(status))
        if create and win_error in (80, 183):
            raise FilesystemConflict(f"Create-only operation found an existing component {name!r}.")
        raise OSError(win_error, f"Handle-relative open/create failed for component {name!r}.")
    return int(handle.value)


def _win_rename_no_replace(
    source_handle: int,
    target_parent_handle: int | None,
    target_name: str,
    *,
    operation: str,
) -> None:
    """Rename a pinned object relative to a pinned parent, without replacement."""
    api = _win_api()
    wt = api["wintypes"]
    layout = api["RenameInfo"]
    name_data = target_name.encode("utf-16-le")
    offset = layout.FileName.offset
    buffer = ctypes.create_string_buffer(offset + len(name_data))
    info = ctypes.cast(buffer, ctypes.POINTER(layout)).contents
    info.ReplaceIfExists = 0
    info.RootDirectory = (
        wt.HANDLE() if target_parent_handle is None else wt.HANDLE(target_parent_handle)
    )
    info.FileNameLength = len(name_data)
    ctypes.memmove(ctypes.addressof(buffer) + offset, name_data, len(name_data))

    iosb = api["IoStatusBlock"]()
    status = int(api["ntdll"].NtSetInformationFile(
        wt.HANDLE(source_handle), ctypes.byref(iosb), buffer,
        len(buffer), 10,  # Native FILE_INFORMATION_CLASS: FileRenameInformation.
    ))
    if status >= 0:  # NT_SUCCESS(status)
        return

    unsigned_status = status & 0xFFFFFFFF
    if unsigned_status == 0xC0000035:  # STATUS_OBJECT_NAME_COLLISION
        raise FilesystemConflict(f"{operation} found an existing destination.")
    win_error = int(api["ntdll"].RtlNtStatusToDosError(status))
    if win_error in (80, 183):  # ERROR_FILE_EXISTS / ERROR_ALREADY_EXISTS
        raise FilesystemConflict(f"{operation} found an existing destination.")
    raise OSError(
        win_error,
        f"{operation} failed (NtSetInformationFile status 0x{unsigned_status:08X}).",
    )


def _win_identity(handle: int) -> FileIdentity:
    api = _win_api()
    kernel = api["kernel"]
    wt = api["wintypes"]
    tag = api["AttributeTag"]()
    if not kernel.GetFileInformationByHandleEx(
        wt.HANDLE(handle), 9, ctypes.byref(tag), ctypes.sizeof(tag)
    ):
        raise _win_last_error("GetFileInformationByHandleEx(FileAttributeTagInfo)")
    if tag.attributes & 0x400:
        raise FilesystemIntegrityError("Reparse points and junctions are not accepted.")
    info = api["ByHandle"]()
    if not kernel.GetFileInformationByHandle(wt.HANDLE(handle), ctypes.byref(info)):
        raise _win_last_error("GetFileInformationByHandle")
    file_id = api["FileIdInfo"]()
    if not kernel.GetFileInformationByHandleEx(
        wt.HANDLE(handle), 18, ctypes.byref(file_id), ctypes.sizeof(file_id)
    ):
        raise _win_last_error("GetFileInformationByHandleEx(FileIdInfo)")
    ntfs_file_id, generation = _ntfs_file_identity_parts(bytes(file_id.file_id))
    size = (int(info.size_high) << 32) | int(info.size_low)
    change = (int(info.write.high) << 32) | int(info.write.low)
    kind = "directory" if info.attributes & 0x10 else "file"
    if kind == "file":
        if info.links != 1:
            raise FilesystemIntegrityError("Hard-linked regular files are unsupported.")
        streams = _win_stream_names(handle)
        if not streams or any(name.casefold() != "::$data" for name in streams):
            raise FilesystemIntegrityError("Named alternate data streams are unsupported.")
    return FileIdentity(
        platform="windows", volume_id=f"{int(file_id.volume_serial):016x}",
        file_id=ntfs_file_id, generation=generation,
        kind=kind, size=size, change_time_ns=change,
    )


def _win_final_path(handle: int) -> str:
    api = _win_api()
    buffer = ctypes.create_unicode_buffer(32768)
    length = api["kernel"].GetFinalPathNameByHandleW(
        api["wintypes"].HANDLE(handle), buffer, len(buffer), 0
    )
    if length == 0 or length >= len(buffer):
        raise _win_last_error("GetFinalPathNameByHandleW")
    return buffer.value


def _win_filesystem_name(handle: int) -> str:
    api = _win_api()
    kernel = api["kernel"]
    path = _win_final_path(handle)
    volume_root = ctypes.create_unicode_buffer(32768)
    if not kernel.GetVolumePathNameW(path, volume_root, len(volume_root)):
        raise _win_last_error("GetVolumePathNameW")
    fs_name = ctypes.create_unicode_buffer(64)
    serial, max_component, flags = (
        api["wintypes"].DWORD(), api["wintypes"].DWORD(), api["wintypes"].DWORD()
    )
    if not kernel.GetVolumeInformationW(
        volume_root.value, None, 0, ctypes.byref(serial),
        ctypes.byref(max_component), ctypes.byref(flags), fs_name, len(fs_name)
    ):
        raise _win_last_error("GetVolumeInformationW")
    return fs_name.value.upper()


_WIN_DRIVE_TYPES = {0: "of an unknown type", 1: "without a volume", 4: "a network drive",
                    5: "an optical drive", 6: "a RAM disk"}


def _win_require_local_drive(root: str) -> None:
    """Refuse mapped network drives, which can also report NTFS, and volatile or unclear ones."""
    kind = _win_api()["kernel"].GetDriveTypeW(root)
    if kind not in {2, 3}:  # DRIVE_REMOVABLE and DRIVE_FIXED: a local disk.
        raise FilesystemCapabilityError(
            f"Windows Candidate state requires a local NTFS disk; {root} is "
            f"{_WIN_DRIVE_TYPES.get(kind, 'of an unknown type')}.")


def _win_root_handle(path: str) -> tuple[int, str]:
    api = _win_api()
    kernel = api["kernel"]
    wt = api["wintypes"]
    absolute = os.path.abspath(path)
    drive, tail = os.path.splitdrive(absolute)
    if not drive or not tail.startswith("\\") or drive.startswith("\\\\"):
        raise FilesystemCapabilityError("Only local drive-letter NTFS paths are supported on Windows.")
    root = drive + "\\"
    _win_require_local_drive(root)  # Before anything is opened over a network.
    handle = kernel.CreateFileW(
        root, 0x0001 | 0x0020 | 0x0080 | 0x00100000, 0x7, None, 3,
        0x02000000 | 0x00200000 | 0x80000000, None,  # BACKUP_SEMANTICS | OPEN_REPARSE_POINT | WRITE_THROUGH
    )
    invalid = ctypes.c_void_p(-1).value
    if handle == invalid:
        raise _win_last_error("CreateFileW(volume root)")
    try:
        _win_identity(int(handle))
        fs_name = _win_filesystem_name(int(handle))
        if fs_name != "NTFS":
            raise FilesystemCapabilityError(
                f"Windows Candidate state requires local NTFS; detected {fs_name!r}."
            )
        return int(handle), root
    except BaseException:
        kernel.CloseHandle(wt.HANDLE(handle))
        raise


# NTFS bounds a file's attribute list, so 4 MiB is well above any real result.
# Reaching the limit still fails closed instead of growing without end.
_WIN_STREAM_BUFFER_INITIAL = 64 * 1024
_WIN_STREAM_BUFFER_LIMIT = 4 * 1024 * 1024


def _win_stream_names(handle: int) -> list[str]:
    """Enumerate named data streams from the already-open file handle."""
    api = _win_api()
    kernel = api["kernel"]
    wt = api["wintypes"]
    layout = api["FileStreamInfo"]
    buffer_size = _WIN_STREAM_BUFFER_INITIAL
    while True:
        buffer = ctypes.create_string_buffer(buffer_size)
        if kernel.GetFileInformationByHandleEx(
            wt.HANDLE(handle), 7, buffer, buffer_size  # FileStreamInfo
        ):
            break
        code = ctypes.get_last_error()
        if code == 234 and buffer_size < _WIN_STREAM_BUFFER_LIMIT:  # ERROR_MORE_DATA
            # The result is incomplete, so discard it and ask again with more room.
            buffer_size = min(buffer_size * 4, _WIN_STREAM_BUFFER_LIMIT)
            continue
        raise FilesystemCapabilityError(
            f"Windows handle-based stream enumeration failed (WinError {code})."
        )
    names: list[str] = []
    offset = 0
    while True:
        if offset + layout.StreamName.offset > buffer_size:
            raise FilesystemIntegrityError("Malformed Windows stream information buffer.")
        next_offset = ctypes.c_uint32.from_buffer(buffer, offset).value
        name_length = ctypes.c_uint32.from_buffer(buffer, offset + 4).value
        name_start = offset + layout.StreamName.offset
        if name_length % 2 or name_start + name_length > buffer_size:
            raise FilesystemIntegrityError("Malformed UTF-16 stream name.")
        raw_name = ctypes.string_at(ctypes.addressof(buffer) + name_start, name_length)
        try:
            name = raw_name.decode("utf-16-le", errors="strict")
        except UnicodeError as error:
            raise FilesystemIntegrityError("Invalid UTF-16 stream name.") from error
        names.append(name)
        if next_offset == 0:
            break
        if next_offset < layout.StreamName.offset or offset + next_offset >= buffer_size:
            raise FilesystemIntegrityError("Invalid NextEntryOffset in stream information.")
        offset += next_offset
    return names


def _win_directory_names(handle: int) -> list[str]:
    """Enumerate one directory by its already-open native handle."""
    api = _win_api()
    kernel = api["kernel"]
    wt = api["wintypes"]
    layout = api["FileIdBothDirectoryInfo"]
    buffer_size = 1024 * 1024
    buffer = ctypes.create_string_buffer(buffer_size)
    names: list[str] = []
    first = True
    while True:
        ctypes.memset(buffer, 0, buffer_size)
        information_class = 11 if first else 10  # RestartInfo, then continuation Info
        ok = kernel.GetFileInformationByHandleEx(
            wt.HANDLE(handle), information_class, buffer, buffer_size
        )
        if not ok:
            code = ctypes.get_last_error()
            if code == 18:  # ERROR_NO_MORE_FILES
                break
            if code in (87, 50, 120):
                raise FilesystemCapabilityError(
                    "Handle-relative Windows directory enumeration is unsupported."
                )
            raise OSError(code, "GetFileInformationByHandleEx(directory enumeration) failed.")
        offset = 0
        while True:
            if offset + layout.FileName.offset > buffer_size:
                raise FilesystemIntegrityError("Malformed Windows directory enumeration buffer.")
            next_offset = ctypes.c_uint32.from_buffer(buffer, offset).value
            name_length = ctypes.c_uint32.from_buffer(buffer, offset + 60).value
            name_start = offset + layout.FileName.offset
            if name_length % 2 or name_start + name_length > buffer_size:
                raise FilesystemIntegrityError("Malformed UTF-16 name in Windows directory enumeration.")
            raw_name = ctypes.string_at(ctypes.addressof(buffer) + name_start, name_length)
            try:
                name = raw_name.decode("utf-16-le", errors="strict")
            except UnicodeError as error:
                raise FilesystemIntegrityError("Invalid UTF-16 filename in Windows directory.") from error
            if name not in {".", ".."}:
                names.append(name)
            if next_offset == 0:
                break
            if next_offset < layout.FileName.offset or offset + next_offset >= buffer_size:
                raise FilesystemIntegrityError("Invalid NextEntryOffset in Windows directory enumeration.")
            offset += next_offset
        first = False
    return names


class SafeFile:
    """A regular file pinned by an open native handle."""

    def __init__(self, parent: "SafeDirectory", name: str, handle: int):
        self.parent = parent
        self._handle = handle
        self._closed = False
        try:
            self.name = validate_component(name)
            self.identity = self._query_identity()
            if self.identity.kind != "file":
                raise FilesystemIntegrityError("Expected a regular file.")
        except BaseException:
            self.close()
            raise

    def _query_identity(self) -> FileIdentity:
        if self._closed:
            raise FilesystemError("File handle is closed.")
        if os.name == "nt":
            return _win_identity(self._handle)
        return _linux_identity(self._handle)

    def verify_identity(self, expected: FileIdentity | None = None) -> FileIdentity:
        current = self._query_identity()
        expected = self.identity if expected is None else expected
        if not current.same_object(expected):
            raise FilesystemIdentityError("The open file handle no longer identifies the recorded object.")
        return current

    def write_all(self, payload: bytes) -> None:
        if self._closed or not isinstance(payload, bytes):
            raise FilesystemError("A live file handle and byte payload are required.")
        if os.name == "nt":
            api = _win_api()
            written_total = 0
            while written_total < len(payload):
                chunk = payload[written_total:written_total + 1024 * 1024]
                buffer = ctypes.create_string_buffer(chunk)
                written = api["wintypes"].DWORD()
                if not api["kernel"].WriteFile(
                    api["wintypes"].HANDLE(self._handle), buffer, len(chunk),
                    ctypes.byref(written), None,
                ):
                    raise _win_last_error("WriteFile")
                if written.value == 0:
                    raise FilesystemError("WriteFile made no forward progress.")
                written_total += written.value
        else:
            view = memoryview(payload)
            while view:
                count = os.write(self._handle, view)
                if count <= 0:
                    raise FilesystemError("write() made no forward progress.")
                view = view[count:]

    def read_all(self, max_bytes: int = 16 * 1024 * 1024) -> bytes:
        if self._closed or type(max_bytes) is not int or max_bytes < 0:
            raise FilesystemError("Invalid read request.")
        before = self.verify_identity()
        if before.size > max_bytes:
            raise FilesystemIntegrityError("File exceeds the configured read limit.")
        chunks: list[bytes] = []
        if os.name == "nt":
            api = _win_api()
            wt = api["wintypes"]
            position = ctypes.c_longlong()
            if not api["kernel"].SetFilePointerEx(wt.HANDLE(self._handle), 0, ctypes.byref(position), 0):
                raise _win_last_error("SetFilePointerEx")
            remaining = max_bytes + 1
            while remaining:
                buffer = ctypes.create_string_buffer(min(1024 * 1024, remaining))
                read = wt.DWORD()
                if not api["kernel"].ReadFile(
                    wt.HANDLE(self._handle), buffer, len(buffer), ctypes.byref(read), None
                ):
                    code = ctypes.get_last_error()
                    if code == 38:  # ERROR_HANDLE_EOF
                        break
                    raise OSError(code, "ReadFile failed.")
                if read.value == 0:
                    break
                chunks.append(buffer.raw[:read.value])
                remaining -= read.value
                if remaining <= 0:
                    break
        else:
            offset = 0
            while offset <= max_bytes:
                chunk = os.pread(self._handle, min(1024 * 1024, max_bytes + 1 - offset), offset)
                if not chunk:
                    break
                chunks.append(chunk)
                offset += len(chunk)
        data = b"".join(chunks)
        if len(data) > max_bytes:
            raise FilesystemIntegrityError("File exceeds the configured read limit.")
        after = self.verify_identity()
        if before.size != after.size or before.change_time_ns != after.change_time_ns:
            raise FilesystemIdentityError("File content changed while it was being read.")
        if len(data) != after.size:
            raise FilesystemIntegrityError("File size does not match its handle metadata.")
        return data

    def sha256(self) -> str:
        """Hash a regular file through its pinned handle without loading it into memory."""
        import hashlib

        before = self.verify_identity()
        digest = hashlib.sha256()
        total = 0
        if os.name == "nt":
            api = _win_api()
            wt = api["wintypes"]
            original_position = ctypes.c_longlong()
            if not api["kernel"].SetFilePointerEx(
                wt.HANDLE(self._handle), 0, ctypes.byref(original_position), 1
            ):
                raise _win_last_error("SetFilePointerEx(current position)")
            start = ctypes.c_longlong()
            if not api["kernel"].SetFilePointerEx(
                wt.HANDLE(self._handle), 0, ctypes.byref(start), 0
            ):
                raise _win_last_error("SetFilePointerEx(start)")
            try:
                while True:
                    buffer = ctypes.create_string_buffer(1024 * 1024)
                    read = wt.DWORD()
                    if not api["kernel"].ReadFile(
                        wt.HANDLE(self._handle), buffer, len(buffer), ctypes.byref(read), None
                    ):
                        code = ctypes.get_last_error()
                        if code == 38:  # ERROR_HANDLE_EOF
                            break
                        raise OSError(code, "ReadFile failed during streaming digest.")
                    if read.value == 0:
                        break
                    digest.update(buffer.raw[:read.value])
                    total += read.value
            finally:
                restored = ctypes.c_longlong()
                if not api["kernel"].SetFilePointerEx(
                    wt.HANDLE(self._handle), original_position.value,
                    ctypes.byref(restored), 0
                ):
                    raise _win_last_error("SetFilePointerEx(restore position)")
        else:
            offset = 0
            while True:
                chunk = os.pread(self._handle, 1024 * 1024, offset)
                if not chunk:
                    break
                digest.update(chunk)
                total += len(chunk)
                offset += len(chunk)
        after = self.verify_identity()
        if (not before.same_object(after) or before.size != after.size
                or before.change_time_ns != after.change_time_ns or total != after.size):
            raise FilesystemIdentityError("File identity or content changed during streaming digest.")
        return digest.hexdigest()

    def flush(self) -> None:
        if self._closed:
            raise FilesystemError("File handle is closed.")
        if os.name == "nt":
            if not _win_api()["kernel"].FlushFileBuffers(_win_api()["wintypes"].HANDLE(self._handle)):
                raise _win_last_error("FlushFileBuffers(file)")
        else:
            os.fsync(self._handle)

    def close(self) -> None:
        if self._closed:
            return
        if os.name == "nt":
            _win_api()["kernel"].CloseHandle(_win_api()["wintypes"].HANDLE(self._handle))
        else:
            os.close(self._handle)
        self._closed = True

    def __enter__(self) -> "SafeFile":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.close()
        return False


def descriptor_identity(descriptor: int) -> FileIdentity:
    """Return the native identity of a file that was opened with ``os.open``."""
    if os.name == "nt":
        import msvcrt
        return _win_identity(msvcrt.get_osfhandle(descriptor))
    return _linux_identity(descriptor)


class SafeDirectory:
    """A directory capability. Mutations are performed relative to its handle."""

    def __init__(
        self,
        handle: int,
        path_hint: str,
        identity: FileIdentity,
        fs_name: str,
        *,
        parent_identity: FileIdentity | None = None,
        delete_access: bool = False,
    ):
        self._handle = handle
        self.path_hint = path_hint
        self.name = os.path.basename(path_hint.rstrip(os.sep))
        self.identity = identity
        self.parent_identity = parent_identity
        self.delete_access = delete_access
        self.filesystem_name = fs_name
        self._closed = False
        if identity.kind != "directory":
            raise FilesystemIntegrityError("Expected a real directory.")

    @classmethod
    def open(cls, path: str | os.PathLike[str]) -> "SafeDirectory":
        if not isinstance(path, (str, os.PathLike)):
            raise TypeError("Directory path must be path-like.")
        absolute = os.path.abspath(os.fspath(path))
        if os.name == "nt":
            root_handle, root_path = _win_root_handle(absolute)
            current = cls._from_handle(root_handle, root_path)
            try:
                drive, tail = os.path.splitdrive(absolute)
                components = [part for part in tail.split("\\") if part]
                for component in components:
                    child = current.open_directory(component)
                    current.close()
                    current = child
                current.path_hint = absolute
                return current
            except BaseException:
                current.close()
                raise
        if not sys.platform.startswith("linux"):
            raise FilesystemCapabilityError("Only Linux and Windows filesystem backends are implemented.")
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        fd = os.open("/", flags)
        current = cls._from_handle(fd, "/")
        try:
            for component in [part for part in absolute.split("/") if part]:
                validate_component(component)
                child = current._open_directory_for_path(component)
                current.close()
                current = child
            current.path_hint = absolute
            return current
        except BaseException:
            current.close()
            raise

    @classmethod
    def _from_handle(
        cls,
        handle: int,
        path_hint: str,
        *,
        parent_identity: FileIdentity | None = None,
        delete_access: bool = False,
    ) -> "SafeDirectory":
        try:
            if os.name == "nt":
                identity = _win_identity(handle)
                fs_name = _win_filesystem_name(handle)
                if fs_name != "NTFS":
                    raise FilesystemCapabilityError("The directory is not on NTFS.")
            else:
                identity = _linux_identity(handle)
                fs_name = _linux_filesystem_name(handle)
            return cls(
                handle, path_hint, identity, fs_name,
                parent_identity=parent_identity, delete_access=delete_access,
            )
        except BaseException:
            if os.name == "nt":
                api = _win_api()
                api["kernel"].CloseHandle(api["wintypes"].HANDLE(handle))
            else:
                os.close(handle)
            raise

    def _ensure_open(self) -> None:
        if self._closed:
            raise FilesystemError("Directory handle is closed.")

    def require_storage(self, durability: StorageDurability) -> None:
        """Reject storage whose contents may not survive a restart."""
        if not isinstance(durability, StorageDurability):
            raise TypeError("A StorageDurability mode is required.")
        self.assert_identity()
        if (durability is StorageDurability.DURABLE
                and self.filesystem_name not in DURABLE_FILESYSTEMS):
            raise FilesystemCapabilityError(
                f"Candidate state requires durable local storage; {self.filesystem_name!r} is "
                "volatile or cannot prove persistence."
            )

    def assert_identity(self) -> FileIdentity:
        self._ensure_open()
        current = _win_identity(self._handle) if os.name == "nt" else _linux_identity(self._handle)
        if not current.same_object(self.identity):
            raise FilesystemIdentityError("The pinned directory handle identity changed.")
        return current

    @property
    def entry(self) -> Path:
        """A path for other code that still names this directory after a replacement.

        Linux opens the directory behind the descriptor, also in child processes.
        Windows has no such path: there the caller must also hold the directory
        with ``bridge.pinned``, which prevents the replacement itself.
        """
        self._ensure_open()
        return Path(self.path_hint if os.name == "nt" else f"/proc/{os.getpid()}/fd/{self._handle}")

    def assert_path_binding(self) -> None:
        """Fail closed if the display path no longer names the pinned directory."""
        self._ensure_open()
        try:
            with SafeDirectory.open(self.path_hint) as current:
                if not current.identity.same_object(self.identity):
                    raise FilesystemIdentityError(
                        "Directory path no longer resolves to the pinned directory object."
                    )
        except FilesystemIntegrityError as error:
            raise FilesystemIdentityError(
                "Directory path was replaced by a redirected or non-directory component."
            ) from error
        except OSError as error:
            raise FilesystemIdentityError(
                "Directory path can no longer be resolved to the pinned directory."
            ) from error

    def open_directory(self, name: str, *, for_rename: bool = False) -> "SafeDirectory":
        return self._open_directory_component(
            name, for_rename=for_rename, allow_mount_transition=False
        )

    def _open_directory_for_path(self, name: str) -> "SafeDirectory":
        """Open one no-follow path component while resolving an absolute root path."""
        return self._open_directory_component(
            name, for_rename=False, allow_mount_transition=True
        )

    def _open_directory_component(
        self, name: str, *, for_rename: bool, allow_mount_transition: bool
    ) -> "SafeDirectory":
        self.assert_identity()
        name = validate_component(name)
        if type(for_rename) is not bool or type(allow_mount_transition) is not bool:
            raise TypeError("Directory open flags must be booleans.")
        if os.name == "nt":
            handle = _win_nt_create_relative(
                self._handle, name, directory=True, create=False, delete=for_rename
            )
        else:
            flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
            flags |= getattr(os, "O_CLOEXEC", 0)
            try:
                handle = os.open(name, flags, dir_fd=self._handle)
            except OSError as error:
                if error.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise FilesystemIntegrityError("Symlink or non-directory component rejected.") from error
                raise
        child_hint = os.path.join(self.path_hint, name)
        child = SafeDirectory._from_handle(
            handle, child_hint, parent_identity=self.identity, delete_access=for_rename
        )
        if (os.name != "nt" and not allow_mount_transition
                and not same_filesystem_mount(child.identity, self.identity)):
            child.close()
            raise FilesystemCapabilityError("Cross-volume directory traversal is unsupported.")
        return child

    def create_directory_exclusive(
        self,
        name: str,
        *,
        fault_hook: Callable[[str], None] | None = None,
    ) -> "SafeDirectory":
        """Create and pin a new directory without trusting a second name lookup.

        Linux mkdirat() does not return the created directory's file descriptor.
        The first no-follow O_PATH lookup is pinned, the usable descriptor is
        opened relative to that pin, and the name is revalidated before return.
        The pre-first-pin syscall interval is documented in
        docs/engineering/v0.4.5/audits/linux-filesystem-race-boundaries.md.
        """
        self.assert_identity()
        name = validate_component(name)
        if fault_hook is not None and not callable(fault_hook):
            raise TypeError("fault_hook must be callable.")
        child_hint = os.path.join(self.path_hint, name)
        if os.name == "nt":
            handle = _win_nt_create_relative(self._handle, name, directory=True, create=True)
            child = SafeDirectory._from_handle(handle, child_hint, parent_identity=self.identity)
            if not same_filesystem_mount(child.identity, self.identity):
                child.close()
                raise FilesystemCapabilityError("Cross-volume directory creation is unsupported.")
            self.flush()
            return child

        parent_stat = os.fstat(self._handle)
        group_writable = bool(parent_stat.st_mode & stat.S_IWGRP)
        other_writable = bool(parent_stat.st_mode & stat.S_IWOTH)
        private_group = (
            group_writable and _linux_group_is_private_to_user(
                parent_stat.st_gid, directory_fd=self._handle
            )
        )
        if (parent_stat.st_uid != os.geteuid()
                or other_writable
                or group_writable and not private_group):
            raise FilesystemCapabilityError(
                "Linux exclusive directory creation requires an euid-owned parent "
                "without other-write permission; group-write is allowed only for a "
                "group verified to be private to the effective UID (UPG)."
            )
        try:
            os.mkdir(name, mode=0o700, dir_fd=self._handle)
        except FileExistsError as error:
            raise FilesystemConflict(f"Create-only directory already exists: {name!r}.") from error

        path_handle = None
        operational_handle = None
        child = None
        try:
            path_flag = getattr(os, "O_PATH", None)
            if path_flag is None:
                raise FilesystemCapabilityError(
                    "Linux O_PATH is required to pin a newly created directory safely."
                )
            pin_flags = (
                path_flag
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_CLOEXEC", 0)
            )
            try:
                path_handle = os.open(name, pin_flags, dir_fd=self._handle)
            except OSError as error:
                if error.errno in (errno.ENOENT, errno.ELOOP, errno.ENOTDIR):
                    raise FilesystemIdentityError(
                        "The created directory name changed before its first handle pin; "
                        "preserve the directory entries and review."
                    ) from error
                raise
            pinned_identity = _linux_identity(path_handle)
            if pinned_identity.kind != "directory":
                raise FilesystemIdentityError("The newly created name did not resolve to a directory.")
            if fault_hook is not None:
                fault_hook("after_directory_pin")

            directory_flags = (
                os.O_RDONLY
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_CLOEXEC", 0)
            )
            try:
                operational_handle = os.open(".", directory_flags, dir_fd=path_handle)
            except OSError as error:
                raise FilesystemIdentityError(
                    "The pinned new directory could not be reopened through its handle."
                ) from error
            child = SafeDirectory._from_handle(
                operational_handle, child_hint, parent_identity=self.identity
            )
            operational_handle = None
            if not child.identity.same_object(pinned_identity):
                raise FilesystemIdentityError(
                    "The operational directory handle differs from the first pinned object."
                )

            try:
                current_handle = os.open(name, pin_flags, dir_fd=self._handle)
            except OSError as error:
                if error.errno in (errno.ENOENT, errno.ELOOP, errno.ENOTDIR):
                    raise FilesystemIdentityError(
                        "The created directory name was replaced after its first handle pin."
                    ) from error
                raise
            try:
                current_identity = _linux_identity(current_handle)
            finally:
                os.close(current_handle)
            if not current_identity.same_object(pinned_identity):
                raise FilesystemIdentityError(
                    "The created directory name no longer identifies the first pinned object."
                )
            if not same_filesystem_mount(child.identity, self.identity):
                raise FilesystemCapabilityError("Cross-volume directory creation is unsupported.")
            self.flush()
            result = child
            child = None
            return result
        finally:
            if child is not None:
                child.close()
            if operational_handle is not None:
                os.close(operational_handle)
            if path_handle is not None:
                os.close(path_handle)

    def open_file(self, name: str, *, read_write: bool = False,
                  for_rename: bool = False) -> SafeFile:
        self.assert_identity()
        name = validate_component(name)
        if type(read_write) is not bool or type(for_rename) is not bool:
            raise TypeError("File open flags must be booleans.")
        if os.name == "nt":
            handle = _win_nt_create_relative(
                self._handle, name, directory=False, create=False,
                read_write=read_write, delete=for_rename,
            )
        else:
            flags = (os.O_RDWR if read_write else os.O_RDONLY)
            flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
            flags |= getattr(os, "O_NONBLOCK", 0)
            try:
                handle = os.open(name, flags, dir_fd=self._handle)
            except OSError as error:
                if error.errno in (errno.ELOOP, errno.EISDIR):
                    raise FilesystemIntegrityError("Symlink or non-regular component rejected.") from error
                raise
        file = SafeFile(self, name, handle)
        if not same_filesystem_mount(file.identity, self.identity):
            file.close()
            raise FilesystemCapabilityError("Cross-volume file access is unsupported.")
        return file

    def create_file_exclusive(self, name: str) -> SafeFile:
        self.assert_identity()
        name = validate_component(name)
        if os.name == "nt":
            handle = _win_nt_create_relative(self._handle, name, directory=False, create=True)
        else:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            flags |= getattr(os, "O_CLOEXEC", 0)
            try:
                handle = os.open(name, flags, 0o600, dir_fd=self._handle)
            except FileExistsError as error:
                raise FilesystemConflict(f"Create-only file already exists: {name!r}.") from error
        file = SafeFile(self, name, handle)
        if not same_filesystem_mount(file.identity, self.identity):
            file.close()
            raise FilesystemCapabilityError("Cross-volume file creation is unsupported.")
        return file

    def rename_no_replace(
        self,
        source: SafeFile,
        target_name: str,
        *,
        fault_hook: Callable[[str], None] | None = None,
    ) -> FileIdentity:
        """Publish a pinned file without replacing the destination.

        Linux renameat2() consumes a source pathname, not a file descriptor.
        The source name is revalidated immediately before the syscall and the
        published target is compared with the pinned source handle afterward.
        If the name is swapped in the remaining syscall gap, the operation
        raises and preserves evidence; RENAME_NOREPLACE still protects an
        existing destination. See the Linux race-boundary audit.
        """
        self.assert_identity()
        target_name = validate_component(target_name)
        if fault_hook is not None and not callable(fault_hook):
            raise TypeError("fault_hook must be callable.")
        if not isinstance(source, SafeFile) or source.parent.identity.same_object(self.identity) is False:
            raise FilesystemIdentityError("Source file is not pinned in this directory.")
        source_identity = source.verify_identity()
        if os.name == "nt":
            _win_rename_no_replace(
                source._handle, None, target_name,
                operation="No-replace file publication",
            )
        else:
            libc = ctypes.CDLL(None, use_errno=True)
            renameat2 = getattr(libc, "renameat2", None)
            if renameat2 is None:
                raise FilesystemCapabilityError("renameat2(RENAME_NOREPLACE) is required.")
            renameat2.argtypes = [
                ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint,
            ]
            renameat2.restype = ctypes.c_int
            with self.open_file(source.name) as current:
                if not current.identity.same_object(source_identity):
                    raise FilesystemIdentityError("Staging file path was replaced before publication.")
            if fault_hook is not None:
                fault_hook("after_source_entry_verified")
            rc = renameat2(
                self._handle, os.fsencode(source.name), self._handle,
                os.fsencode(target_name), 1,
            )
            if rc != 0:
                code = ctypes.get_errno()
                if code == errno.EEXIST:
                    raise FilesystemConflict("No-replace publication found an existing destination.")
                if code in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
                    raise FilesystemCapabilityError("renameat2(RENAME_NOREPLACE) is unsupported.")
                raise OSError(code, "renameat2(RENAME_NOREPLACE) failed.")

        post_identity = source._query_identity()
        if not post_identity.same_object(source_identity):
            fields = ("platform", "volume_id", "file_id", "generation", "kind")
            changed = [field for field in fields
                       if getattr(post_identity, field) != getattr(source_identity, field)]
            raise FilesystemIdentityError(
                "The open file handle changed identity fields after rename: "
                + ", ".join(changed) + "."
            )
        self.flush()
        with self.open_file(target_name) as published:
            if not published.identity.same_object(source_identity):
                raise FilesystemIdentityError(
                    "Published path does not identify the pinned source file; "
                    "the source name may have changed during rename."
                )
            published_identity = published.identity
        source.name = target_name
        return published_identity

    def rename_directory_no_replace(
        self,
        source: "SafeDirectory",
        target_parent: "SafeDirectory",
        target_name: str,
        *,
        fault_hook: Callable[[str], None] | None = None,
    ) -> FileIdentity:
        """Rename a pinned child directory without replacing a destination.

        On Linux renameat2() is source-name based. The source name is checked
        just before the syscall and the target is checked against the pinned
        source handle afterward. A swap in the syscall gap is surfaced as an
        identity failure; no automatic rollback or cleanup is attempted.
        """
        self.assert_identity()
        if not isinstance(target_parent, SafeDirectory):
            raise TypeError("A pinned target_parent SafeDirectory is required.")
        if fault_hook is not None and not callable(fault_hook):
            raise TypeError("fault_hook must be callable.")
        target_parent.assert_identity()
        same_parent = self.identity.same_object(target_parent.identity)
        self.assert_path_binding()
        target_parent.assert_path_binding()
        if not isinstance(source, SafeDirectory) or source._closed:
            raise FilesystemIdentityError("A live source directory handle is required.")
        if source.parent_identity is None or not source.parent_identity.same_object(self.identity):
            raise FilesystemIdentityError("Source directory was not opened through this pinned parent.")
        source_identity = source.assert_identity()
        if source_identity.kind != "directory":
            raise FilesystemIntegrityError("Source handle does not identify a directory.")
        if (not same_filesystem_mount(source_identity, self.identity)
                or not same_filesystem_mount(source_identity, target_parent.identity)):
            raise FilesystemCapabilityError("Directory rename must remain on one filesystem volume.")
        target_name = validate_component(target_name)
        if os.name == "nt":
            if not source.delete_access:
                raise FilesystemCapabilityError(
                    "Windows directory rename requires a handle opened with DELETE access."
                )
            with self.open_directory(source.name, for_rename=True) as current:
                if not current.identity.same_object(source_identity):
                    raise FilesystemIdentityError("Source directory entry was replaced before rename.")
            _win_rename_no_replace(
                source._handle, None if same_parent else target_parent._handle, target_name,
                operation="Directory no-replace rename",
            )
        else:
            libc = ctypes.CDLL(None, use_errno=True)
            renameat2 = getattr(libc, "renameat2", None)
            if renameat2 is None:
                raise FilesystemCapabilityError("renameat2(RENAME_NOREPLACE) is required.")
            renameat2.argtypes = [
                ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint,
            ]
            renameat2.restype = ctypes.c_int
            with self.open_directory(source.name) as current:
                if not current.identity.same_object(source_identity):
                    raise FilesystemIdentityError("Source directory entry was replaced before rename.")
            if fault_hook is not None:
                fault_hook("after_source_entry_verified")
            rc = renameat2(
                self._handle, os.fsencode(source.name),
                target_parent._handle, os.fsencode(target_name), 1,
            )
            if rc != 0:
                code = ctypes.get_errno()
                if code == errno.EEXIST:
                    raise FilesystemConflict("Directory no-replace rename found an existing destination.")
                if code in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
                    raise FilesystemCapabilityError("renameat2(RENAME_NOREPLACE) is unsupported.")
                raise OSError(code, "renameat2(directory RENAME_NOREPLACE) failed.")

        if not source.assert_identity().same_object(source_identity):
            raise FilesystemIdentityError("Renamed directory handle identity changed.")
        self.flush()
        if not same_parent:
            target_parent.flush()
        self.assert_path_binding()
        target_parent.assert_path_binding()
        with target_parent.open_directory(target_name) as published:
            if not published.identity.same_object(source_identity):
                raise FilesystemIdentityError(
                    "Published path does not identify the pinned source directory; "
                    "the source name may have changed during rename."
                )
            published_identity = published.identity
        source.name = target_name
        source.path_hint = os.path.join(target_parent.path_hint, target_name)
        source.parent_identity = target_parent.identity
        return published_identity

    def list_names(self) -> list[str]:
        before = self.assert_identity()
        if os.name == "nt":
            names = _win_directory_names(self._handle)
        else:
            names = os.listdir(self._handle)
        after = self.assert_identity()
        if not before.same_object(after):
            raise FilesystemIdentityError("Pinned directory identity changed during enumeration.")
        folded: dict[str, str] = {}
        for name in names:
            validate_component(name)
            key = unicodedata.normalize("NFC", name).casefold()
            previous = folded.get(key)
            if previous is not None and previous != name:
                raise FilesystemIntegrityError(
                    f"Case-insensitive directory name collision: {previous!r} and {name!r}."
                )
            folded[key] = name
        return sorted(names)

    def flush(self) -> None:
        self.assert_identity()
        if os.name == "nt":
            # Win32 FlushFileBuffers requires GENERIC_WRITE, which is not a
            # supported access mask for the directory handles used here.
            # Instead every handle-relative create/open is issued with
            # FILE_WRITE_THROUGH; NTFS flushes namespace metadata (including
            # create/rename changes) as part of those operations. Returning
            # from the mutation itself is therefore the durability barrier.
            if self.filesystem_name != "NTFS":
                raise FilesystemCapabilityError("Durable directory mutations require NTFS.")
            return
        os.fsync(self._handle)

    def close(self) -> None:
        if self._closed:
            return
        if os.name == "nt":
            _win_api()["kernel"].CloseHandle(_win_api()["wintypes"].HANDLE(self._handle))
        else:
            os.close(self._handle)
        self._closed = True

    def __enter__(self) -> "SafeDirectory":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.close()
        return False


def _linux_filesystem_name(fd: int) -> str:
    """Return a conservative local filesystem label from fstatfs."""
    class _Fsid(ctypes.Structure):
        _fields_ = [("val", ctypes.c_int * 2)]

    class _Statfs(ctypes.Structure):
        _fields_ = [
            ("f_type", ctypes.c_long), ("f_bsize", ctypes.c_long),
            ("f_blocks", ctypes.c_ulong), ("f_bfree", ctypes.c_ulong),
            ("f_bavail", ctypes.c_ulong), ("f_files", ctypes.c_ulong),
            ("f_ffree", ctypes.c_ulong), ("f_fsid", _Fsid),
            ("f_namelen", ctypes.c_long), ("f_frsize", ctypes.c_long),
            ("f_flags", ctypes.c_long), ("f_spare", ctypes.c_long * 4),
        ]
    libc = ctypes.CDLL(None, use_errno=True)
    fstatfs = getattr(libc, "fstatfs", None)
    if fstatfs is None:
        raise FilesystemCapabilityError("fstatfs is required to classify the filesystem.")
    result = _Statfs()
    if fstatfs(fd, ctypes.byref(result)) != 0:
        code = ctypes.get_errno()
        raise OSError(code, "fstatfs failed.")
    types = {
        0xEF53: "ext4", 0x58465342: "xfs", 0x9123683E: "btrfs",
        0x01021994: "tmpfs", 0x794C7630: "overlayfs",
    }
    name = types.get(result.f_type)
    if name is None:
        raise FilesystemCapabilityError(
            f"Filesystem type 0x{result.f_type:x} is not qualified for Candidate state."
        )
    return name


def atomic_write_no_replace(
    directory: SafeDirectory,
    name: str,
    payload: bytes | Callable[[FileIdentity], bytes],
    *,
    fault_hook: Callable[[str], None] | None = None,
) -> FileIdentity:
    """Publish bytes through a flushed same-directory temp and native no-replace rename.

    A failure never removes the staging file or destination. Recovery must inspect
    the exact remaining names and identities before taking any further action.
    """
    if not isinstance(directory, SafeDirectory):
        raise TypeError("A pinned SafeDirectory is required.")
    name = validate_component(name)
    temp_name = f".pending-{uuid.uuid4().hex}.tmp"
    def checkpoint(stage: str) -> None:
        if fault_hook is not None:
            fault_hook(stage)
    with directory.create_file_exclusive(temp_name) as staged:
        checkpoint("after_temp_create")
        identity = staged.verify_identity()
        data = payload(identity) if callable(payload) else payload
        if not isinstance(data, bytes):
            raise TypeError("Publication payload must be bytes.")
        staged.write_all(data)
        checkpoint("after_write")
        staged.flush()
        checkpoint("after_file_flush")
        directory.rename_no_replace(staged, name)
        checkpoint("after_rename")
        directory.flush()
        checkpoint("after_directory_flush")
        with directory.open_file(name) as final:
            if not final.identity.same_object(identity):
                raise FilesystemIdentityError("Final publication identity differs from the staged file.")
            actual = final.read_all(max_bytes=max(len(data), 1))
            if actual != data:
                raise FilesystemIntegrityError("Final publication bytes failed read-back verification.")
            return final.identity


def sha256_bytes(payload: bytes) -> str:
    if not isinstance(payload, bytes):
        raise TypeError("SHA-256 input must be bytes.")
    return hashlib.sha256(payload).hexdigest()
