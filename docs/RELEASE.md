# LLM Bridge release procedure

The only active release version authority is `pyproject.toml`. `bridge.py`, `uv.lock` and the README heading are checked mirrors. The Windows ZIP is constructed by `scripts/release_package.py`; a build is not a published release.

1. Prepare a reviewable release candidate on a branch and merge only after the existing Verify matrix passes. The reviewed source commit and its PR are recorded as release evidence.
2. Select **Actions → Release → Run workflow → main**, enter the matching version (for example `0.4.3`). This is the explicit production boundary. Never dispatch against a feature branch.
3. The workflow rechecks the exact checkout/main, version mirrors, tag conflicts and a successful full Linux+Windows Verify run on that exact main commit. It reuses that CI evidence rather than repeating the full suite, builds the operational ZIP, validates its source bytes and starts its Windows launcher before creating the tag and Release. No release is created on failed qualification.
4. The workflow downloads both assets from the published Release and verifies that the bytes match the built files. Observe the actual workflow outcome; a published release with failed post-publication verification is **published but not verified**, not a failed/absent publication.

Published tags and assets are immutable in this process. Do not retry publication blindly after an ambiguous failure. Inspect GitHub Releases, tag, workflow log and assets first. If a release is defective, keep the evidence, stop promotion, publish a corrected next version; do not silently replace the existing asset.

The checksum file provides a file-integrity check, not an independent authenticity/signature proof. This first release has no SBOM or external registry, since runtime dependencies are empty and the only channel is GitHub Releases. After publication, Windows local Owner acceptance (Explorer download/extract/launch and a real repository round) remains distinct from runner tests.

## Windows quick start (فارسی)

از صفحه Releases فایل `LLM-Bridge-v0.4.3-Windows.zip` را دانلود و Extract کنید؛ **Source code.zip** بسته عملیاتی نیست. پوشه را جدا از سورس توسعه نگه دارید. اگر uv نصب نیست، مطابق README نسخه رسمی uv را نصب کنید یا `uv.exe` را کنار `Launch.cmd` قرار دهید. برای اجرا روی `Launch.cmd` دوبار کلیک کنید. از داخل Bridge مخزن را انتخاب کنید و Capture بگیرید. فایل Mission برگشتی متخصص را با Apply وارد کنید؛ نتیجه را در GitHub Desktop مرور و Commit کنید و Snapshot بعدی را بگیرید.
