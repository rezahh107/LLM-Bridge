# LLM Bridge v0.6.0

These notes describe the v0.6.0 release candidate.

## What's new

- **A clearer native workflow.** The Tkinter window has a persistent purpose and repository context area, a two-tab workflow, branch-state guidance, and concise result summaries that keep technical reports available separately.
- **Offline bilingual guidance.** The operational Windows package includes `QUICK_GUIDE.html` in English and Persian, with no network dependency.
- **Branch-aware actions.** The interface reports the selected repository's branch state. A detached HEAD can be inspected and refreshed, while operations that require a named branch remain unavailable until one is selected.
- **Repository-scoped recovery.** Unverified recovery blocks conflicting operations for the affected repository, survives application restarts, and is released only by complete recovery evidence tied to the same repository and active job.
- **Safer Exchange retries.** Effectful external and remote steps are recorded before execution. Stable target identities and explicit reconciliation prevent an uncertain GitHub, remote Git, or local stage-reference operation from being repeated blindly.
- **More reliable Git diagnostics.** The controlled runtime isolates system Git attributes. Bridge detects CRLF working-tree bytes that differ from LF index blobs even when status appears clean, and distinguishes line-ending differences from other tracked path/index mismatches.

## Reliability and qualification

- Expand adversarial regression coverage for recovery lifecycle, repository and branch gating, external-effect persistence, job correlation, UI state transitions, packaged guide delivery, and CRLF/stat-cache behavior.
- Qualify the packaged application and its UI through the existing cross-platform Verify workflow, including Windows-specific GitHub Desktop, NTFS, and Job Object checks where the runner supports them.

## Compatibility and requirements

- Protocol 3 mission and snapshot formats remain the product's exchange contract.
- Python 3.12 or newer (within the supported 3.12 series) and Git 2.40.0 or newer are required.
- Windows operational distribution remains a ZIP package with a SHA-256 checksum file.

## Known qualification boundary

The hosted Windows qualification does not establish acceptance on every Owner device, Explorer configuration, antivirus product, or signed-in GitHub Desktop installation. The Owner's local download, extraction, launch, and real-repository round remain separate acceptance activities.
