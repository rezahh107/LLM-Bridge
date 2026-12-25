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

**Unavoidable boundary:** a hostile rename/replacement completed after `mkdirat` but before the first `O_PATH` lookup cannot be distinguished from the original directory using these syscalls: `mkdirat` supplied no inode handle or identity token to compare. The implementation does not claim to close that pre-first-pin interval. Creation is admitted only when the parent is owned by the effective UID and has no other-write permission. Group-write is accepted only when the parent group is positively verified as private to the effective UID (the single-user UPG case, including a legitimate `0o775` parent), and neither an extended POSIX access ACL nor a default ACL is present. ACL lookup errors or account/group uncertainty fail closed. The later second-lookup race is closed by deriving the usable descriptor from the first pin and revalidating the name before returning. A malicious process with the same effective UID remains inside this syscall-level limitation; the Linux API does not expose an atomic mkdir-and-return-fd primitive.

The deterministic regression test injects a replacement after the first pin. It proves that the returned capability is not silently rebound to the replacement, that the operation fails closed, and that both the moved original and replacement data are preserved.

## 2. Mount traversal and overlayfs identity

Resolving an absolute directory path from `/` is allowed to cross mountpoints on the way to the requested root. Every component is still opened with `O_NOFOLLOW`; a symlink is never an allowed shortcut. This path-resolution exception is private to `SafeDirectory.open()`. A later `open_directory()` from an already-pinned directory continues to reject a child on a different mount.

Linux `FileIdentity.volume_id` retains `statx` device major/minor and `mnt_id`. The two comparisons intentionally answer different questions:

- `same_filesystem_mount()` compares Linux `mnt_id` to decide whether a handle-relative operation crosses a mount boundary. This permits overlayfs files/directories whose backing `st_dev` differs while remaining in the same mount.
- `FileIdentity.same_object()` continues to compare the complete volume identity, file ID/inode, and birth-time generation. It is not weakened to mount-only equality. If overlayfs copy-up changes the backing-device identity or object generation, the new object does not compare as the previously pinned object; identity verification fails closed.

The regressions verify that absolute mountpoint resolution succeeds, that a normal `open_directory()` cannot cross that mount boundary, and that same-`mnt_id` identities with different device numbers are mount-equivalent but not the same object.

## 3. File and directory no-replace rename

Linux `renameat2(olddirfd, oldpath, newdirfd, newpath, RENAME_NOREPLACE)` is atomic with respect to the destination: an existing `newpath` is not replaced. Its source argument remains a pathname; the syscall does not accept the pinned source file/directory descriptor as the rename operand.

The backend now:

1. Reopens and compares the source name against the pinned source identity immediately before `renameat2`.
2. Executes `RENAME_NOREPLACE` relative to the pinned source and destination parents.
3. Reopens the published target and compares it with the pinned source handle before updating the in-memory source name/path metadata.
4. Raises `FilesystemIdentityError` when the target does not identify the pinned source. It does not delete, overwrite, or attempt an automatic rollback of either object.

**Unavoidable boundary:** a hostile process can replace the source name in the interval between the last identity check and `renameat2`. In that case the kernel may rename the substituted entry to the target name. The postcondition check makes the operation fail closed (no success is reported and no existing destination is overwritten), but it cannot undo the namespace move safely. Both the pinned original and the moved replacement are preserved for review. This is not an atomic source-handle rename guarantee.

The deterministic file and directory regression tests replace the checked source name exactly after the identity check and before `renameat2`. Each test requires a surfaced identity failure and verifies that the pinned original and replacement bytes remain intact.

## 4. Removal below a checked parent

`unlinkat` is atomic, but it takes a name and not a file descriptor. `bridge.remove_entry` opens every parent directory without following links, confirms the exact content through the path, and then removes the name relative to the pinned parent. A parent that is swapped for a link after the confirmation therefore cannot send the removal outside the repository. On Windows, the parent handles do not share delete access, so the swap itself fails.

**Remaining boundary:** another process can still replace the *last* component between the confirmation and the removal or replacement. That edit is lost. Bridge does not claim an atomic compare-and-remove. Editors must stay paused during Direct Apply. A Candidate avoids this case, because Bridge never changes the Owner's files there.

`tests/test_findings.py` swaps the parent at exactly this point for a deletion, a replacement, an addition and a rollback removal.

## 5. Candidate Registry Git-mutation lease

`CandidateRegistry.open()` now acquires the exclusive cross-process writer lock before reading/replaying the journal; a concurrent healthy initialization or transition is reported as `RegistryBusy`, not misclassified as recovery damage. `assert_git_mutation_allowed()` reads and validates the latest durable state while holding that same writer lock, then holds it through the caller's complete sensitive Git effect.

The owning thread may commit the durable post-effect state (for example, `REGISTERING -> REGISTERED`) inside the active lease without releasing and reacquiring the lock. A competing actor attempting `REGISTERING -> REVIEW_REQUIRED` still receives `RegistryBusy` until that commit and the Git effect are complete. The competing actor may proceed only after the lease is released. Callers must execute the whole Git mutation and its durable result transition inside:

```python
with registry.assert_git_mutation_allowed(purpose="WORKTREE_REGISTRATION", timeout_seconds=300) as lease:
    lease.execute(runtime, args, cwd=repository, profile=profile)
    registry.transition(...)
```

Lease ownership and Git effect are recorded separately:

- A durable `lease-<n>-intent.json` precedes the effect. It names the lease, purpose, bound, state record and owner process identity. If it cannot be published, the effect does not start.
- Every Git operation run through the lease gets a timeout no longer than the remaining lease time. After the deadline no further operation may start, but the writer lock is not released and nothing is reported as terminated.
- A durable `lease-<n>-outcome.json` records `COMPLETED`, `FAILED`, `TIMED_OUT` or `INTERRUPTED`, together with each operation's observed exit, reap and process-tree evidence. A timed-out operation never becomes a success state, even if its caller ignores the exception.
- Without a `COMPLETED` outcome, no second lease and no success state is possible. An unlocked file or a previous owner that cannot be observed is not evidence. `reconcile_lease()` must first record the inspected repository effect, and only when all processes of that lease are proven to have ended. `NO_EFFECT` and `COMPLETE` resolve the lease; `PARTIAL` and `AMBIGUOUS` never do.

Registry storage must be durable. `tmpfs` is volatile, and `overlayfs` cannot show whether its upper layer is durable, so both are refused by default. `StorageDurability.VOLATILE_TEST_ONLY` is an explicit per-call test mode; it is not inherited when a registry is reopened, and its results are not durability evidence.

This remains the Mission Candidate state machine only. It does not reinterpret or reuse Patch Candidate ownership states.

## 6. The recorded Git common directory

A Source snapshot and a Mission Candidate record the native identity of the Git common directory. The path of that directory can later name another repository, such as a new clone or a restored copy.

**Defect that was corrected:** the settlement of a pin compared the identity, closed the directory and then used its path for the lock, the reference inspection and the deletion. A repository that took the path in between was locked, read and changed instead. The journal then recorded `PIN_DELETED` or `PIN_ABSENT` although the pin of the original remained. The release of the pin after a failed capture had the same gap. The registration of a Mission Candidate did not compare the identity at all when no lease existed yet, so there a replacement needed no race.

`source_snapshot.hold_repository` now opens the directory once, compares its identity and keeps it open until the last record is written:

- **Linux:** the lock file is opened through the descriptor. Git gets `/proc/<Bridge>/fd/<n>` as its explicit Git directory (`git_runtime.PinnedGitDirectory`), and the kernel resolves that name to the open directory. System call traces of Git 2.43.0 show that `for-each-ref` and `update-ref` also build their lock files and the new `packed-refs` below that name. A relative Git directory is not enough: Git derives the names of its lock files from the current path. The original can therefore be moved at any moment, and the work still happens in it.
- **Windows:** every directory from the drive to the Git directory is open without sharing delete access. The system then refuses to rename or remove them. Git uses the ordinary path, which cannot change its meaning meanwhile.
- **Both:** Git does not search for a repository, so a damaged Git directory is an error and never leads to an enclosing repository. A pin that Git cannot read, or that became a symbolic reference, does not count as absent. A lock that was taken by path must be the lock file of the held directory.

**Remaining boundaries:**

- `git worktree add` starts another Git process that uses the real path again. A replacement on Linux while that command runs can redirect its last steps. The branch and the registration are created in the original first. The result is then compared with the held directory, and a difference ends in review.
- The later steps of a Mission Candidate work in the Candidate folder, whose `.git` file contains a path. On Linux, the repository identity is compared again before the Candidate becomes ready, but it is not held for each of these reads.
- The identity covers the common directory itself. A program that replaces something *inside* it, for example `refs` with a link, changes the recorded repository and is not detected as a replacement.
- On Windows, a changed drive assignment (`subst`) during the operation is not excluded and not tested.
- A Direct Apply records no earlier repository identity. Its recovery uses the repository that the Owner selects.

`tests/test_repository_identity.py` replaces the repository at five steps of the settlement, during a capture and during a registration. It also runs a second process that replaces the repository again and again while recovery and Git work.

## References

- Linux `renameat2` uses old/new pathnames relative to directory FDs; `RENAME_NOREPLACE` protects the destination from replacement: https://man7.org/linux/man-pages/man2/renameat2.2.html
- Linux `openat` describes directory FDs as stable references and `O_PATH` as a source of directory descriptors: https://man7.org/linux/man-pages/man2/open.2.html
