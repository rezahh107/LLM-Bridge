# Linux filesystem race boundaries — v0.4.5

This record distinguishes atomic namespace guarantees from the weaker binding between a pathname and an already-open handle. The Linux backend uses directory descriptors for containment, but not every Linux mutation syscall is handle-relative.

## 1. Exclusive directory creation

Linux `mkdirat(dirfd, name, mode)` creates a directory entry but does not return a file descriptor for the created inode. The backend therefore cannot atomically obtain both the mkdir result and a handle to that exact object in one syscall.

The implementation now:

1. Calls `mkdirat` relative to the pinned parent.
2. Pins the first no-follow `O_PATH | O_DIRECTORY` lookup of the new name.
3. Opens `.` relative to that pinned descriptor, rather than reopening the mutable parent/name pair.
4. Reopens the requested name with `O_PATH | O_NOFOLLOW` and compares its native identity to the first pinned identity before returning the operational directory capability.
5. Raises `FilesystemIdentityError` and preserves all entries if a replacement is observed after the first pin.

**Unavoidable boundary:** a hostile rename/replacement completed after `mkdirat` but before the first `O_PATH` lookup cannot be distinguished from the original directory using these syscalls: `mkdirat` supplied no inode handle or identity token to compare. The implementation does not claim to close that pre-first-pin interval. To fail closed for the cross-UID case, creation is rejected unless the parent is owned by the effective UID and has no group/other write bits. The later second-lookup race is closed by deriving the usable descriptor from the first pin and revalidating the name before returning. A malicious process with the same effective UID and write access remains inside this syscall-level limitation; the Linux API does not expose an atomic mkdir-and-return-fd primitive.

The deterministic regression test injects a replacement after the first pin. It proves that the returned capability is not silently rebound to the replacement, that the operation fails closed, and that both the moved original and replacement data are preserved.

## 2. File and directory no-replace rename

Linux `renameat2(olddirfd, oldpath, newdirfd, newpath, RENAME_NOREPLACE)` is atomic with respect to the destination: an existing `newpath` is not replaced. Its source argument remains a pathname; the syscall does not accept the pinned source file/directory descriptor as the rename operand.

The backend now:

1. Reopens and compares the source name against the pinned source identity immediately before `renameat2`.
2. Executes `RENAME_NOREPLACE` relative to the pinned source and destination parents.
3. Reopens the published target and compares it with the pinned source handle before updating the in-memory source name/path metadata.
4. Raises `FilesystemIdentityError` when the target does not identify the pinned source. It does not delete, overwrite, or attempt an automatic rollback of either object.

**Unavoidable boundary:** a hostile process can replace the source name in the interval between the last identity check and `renameat2`. In that case the kernel may rename the substituted entry to the target name. The postcondition check makes the operation fail closed (no success is reported and no existing destination is overwritten), but it cannot undo the namespace move safely. Both the pinned original and the moved replacement are preserved for review. This is not an atomic source-handle rename guarantee.

The deterministic file and directory regression tests replace the checked source name exactly after the identity check and before `renameat2`. Each test requires a surfaced identity failure and verifies that the pinned original and replacement bytes remain intact.

## 3. Candidate Registry Git-mutation lease

`CandidateRegistry.assert_git_mutation_allowed()` is now a context manager. It reads and validates the latest durable state while holding the exclusive cross-process writer lock, then holds that lock through the caller's complete sensitive Git effect.

A competing registry transition such as `REGISTERING -> REVIEW_REQUIRED` receives `RegistryBusy` while the lease is active. Once the lease is released, the competing transition can proceed. Callers must execute the whole Git mutation inside:

```python
with registry.assert_git_mutation_allowed() as snapshot:
    perform_sensitive_git_mutation()
```

This remains the Mission Candidate state machine only. It does not reinterpret or reuse Patch Candidate ownership states.

## References

- Linux `renameat2` uses old/new pathnames relative to directory FDs; `RENAME_NOREPLACE` protects the destination from replacement: https://man7.org/linux/man-pages/man2/renameat2.2.html
- Linux `openat` describes directory FDs as stable references and `O_PATH` as a source of directory descriptors: https://man7.org/linux/man-pages/man2/open.2.html
