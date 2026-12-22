# ممیزی مستقل مهندسی — LLM-Bridge Native Main Support v0.3.0-CANDIDATE

**تاریخ ممیزی:** 2026-12-22  
**بسته:** `LLM-Bridge-Native-Main-Support-v0.3.0-CANDIDATE.zip`  
**SHA-256 تأییدشده:** `6355eb53ef938280ec29df5435500cbbec29c8883598dc3b858407d13fea17e3`  
**Repository:** `rezahh107/LLM-Bridge`  
**Baseline لازم:** `78cf41866b11bb9d18804b8e66c988fcbd6241a5`  
**Target:** `0.4.5` · **Mission Protocol:** 3

---

## 1. Executive verdict

# RETURN TO ENGINEERING FOR CORRECTIONS

معماری اصلی Transaction در v0.3.0 نسبت به v0.2.0 پیشرفت واقعی دارد: Backupها قبل از اولین جایگزینی ساخته و fsync می‌شوند؛ journal اتمیک است؛ hard process termination در چند نقطهٔ مهم با اجرای مجدد قابل بازیابی است؛ rollback پس از شکست یک فایل ادامه پیدا می‌کند؛ و lock در Linux بین processها کار می‌کند.

بااین‌حال، ممیزی مستقل چهار مسیر خرابی قابل بازتولید در منطق بازیابی/نصب پیدا کرد و یک ریسک مشروط Windows در path validation شناسایی شد:

1. **FND-05 — حذف manifest باعث پاک‌شدن Backupها و باقی‌ماندن checkout نیمه‌نصب‌شده می‌شود.**
2. **FND-06 — Recovery حذف کاربرانهٔ یک فایل موجود را به‌اشتباه به نصب نسبت می‌دهد و فایل را بازمی‌سازد؛ در حالت فایل جدید نیز محتوای یکسان می‌تواند باعث حذف فایل کاربر شود.**
3. **FND-07 — پیش از ثبت `COMMITTED` hash نهایی همهٔ مقصدها دوباره بررسی نمی‌شود؛ یک تغییر هم‌زمان می‌تواند باعث موفقیت کاذب و حذف Backupها شود.**
4. **FND-08 — Windows directory junction در بررسی مسیر مانند symlink رد نمی‌شود و می‌تواند مسیر مقصد Recovery را به خارج از Repository هدایت کند.**
5. **FND-09 — HEAD فقط پیش از گرفتن lock بررسی می‌شود؛ در صورت تغییر branch بین آن بررسی و Recovery، بازیابی روی checkout جدید انجام می‌شود و سپس تغییر HEAD کشف می‌شود.**

بنابراین FND-04 برای نقاط استاندارد قطع process تا حد زیادی اصلاح شده، اما Recovery هنوز در برابر از دست‌رفتن journal، تغییرات بین crash و retry و بعضی raceها fail-closed نیست. بسته از نظر helper tests امیدوارکننده است، ولی هنوز برای تأیید v0.4.5 آماده نیست.

## 2. Reassessment یافته‌های قبلی

| Finding | وضعیت مستقل | شواهد و تست | نکتهٔ باقی‌مانده |
|---|---|---|---|
| FND-01 — Sidecar retry | **RESOLVED** | `candidate_worktree.py:99-139`; تست‌های write/fsync/replace و legacy temp، 15/15 Candidate tests | `os.replace` پس از fsync فایل اجرا می‌شود، ولی parent directory fsync ندارد؛ power-loss durability این metadata در این بسته اثبات نشده است. این موضوع defect تکرارشدهٔ retry نیست. |
| FND-02 — core.fsmonitor | **RESOLVED** | `apply_patch.py:24-41`; `tests/test_installer_safety.py:15-48`؛ positive control واقعاً marker را اجرا کرد و `run_git` آن را اجرا نکرد | همهٔ فراخوانی‌های Git در خود Installer از همین یک `subprocess.run` عبور می‌کنند. GitHub Desktop/Windows qualification جداگانه باقی است. |
| FND-04 — Partial install after interruption | **PARTIALLY RESOLVED** | هشت تست تراکنش Pass؛ چند interruption point دیگر نیز مستقل Pass شدند | FND-05، FND-06، FND-07 و FND-09 نشان می‌دهند Recovery هنوز در وضعیت‌های مهم fail-closed و race-safe نیست. |

### FND-01 — جزئیات

`_write_record()` از `tempfile.mkstemp()` در همان پوشه استفاده می‌کند، نوشتن کوتاه را loop می‌کند، فایل را fsync و descriptor را می‌بندد و سپس `os.replace()` می‌کند. Failure injectionهای write، fsync و replace در تست‌های واقعی بسته اجرا شدند و retry بعدی موفق بود. Sidecar قبلی در این شکست‌ها حفظ شد.

### FND-02 — جزئیات

در `apply_patch.py` تنها مسیر runtime برای اجرای Git، `run_git()` است. این wrapper هم `-c core.fsmonitor=false` را اعمال می‌کند و هم متغیرهای اصلی routing مانند `GIT_DIR`، `GIT_WORK_TREE`، `GIT_INDEX_FILE` و `GIT_COMMON_DIR` را از محیط فرزند حذف می‌کند. تست `test_preflight_status_does_not_execute_configured_fsmonitor` ابتدا با Git عادی اجرای marker را اثبات می‌کند و سپس عدم اجرای marker از مسیر Installer را می‌سنجد.

## 3. یافته‌های جدید

### FND-05 — Missing manifest causes destructive cleanup of recovery backups

- **Severity:** High
- **Status:** Reproduced
- **مراجع:** `apply_patch.py:221-246`، به‌ویژه `229-245`؛ تعامل با `apply_file_transaction` در `411-437` و `439-468`.

**شرح فنی:** اگر `manifest.json` وجود نداشته باشد، `_load_transaction()` فرض می‌کند تراکنش در مرحلهٔ preparation متوقف شده و هنوز هیچ مقصدی جایگزین نشده است. در این branch، وجود پوشهٔ `backups` و فایل‌های شماره‌دار مجاز تلقی می‌شود و سپس `_remove_transaction_artifacts()` آن‌ها را حذف می‌کند. این تابع هیچ راهی برای فهمیدن اینکه فایل‌های مقصد قبلاً جایگزین شده‌اند یا نه ندارد؛ mapping نام backupها به مقصدها فقط در manifest وجود دارد.

**بازآزمایی:**

1. با helper واقعی و subprocess، نصب پس از اولین `os.replace()` با `os._exit()` متوقف شد.
2. مقصد `a.txt` در وضعیت `patched-a` و Backup آن موجود بود.
3. `manifest.json` حذف شد تا حالت journal گم‌شده شبیه‌سازی شود.
4. `recover_transaction()` مقدار `None` برگرداند، transaction directory و Backupها را حذف کرد، اما `a.txt` همچنان patched ماند.

این رفتار دوباره یک checkout نیمه‌نصب‌شده و غیرقابل‌بازیابی می‌سازد. این سناریو ناشی از SIGKILL عادی در نقاط تست‌شده نیست؛ trigger آن حذف/از دست‌رفتن manifest پس از شروع تراکنش است. اما audit صراحتاً missing/corrupt journal را در scope قرار داده و پیاده‌سازی نباید Backupهای تنها نسخهٔ original را در این وضعیت حذف کند.

**پیامد واقعی:** از دست‌رفتن تنها Backupها و باقی‌ماندن تغییرات ناقص؛ اجرای مجدد نیز به‌دلیل dirty tree متوقف می‌شود.

**اصلاح لازم:** اگر manifest وجود ندارد ولی transaction directory یا Backupهای آن وجود دارند، به‌جای cleanup خودکار، fail closed کند و تمام artifactها را حفظ کند؛ فقط وقتی بتوان با قطعیت اثبات کرد که هیچ Backup/transaction data ساخته نشده، cleanup خودکار مجاز باشد. Recovery باید نتیجهٔ «journal missing; manual inspection required» بدهد.

**Regression test:** crash پس از اولین جایگزینی، حذف manifest، اجرای Recovery؛ باید هیچ Backup یا مقصدی تغییر نکند و نتیجه صریحاً unresolved باشد.

### FND-06 — Recovery overwrites a user deletion and may delete an independently created file

- **Severity:** Medium
- **Status:** Reproduced
- **مراجع:** `apply_patch.py:307-348`، به‌ویژه `315-331` و `333-340`.

**شرح فنی:** برای مقصدی که پیش از نصب وجود داشته، اگر `actual_state == "missing"` باشد، شرط خط 317 وارد restore می‌شود و Backup بدون بررسی اینکه فایل توسط خود Installer حذف نشده (Installer اصلاً مقصدهای موجود را حذف نمی‌کند) به مقصد بازنویسی می‌شود. بنابراین حذف عمدی فایل توسط کاربر در فاصلهٔ crash و retry به‌عنوان تغییر Installer تفسیر می‌شود.

برای مقصدی که پیش از نصب وجود نداشته، اگر بعد از crash یک فایل مستقل با hash دقیقاً برابر `new_sha256` ایجاد شود، مسیر خطوط 333-337 آن را فایل ایجادشده توسط تراکنش می‌پندارد و حذف می‌کند. hash محتوا به‌تنهایی مالکیت فایل را ثابت نمی‌کند.

**بازآزمایی:**

- بعد از crash واقعی پس از اولین جایگزینی، `a.txt` که در ابتدا وجود داشت توسط تست حذف شد. Recovery بدون خطا آن را از Backup بازساخت.
- بعد از crash پس از جایگزینی دو مقصد، `new.txt` که در ابتدا وجود نداشت به‌صورت مستقل با بایت‌های `new-file` ایجاد شد. Recovery آن فایل را حذف کرد چون hash برابر `new_sha256` بود.

تست موجود `test_recovery_refuses_to_overwrite_unrelated_user_content` فقط محتوایی با hash متفاوت را می‌سنجد؛ این دو حالت را پوشش نمی‌دهد.

**پیامد واقعی:** حذف کاربرانهٔ فایل می‌تواند نادیده گرفته شود و فایل جدیدی که بعد از crash ایجاد شده حذف شود. این با ادعای حفظ unrelated user content سازگار نیست.

**اصلاح لازم:** برای فایل موجودی که اکنون missing است، Recovery باید وضعیت را ambiguous/unresolved تلقی کند؛ تراکنش هیچ‌گاه یک مقصد موجود را unlink نمی‌کند، پس missing شدن آن متعلق به عملیات نصب نیست. برای مقصدهای جدید نیز hash تنها اثبات مالکیت نیست؛ باید هویت فایل ایجادشده توسط تراکنش قابل‌اثبات باشد، یا Recovery در حالت ambiguity از حذف خودداری کند و Backup/Journal را حفظ کند.

**Regression test:** دو تست مستقل برای حذف مقصد موجود و ایجاد فایل جدید با محتوای byte-identical در فاصلهٔ crash و recovery؛ هیچ‌کدام نباید بی‌صدا تغییر کاربر را overwrite/delete کنند.

### FND-07 — COMMITTED is persisted without a final destination-hash verification

- **Severity:** Medium
- **Status:** Reproduced
- **مراجع:** `apply_patch.py:439-455`، به‌ویژه `449-455`؛ cleanup در `470-476`.

**شرح فنی:** پیش از جایگزینی هر فایل، کد بررسی می‌کند مقصد هنوز original یا missing است. اما پس از جایگزینی همهٔ مقصدها، پیش از تغییر state به `COMMITTED`، همهٔ فایل‌ها را دوباره hash نمی‌کند. در نتیجه فایل اول می‌تواند بعد از جایگزینی و قبل از commit marker توسط یک process دیگر تغییر کند؛ Installer همچنان COMMITTED می‌نویسد، Backupها را پاک می‌کند و با موفقیت برمی‌گردد.

**بازآزمایی:** با تزریق تغییر به `a.txt` درست بعد از جایگزینی آخرین مقصد و پیش از نوشتن COMMITTED، `apply_file_transaction()` موفق برگشت؛ `a.txt` دیگر برابر `new_sha256` نبود و transaction directory/Backupها حذف شده بودند.

**پیامد واقعی:** Installer ممکن است موفقیت نصب یک مجموعهٔ فایل را اعلام کند درحالی‌که مجموعهٔ خروجی با plan برابر نیست؛ دیگر Backup قابل اتکایی برای rollback باقی نمی‌ماند. این race برای editor، formatter، sync client یا یک Git operation هم‌زمان ممکن است.

**اصلاح لازم:** درست پیش از ثبت COMMITTED، state و hash همهٔ مقصدها را دوباره با `new_sha256` تطبیق دهد. اگر drift وجود دارد، نباید COMMITTED یا cleanup انجام شود؛ تراکنش باید در وضعیت قابل‌بازیابی باقی بماند و رفتار rollback در برابر محتوای غیرمنتسب به تراکنش fail-closed باشد.

**Regression test:** پس از آخرین destination replace و پیش از journal COMMITTED، یک مقصد قبلی را تغییر دهید؛ Installer نباید success برگرداند یا Backupها را پاک کند.

### FND-08 — Windows directory junction is not rejected by destination path validation

- **Severity:** High
- **Status:** Conditional — Windows runtime unavailable
- **مراجع:** `apply_patch.py:101-122`، به‌ویژه `114-121`؛ همچنین `_path_state` در `125-132` و recovery call در `311`.

**شرح فنی:** `_repo_destination()` برای parent componentها `lstat()` می‌زند و فقط حالتی را رد می‌کند که `S_ISLNK` باشد یا `S_ISDIR` نباشد. Windows directory junction یک reparse point مستقل از symbolic link است؛ Python 3.12 به‌طور جداگانه `Path.is_junction()` را فراهم می‌کند. کد نه `is_junction()` و نه reparse-point metadata را بررسی می‌کند. بنابراین یک junction که به‌عنوان directory دیده می‌شود ممکن است از guard عبور کند و عملیات بعدی روی `destination` به مقصد بیرون از checkout resolve شود.

**پیامد واقعی:** در Windows، اگر parent directory یکی از مقصدهای Patch/Recovery به junction هدایت شود، rollback می‌تواند فایل را در path خارجی بخواند/ایجاد/جایگزین کند. این موضوع به‌خصوص در Recovery مهم است چون مسیر بعد از crash دوباره بررسی می‌شود.

**مبنای مستنداتی:** Python 3.12 مستند کرده که junctionها نوع جداگانه‌ای هستند و `Path.is_junction()` برای تشخیص آن‌ها وجود دارد؛ `os.lstat` نیز روی Windows reparse pointهایی از جمله junction را بدون دنبال‌کردن باز می‌کند. منابع رسمی: [pathlib.Path.is_junction](https://docs.python.org/3.12/library/pathlib.html#pathlib.Path.is_junction) و [os.lstat](https://docs.python.org/3.12/library/os.html#os.lstat).

**اصلاح لازم:** تمام parent و final destinationها در مسیر نصب و recovery باید junction/reparse point بودنشان را رد کنند؛ صرف `S_ISLNK` کافی نیست. همچنین مسیر نهایی باید از نظر canonical location داخل root باقی بماند.

**Regression test:** روی Windows واقعی، برای parent destination یک directory junction به پوشهٔ خارج از checkout بسازید و ثابت کنید Installer و Recovery قبل از هر read/write آن را رد می‌کنند و فایل خارجی تغییر نمی‌کند.

### FND-09 — HEAD is revalidated after Recovery, not immediately after acquiring the lock

- **Severity:** Medium
- **Status:** Reproduced with controlled Git-state sequencing; real concurrent Desktop checkout not run
- **مراجع:** `apply_patch.py:1266-1279` و `1286-1289`.

**شرح فنی:** `main()` ابتدا root، git_dir و HEAD را پیش از lock می‌خواند (`1266-1274`). سپس lock را می‌گیرد و بی‌درنگ Recovery را اجرا می‌کند (`1276-1279`). بررسی دوم HEAD تازه پس از Recovery است (`1286`). Lock فقط دیگر Installerها را serialize می‌کند و GitHub Desktop یا یک Git process مستقل را متوقف نمی‌کند.

اگر checkout/HEAD بین اولین بررسی و گرفتن lock تغییر کند، Recovery می‌تواند Backupهای مربوط به baseline را روی working tree جدید اعمال کند و فقط پس از آن تغییر HEAD را تشخیص دهد. در آزمایش کنترل‌شده، `run_git` در بررسی اول baseline و در بررسی دوم HEAD متفاوت برگرداند؛ Recovery پیش از خروج با خطا اجرا شد و فایل مقصد به original برگردانده شد.

**پیامد واقعی:** در race محدود با branch switch می‌تواند محتوای checkout جدید را پیش از تشخیص mismatch بازنویسی کند.

**اصلاح لازم:** پس از گرفتن lock و پیش از هر Recovery، HEAD دقیق دوباره بررسی شود. اگر با BASE_HEAD برابر نیست، هیچ Recovery یا cleanupی اجرا نشود و transaction artifacts برای inspection حفظ شوند. بررسی پس از Recovery نیز به‌عنوان دفاع دوم باقی بماند.

**Regression test:** mock یا subprocess کنترل‌شده‌ای که HEAD بین pre-lock check و lock acquisition تغییر می‌کند؛ Recovery نباید پیش از post-lock validation اجرا شود.

## 4. Transaction and Recovery Assessment

| حوزه | ارزیابی | شواهد / محدودیت |
|---|---|---|
| Transaction preparation | **در حالت عادی صحیح** | همهٔ Backupهای موجود در `backups/` نوشته و fsync می‌شوند، سپس manifest با `PREPARED` اتمیک جایگزین و directory fsync می‌شود؛ اولین مقصد فقط بعد از آن جایگزین می‌شود (`411-437`, `439-452`). |
| Backup durability | **Linux: تأیید در مسیر تست‌شده** | فایل‌های Backup fsync و پوشه fsync می‌شود. Windows directory fsync عمداً no-op است؛ power-loss durability آن اثبات نشده (`52-62`). |
| Journal integrity | **PARTIAL** | schema، ID، root، HEAD، state، hashها، duplicate paths و path syntax بررسی می‌شوند (`147-188`). JSON خراب/ناخوانا حفظ می‌شود؛ اما manifest گم‌شده با cleanup مخرب مدیریت می‌شود (FND-05). Journal امضای مستقل/احراز اصالت ندارد و pathها به inventory ثابت 15 فایل bind نشده‌اند. |
| State transitions | **در تست‌های معمول صحیح** | PREPARED rollback، COMMITTED verify/finalize، ROLLED_BACK verify/finalize؛ interruption بعد از COMMITTED و هنگام cleanup با موفقیت تست شد. پیش از COMMITTED کنترل hash نهایی ناقص است (FND-07). |
| Hard process termination | **PASS در نقاط آزموده‌شده** | قبل از PREPARED، بعد از PREPARED، بعد از replaceهای کامل و قبل از COMMITTED، بعد از COMMITTED و هنگام cleanup به‌طور مستقل تست شد. |
| Recovery idempotency | **PASS در نقاط آزموده‌شده** | interruption حین restore و پس از ثبت ROLLED_BACK با اجرای مجدد تکمیل شد. |
| Rollback continuation | **PASS** | خطای restore برای `b.txt` مانع restore فایل `a.txt` نشد و Backupها برای retry حفظ شدند. |
| Missing/corrupted backup | **محتاطانه، ناقص** | manifest خراب/JSON نامعتبر artifactها را حفظ کرد؛ Backup خراب/ناقص به‌صورت per-entry unresolved می‌شود. Missing manifest اما Backupها را پاک می‌کند (FND-05). |
| Unrelated user content | **PARTIAL / Defective** | content hash متفاوت برای فایل مقصد محافظت می‌شود؛ missing existing file و identical new content درست تشخیص داده نمی‌شوند (FND-06). |
| Committed cleanup | **در process interruption آزموده‌شده PASS** | پس از COMMITTED، قطع هنگام حذف پوشهٔ Backup و retry بعدی، new files را نگه داشت و cleanup را تمام کرد. |
| Concurrency / lock | **Linux basic contention PASS** | process دوم در زمان lock process اول رد شد؛ پس از SIGKILL process اول، process جدید lock را گرفت. Race با Git checkout خارجی و Windows lock semantics آزموده نشده‌اند. |
| Filesystem / path safety | **Linux paths: partial** | symlink/non-regular file و `..`/absolute/backslash رد می‌شوند؛ Windows junction بررسی نشده و FND-08 مطرح است. TOCTOU filesystem race نیز به‌طور کامل مهار نشده است. |
| Metadata preservation | **Partial** | byte content و mode بیت‌های فایل موجود ذخیره می‌شوند؛ owner/ACL/xattrs/timestamps و Windows attributes به‌طور کامل snapshot/restore نمی‌شوند. در سورس‌های عادی پروژه اثر عملی ممکن است کم باشد، اما معادل byte+mode نیست. |

### Interruption points که مستقلاً آزموده شدند

- قبل از persist شدن PREPARED: cleanup بدون تغییر مقصدها — PASS.
- بعد از persist شدن PREPARED و قبل از اولین replace: rollback — PASS.
- بعد از همهٔ destination replaceها و پیش از COMMITTED: rollback — PASS.
- بلافاصله پس از persist شدن COMMITTED: finalize و حفظ فایل‌های جدید — PASS.
- هنگام حذف پوشهٔ Backup در cleanup: finalize مجدد — PASS.
- هنگام persist شدن ROLLED_BACK در Recovery: اجرای مجدد و finalize — PASS.
- قطع Recovery بعد از یک restore: اجرای مجدد و تکمیل — PASS.
- Lock contention بین دو process و release پس از SIGKILL — PASS روی Linux.

### حالت‌هایی که defect یا limitation نشان دادند

- manifest حذف‌شده پس از hard crash: Backupها پاک و مقصد patched باقی می‌ماند — FAIL.
- مقصد موجود که بعد از crash توسط کاربر حذف شده: بی‌درنگ از Backup بازساخته می‌شود — FAIL.
- مقصد جدید که بعد از crash با محتوای یکسان توسط کاربر ایجاد شده: حذف می‌شود — FAIL.
- تغییر یک مقصد بعد از replace نهایی و قبل از COMMITTED: نصب با success ثبت و Backupها پاک می‌شوند — FAIL.
- تغییر HEAD بین بررسی اولیه و lock: Recovery پیش از تشخیص mismatch انجام می‌شود — FAIL.
- Windows junction/reparse-point behavior: NOT RUN؛ ریسک مشروط از source inspection.

## 5. Test and Evidence Matrix

**محیط:** Linux x86_64 · Python `3.13.5` · Git `2.47.3`  
Python 3.12 در محیط موجود نبود. Windows و GitHub Desktop در دسترس نبودند.

| Test / Qualification | Result | Environment | Evidence / Limitation |
|---|---|---|---|
| ZIP SHA-256 و archive integrity | PASS | Linux | Hash محاسبه‌شده دقیقاً با فایل checksum برابر بود؛ `unzip -t` بدون خطا. |
| `python -m unittest tests.test_candidate_worktree -v` | PASS | Linux / Python 3.13.5 / Git 2.47.3 | 15/15. |
| `python -m unittest tests.test_installer_safety -v` | PASS | Linux / Python 3.13.5 | 1/1؛ positive-control fsmonitor marker اجرا شد. |
| `python -m unittest tests.test_installer_transaction -v` | PASS | Linux / Python 3.13.5 | 8/8. |
| `python -m unittest tests.test_candidate_integration -v` | BLOCKED | Linux / Python 3.13.5 | `ModuleNotFoundError: No module named 'bridge'`; بسته source-transform است و `bridge.py` baseline را شامل نمی‌شود. |
| `python -m unittest tests.test_linked_worktree_support -v` | BLOCKED | Linux / Python 3.13.5 | همان محدودیت نبود `bridge.py`. |
| `python -m py_compile apply_patch.py candidate_worktree.py tests/*.py` | PASS | Linux / Python 3.13.5 | Syntax compilation موفق. |
| `python -m unittest discover -s tests -v` | PARTIAL | Linux / Python 3.13.5 | 24 تست موفق، 2 module import errors از نبود `bridge.py`. |
| Extra interruption-boundary tests | PASS | Linux / Python 3.13.5 | شش نقطهٔ اضافی قبل/بعد journal، پیش/پس از COMMITTED، حین cleanup و state update. |
| Extra POSIX lock contention test | PASS | Linux | process دوم رد شد؛ پس از kill شدن holder، lock آزاد و قابل‌گرفتن بود. |
| Missing-manifest recovery test | FAIL | Linux | بعد از crash واقعی، حذف manifest باعث حذف Backupها و باقی‌ماندن `patched-a` شد. |
| User-deleted existing destination test | FAIL | Linux | Recovery فایل حذف‌شده را از Backup بازساخت. |
| User-created identical new file test | FAIL | Linux | Recovery فایلی با hash برابر `new_sha256` را حذف کرد. |
| Final hash before COMMITTED test | FAIL | Linux | تغییر فایل بعد از آخرین replace نادیده گرفته شد؛ تابع success داد و Backupها حذف شدند. |
| HEAD-check ordering test | FAIL | Linux / controlled run_git sequence | Recovery قبل از بررسی دوم HEAD انجام شد. |
| Windows directory junction test | NOT RUN | Windows unavailable | Source guard فقط `S_ISLNK` را بررسی می‌کند؛ junction path جداگانه‌ای است. |
| Python 3.12 full suite | NOT RUN | Python 3.12 unavailable | محیط فقط Python 3.13.5 داشت؛ پروژه `>=3.12,<3.13` را اعلام می‌کند. |
| Windows/GitHub Desktop operational qualification | BLOCKED | Windows unavailable | GitHub Desktop bundled Git، Tkinter و Worktree selector در این محیط وجود نداشت. |

## 6. Exact-Baseline Integration

### هویت baseline

از طریق GitHub read-only connector دوباره تأیید شد:

- Commit: `78cf41866b11bb9d18804b8e66c988fcbd6241a5`
- Commit message: `Merge pull request #9 from rezahh107/release/v0.4.4`
- Root tree: `1972065bfbc2d7508744a21e8f5d470d626d6056`
- Recursive tree entries: 30؛ `truncated=false`.
- `pyproject.toml`: version `0.4.4` و `requires-python = ">=3.12,<3.13"`.
- `bridge.py`: header صریح Protocol 3 و `VERSION = "0.4.4"`.
- هر 11 مسیر موجودی که Manifest برای patch اعلام می‌کند در tree دقیق baseline وجود دارند.

### وضعیت integration واقعی

| فعالیت | وضعیت |
|---|---|
| Remote commit و tree دقیق تأیید شد | **PASS** |
| Local disposable checkout از exact SHA ساخته شد | **BLOCKED** |
| Installer روی exact baseline اجرا شد | **NOT RUN** |
| Git diff کامل خروجی بررسی شد | **NOT RUN** |
| تعداد 11 فایل patched و 4 فایل added در checkout واقعی تأیید شد | **NOT RUN**؛ فقط Manifest و tree بررسی شدند |
| `bridge.py` و `app.py` تولیدشده compile شدند | **NOT RUN** |
| Integration و linked-worktree tests روی برنامهٔ تولیدشده اجرا شدند | **BLOCKED** |
| Existing Bridge regression suite اجرا شد | **NOT RUN** |

تلاش برای دریافت archive/checkout از محیط Linux به‌دلیل DNS/network ناکام بود. بنابراین remote identity و tree تأیید شده‌اند، اما checkout واقعی در runtime ساخته نشده و هیچ ادعای نصب/Integration مطرح نمی‌شود. Baseline دیگری جایگزین نشده است.

### Inventory اعلام‌شده در Manifest

**11 فایل موجود برای patch:**

- `bridge.py`
- `app.py`
- `pyproject.toml`
- `uv.lock`
- `scripts/release_package.py`
- `tests/qualify_delivery.py`
- `tests/test_release.py`
- `tests/test_bridge.py`
- `tests/qualify_desktop_git.py`
- `README.md`
- `SPECIALIST.md`

**4 فایل جدید برای افزودن:**

- `candidate_worktree.py`
- `tests/test_candidate_worktree.py`
- `tests/test_candidate_integration.py`
- `tests/test_linked_worktree_support.py`

ZIP شامل 11 فایل package است؛ `apply_patch.py` و `tests/test_installer_safety.py` و `tests/test_installer_transaction.py` package-only هستند و طبق Manifest به Repository مقصد افزوده نمی‌شوند.

## 7. End-to-End Readiness

| مرحلهٔ workflow | وضعیت | شواهد |
|---|---|---|
| Owner روی `main`/`master` برنامه را باز می‌کند | NOT VERIFIED | Tkinter app runtime اجرا نشد. |
| Snapshot capture | NOT VERIFIED | `bridge.py` baseline محلی و patched در دسترس نبود. |
| Protocol 3 Mission generation | NOT VERIFIED | تست integration که `bridge.mission()` را فراخوانی می‌کند import نمی‌شود. |
| Mission review | NOT VERIFIED | UI end-to-end اجرا نشد. |
| Candidate Worktree creation | **VERIFIED WORKING — helper level** | 15 تست Candidate با Git واقعی و temporary repositories؛ `main` و `master` helper paths پوشش داده شدند. |
| Mission Apply داخل Candidate | NOT VERIFIED | integration به `bridge.py` نیاز دارد. |
| Original checkout preservation | **VERIFIED WORKING — helper level** | تست‌های helper branch/HEAD/index و tracked-tree invariants را کنترل می‌کنند؛ E2E برنامه تأیید نشده. |
| Tkinter Candidate folder action | NOT VERIFIED | UI test package در integration module مسدود است. |
| GitHub Desktop visibility/selection | NOT VERIFIED | Windows/GitHub Desktop وجود نداشت. |
| Owner local Candidate commit | NOT VERIFIED | هیچ qualification عملیاتی Windows اجرا نشد. |
| No automatic commit/push/merge/PR/release | Source-level design retained; runtime NOT VERIFIED | کد Candidate تغییرات را uncommitted نگه می‌دارد؛ عملیات GitHub انجام نشد. |

## 8. Required Corrections

### Mandatory

1. **FND-05:** missing manifest را fail-closed مدیریت کنید. اگر Backup یا transaction directory وجود دارد، آن‌ها را بدون manifest پاک نکنید.
2. **FND-06:** missing destination برای فایلی که قبل از نصب موجود بوده، ambiguity/unresolved باشد؛ restore خودکار نکنید. برای فایل‌های جدید، hash به‌تنهایی مالکیت را ثابت نمی‌کند؛ روش ownership قابل‌اعتماد یا refusal در حالت مبهم لازم است.
3. **FND-07:** قبل از ثبت `COMMITTED` تمام destinationها را دوباره با `new_sha256` تطبیق دهید. در صورت drift، Backupها را حفظ کنید و success اعلام نکنید.
4. **FND-08:** مسیرهای Windows junction/reparse-point را مانند symlink رد کنید و path confinement را روی مسیر canonical اعمال کنید.
5. **FND-09:** بلافاصله پس از گرفتن installer lock و قبل از Recovery، HEAD دقیق را دوباره بررسی کنید.

### Optional hardening

- Journal را به inventory ثابت destinationهای مجاز v0.4.5 bind کنید؛ صرف relative-path syntax برای journal قابل‌اعتماد کافی نیست.
- نام `.git` را با مقایسهٔ case-insensitive در Windows و macOS نیز محافظت کنید؛ `.GIT` نباید به‌عنوان مقصد عادی پذیرفته شود.
- برای cleanup، تنها Backupهایی را حذف کنید که با entries ثبت‌شده در journal مطابقت دقیق دارند؛ صرف regex نام فایل کافی نیست.
- برای Candidate sidecar در صورت نیاز به power-loss persistence، پس از `os.replace()`، parent directory نیز fsync شود.

### Missing operational evidence

- اجرای v0.3.0 Installer روی disposable checkout دقیق `78cf41866b11bb9d18804b8e66c988fcbd6241a5`.
- بررسی diff کامل و اجرای integration و Bridge regression tests.
- Python 3.12.
- Windows با Python 3.12 و GitHub Desktop bundled Git.
- junction/reparse-point regression و Windows lock/recovery interruption tests.
- Tk Snapshot → Protocol 3 Mission → Candidate Apply → GitHub Desktop → local Owner commit.

## 9. Final Acceptance Recommendation

1. **آیا v0.3.0 در سطح package از نظر فنی sound است؟** خیر، هنوز نه به‌طور کامل. هستهٔ transaction در مسیرهای متعارف خوب عمل می‌کند، اما چند مسیر بازیابی و path safety قابل‌توجه باقی است.
2. **آیا FND-04 کاملاً حل شده است؟** خیر؛ **Partially Resolved**. hard process interruption در مسیرهای استاندارد تست‌شده مدیریت می‌شود، اما missing journal و تغییرات هم‌زمان/میانی می‌توانند Recovery را ناامن کنند.
3. **آیا برای exact-baseline integration qualification آماده است؟** پس از اصلاح FND-05 تا FND-09 و تست مجدد package-level؛ در وضعیت فعلی پیش از integration باید اصلاح شود.
4. **آیا آمادهٔ پذیرش به‌عنوان v0.4.5 است؟** خیر. Python 3.12، exact-baseline installation، generated diff، Bridge integration، Windows و GitHub Desktop هنوز تأیید نشده‌اند.
5. **کوچک‌ترین اقدام بعدی چیست؟** یک correction patch محدود برای پنج finding بالا (بدون تغییر Candidate Worktree architecture)، سپس اجرای دوبارهٔ transaction failure suite؛ پس از سبزشدن آن، Installer روی disposable checkout دقیق baseline اعمال و diff واقعی بررسی شود.

**هیچ تغییری در ZIP، Repository واقعی یا GitHub انجام نشد. هیچ branch، commit، tag، PR، merge، push یا release ایجاد نشد. v0.4.5 پذیرفته یا منتشر نشده است.**