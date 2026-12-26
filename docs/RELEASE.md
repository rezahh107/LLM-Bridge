# LLM Bridge release procedure

The only active release version authority is `pyproject.toml`. `bridge.py`, `uv.lock` and the README heading are checked mirrors. The Windows ZIP is constructed by `scripts/release_package.py`; a build is not a published release.

1. Prepare a reviewable release candidate on a branch and merge only after both Verify platforms pass. The reviewed source commit and its PR are recorded as release evidence.
2. Select **Actions → Release → Run workflow → main**, enter the matching version (for example `0.5.0`). This is the explicit production boundary. Never dispatch against a feature branch.
3. The workflow rechecks the exact checkout/main, version mirrors, tag conflicts and the newest complete [CI result](CI.md) of the exact main commit. A missing, incomplete, unfinished or failed newest result means HOLD, even if an older run passed. It builds the ZIP, requires the same SHA-256 that CI tested on both platforms, validates its source bytes and checksum and starts the Windows launcher before claiming the tag and creating the Release.
4. Immediately before publication, the workflow confirms the last observed Main SHA and claims the tag with GitHub's create-ref operation. It verifies the tag target, creates the release using that tag, downloads both assets, compares them with the built files, and rechecks the digest and tag target. A remaining interval can still allow Main to advance. A tag without a release and a release that failed verification each require inspecting actual external state before a retry.

Published tags and assets are immutable in this process. Do not retry publication blindly after an ambiguous failure. Inspect GitHub Releases, tag, workflow log and assets first. If a release is defective, keep the evidence, stop promotion, publish a corrected next version; do not silently replace the existing asset.

The checksum file provides a file-integrity check, not an independent authenticity/signature proof. The current release process has no SBOM or external registry, since runtime dependencies are empty and the only channel is GitHub Releases. After publication, Windows local Owner acceptance (Explorer download/extract/launch and a real repository round) remains distinct from runner tests. `python tests/qualify_github_desktop.py owner <extracted folder>` checks the Candidate handoff with the installed GitHub Desktop.

## Windows quick start (فارسی)

اگر نسخهٔ موردنظر در GitHub Releases منتشر شده است، از بخش Assets در Releases فایل Windows ZIP نسخهٔ موردنظر را دانلود و Extract کنید. برای تحویل مستقیم، از ZIP عملیاتی همراه نتیجه استفاده کنید. پوشه را جدا از سورس توسعه نگه دارید. اگر uv نصب نیست، مطابق README نسخه رسمی uv را نصب کنید یا `uv.exe` را کنار `Launch.cmd` قرار دهید. برای اجرا روی `Launch.cmd` دوبار کلیک کنید. از داخل Bridge مخزن را انتخاب کنید و Capture بگیرید. فایل Mission برگشتی متخصص را با Apply وارد کنید؛ نتیجه را در GitHub Desktop مرور و Commit کنید و Snapshot بعدی را بگیرید.
