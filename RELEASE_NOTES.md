# LLM Bridge v0.4.4

## What's new

- **Sync repository** fetches the active branch's configured upstream and safely fast-forwards a clean, behind-only checkout without opening GitHub Desktop. Sync is optional and independent of Capture.
- Local commits, uncommitted changes and ignored files are protected. Ahead or diverged branches are not merged; unsupported checkout transitions and unconfirmed outcomes are reported. Sync never pushes, resets, rebases or resolves conflicts automatically.
- Improved checkout safeguards and recovery of the interface after a worker-start failure. Encoding and integrated GUI Sync qualification have been strengthened.
- Protocol 3 and the existing Capture, Apply and Recovery workflow remain compatible.

## Windows package

Download `LLM-Bridge-v0.4.4-Windows.zip` and verify it using `SHA256SUMS.txt`. Extract it separately from your development checkout and double-click `Launch.cmd`. See README.md for uv and Git requirements, Sync limitations and the Owner workflow.

Open `SOURCE.txt` to identify the exact source commit. The packaged tool, Snapshot and instructions are delivered together when you capture for a specialist.
