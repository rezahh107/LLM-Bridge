# گزارش ممیزی مستقل مهندسی — LLM-Bridge Native Main Support v0.4.0-CANDIDATE

**حکم نهایی: `RETURN TO ENGINEERING FOR CORRECTIONS`**

**دامنه:** ممیزی فقط‌خواندنی بستهٔ `LLM-Bridge-Native-Main-Support-v0.4.0-CANDIDATE.zip`، تست‌های همراه و بازتولید مستقل مسیرهای حساس. هیچ فایل داخل ZIP یا Repository تغییر داده نشد.

---

## A. خلاصهٔ اجرایی

نسخهٔ v0.4.0 پیشرفت واقعی نسبت به v0.3.0 دارد: اعتبارسنجی قفل‌شدهٔ HEAD، journal با وضعیت‌های متعدد، terminal marker، تست‌های process-kill و محافظت بهتر از reparse pointها اضافه شده‌اند. بخش بزرگی از سناریوهای اعلام‌شده نیز در تست‌های مستقل Pass شدند.

بااین‌حال، ادعای «Recovery تعارض‌محور و امن در برابر تغییرات مستقل کاربر» هنوز قابل‌قبول نیست. چهار مسیر خطرناک با استفاده از توابع production در بسته بازتولید شد:

1. **File identity مبتنی بر `(st_dev, st_ino)` قابل reuse است.** پس از حذف فایل staged و ایجاد مجدد فایلی با همان محتوا، فایل‌سیستم آزمایش‌شده همان inode را بلافاصله reuse کرد. Recovery فایل مستقل کاربر را transaction-owned تشخیص داد و آن را حذف یا با نسخهٔ قدیمی جایگزین کرد.
2. **Recovery یک TOCTOU بین snapshot نهایی و `os.replace()` دارد.** تغییر کاربر درست پیش از replace از بین رفت؛ Recovery با وجود آن `ROLLED_BACK` موفق گزارش کرد.
3. **Path containment روی POSIX در برابر تعویض هم‌زمان parent directory مقاوم نیست.** یک race بین بررسی `lstat` و عملیات path-based باعث شد فایل خارج از Repository بازنویسی شود.
4. **قفل Installer مانع تغییر HEAD توسط Git خارجی نیست.** یک `git switch` واقعی پس از آخرین `state_guard()` و هنگام ثبت `COMMITTED` موفق شد؛ Installer با HEAD جدید، نصب را موفق اعلام کرد و Backupها را پاک کرد.

همچنین final verification یک فاصلهٔ زمانی تا نوشتن `COMMITTED` دارد؛ در این فاصله تغییر مقصد می‌تواند باعث شود Installer موفقیت را گزارش کند، درحالی‌که مقصد دیگر با خروجی مورد انتظار برابر نیست.

بنابراین این بسته هنوز برای Integration Qualification به‌عنوان یک Candidate قابل اتکا نیست؛ ابتدا باید یافته‌های مالکیت فایل، TOCTOU، containment و race مربوط به HEAD اصلاح شوند.

## B. تأیید هویت و یکپارچگی بسته

| مورد | نتیجه |
|---|---|
| ZIP | سالم؛ `ZipFile.testzip()` مقدار `None` برگرداند |
| اندازهٔ ZIP | 63,908 bytes |
| SHA-256 خارجی | `eda4f76c980e8e6d0a3f3489326860c064e87665223ac0376e301ffba4ca4590` |
| تطبیق SHA-256 | PASS؛ با فایل `.zip.sha256` برابر است |
| checksum داخلی | 12 از 12 فایل PASS |
| فایل‌های ZIP | 13 فایل؛ مطابق `package_files` در Manifest |
| فایل undeclared در ZIP | مشاهده نشد |
| ماهیت بسته | Source-transform installer، نه توزیع کامل برنامه |

`bridge.py` و `app.py` عمداً در ZIP نیستند؛ Installer آن‌ها را از baseline هدف transform می‌کند. Manifest یازده فایل موجود برای اصلاح و چهار فایل جدید را اعلام می‌کند. این inventory از روی declarationهای `source_files` و `new_files` در Installer نیز قابل مشاهده است، اما به‌دلیل عدم اجرای Installer روی checkout محلی exact baseline، Git diff واقعی تولیدشده بررسی نشد.

## C. ارزیابی Findings قبلی

| Finding | وضعیت قبلی | نتیجهٔ مستقل | توضیح |
|---|---|---|---|
| FND-01 | Resolved | **RESOLVED در سطح package** | `mkstemp` یکتا، write loop، fsync، close پیش از `os.replace` و حفظ رکورد قبلی دیده شد؛ 15 تست Candidate Pass شدند. Directory-fsync برای دوام در برابر قطع برق در این بخش وجود ندارد، اما retry defect قبلی رفع شده است. |
| FND-02 | Resolved | **RESOLVED** | مسیر runtime اجرای Git در Installer از `run_git()` عبور می‌کند؛ `-c core.fsmonitor=false` و پاک‌سازی متغیرهای routing/config دیده شد. تست marker-writing با positive control Pass شد. |
| FND-04 | Partially resolved | **PARTIALLY RESOLVED** | تست‌های process termination و restart recovery موفق‌اند، اما raceهای FND-06، FND-07 و FND-08 همچنان می‌توانند دادهٔ مستقل را تغییر دهند. |
| FND-05 | New | **RESOLVED در سطح package، با محدودیت** | Manifest ناقص/خراب بدون terminal marker باعث fail-closed و نگهداری backup می‌شود؛ terminal marker برای مرحلهٔ cleanup به‌عنوان شاهد دوم بررسی می‌شود. حذف کل transaction directory خارج از حفاظت این مدل است. |
| FND-06 | New | **STILL PRESENT / PARTIALLY RESOLVED** | ترکیب hash و file identity تغییرات متداول را می‌گیرد، اما inode reuse و race بین check و replace مالکیت را بی‌اعتبار می‌کند. |
| FND-07 | New | **PARTIALLY RESOLVED** | تغییر مقصد پیش از اجرای verifier تشخیص داده می‌شود؛ اما فاصلهٔ پس از verifier و پیش از ثبت COMMITTED باقی است و false success بازتولید شد. |
| FND-08 | New | **NOT RESOLVED در سطح عمومی؛ Windows NOT QUALIFIED** | تست junction واقعی Skip شد. علاوه بر آن، path-based mutation روی POSIX در برابر تعویض parent directory آسیب‌پذیر است و خارج از Repository را بازنویسی کرد. |
| FND-09 | New | **PARTIALLY RESOLVED** | ترتیب validation پس از lock درست شده است، اما lock با GitHub Desktop یا Git خارجی مشترک نیست؛ تغییر HEAD پس از آخرین state guard و پیش از COMMITTED بازتولید شد. |

## D. یافته‌های جدید و بازتولیدشده

### FND-10 — Reuse شدن inode باعث تشخیص اشتباه مالکیت فایل مستقل می‌شود

- **Severity:** High
- **Status:** Reproduced
- **Affected code:** `apply_patch.py:160-174`, `apply_patch.py:905-918`, `apply_patch.py:979-989`, `apply_patch.py:991-1021`

**شرح فنی:**

تابع `_same_identity()` مالکیت را بر اساس برابری `device` و `file_id` تعیین می‌کند. Recovery علاوه بر hash، هویت فایل را نیز مقایسه می‌کند؛ اما شناسهٔ inode در POSIX پس از unlink شدن قابل reuse است. نگه‌داشتن staged identity در Manifest به‌تنهایی تضمین نمی‌کند که آن inode هنوز متعلق به همان فایل staged باشد.

**بازتولید مستقل:**

1. تراکنش واقعی `apply_file_transaction()` در subprocess تا پس از جایگزینی مقصد اجرا و با `os._exit()` متوقف شد.
2. فایل مقصد حذف شد.
3. فایل جدیدی با محتوای بایت‌به‌بایت یکسان ساخته شد.
4. در محیط آزمایش‌شده، فایل‌سیستم همان `(st_dev, st_ino)` قبلی را بلافاصله reuse کرد.
5. `recover_transaction()` فایل جدید را به‌عنوان فایل متعلق به تراکنش تشخیص داد و آن را حذف کرد. در سناریوی مقصد موجود نیز نسخهٔ مستقل کاربر با Backup قدیمی جایگزین شد.

نمونهٔ نتیجهٔ واقعی: شناسهٔ staged و فایل تازه‌ساخته‌شده هر دو `device=27, file_id=786916` بودند؛ Recovery با نتیجهٔ `ROLLED_BACK` فایل مستقل را حذف کرد.

**پیامد:** حذف یا بازنویسی دادهٔ مستقل کاربر، برخلاف ادعای FND-06.

**اصلاح لازم:** اتکا به inode/hash به‌تنهایی کافی نیست. باید هویت transaction-owned پس از rename نیز در برابر reuse پایدار بماند؛ برای نمونه، یک ownership anchor پایدار از همان file object تا پایان تراکنش، یا سازوکاری معادل با تضمین معتبر پلتفرم. اگر مالکیت قطعی قابل اثبات نیست، Recovery باید conflict اعلام کند و مقصد را تغییر ندهد.

**Regression لازم:** crash پس از replace، حذف مقصد، ایجاد مجدد همان محتوا با inode reuse، سپس Recovery؛ برای فایل جدید و موجود.

### FND-11 — Recovery بین آخرین بررسی و جایگزینی، ویرایش کاربر را overwrite می‌کند

- **Severity:** High
- **Status:** Reproduced
- **Affected code:** `apply_patch.py:964-977`؛ مسیر مشابه حذف فایل جدید در `apply_patch.py:980-985`

**شرح فنی:**

Recovery مقصد را در خطوط 964–967 با staged identity و digest بررسی می‌کند؛ سپس در خط 973، `os.replace(restore_temp, destination)` را اجرا می‌کند. بین این دو عملیات، مقصد باز نگه داشته نشده و mutation به‌صورت compare-and-swap انجام نمی‌شود. Installer lock نیز مانع یک Editor یا Process خارجی نیست.

**بازتولید مستقل:**

1. تراکنش پس از جایگزینی مقصد crash شد.
2. در Recovery، درست در لحظهٔ فراخوانی `os.replace()`، یک ویرایش مستقل به مقصد نوشته شد.
3. سپس `os.replace()` اصلی اجرا شد.
4. Recovery نتیجهٔ `ROLLED_BACK` داد و محتوای جدید کاربر با نسخهٔ original جایگزین شده بود.

**پیامد:** از بین رفتن ویرایش کاربر در حالی که Recovery موفق گزارش می‌شود.

**اصلاح لازم:** قبل از mutation باید راهکاری وجود داشته باشد که state مورد بررسی را تا خود عملیات تغییرناپذیر/قابل‌تطبیق نگه دارد؛ صرفاً recheck نزدیک‌تر به `os.replace()` کافی نیست. اگر platform primitive مناسب برای compare-and-swap وجود ندارد، رفتار باید fail-closed باشد و محدودیت concurrent writers صریحاً اعمال شود.

**Regression لازم:** injection تغییر مقصد دقیقاً پس از آخرین snapshot و پیش از replace؛ برای `os.replace`، unlink مقصد جدید و مسیر `keep-current`.

### FND-12 — تعویض parent directory می‌تواند write را از Repository خارج کند

- **Severity:** High
- **Status:** Reproduced
- **Affected code:** `apply_patch.py:186-200`, `apply_patch.py:246-260`, `apply_patch.py:1073-1103`, `apply_patch.py:1228-1248`

**شرح فنی:**

`_repo_destination()` parentها را با `lstat()` بررسی می‌کند. روی POSIX، `_destination_guard()` پس از این بررسی هیچ directory descriptor یا handleای را pin نمی‌کند و path معمولی را yield می‌کند. عملیات بعدی همچنان path-based (`open`، `os.replace` و `unlink`) است. تعویض parent با symlink بین validation و mutation می‌تواند مقصد و source path را به یک directory بیرونی هدایت کند.

**بازتولید مستقل:**

1. مقصد در `repo/sub/target.txt` قرار گرفت و یک فایل victim در `outside/target.txt` ایجاد شد.
2. درست هنگام `os.replace()`، دایرکتوری `repo/sub` به `sub.saved` تغییر نام داده شد و symlink `repo/sub → outside` ساخته شد.
3. stage file تراکنش به‌صورت hard link در مسیر temporary بیرونی قرار گرفت تا source path همچنان همان file identity را resolve کند.
4. `os.replace(repo/sub/temp, repo/sub/target.txt)` از symlink عبور کرد و `outside/target.txt` را با محتوای patch جایگزین کرد.
5. Installer بعداً ناهماهنگی مقصد داخلی را تشخیص داد و rollback کرد؛ ولی فایل بیرونی قبلاً overwrite شده بود.

**پیامد:** نوشتن خارج از مرز Repository و از دست رفتن محتوای فایل بیرونی. پیام «original checkout was restored» این side effect بیرونی را پوشش نمی‌دهد.

**اصلاح لازم:** عملیات باید نسبت به directory handle/descriptor معتبر انجام شوند، نه مسیرهایی که پس از بررسی دوباره resolve می‌شوند. در POSIX، استفاده از descriptor-relative traversal و mutation با no-follow semantics لازم است؛ در Windows نیز handle-pinned pathها باید با identity ثبت‌شده تطبیق داده شوند. اگر containment قابل تضمین نیست، مسیر باید قبل از هر mutation رد شود.

**Regression لازم:** parent swap به symlink در فاصلهٔ validation تا stage creation، replace، rollback و cleanup؛ بررسی عدم تغییر هر فایل بیرونی.

### FND-13 — فاصلهٔ final verification تا COMMITTED باعث false success می‌شود

- **Severity:** Medium
- **Status:** Reproduced
- **Affected code:** `apply_patch.py:1106-1117`, `apply_patch.py:1256-1265`, `apply_patch.py:1279-1283`, `apply_patch.py:2187-2190`

**شرح فنی:**

`_verify_committed_destinations()` اجرا می‌شود؛ سپس `state_guard()` فراخوانی می‌شود و بعد Manifest با وضعیت `COMMITTED` نوشته می‌شود. تغییر مقصد پس از اتمام verification و درست پیش از نوشتن COMMITTED در این فاصله دیده نمی‌شود.

**بازتولید مستقل:**

با hook کردن `_atomic_json_write()`، در فراخوانی‌ای که `state == COMMITTED` بود، مقصد به محتوای مستقل کاربر تغییر کرد و سپس نوشتن manifest ادامه یافت. `apply_file_transaction()` به‌صورت عادی برگشت؛ cleanup با پیام `patch is committed, but transaction cleanup is pending` شکست خورد و transaction artifacts باقی ماندند. مسیر `main()` پس از بازگشت تابع، پیام موفقیت `Patched ...` و exit code صفر را صادر می‌کند.

**پیامد:** به Owner گفته می‌شود نصب موفق بوده، درحالی‌که فایل مقصد با خروجی مورد انتظار برابر نیست. Backupها در این reproduction حذف نشدند؛ بنابراین finding فعلی false success و cleanup-pending است، نه اثبات از دست رفتن Backup.

**اصلاح لازم:** نتیجهٔ COMMITTED و موفقیت CLI باید به verification واقعی و وضعیت cleanup/attestation متصل باشد. در صورت عدم تطبیق مقصد، Installer نباید پیام موفقیت و exit code صفر بدهد. محدودیت تغییرات هم‌زمان پس از نقطهٔ commit باید شفاف و قابل تشخیص باشد.

**Regression لازم:** تغییر فایل پس از پایان verifier و قبل از atomic write مربوط به COMMITTED؛ بررسی status خروجی، وجود recovery artifacts و عدم اعلام موفقیت.

### FND-14 — HEAD می‌تواند پس از آخرین state guard و پیش از COMMITTED عوض شود

- **Severity:** Medium
- **Status:** Reproduced
- **Affected code:** `apply_patch.py:2095-2111`, `apply_patch.py:1256-1265`, `apply_patch.py:1285-1346`

**شرح فنی:**

اعتبارسنجی HEAD پس از lock و چندین بار در طول تراکنش انجام می‌شود؛ این اصلاح مهمی نسبت به ترتیب قبلی است. بااین‌حال lock فقط بین اجرای LLM-Bridge و Recovery مشترک است و Git خارجی آن را رعایت نمی‌کند. پس از آخرین `state_guard()` و پیش از persist شدن COMMITTED، branch switch ممکن است رخ دهد. پس از این نقطه، transaction cleanup نیز HEAD را دوباره بررسی نمی‌کند.

**بازتولید مستقل:**

یک Git repository موقت واقعی با دو branch دارای tree یکسان ساخته شد. در فراخوانی نوشتن وضعیت COMMITTED، یک subprocess واقعی `git switch other` اجرا کرد. Switch موفق شد؛ `apply_file_transaction()` موفق برگشت، فایل patch‌شده باقی ماند و transaction artifacts پاک شدند، درحالی‌که HEAD دیگر commit اولیه نبود.

**پیامد:** patch می‌تواند با source identity متفاوت از baseline پذیرفته و به‌عنوان موفق گزارش شود.

**اصلاح لازم:** حداقل state guard باید بعد از commit-intent/در نقطهٔ نهایی و پیش از حذف Backupها نیز اعمال شود. بااین‌حال، هیچ application-level lock نمی‌تواند GitHub Desktop یا Git خارجی را مجبور به رعایت همان lock کند. تضمین نهایی باید با revalidation چندمرحله‌ای، نگه‌داشتن Backup تا تأیید نهایی و گزارش fail-closed طراحی شود؛ raceهای باقی‌مانده باید صریحاً بیان شوند.

**Regression لازم:** اجرای `git switch` خارجی بین آخرین state guard و COMMITTED؛ بررسی عدم پاک‌شدن Backup و عدم گزارش موفقیت برای HEAD متفاوت.

## E. ارزیابی Transaction و Recovery State Machine

### E.1 مسیر نصب

از روی کد، ترتیب عمده چنین است:

1. ثبت شناسهٔ root و Git metadata directory.
2. ساخت transaction directory و sync کردن Git directory.
3. ساخت `backups/`.
4. نوشتن manifest با `PREPARING` و flush/fsync.
5. نوشتن backupها، fsync هر فایل و fsync پوشهٔ backup.
6. خواندن و hash-check همهٔ backupها.
7. persist کردن `PREPARED`.
8. ساخت stage temp با نام تصادفی، ثبت identity و readiness در manifest.
9. تطبیق مقصد با original identity/hash و `os.replace()` stage به مقصد.
10. persist کردن `COMMITTING`، بررسی همهٔ مقصدها و سپس persist کردن `COMMITTED`.
11. ساخت terminal marker و cleanup.

این طراحی از نظر ترتیب backup پیش از اولین replacement، نسبت به v0.3.0 قوی‌تر است. در Linux، file fsync و directory fsync در مسیرهای اصلی دیده شد.

### E.2 مسیر Recovery

Recovery:
- قبل از rollback، Backupهای لازم را validate می‌کند.
- در جهت معکوس روی entryها حرکت می‌کند.
- conflict را برای فایل missing یا independent identity/content گزارش می‌کند.
- برای هر restoration، temp یکتا می‌سازد و وضعیت آن را در manifest ثبت می‌کند.
- بعد از rollback، original state را دوباره بررسی و سپس `ROLLED_BACK` را ثبت می‌کند.
- terminal marker را پیش از حذف Backupها تولید می‌کند.

تست‌های قطع فرایند در PREPARING، replacement، recovery، `COMMITTING`، terminal state و cleanup عمدتاً Pass شدند. این امر restartability مسیرهای تست‌شده را تأیید می‌کند، اما ایمنی در برابر raceهای بین filesystem check و path-based mutation را ثابت نمی‌کند.

### E.3 دوام پلتفرمی

در `apply_patch.py:52-63`، `_fsync_directory()` روی Windows عمداً no-op است. بنابراین حتی اگر file fsync انجام شود، package ادعای دوام کامل namespace در برابر power loss روی Windows ندارد؛ این محدودیت در مستندات نیز ذکر شده است. Windows replacement، lock و reparse behavior در این محیط اجرا نشدند.

### E.4 Lock و Repository identity

ترتیب HEAD validation پس از lock درست‌تر شده و concurrency میان دو اجرای همین Installer در Linux تست شده است. اما lock advisory است و GitHub Desktop یا Git دیگر آن را نمی‌شناسند. بازتولید FND-14 نشان داد این صرفاً یک توضیح نظری نیست؛ تغییر HEAD در پنجرهٔ مشخصی پس از آخرین guard امکان‌پذیر است.

## F. ارزیابی Findings قبلی به تفکیک شواهد

### FND-01 — Sidecar

- فایل: `candidate_worktree.py:99-139`
- temporary یکتا با `mkstemp` در پوشهٔ مقصد ساخته می‌شود.
- حلقهٔ `os.write` short write را مدیریت می‌کند.
- descriptor fsync و سپس close می‌شود.
- `os.replace` فقط پس از نوشتن کامل اجرا می‌شود.
- cleanup فقط temporary همان اجرا را هدف می‌گیرد.
- تست‌های write/fsync/replace failure و retry در Candidate suite اجرا شدند.

نتیجه: ایراد retry قبلی رفع شده است. Hard power-loss durability برای directory entry تغییر Sidecar تأیید نشده، اما این موضوع بازتولید FND-01 نیست.

### FND-02 — fsmonitor

- فایل: `apply_patch.py:24-41`
- `run_git()` از `-c core.fsmonitor=false` استفاده می‌کند.
- متغیرهای اصلی Git repository-routing/config از environment حذف می‌شوند.
- جست‌وجوی source برای subprocessهای Installer نشان داد اجرای Git فعال از همین wrapper عبور می‌کند؛ `Popen`های دیگر برای بازکردن پوشه‌اند و `check_output`های Git در متن test transformation قرار دارند.
- regression marker test با positive control PASS شد.

نتیجه: FND-02 حل‌شده است.

### FND-05 — Manifest

- فایل: `apply_patch.py:612-705`
- اگر manifest غایب و terminal marker هم غایب باشد، transaction directory غیرخالی به‌عنوان مبهم شناخته و backupها حفظ می‌شوند.
- manifest خراب با نبود terminal marker باعث fail-closed می‌شود.
- terminal marker مقصدها، repository identity و manifest digest را بررسی می‌کند.
- cleanup فقط پس از terminal marker معتبر مجاز است.

نتیجه: سناریوهای اعلام‌شدهٔ حذف/خرابی manifest در تست‌ها درست عمل کردند. backup artifacts در یک transaction directory قرار دارند؛ حذف کامل کل directory توسط عامل خارجی از طریق سازوکار دیگری قابل کشف نیست و خارج از سناریوی process interruption معمولی است.

## G. ماتریس تست و شواهد

### G.1 محیط

| مشخصه | مقدار |
|---|---|
| OS | Linux 6.18.64 x86_64 |
| glibc | 2.41 |
| Python | 3.13.5 |
| Git | 2.47.3 |
| Python 3.12 | در دسترس نبود |
| Windows | در دسترس نبود |
| GitHub Desktop | در دسترس نبود |
| Local exact-baseline checkout | در دسترس نبود |

### G.2 فرمان‌ها و نتایج واقعی

| فرمان | نتیجه | شواهد |
|---|---|---|
| `python -m unittest tests.test_candidate_worktree -v` | PASS | 15/15 |
| `python -m unittest tests.test_installer_safety -v` | PASS | 1/1 |
| `python -m unittest tests.test_installer_transaction -v` | PASS | 8/8 |
| `python -m unittest tests.test_installer_integrity -v` | PASS با Skip | 23 PASS، یک Windows-only Skip |
| `python -m py_compile apply_patch.py candidate_worktree.py tests/*.py` | PASS | بدون خطای syntax |
| `python -m unittest tests.test_candidate_integration -v` | BLOCKED | `ModuleNotFoundError: No module named 'bridge'` |
| `python -m unittest tests.test_linked_worktree_support -v` | BLOCKED | `ModuleNotFoundError: No module named 'bridge'` |
| `python -m unittest discover -s tests -v` | PARTIAL | 50 entry: 47 PASS، یک Skip، دو Import Error |

دو خطای Import مربوط به ماژول‌های integration هستند که عمداً به `bridge.py` baseline نیاز دارند؛ چون source-transform package فایل پایه را درون خود ندارد، این خطاها defect مستقل محصول نیستند، ولی Integration evidence نیز محسوب نمی‌شوند.

### G.3 بازتولیدهای adversarial خارج از تست‌های بسته

| سناریو | نتیجه |
|---|---|
| حذف مقصد staged و ایجاد مجدد همان bytes با inode reuse | **بازتولید شد؛ فایل مستقل حذف/بازنویسی شد** |
| تغییر کاربر درست پیش از `os.replace` در Recovery | **بازتولید شد؛ تغییر کاربر overwrite شد** |
| تعویض parent با symlink به بیرون از Repository در فاصلهٔ guard تا replace | **بازتولید شد؛ فایل بیرونی overwrite شد** |
| ویرایش مقصد هنگام persist شدن COMMITTED، بعد از final verification | **بازتولید شد؛ تابع موفق برگشت و cleanup pending هشدار داد** |
| `git switch` خارجی بین آخرین state guard و COMMITTED | **بازتولید شد؛ Installer با HEAD متفاوت موفق برگشت** |

این بازتولیدها با monkeypatch و subprocess فقط در fixtureهای موقت انجام شدند؛ فایل‌های بسته و Repository واقعی تغییر نکردند.

## H. Exact-Baseline و Operational Qualification

### H.1 Remote baseline

از طریق GitHub Read-only Connector تأیید شد:

- Repository: `rezahh107/LLM-Bridge`
- Commit: `78cf41866b11bb9d18804b8e66c988fcbd6241a5`
- Root tree: `1972065bfbc2d7508744a21e8f5d470d626d6056`
- Recursive tree entries: 30، `truncated=false`
- `pyproject.toml` blob: `072c36ad7c4915ac2e23cdaa778e5a1e3bab3067`
- Version: `0.4.4`
- Python constraint: `>=3.12,<3.13`

### H.2 Local integration

| مرحله | وضعیت |
|---|---|
| Remote commit identity | VERIFIED READ-ONLY |
| Remote tree identity | VERIFIED READ-ONLY |
| Local checkout دقیق commit | BLOCKED |
| علت | `git ls-remote https://github.com/rezahh107/LLM-Bridge.git` با `Could not resolve host: github.com` شکست خورد |
| اجرای Installer | NOT RUN |
| Diff واقعی تولیدشده | NOT INSPECTED |
| Syntax فایل generated bridge.py/app.py | NOT RUN |
| Candidate Bridge integration tests | BLOCKED؛ baseline `bridge.py` محلی موجود نیست |
| Existing Bridge regression suite | NOT RUN روی برنامهٔ transform‌شده |

Remote tree verification جایگزین اجرای Installer روی checkout محلی نیست.

### H.3 Windows و GitHub Desktop

NOT RUN. Junction واقعی، Windows reparse behavior، File API و sharing modes، `msvcrt` lock، Windows replacement، قطع فرایند، Python 3.12، Tkinter، GitHub Desktop Worktree dropdown و local Owner commit آزمایش نشدند.

### H.4 End-to-end readiness

| مرحله | وضعیت |
|---|---|
| Snapshot از `main/master` از طریق Bridge | NOT VERIFIED |
| Protocol 3 Mission | NOT VERIFIED در برنامهٔ تولیدشده؛ Protocol در patch تغییر داده نشده است |
| Mission review | NOT VERIFIED |
| Candidate helper creation | VERIFIED WORKING در تست‌های helper روی Linux |
| Candidate creation از مسیر واقعی Bridge | NOT VERIFIED |
| Candidate Apply از مسیر واقعی Bridge | NOT VERIFIED |
| Original checkout preservation | VERIFIED در محدودهٔ helper tests؛ end-to-end NOT VERIFIED |
| Tkinter Candidate folder action | NOT VERIFIED |
| GitHub Desktop Worktree visibility/selection | NOT VERIFIED |
| Owner local commit | NOT VERIFIED |
| Push/merge/PR/release | انجام نشد؛ مجاز نیز نبود |

## I. اصلاحات لازم

### Mandatory

1. **FND-10:** بازطراحی شواهد ownership به‌نحوی که file-id reuse پس از unlink نتواند فایل مستقل را transaction-owned جلوه دهد. تست باید inode reuse را به‌صورت deterministic در filesystem مناسب ایجاد کند.
2. **FND-11:** حذف فاصلهٔ بررسی مالکیت تا replace/unlink یا fail-closed در برابر concurrent writers. تست باید تغییر را دقیقاً در این فاصله inject کند.
3. **FND-12:** استفاده از عملیات directory-handle/descriptor-relative و no-follow واقعی در تمام stage/replace/restore/delete/cleanup paths. تست symlink swap خارج از Repository باید روی POSIX اجرا شود؛ تست junction/reparse واقعی نیز روی Windows لازم است.
4. **FND-13:** جلوگیری از false success پس از شکست attestation/commit verification؛ CLI نباید `Patched...` و exit code صفر بدهد وقتی مقصد نهایی تأیید نشده است.
5. **FND-14:** تقویت binding به HEAD پس از آخرین guard و پیش از پاک‌سازی Backupها؛ سناریوی external Git switch باید regression test داشته باشد. محدودیت عدم هماهنگی با GitHub Desktop باید همچنان صریح اعلام شود.

### Missing operational evidence

1. اجرای Installer روی checkout موقت exact baseline.
2. بررسی کامل Git diff و inventory واقعی.
3. Syntax و integration tests روی `bridge.py` و `app.py` تولیدشده.
4. اجرای suite با Python 3.12 مطابق `pyproject.toml`.
5. Windows qualification واقعی با GitHub Desktop bundled Git.

### Optional

- بهبود گزارش CLI برای مسیرهای recovery conflict و cleanup pending.
- افزودن directory-fsync/FlushFileBuffers متناظر در پلتفرم‌هایی که API معتبرش در دسترس است؛ در غیر این صورت محدودیت power-loss durability صریح بماند.

## J. توصیهٔ نهایی

1. **آیا v0.4.0 از نظر package integrity درست بسته‌بندی شده است؟** بله؛ ZIP و checksumها صحیح‌اند.
2. **آیا FND-01 و FND-02 رفع شده‌اند؟** بله، در محدودهٔ رفتار تست‌شده.
3. **آیا FND-05 حل شده است؟** مسیر manifest missing/corrupt در تست‌های بسته fail-closed است.
4. **آیا FND-06 تا FND-09 کامل حل شده‌اند؟** خیر؛ FND-06، FND-07، FND-08 و race مربوط به FND-09 هنوز نقص دارند یا فقط جزئاً مهار شده‌اند.
5. **آیا v0.4.0 برای Integration Qualification بعدی آماده است؟** توصیه نمی‌شود تا ابتدا یافته‌های FND-10 تا FND-14 اصلاح شوند؛ به‌ویژه FND-12 و FND-10 مستقیماً خطر داده دارند.
6. **آیا نسخهٔ v0.4.5 پذیرفته شده است؟** خیر.

**کوچک‌ترین اقدام بعدی:** مهندسی باید FND-10 تا FND-14 را به‌صورت یک اصلاح یکپارچهٔ transaction/ownership/containment برطرف کند و تست‌های adversarial بالا را به suite اضافه کند. پس از ممیزی مستقل مجدد، مرحلهٔ Integration روی exact baseline و سپس Python 3.12/Windows آغاز شود.

---

## K. محدودهٔ عدم تغییر

- ZIP اصلی فقط خوانده و در مسیر موقت برای اجرا extract شد؛ خود فایل ZIP تغییر نکرد.
- هیچ فایل داخل بسته اصلاح نشد.
- هیچ فایل یا branch در Repository واقعی تغییر نکرد.
- هیچ commit، push، merge، PR، tag، release یا publication انجام نشد.
- هیچ مبنای جایگزینی به‌جای commit اعلام‌شده استفاده نشد.