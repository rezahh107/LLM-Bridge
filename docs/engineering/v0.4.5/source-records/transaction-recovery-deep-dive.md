# تحلیل عمیق شکست‌های Transaction & Recovery در LLM-Bridge v0.4.0

## هدف و مبنای تحلیل

این گزارش یک تحلیل معماری از Candidate واقعی `LLM-Bridge-Native-Main-Support-v0.4.0-CANDIDATE.zip` و گزارش ممیزی مستقل همان نسخه است. ZIP با SHA-256 اعلام‌شده تطبیق داده شد و فقط در مسیر موقت برای بازرسی استخراج شد. هیچ فایل بسته یا Repository تغییر نکرد.

مبنای محصول:

- Repository: `rezahh107/LLM-Bridge`
- Baseline: `78cf41866b11bb9d18804b8e66c988fcbd6241a5`
- Source: `0.4.4` → target `0.4.5`
- Mission Protocol: `3`
- بستهٔ مورد بررسی: source-transform installer، نه برنامهٔ کامل

مبنای کد در ارجاعات این گزارش، `apply_patch.py` و `candidate_worktree.py` داخل ZIP v0.4.0 است. شماره‌خط‌ها به همین نسخه اشاره می‌کنند.

---

# A. مدل علت ریشه‌ای

## A1. نتیجهٔ اصلی

مشکل بنیادی این سیستم «نبود یک Journal قوی‌تر» نیست. Journal و Backup برای بازیابی پس از توقف فرایند ضروری‌اند، اما به‌تنهایی سه سؤال متفاوت را حل نمی‌کنند:

1. **وضعیت پایدار چه بوده است؟** — مسئلهٔ durability و crash recovery.
2. **فایلی که اکنون در یک path دیده می‌شود واقعاً همان object متعلق به تراکنش است؟** — مسئلهٔ ownership continuity.
3. **بین بررسی وضعیت و mutation، هیچ عامل دیگری نتوانسته وضعیت را عوض کند؟** — مسئلهٔ atomic conditional mutation و concurrency.

v0.4.0 در سؤال اول پیشرفت مهمی دارد؛ اما سؤال دوم و سوم را با ترکیب `SHA-256 + (st_dev, st_ino/file_id) + recheck نزدیک به os.replace()` پاسخ می‌دهد. این ترکیب در محیط آرام، crash-only و بدون writer خارجی مفید است؛ اما مالکیت پایدار و mutation شرطی اتمیک را در برابر تغییر هم‌زمان تضمین نمی‌کند.

مسئلهٔ چهارم نیز باقی است: تغییر ۱۵ فایل با ۱۵ جایگزینی مستقل، حتی اگر هر `os.replace()` اتمیک باشد، یک commit اتمیک چندفایلی نیست. Journal می‌تواند بعد از crash وضعیت را به عقب برگرداند، ولی در زمان اجرای تراکنش یا پیش از recovery، snapshot ناقص می‌تواند دیده شود.

**پس مدل فعلی برای «فرایند crash کند، سپس recovery در محیط ساکن اجرا شود» طراحی شده است؛ نه برای «هر process دیگری آزادانه فایل‌ها، parent directory یا Git HEAD را هم‌زمان تغییر دهد».**

## A2. بازیگران واقعی سیستم

| بازیگر | توانایی/اثر | آیا Lock آن را متوقف می‌کند؟ |
|---|---|---|
| Installer Python process | ایجاد Journal/Backup/Stage، replace مقصدها، ثبت state و cleanup | بله، در برابر Installer/Recovery دیگری که همان lock را رعایت کند |
| Recovery invocation بعدی | خواندن Journal و Backup و restore یا finalize | بله، با همان lock در همان Git directory |
| Git subprocessهای خود Installer | خواندن root، git dir، HEAD، status | از طریق wrapper با `core.fsmonitor=false` و environment پاک‌شده |
| GitHub Desktop یا Git خارجی | branch switch، checkout، index/worktree mutation | خیر؛ lock اختصاصی LLM-Bridge را نمی‌شناسد |
| Editor/IDE/formatter/user process | نوشتن، حذف، rename یا ذخیرهٔ اتمیک فایل‌ها | خیر |
| Antivirus/indexer/backup software | بازکردن، اسکن، بعضاً قفل/تأخیر عملیات فایل | خیر؛ ممکن است عملیات را fail کند یا race window را تغییر دهد |
| Kernel/filesystem/storage | اجرای rename، تخصیص inode/file ID، کش و durability | primitiveهای سیستم‌عامل در این لایه اعمال می‌شوند |
| Runtime دیگری که فایل‌های پروژه را می‌خواند | امکان مشاهدهٔ حالت چندفایلی میانی | خیر |

## A3. اشیای پایدار و گذرا

در `apply_patch.py`، اشیای مهم عبارت‌اند از:

- **Repository root** و **per-worktree Git directory**؛ هویت هر دو با directory identity بررسی می‌شود.
- `llm-bridge-patch.lock` در Git directory؛ قفل advisory بین اجرای همین Installer/Recovery.
- `llm-bridge-patch-transaction/`؛ anchor کشف تراکنش.
- `manifest.json`؛ Journal mutable با state و entryهای مقصدها.
- `backups/NNNN.bin`؛ نسخهٔ اصلی فایل‌هایی که قبل از نصب وجود داشته‌اند.
- فایل‌های stage با نام `*.bridge-patch-<transaction-id>.tmp` در کنار مقصد.
- فایل‌های restore با نام `*.bridge-recover-<transaction-id>-<random>.tmp` در کنار مقصد.
- `terminal.json`؛ شاهد دوم برای مرحلهٔ نهایی و cleanup.
- خود destination pathها.
- وضعیت Git شامل `HEAD`، root، git dir و clean-tree precondition.

نکتهٔ مهم: `manifest.json` و Backupها در Git metadata directory هستند، ولی Stage/Restore tempها در parent همان مقصد ساخته می‌شوند. بنابراین عملیات Journal و عملیات destination دو حوزهٔ namespace متفاوت دارند و باید هر دو جداگانه امن باشند.

## A4. بازسازی مسیر واقعی تراکنش

### 1. Discovery و lock

`main()` ابتدا root، top-level و Git directory را با Git read-only query پیدا می‌کند (`apply_patch.py:2079-2097`). سپس `installer_lock()` را می‌گیرد (`1285-1346`) و بعد از آن root، git dir و exact HEAD را دوباره اعتبارسنجی می‌کند (`2097-2111`). این ترتیب برای جلوگیری از HEAD-check پیش از lock اصلاح شده است.

### 2. Recovery پیش از clean-tree preflight

پس از lock و state guard، `recover_transaction(..., lock_held=True)` اجرا می‌شود؛ سپس Git state و clean-tree بررسی می‌شوند (`2113-2129`). این ترتیب درست است چون یک تراکنش نیمه‌تمام ممکن است خودش Working Tree را dirty کرده باشد.

### 3. آماده‌سازی plan در حافظه

۱۱ فایل موجود خوانده، UTF-8 و line ending بررسی، transformationها در حافظه اعمال و ۴ فایل جدید به plan اضافه می‌شوند (`2131-2175`). قبل از transaction، HEAD و cleanliness دوباره بررسی می‌شوند (`2177-2185`). این مرحله هنوز مقصدها را تغییر نمی‌دهد.

### 4. شروع Transaction و `PREPARING`

`apply_file_transaction()` lock را در صورت نیاز می‌گیرد (`1119-1128`)، root/git-dir identity را می‌خواند، مقصدها را inventory می‌کند و برای هر entry این اطلاعات را ثبت می‌کند: وجود اولیه، original hash، original file identity، new hash، backup path و stage temp name (`1129-1179`).

سپس transaction directory و backup directory ساخته می‌شود. `PREPARING` manifest با atomic JSON write و fsync ثبت می‌شود (`1182-1200`). Backupها نوشته و file-fsync می‌شوند، backup directory fsync می‌شود و تمام Backupها دوباره از نظر hash خوانده/تأیید می‌شوند (`1202-1209`). پس از آن state به `PREPARED` تغییر می‌کند (`1210-1212`).

**معنای دقیق `PREPARING`: هنوز هیچ destinationی مجاز به تغییر نیست؛ سیستم در حال ساختن قابلیت rollback است.** Recovery این state فقط وقتی آن را پاک می‌کند که همهٔ مقصدها هنوز exact original identity/content یا missing باقی مانده باشند (`788-816`).

### 5. Stage و replace متوالی

برای هر فایل:

- `state_guard()` اجرا می‌شود.
- Stage temp در parent مقصد به‌صورت exclusive ایجاد می‌شود.
- Stage identity قبل از نوشتن محتوا در manifest ثبت می‌شود.
- محتوا نوشته و fsync می‌شود؛ hash و identity کنترل و `staged_ready=True` ثبت می‌شود (`1073-1103`).
- destination دوباره با original identity/hash یا missing مقایسه می‌شود.
- Stage دوباره با new hash و stage identity مقایسه می‌شود.
- state guard اجرا می‌شود.
- `os.replace(stage, destination)` اجرا می‌شود (`1222-1248`).
- parent directory fsync و post-replace snapshot انجام می‌شود.

این چرخه برای هر فایل مستقل است. میان جایگزینی فایل اول و فایل آخر، Working Tree عملاً یک وضعیت مختلط دارد.

### 6. Commit intent، verification و COMMITTED

پس از همهٔ جایگزینی‌ها، `COMMITTING` پایدار می‌شود. سپس `_verify_committed_destinations()` تمام destinationها را از روی filesystem واقعی با new hash و staged identity تطبیق می‌دهد (`1106-1117`, `1256-1265`). در صورت موفقیت، state guard اجرا و `COMMITTED` نوشته می‌شود.

**فاصلهٔ بحرانی:** final verification، state guard و persist کردن `COMMITTED` سه عمل جدا هستند. هیچ primitive واحدی آن‌ها را با destinationهای متعدد و HEAD Git در یک لحظهٔ serializable قرار نمی‌دهد.

### 7. Recovery / rollback

`_load_transaction()` transaction directory را کشف می‌کند (`612-705`). اگر manifest missing/corrupt باشد و شاهد terminal معتبر وجود نداشته باشد، در وضعیت مبهم fail-closed می‌کند و artifactها را نگه می‌دارد. قبل از rollback، همهٔ Backupها validate می‌شوند (`822-827`).

Recovery entryها را معکوس بررسی می‌کند (`867+`):

- اگر مقصد همان original است، دست نمی‌زند.
- اگر مقصد همان restored file است، دست نمی‌زند.
- اگر مقصد با stage identity + new hash تطبیق دارد، برای فایل موجود، Backup را در restore temp می‌نویسد و با `os.replace` برمی‌گرداند.
- اگر مقصد ابتدا absent بوده و هنوز missing است، کاری نمی‌کند؛ اگر stage-owned تشخیص داده شود، unlink می‌کند.
- اگر missing/edited/replaced یا ambiguous باشد، conflict گزارش می‌کند و Backupها را نگه می‌دارد.
- پس از همهٔ entryها، original/kept state دوباره بررسی و `ROLLED_BACK` ثبت می‌شود (`1031-1055`).

### 8. Terminal cleanup

برای state نهایی، terminal marker نوشته می‌شود. سپس Backupها حذف می‌شوند؛ manifest و marker به ترتیب حذف و transaction directory پاک می‌شود (`_remove_transaction_artifacts`, حدود `527-610`). اگر cleanup در state terminal قطع شود، marker برای ادامهٔ cleanup استفاده می‌شود؛ اگر manifest غیرterminal گم/خراب باشد، backupها نباید حذف شوند.

---

# B. ساختار علّی Findings: FND-05 تا FND-14

این Findings مستقلِ کاملاً جدا نیستند. چند خانوادهٔ ریشه‌ای دارند.

| خانوادهٔ علت | Findings مرتبط | فقدان تضمین بنیادی | نمود شکست |
|---|---|---|---|
| کشف و دوام evidence تراکنش | FND-05، بخش‌هایی از FND-04 | Journal/Backup باید تا رسیدن به terminal state قابل کشف و قابل اتکا بماند | manifest loss، orphan artifact، cleanup اشتباه |
| پیوستگی مالکیت object | FND-06، FND-10 | path فعلی باید بدون ابهام به همان file object معرفی‌شده در Journal اشاره کند | inode/file-ID reuse باعث تشخیص فایل مستقل به‌عنوان stage متعلق به تراکنش |
| فاصلهٔ check و mutation | FND-11، FND-12، FND-13، FND-14 | state بررسی‌شده باید تا عملیات نهایی ثابت بماند یا عملیات نسبت به همان object handle انجام شود | edit، parent swap یا branch switch در پنجرهٔ TOCTOU |
| state machine و حقیقت commit | FND-07، FND-13 | `COMMITTED` باید بر مشاهدهٔ نهایی قابل اتکا استوار باشد | verifier موفق، سپس مقصد عوض می‌شود، سپس success ثبت می‌شود |
| repository identity با actor خارجی | FND-09، FND-14 | HEAD/root/gitdir باید تا پایان عملیات همان باشند | application lock خارجی‌ها را هماهنگ نمی‌کند |
| path namespace و containment | FND-08، FND-12 | تمام اجزای مسیر باید در یک namespace کنترل‌شده resolve و mutate شوند | junction/symlink/path replacement باعث خروج از root |

## B1. FND-05 در برابر FND-06

FND-05 می‌پرسد: «آیا recovery evidence هنوز موجود و قابل کشف است؟»؛ FND-06 می‌پرسد: «آیا مقصد فعلی واقعاً متعلق به تراکنش است؟» اولی دربارهٔ availability/integrity of metadata است، دومی دربارهٔ referential identity در namespace مقصد. Journal عالی بدون ownership proof هنوز می‌تواند فایل اشتباه را حذف کند؛ ownership proof خوب بدون Backup پایدار نیز نمی‌تواند original را بازیابی کند.

## B2. FND-06 و FND-10

FND-06 hash را برای مالکیت کافی نمی‌داند و file identity را اضافه می‌کند. FND-10 نشان می‌دهد خود file identity هم لزوماً continuity نیست: بعد از unlink، inode/file ID می‌تواند دوباره تخصیص داده شود. اگر stage object دیگر هیچ hard link یا handle پایدار نداشته باشد، شناسهٔ قبلی ممکن است به یک file object مستقل برسد. hash برابر، identity برابر و object تاریخی متفاوت می‌شوند.

راه‌حل مفهومی «شناسهٔ قوی‌تر» به‌تنهایی نیست؛ لازم است خود object متعلق به تراکنش تا پایان تصمیم Recovery زنده نگه داشته شود (مثلاً ownership hard-link anchor در همان volume یا handle/object pin پایدار)، یا عملیات طوری طراحی شود که فایل جابه‌جا/حذف‌شدهٔ فعلی ابتدا به فضای quarantine منتقل و سپس inspect شود، نه اینکه بر اساس snapshot قدیمی حذف شود.

## B3. FND-11 و FND-12

FND-11 دربارهٔ آخرین component است: فایل مقصد بعد از snapshot و پیش از `os.replace()` عوض می‌شود. FND-12 دربارهٔ componentهای میانی است: parent directory بعد از `lstat()` عوض می‌شود و path دوباره از ابتدا resolve می‌شود. هر دو نتیجهٔ یک الگوی واحدند:

`check(path) → time gap → mutate(path)`

path یک نام lookup است، نه handle دائمی به همان object. recheck نزدیک‌تر فاصله را کم می‌کند اما به‌تنهایی compare-and-swap نمی‌سازد.

## B4. FND-07 و FND-13

FND-07 کمبود verify نهایی را شناسایی کرد. v0.4.0 یک pass مستقل اضافه کرد. FND-13 نشان داد verifier و ثبت COMMITTED هنوز دو عملیات جدا هستند. اگر فایل پس از verify و پیش از ثبت state تغییر کند، Journal ممکن است claim کند commit کامل شده است، درحالی‌که destination دیگر آن وضعیت را ندارد. این مشکل «نداشتن hash check» نیست؛ نبود یک commit boundary قابل serializability است.

## B5. FND-09 و FND-14

FND-09 ترتیب قفل و validation را اصلاح کرد. FND-14 محدودیت ذاتی این lock را نشان می‌دهد: فقط فرآیندهایی را هماهنگ می‌کند که همان lock را رعایت کنند. GitHub Desktop و Git CLI خارجی از lock اختصاصی LLM-Bridge خبر ندارند. چند state guard نیز check هستند، نه exclusion. به همین دلیل race پس از آخرین guard و پیش از COMMITTED همچنان ممکن است.

## B6. FND-08 و FND-12 بین پلتفرم‌ها

روی POSIX، کد فعلی `_repo_destination()` را با `lstat()` بررسی می‌کند، ولی عملیات بعدی همچنان path-based است و directory descriptor را pin نمی‌کند. روی Windows، `_destination_guard()` handleهای directory را بدون `FILE_SHARE_DELETE` نگه می‌دارد؛ این می‌تواند rename/delete بعدی بعضی parentها را مسدود کند، اما هنوز pathهای absolute را برای بازکردن componentها و `os.replace/unlink` به‌کار می‌گیرد و identity زنجیرهٔ handleها را در برابر root ثبت‌شده تطبیق نمی‌دهد. جزئیات Reparse traversal و sharing mode نیز Windows-specific هستند.

---

# C. Invariantهای بنیادی

این‌ها حداقل خواص یک طراحی قابل اعتمادند؛ نه فهرست patchهای موردی.

| ID | Invariant لازم | چرا لازم است / چه چیزی می‌شکند؟ | شواهدی که باید دیده شود | نگه‌دارنده | آیا با actor خارجی قابل تضمین است؟ |
|---|---|---|---|---|---|
| I1 | **Repository binding continuity:** root، git dir، worktree و source HEAD تا پایان همان transaction باشند | جلوگیری از اجرای recovery روی checkout دیگر؛ FND-09/14 | file identity زنجیرهٔ root/gitdir، exact HEAD، branch/worktree identity در نقاط حساس | coordinator + OS handles + Git state guard | نه با advisory lock تنها؛ فقط با quiescence یا isolation/coordination بیرونی |
| I2 | **Original preservation:** original bytes تا terminal outcome در storage پایدار باقی بمانند | rollback بدون backup ممکن نیست؛ FND-04/05 | backup hash، file fsync، parent fsync، journal state و test crash | transaction store | در برابر process crash بله؛ در برابر حذف/خرابی کل metadata area یا power-loss پلتفرم‌وابسته |
| I3 | **Object continuity:** destination فعلی اگر transaction-owned تلقی می‌شود باید همان file object باشد، نه فقط همان نام/bytes/شناسهٔ قابل reuse | FND-06/10 | anchor زندهٔ همان object، object handle یا atomic displacement evidence | ownership layer | بدون anchor یا exclusive access تضمین نمی‌شود |
| I4 | **Conditional mutation:** تغییر/حذف باید فقط در صورتی انجام شود که target هنوز همان object/state مورد انتظار باشد | FND-11 | عملیات اتمیک شرطی یا displaced-object capture؛ تست race در syscall boundary | filesystem adapter | primitive عمومی cross-platform CAS برای replace موجود نیست؛ نیازمند platform adapter یا منع writer خارجی |
| I5 | **Namespace containment:** تمام lookup و mutationها نسبت به root/dir handle مورد اعتماد انجام شوند و reparse/symlink escape رخ ندهد | FND-08/12 | dirfd/handle-relative traversal، reparse checks، test parent swap، no-follow | filesystem adapter | برای symlink traversal هنگام lookup قابل تقویت قوی است؛ در برابر جابه‌جایی خود directory توسط actor دارای حق rename، به قفل/مجوز/namespace isolation نیاز دارد |
| I6 | **Journal/backup consistency:** Journal هرگز جلوتر از evidence durable نباشد؛ evidence گمشده به معنای safe cleanup نیست | FND-04/05 | write-ahead ordering، generation/digest chain، terminal witness، orphan scan | transaction store | در برابر crash process بله؛ در برابر tampering عمدی همان-user نه بدون trust boundary جدا |
| I7 | **Commit truth:** state COMMITTED فقط زمانی ثبت شود که تمام خروجی‌ها و repository binding در commit boundary معتبر باشند | FND-07/13/14 | full-set attestation + exclusion/serialization تا ثبت commit | coordinator + filesystem adapter | با external writers بدون هماهنگی کامل تضمین نمی‌شود |
| I8 | **Recovery idempotence:** هر گام recovery پس از crash قابل تشخیص و تکرار باشد و backup تا اتمام باقی بماند | FND-04/05 | fault injection در هر write/rename/fsync/cleanup point | recovery engine | برای process crash با journal مناسب؛ power-loss تابع FS/storage |
| I9 | **Conflict monotonicity:** هر state مبهم یا تغییر مستقل به conflict تبدیل شود؛ Recovery آن را حدس نزند | FND-06/10/11 | تست user edit/delete/recreate، conflict log و retention backup | recovery engine | بله به‌صورت policy fail-closed، به شرط اینکه تشخیص conflict race-free باشد |
| I10 | **No false success:** خروجی CLI success باید دقیقاً از state machine نهایی و attestation نهایی حاصل شود | FND-13 | return status، exit code، structured result و final state | CLI/orchestrator | فقط تا نقطهٔ commit؛ تغییرات قانونی پس از commit خارج از transaction هستند |
| I11 | **Visibility isolation:** مصرف‌کننده نباید حالت مختلط چندفایلی را به‌عنوان نسخهٔ فعال ببیند | ساختار چند-file replacement | test concurrent readers در تمام بینابین‌ها | deployment model | در مدل فعلی تضمین نمی‌شود؛ به staging در نسخهٔ جدا/یک pointer switch نیاز دارد |
| I12 | **Durability contract explicit:** ادعای durability دقیقاً متناسب با fsync/FlushFileBuffers و filesystem واقعی باشد | process crash ≠ power loss | platform-specific crash/power test و documented FS scope | platform adapter | در همهٔ volumeها/NASها قابل تعمیم نیست |

## C1. کدام شواهد کافی نیستند؟

- **Hash** bytes را مقایسه می‌کند؛ مالکیت object را اثبات نمی‌کند.
- **inode/file ID** در محدودهٔ عمر object مفید است، اما بعد از حذف و reuse شناسه لزوماً تاریخچهٔ مالکیت را ثابت نمی‌کند.
- **Path** نامی است که دوباره resolve می‌شود؛ به‌تنهایی binding به directory/file object نیست.
- **Recheck** فاصلهٔ race را کوچک می‌کند؛ آن را حذف نمی‌کند.
- **flock/msvcrt lock** فقط participantهای همکار را serialize می‌کند.
- **os.replace/rename** اتمیک بودن یک rename را فراهم می‌کند؛ compare-and-swap روی هویت destination و transaction چندفایلی را نه.
- **COMMITTED marker** state را پایدار می‌کند؛ اگر writer دیگری دقیقاً پیش از آن فایل را تغییر دهد، marker به‌تنهایی حقیقت فایل را تضمین نمی‌کند.
- **`_exit()` test** process crash را مدل می‌کند، نه power loss؛ kernel هنوز زنده است و ممکن است cacheهای سیستم‌عامل flush شوند.

---

# D. محدودیت‌های معماری فعلی

| ویژگی | طبقه‌بندی برای v0.4.0 | توضیح |
|---|---|---|
| Write-ahead PREPARING و Backup قبل از PREPARED | **در کد پیاده‌سازی‌شده** | ترتیب مناسب برای process crash، مشروط به durability واقعی filesystem |
| کشف missing/corrupt manifest وقتی transaction directory باقی است | **در کد پیاده‌سازی‌شده** | fail-closed و حفظ artifactها؛ حذف کل directory توسط actor خارجی قابل کشف نیست |
| حفظ backupها تا terminal marker | **در کد پیاده‌سازی‌شده** | cleanup terminal پس از state نهایی |
| idempotent restore temp در interruptionهای تست‌شده | **در محدودهٔ تست‌ها** | partial restore temp قابل rewrite است |
| file identity + digest | **احتمالاً قابل اتکا، نه اثبات مالکیت** | reuse و check/use race باقی است |
| path containment در POSIX | **کشفی، نه کنترل‌شده** | `lstat` قبل از path-based mutation |
| Windows parent handles | **مشروط و runtime-unverified** | `OPEN_REPARSE_POINT` و no-delete share کمک می‌کنند، اما chain به‌طور handle-relative resolve نشده و final file locking/CAS کامل نیست |
| commit verification | **قابل تشخیص پیش از commit، نه atomic با commit marker** | verify و marker جدا هستند |
| HEAD check با lock اختصاصی | **فقط برای LLM-Bridge peers** | Git خارجی/desktop lock را رعایت نمی‌کند |
| multi-file visibility atomicity | **قابل تضمین نیست در مدل فعلی** | ۱۵ جایگزینی path-by-path |
| power-loss durability Windows | **اعلاماً تضمین نشده** | `_fsync_directory()` در Windows no-op است |

## D1. Atomic replace در برابر conditional replace

`os.replace(src, dst)` اگر موفق شود، نام destination را با source جایگزین می‌کند. این عمل برای یک نام فایل اتمیک است؛ اما معنا ندارد که «فقط اگر destination هنوز همان inode/hash مشاهده‌شده در ۵ میلی‌ثانیه قبل است، replace کن». عملیات بررسی و rename جدا هستند.

روی Linux، `renameat2(RENAME_NOREPLACE)` می‌تواند ایجاد مقصدی که وجود ندارد را به‌صورت اتمیک شرطی کند. برای مقصد موجود، `RENAME_EXCHANGE` می‌تواند دو نام را اتمیک جابه‌جا کند؛ سپس فایل قبلی در path موقت باقی می‌ماند و قابل inspect است. این مدل به جای نابودی فوری displaced object، آن را حفظ می‌کند. با این حال، exchange به‌تنهایی lock همهٔ writers یا transaction چندفایلی نیست.

## D2. File identity در برابر ownership continuity

هویت device/file-id به یک object موجود اشاره می‌کند، اما پس از حذف object می‌تواند دوباره تخصیص یابد. استمرار ownership بهتر است با زنده نگه‌داشتن خود object حاصل شود: مثلاً hard-link anchor در همان volume تا پایان تراکنش، یا handle/reference پایدار تا نقطهٔ تصمیم. این کار باید روی filesystemهایی که hard link/شناسهٔ پایدار را پشتیبانی نمی‌کنند fail-closed شود؛ backup content hash به‌تنهایی جای object continuity را نمی‌گیرد.

## D3. Path validation در برابر containment هنگام mutation

`lstat(parent)` در زمان t0 می‌گوید آن path به یک directory عادی resolve شده است. در زمان t1، همان path ممکن است symlink/junction دیگری را نشان دهد. اگر mutation در t1 با absolute path انجام شود، kernel دوباره مسیر را resolve می‌کند. بنابراین objectی که در t0 دیده شد لزوماً object mutation در t1 نیست.

Directory descriptor/handle و عملیات relative می‌تواند lookup را به directory object معین bind کند. Linux `openat2()` گزینه‌هایی مثل `RESOLVE_BENEATH`, `RESOLVE_NO_SYMLINKS` و `RESOLVE_NO_MAGICLINKS` دارد که resolution را نسبت به `dirfd` محدود می‌کنند؛ این‌ها برای مهار symlink/path traversal هنگام lookup مفیدند، اما جای منع rename/move خود directory یا coordination را نمی‌گیرند. مستند: [openat2(2)](https://www.man7.org/linux/man-pages/man2/openat2.2.html).

## D4. Application lock در برابر Git coordination

Lock اختصاصی فقط قرارداد همکاری میان کدهایی است که آن را می‌گیرند. GitHub Desktop، `git switch`, editor یا external process آن را خودکار نمی‌گیرند. state guardهای مکرر می‌توانند تغییرات را کشف کنند، اما اگر external operation دقیقاً بین guard و mutation رخ دهد، آسیب پیش از کشف ممکن است اتفاق بیفتد.

## D5. Commit verification در برابر commit boundary

`_verify_committed_destinations()` تمام فایل‌ها را می‌خواند و سپس COMMITTED در manifest نوشته می‌شود. این الگو در حالت no-writer منطقی است؛ ولی با writer خارجی، فایل می‌تواند پس از verify تغییر کند. برای یک state چندفایلی، commit حقیقی نیازمند serialization یا ساخت یک نسخهٔ immutable و تغییر یک reference واحد است. marker پایدار صرفاً گزارشی از مشاهدهٔ پیشین است.

## D6. Process crash در برابر power loss

`os._exit()` finally/atexit را اجرا نمی‌کند، اما kernel و page cache باقی می‌مانند. Power loss ممکن است cacheهای داده و metadata را از بین ببرد. روی POSIX، file fsync به‌علاوهٔ fsync دایرکتوری پس از rename/creation، مسیر معمول durability را تقویت می‌کند؛ تضمین نهایی به semantics filesystem و storage device بستگی دارد. در کد v0.4.0، `_fsync_directory()` در Windows no-op است؛ پس Windows power-loss namespace durability صریحاً در محدودهٔ تضمین نیست.

---

# E. گزینه‌های معماری

## E1. گزینهٔ ۱ — نگه‌داشتن Journal فعلی با quiescence اجباری

**شرح:** در طول Install/Recovery، Owner باید GitHub Desktop، editor، formatter و هر writer دیگری را ببندد/متوقف کند. Journal، Backup، terminal marker و state guard حفظ شوند. روی pathها نیز primitiveهای امن‌تر هر پلتفرم اعمال شوند.

- **Invariantهای پوشش‌داده‌شده:** crash recovery، backup preservation، recovery interruption، بخشی از repository consistency.
- **حل‌نشده:** اگر writer خارجی قرارداد را رعایت نکند، check/use و HEAD races ممکن است. چندفایلی بودن هنوز در حین نصب قابل مشاهده است.
- **POSIX:** dirfd/openat2 و renameat2 امکان کاهش raceهای lookup و displaced-object capture را می‌دهند.
- **Windows:** handle-based traversal و rename-by-handle قابل بررسی است؛ sharing conflicts باید fail-closed شوند.
- **Crash:** با Journal قابل بازیابی؛ power loss platform-specific.
- **پیچیدگی:** متوسط؛ نزدیک‌ترین گزینه به کد موجود.
- **هزینهٔ نگهداری:** دو adapter filesystem و دستورالعمل maintenance window.
- **سازگاری Bridge:** بالا؛ فایل‌ها همان checkout را تغییر می‌دهند.

**ارزیابی:** اگر threat model رسماً «هیچ writer خارجی در طول transaction» باشد، این گزینه می‌تواند عملی باشد. اما این فرض باید operationally enforce/verify شود، نه صرفاً در README توصیه شود. در محصولی که GitHub Desktop و Editor عادی دارد، این فرض شکننده است.

## E2. گزینهٔ ۲ — Platform-native object/handle operations

### POSIX/Linux

- Root directory را با `open()` و directory FD نگه‌دار.
- pathهای relative را با `openat2()` و `RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS | RESOLVE_NO_MAGICLINKS` باز کن.
- برای destination موجود، به‌جای replace کور، `renameat2(RENAME_EXCHANGE)` را برای نگه‌داشتن displaced object بررسی کن؛ سپس object بیرون‌آمده را با backup/expected original مقایسه کن.
- برای originally absent destination، `RENAME_NOREPLACE` مناسب‌تر از check-then-create است.
- از `unlinkat()`/rename relative به dirfd استفاده کن و قبل از delete، object را به فضای quarantine منتقل و inspect کن.

**چه چیزی را حل می‌کند:** symlink traversal در resolution، path replacement ساده، capture اتمیک object displaced در exchange.

**چه چیزی را حل نمی‌کند:** جابه‌جایی خود دایرکتوری پس از بازشدن FD؛ writers که خود file object باز را تغییر می‌دهند؛ commit چندفایلی؛ lock خارجی.

### Windows

- هر component را با handle باز و `FileAttributeTagInfo` را از خود handle بررسی کن.
- از absolute path walk پس از اعتبارسنجی پرهیز کن؛ تا جای ممکن relative name را با `RootDirectory` handle و `SetFileInformationByHandle(FILE_RENAME_INFO)` انجام بده.
- FILE_RENAME_INFO مستند می‌کند که `RootDirectory` می‌تواند directory handle برای تفسیر relative path باشد؛ `SetFileInformationByHandle` روی handle object کار می‌کند. منابع: [FILE_RENAME_INFO](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_rename_info) و [SetFileInformationByHandle](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-setfileinformationbyhandle).
- `CreateFileW` sharing mode می‌تواند بازشدن/rename/delete بعدی را محدود کند؛ اما اگر handle قبلی یا sharing ناسازگار وجود داشته باشد، باید عملیات fail شود. [CreateFileW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew).
- `ReplaceFileW` backup اختیاری ایجاد می‌کند و replacement را در یک API انجام می‌دهد، اما API path-based است و خودش compare-and-swap بر اساس file ID ثبت‌شده نیست؛ حتی مستندات برای failure result حالت‌های متفاوتی از جابه‌جایی source/target/backup را ذکر می‌کنند. [ReplaceFileW](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-replacefilew).

**ارزیابی:** Windows به adapter اختصاصی نیاز دارد؛ انتقال مستقیم semantics POSIX به `os.replace()` روی Windows کافی نیست. Runtime qualification با NTFS و GitHub Desktop ضروری است.

## E3. گزینهٔ ۳ — Immutable ownership anchor + displaced-object quarantine

**شرح:** هنگام ساخت stage، همان file object علاوه بر stage path، یک hard link/anchor transaction-owned در storage خصوصی و همان volume دارد. این anchor تا terminal state حذف نمی‌شود؛ بنابراین اگر destination unlink و با bytes مشابه دوباره ساخته شود، object stage هنوز زنده است و file ID آن نمی‌تواند به‌سادگی reuse شود.

در هر replacement، object قبلی destination به‌جای دور ریختن، به نام quarantine منتقل یا با stage exchange می‌شود. بعد از mutation، actual displaced object بررسی می‌شود. اگر object همان original مورد انتظار نبود، آن را حفظ و conflict گزارش می‌کنیم.

- **حل می‌کند:** reuse شناسه در سناریوی staged object حذف‌شده؛ از بین رفتن فوری فایل displaced.
- **حل نمی‌کند:** concurrent in-place write روی objectی که هنوز در destination است، تعویض parent path، multi-file atomicity.
- **POSIX:** hard link و `renameat2(RENAME_EXCHANGE)` گزینهٔ عملی روی همان filesystem؛ hard link cross-volume ممکن نیست.
- **Windows:** HardLink API و handle-based rename قابل ارزیابی‌اند؛ sharing/ACL/FS پشتیبانی باید تست شود.
- **پیچیدگی:** متوسط تا زیاد؛ lifecycle anchor و orphan cleanup باید دقیق باشد.
- **هزینهٔ نگهداری:** adapter و test matrix بیشتر.

**ارزیابی:** برای بهبود ownership proof در مدل in-place مفید است، اما به‌تنهایی FND-11/FND-12 را حل نمی‌کند.

## E4. گزینهٔ ۴ — ساخت نسخهٔ کامل در Git Worktree/checkout ایزوله (پیشنهاد اصلی)

**شرح:** به‌جای patch کردن Working Tree فعال، Installer از exact baseline یک linked Worktree/checkout خصوصی می‌سازد؛ transformationها را فقط در آن محیط اعمال و تست می‌کند. تا پایان verification، candidate در UI/مسیر Owner به‌عنوان ready عرضه نمی‌شود. در پایان state به `READY_FOR_OWNER` تغییر می‌کند و Owner همان worktree را در GitHub Desktop باز می‌کند، diff را review و local commit را خودش انجام می‌دهد. Original checkout روی `main/master` untouched می‌ماند.

این رویکرد از primitive موجود محصول استفاده می‌کند: `candidate_worktree.py` همین حالا برای Mission از `main/master` یک linked Worktree با branch `bridge/candidate/<id>` می‌سازد، source را پیش و پس از creation بررسی می‌کند و تغییرات Mission را از original checkout جدا می‌سازد.

- **Invariantهای قوی‌تر:** original checkout preservation؛ حذف نیاز به rollback چندفایلی روی فایل‌های Owner؛ isolation از editorهایی که هنوز روی original checkout کار می‌کنند؛ commit/review در همان Owner workflow.
- **باقی‌مانده:** transaction داخل candidate هنوز به crash recovery نیاز دارد؛ external process می‌تواند candidate را پس از آشکار شدن تغییر دهد؛ Git worktree metadata/refها shared هستند؛ path containment و file ownership در candidate باید همچنان درست باشد.
- **Crash:** اگر staging candidate نیمه‌کاره بماند، original دست‌نخورده است. Candidate باید quarantine/retained بماند و تنها اگر ownership/cleanliness قطعی بود discard شود؛ حذف اجباری نکن.
- **POSIX/Windows:** Git مدیریت worktree registration را انجام می‌دهد؛ اما path handling و file writes همچنان نیازمند filesystem adapter هستند.
- **پیچیدگی:** متوسط؛ branch/worktree auto-provisioning و lifecycle candidate.
- **هزینهٔ نگهداری:** از نظر state machine ساده‌تر از rollback دست‌کاری ۱۵ فایل Owner؛ هزینهٔ مدیریت worktree candidate اضافه می‌شود.
- **سازگاری Bridge:** بالاترین سازگاری با معماری Candidate پذیرفته‌شده، اما خروجی Installer در یک Worktree/branch جدید خواهد بود، نه همان checkout اصلی.

**ارزیابی:** بهترین گزینه برای نیاز اصلی حفظ داده است، چون به‌جای تلاش برای اثبات مالکیت فایل‌هایی که در checkout فعال Owner overwrite شده‌اند، از ابتدا checkout فعال را تغییر نمی‌دهد. این تغییر، تغییر معماری Candidate نیست؛ reuse همان الگوی isolation در مرحلهٔ نصب است. باید تأیید شود که Owner با تغییر مسیر توسعه به یک Worktree/branch خودکار موافق است؛ GitHub Desktop workflow باید تست شود.

## E5. گزینهٔ ۵ — ساخت tree و pointer-switch

**شرح:** خروجی کامل در directory/version مستقل ساخته شود، سپس یک pointer واحد مانند `current`/symlink یا یک ref/version selector اتمیک تغییر کند.

- **Invariant:** مشاهده‌کننده فقط نسخهٔ قبلی یا جدید را می‌بیند، نه ترکیب فایل‌های دو نسخه.
- **مانع:** ساختار فعلی Git repository به فایل‌های مستقیم در root نیاز دارد؛ pointer-switch کل root با `.git`، مسیر GitHub Desktop، open handles، Windows rename restrictions و worktree registry پیچیده می‌شود.
- **ارزیابی:** ایدهٔ تمیز از نظر atomic visibility، اما برای این CLI/Developer checkout احتمالاً پیچیده‌تر از Worktree ایزوله است. فقط اگر حفظ path ثابت و activation اتمیک الزام قطعی شود دوباره بررسی شود.

## E6. مقایسهٔ خلاصه

| گزینه | Crash recovery | ownership در برابر inode reuse | check/use race | path containment | multi-file visibility | پیچیدگی |
|---|---|---|---|---|---|---|
| Journal فعلی + quiescence | خوب، process-crash | ضعیف/مشروط | وابسته به quiescence | فعلاً ناکافی | ندارد | کم تا متوسط |
| Native handles/dirfd | خوب با Journal | با anchor بهتر | بخشی؛ CAS کامل ندارد | قوی‌تر | ندارد | زیاد، platform-specific |
| Anchor + exchange/quarantine | خوب | قوی‌تر | displaced state را حفظ می‌کند؛ raceها را کامل حذف نمی‌کند | نیازمند dirfd/handles | ندارد | متوسط تا زیاد |
| Isolated Worktree build | خوب؛ original untouched | برای original دیگر نیاز نیست | برای candidate محدود/قابل مدیریت | همچنان نیازمند adapter | original متأثر نمی‌شود | متوسط |
| Whole-tree pointer-switch | خوب | کمتر نیاز به inference | activation واحد کمک می‌کند | بر اساس root staging | قوی‌ترین | زیاد و ناسازگارتر با مسیر فعلی |

---

# F. Failure Model پیش‌بینی‌کننده

| سناریو | وضعیت/عملیات | مکانیزم شکست | Invariant در معرض نقض | رفتار امن لازم | تست بازتولید |
|---|---|---|---|---|---|
| Process kill پیش از `PREPARING` | فقط plan در حافظه | هیچ Journal نیست؛ destination نباید تغییر کرده باشد | I2/I6 | اجرای بعدی preflight عادی؛ هیچ file change | `os._exit` در هر مرحلهٔ plan |
| Kill حین نوشتن Backup | `PREPARING` | Backup ناقص/ناقص‌نوشته | I2/I6 | هیچ destination تغییر نکند؛ manifest بماند؛ backup ناقص حذف فقط وقتی originalها exact و untouched هستند | kill بعد از هر write/fsync هر backup |
| Kill بعد از Backup و پیش از `PREPARED` | `PREPARING` | backupها هستند اما state هنوز آماده نیست | I2/I6 | verify originals untouched؛ finalize preparation rollback | kill دقیق بعد از backup dir fsync |
| Kill پس از `PREPARED` و پیش از اولین replace | آماده برای تغییر | stage temp شاید وجود داشته باشد | I3/I8 | rollback بدون تغییر original؛ temp فقط با ownership اثبات‌شده پاک شود | kill بعد از stage create/manifest update |
| Kill بعد از هر `os.replace` | بخشی از فایل‌ها patch | مقصدها در حالت ترکیبی‌اند | I2/I3/I8/I11 | recovery از Backup؛ conflict-safe؛ original حفظ شود | kill بعد از هر replacement و قبل/بعد parent fsync |
| Power loss هنگام replace | kernel و storage نیز متوقف | durability ترتیب rename/dir entries ممکن است ناقص شود | I2/I6/I12 | restart باید Journal/FS را reconcile کند؛ محدودیت FS ثبت شود | VM hard power-off، نه `_exit()` |
| User edit پیش از replace | مقصد بین snapshot و mutation عوض می‌شود | check/use race؛ `os.replace` کور | I4/I9 | displaced object حفظ شود یا transaction fail بدون overwrite | barrier بین last snapshot و syscall |
| User edit پس از replace | staged file در مقصد | edit-in-place یا atomic save | I3/I9 | conflict؛ از restore کور جلوگیری؛ user bytes حفظ | mutate after rename, before verification |
| Delete/recreate با bytes یکسان | stage object unlink شده | inode/file ID reuse | I3 | anchor object زنده یا conflict؛ hash equality کافی نیست | unlink, recreate loop, compare file ID |
| Parent rename + symlink | parent path عوض می‌شود | path resolution مجدد به خارج root | I5 | dirfd/handle relative; no-follow; اگر parent move شد، containment policy تعیین شود | symlink swap قبل از create/replace/unlink |
| Windows junction/reparse | component میانی reparse | OPEN_REPARSE_POINT فقط روی component بازشده؛ path walk هنوز حساس | I5 | component-by-component handle traversal؛ reparse rejection؛ handle-relative mutation | junction واقعی و reparse tags مختلف روی NTFS |
| User file open/locked by AV | عملیات replace/rename رد می‌شود | sharing violation/handle conflict | I8/I9 | stop، backup حفظ، retry؛ force/delete ممنوع | Windows sharing mode matrix |
| External `git switch` | HEAD/worktree/index عوض می‌شود | lock LLM-Bridge رعایت نمی‌شود | I1/I7 | detect و stop؛ backup حفظ؛ در حالت in-place تضمین کامل فقط با quiescence | Git subprocess barrier بین guard و mutation/COMMITTED |
| Concurrent second Installer | transaction directory مشترک | دو writer روی Journal/dest | I6/I8 | OS lock مشترک و path identity validation؛ lock شکست → no mutation | دو subprocess simultaneous |
| دو linked Worktree Installer | per-worktree git dirs متفاوت | lockها ممکن است جدا باشند؛ refs/common dir مشترک | I1/I6 | coordination level بر اساس common git dir یا isolation | اجرای هم‌زمان در دو linked worktree |
| Missing/corrupt manifest | transaction dir و backup وجود دارد | recovery evidence ناقص | I2/I6 | preserve all؛ no cleanup؛ manual inspection | delete/corrupt manifest بعد از هر state |
| Missing terminal marker | cleanup phase یا corruption | نمی‌دانیم terminal است یا نه | I6/I8 | preserve؛ فقط اگر terminal manifest/attestation مستقل معتبر باشد cleanup | حذف marker قبل/بعد backup cleanup |
| Recovery kill حین temp write | restore temp partial | restore object ناقص | I3/I8 | Backup original حفظ؛ temp reserved و rewriteable فقط اگر ownership ثابت | kill بعد از short write/fsync |
| Recovery kill بعد از replace | destination restored، manifest قدیمی | restart ممکن است دوباره restore کند | I8 | object identity/terminal state idempotent؛ restore temp ownership anchor | kill پس از rename، قبل Journal update |
| یک conflict میان چند فایل | یک مقصد ambiguous، بقیه safe | rollback partial | I9 | safe entries بازیابی؛ unresolved entry و همهٔ evidence حفظ | inject conflict روی entry میانی |
| Verify succeeds, then user edit | `COMMITTING`→`COMMITTED` gap | commit marker stale | I7/I10 | quiescence/atomic swap/handle protection؛ نه صرف recheck | edit در فاصلهٔ verifier و manifest write |
| Kill during cleanup | COMMITTED یا ROLLED_BACK | Backupها بخشی حذف شده‌اند | I6/I8 | terminal marker معتبر؛ فقط cleanup ادامه یابد | kill بعد از هر unlink/rmtree step |
| کل transaction directory حذف | همهٔ evidence پاک | orphan state ممکن است مقصد نیمه‌patch باشد | I2/I6 | طراحی باید directory را محافظت کند یا مستقل discoverable backup index داشته باشد؛ در برابر actor مجاز حذف‌گر، تضمین مطلق ناممکن است | حذف کل directory حین PREPARED |
| Runtime reader در میانهٔ نصب | ۱ تا n فایل تعویض شده | mixed-version import/read | I11 | نصب در worktree جدا یا single-pointer activation | concurrent reader snapshot در هر boundary |
| Disk full / quota | backup/temp/journal write | نوشتن ناقص یا fsync failure | I2/I6 | قبل از اولین destination replace تمام فضای لازم allocate و verify شود؛ failure → original untouched | filesystem quota و ENOSPC injection |
| Metadata/ACL/ADS preservation | replacement فایل | mode/DACL/streams/xattrs از بین بروند | integrity semantics | حفظ metadata لازم یا اعلام exact policy | ACL/xattr/ADS tests روی هر OS |

---

# G. نتیجهٔ طراحی و مسیر پیشنهادی

## G1. Root-cause model

خرابی‌ها از چهار مرز مستقل ناشی می‌شوند:

1. **Durability boundary:** Journal/Backup ممکن است قبل از mutation یا هنگام cleanup قطع شود. v0.4.0 این مرز را با PREPARING، fsync، terminal marker و fail-closed بهتر پوشش داده است.
2. **Object ownership boundary:** path و hash و inode/file ID، در طول زمان اثبات نمی‌کنند که object حاضر همان object قبلی است. File-ID reuse و delete/recreate این فرض را می‌شکنند.
3. **Namespace boundary:** بررسی path و بعد استفاده از همان string path، دو lookup جدا هستند. parent می‌تواند بین آن‌ها عوض شود. path-based rename/unlink از directory object بررسی‌شده پیروی نمی‌کند.
4. **Coordination/commit boundary:** lock فقط participantهای همکار را می‌بندد. HEAD و مقصدها می‌توانند توسط Git/Editor خارجی عوض شوند. final verification و COMMITTED هم یک عمل اتمیک نیستند.

این چهار مرز به یکدیگر متصل‌اند، اما یک علت واحد نیستند. Journal بهتر فقط مرز اول را حل می‌کند.

## G2. مجموعهٔ Invariant حداقلی

پیش از انتخاب پیاده‌سازی، SCE باید این invariants را به‌عنوان Acceptance Properties ثبت کند:

1. Original data تا terminal state حذف‌ناپذیر باقی بماند.
2. Recovery هرگز path را فقط بر اساس نام یا hash به‌عنوان transaction-owned تلقی نکند.
3. تغییر/حذف destination تا جای ممکن object-preserving و conditional باشد؛ ambiguity به conflict تبدیل شود.
4. تمام operations نسبت به directory handle/descriptor مورد اعتماد انجام شوند؛ reparse/symlink path escape ممنوع باشد.
5. Repository identity/HEAD پیش و پس از operations حساس کنترل شود، ولی هیچ ادعای exclusive coordination با Git خارجی مطرح نشود مگر عملاً فراهم شود.
6. `COMMITTED` فقط پس از attestation کامل و در محیطی که writers تا commit boundary متوقف‌اند ثبت شود.
7. multi-file state به مصرف‌کنندهٔ عادی به‌عنوان نسخهٔ فعال نمایش داده نشود.
8. Cleanup فقط در terminal state و با evidence مستقل از یک فایل Journal انجام شود.
9. conflict recovery باید user data را نگه دارد، حتی اگر به معنی باقی‌ماندن candidate ناقص باشد.
10. process-crash و power-loss دو سطح qualification مستقل باشند.

## G3. اجزایی که می‌توان نگه داشت

- Candidate Worktree architecture برای Main/Master Mission: مناسب است و لازم نیست بازطراحی شود.
- Protocol 3 و Mission identity: خارج از علت این خرابی‌ها هستند؛ حفظ شوند.
- Write-ahead Journal، Backup verification، PREPARING/PREPARED/COMMITTING و terminal marker: ایده‌های درست و قابل حفظ‌اند.
- Git environment sanitization و `core.fsmonitor=false`: مستقل از transaction model است؛ حفظ شود.
- Sidecar retry implementation: مستقل از این failure family است؛ حفظ شود.

## G4. آنچه باید تغییر کند

- ownership نباید صرفاً از hash + reusable file ID infer شود.
- عملیات مقصد نباید به `path snapshot → os.replace/unlink(path)` متکی بماند.
- path containment باید از validation لحظه‌ای به handle/descriptor-bound operations منتقل شود.
- commit باید از «نوشتن یک state label بعد از چند read» به boundary serializable/isolated تبدیل شود.
- state چندفایلی نباید در checkout زندهٔ Owner به‌صورت sequential visible شود، اگر شرط پذیرش visibility consistency است.

## G5. معماری هدف پیشنهادی

**پیشنهاد اصلی: نصب/تبدیل source را در یک Patch Candidate Worktree ایزوله انجام بده؛ Working Tree فعال Owner را دست‌نخورده نگه دار.**

مدل پیشنهادی:

```text
Exact baseline HEAD
       |
       v
Read-only preflight + pure transform plan
       |
       v
Create private Patch Candidate Worktree
       |   - automatic unique local branch
       |   - source HEAD pinned to exact baseline
       |   - not exposed to Owner yet
       v
Apply 15-file transform inside isolated candidate
       |   - platform-specific safe filesystem adapter
       |   - write-ahead journal + durable backups
       |   - preserve unknown artifacts on conflict
       v
Verify generated files + full diff + tests
       |   - exact HEAD / git dir / branch binding
       |   - all final file hashes and expected absences
       |   - no unexpected paths
       v
READY_FOR_OWNER
       |
       v
Owner opens Candidate in GitHub Desktop
       |   - reviews diff
       |   - makes local commit if approved
       |   - no automatic push/PR/merge/release
       v
Existing Owner-controlled workflow
```

State model پیشنهادی:

- `ALLOCATING`: worktree/branch ایجاد می‌شود، هنوز برای Owner قابل مشاهده نیست.
- `STAGING`: transformation در candidate اجرا می‌شود؛ Journal فقط برای همان private candidate است.
- `VERIFYING`: full output/diff/tests و source binding دوباره بررسی می‌شوند.
- `READY_FOR_OWNER`: candidate کامل و قابل review است؛ Installer دیگر آن را rollback یا پاک نمی‌کند.
- `ABORTED_CLEAN`: فقط اگر candidate هنوز هیچ دادهٔ Owner نداشته و non-forced Git cleanup موفق و هویت branch/worktree ثابت باشد.
- `QUARANTINED`: هر وضعیت مبهم؛ هیچ cleanup خودکار.

مزیت اصلی: **در صورت crash یا conflict، original checkout Owner از ابتدا تغییر نکرده است.** بنابراین نیاز به استنباط اینکه «آیا این فایل زندهٔ Owner متعلق به Installer بوده؟» به‌شدت کوچک می‌شود. Candidate هنوز می‌تواند به کمک Journal از crash بازیابی شود؛ اما اگر ownership ambiguity وجود داشته باشد، آن را نگه می‌داریم و source checkout کاربر را قربانی نمی‌کنیم.

هزینه/تغییر لازم: Installer به‌جای تغییر checkout فعلی، یک linked worktree/branch خودکار می‌سازد و Owner از مسیر آن کار می‌کند. این باید به‌صورت explicit با Owner workflow تأیید شود. این کار manual branch creation اضافه نمی‌کند؛ branch/worktree توسط Bridge ساخته می‌شود و Owner همچنان commit/publish را کنترل می‌کند.

### چرا نه فقط Journal قوی‌تر؟

چون Journal به‌تنهایی نمی‌تواند:

- یک editor خارجی را مجبور کند lock را رعایت کند؛
- `os.replace` را به compare-and-swap روی destination object تبدیل کند؛
- parent directory جابه‌جا‌شده را از path string تشخیص دهد؛
- inode reuse را ناممکن کند؛
- ۱۵ فایل را در یک rename اتمیک به‌عنوان یک مجموعه منتشر کند.

ایزوله‌سازی مسئله را کوچک‌تر می‌کند: به‌جای حفاظت از هر فایل در checkout زندهٔ Owner در برابر هر writer، برنامه یک checkout خصوصی می‌سازد و فقط پس از کامل‌شدن آن را به Owner تحویل می‌دهد.

## G6. Residual risk model

حتی معماری پیشنهادی هم همه‌چیز را مطلقاً حل نمی‌کند:

- همان-user malicious process می‌تواند در صورت دسترسی نوشتن به `.git`/candidate، Journal یا فایل‌ها را دستکاری کند. مقابله با آن نیازمند OS sandbox/ACL یا process isolation واقعی است، نه hash بیشتر.
- GitHub Desktop و Git خارجی lock اختصاصی Bridge را رعایت نمی‌کنند؛ اگر candidate در حین staging در دسترس کاربران دیگر قرار بگیرد، race دوباره ممکن است. تا `READY_FOR_OWNER` باید خصوصی بماند.
- Power-loss durability روی Windows و فایل‌سیستم‌های شبکه‌ای باید جداگانه qualification شود. اگر API لازم در دسترس نیست، سطح تضمین باید محدود بماند.
- فایل‌سیستم ممکن است hard link، file ID پایدار یا primitive rename مورد انتظار را فراهم نکند. در این حالت باید fail-closed شود یا به مدل staging ایزوله fallback کند.
- Antivirus و indexing ممکن است atomic rename/ReplaceFile را موقتاً block کنند؛ نتیجه باید retryable failure باشد، نه fallback ناامن.
- بعد از `READY_FOR_OWNER`، هر تغییر جدید در Candidate متعلق به Owner است؛ Bridge نباید در recovery بعدی آن را خودکار rollback کند.

---

# H. برنامهٔ Verification برای اثبات Invariants

## H1. Production-path tests

تمام تست‌ها باید از همان helperها و entry pointهای production استفاده کنند؛ نه یک مدل شبیه‌سازی جدا.

### State and durability

- fault injection بعد از هر `open/write/flush/fsync/replace/unlink/rmdir` مهم.
- kill subprocess در هر transition و اجرای process جدید برای recovery.
- قطع قبل/بعد از `PREPARING`, `PREPARED`, `COMMITTING`, `COMMITTED`, `ROLLED_BACK`, terminal marker.
- Backup corruption و missing/corrupt manifest/marker.
- ENOSPC/quota، permission denied، antivirus-like sharing violation.
- process-crash tests جدا از VM power-cut tests.

### Ownership

- unlink/recreate identical content با inode reuse واقعی یا filesystem test image کنترل‌شده.
- in-place write بین last snapshot و rename.
- atomic editor-save (write temp + rename) در همان فاصله.
- delete/recreate هنگام rollback.
- file-ID reuse پس از حذف و restart.
- Hard-link anchor: تا پایان transaction، اثبات شود staged object هنوز از transaction store link دارد.
- `keep-current` snapshot و تغییر پس از approval، شامل deletion/recreate و same bytes.

### Namespace containment

- parent symlink swap پیش از stage create، میان validation و replace، میان verification و unlink، و در cleanup.
- dir rename خارج root پس از pin شدن descriptor.
- mount/bind mount crossing و symlink/magic link برای Linux.
- Windows junction، mount point، symlink، cloud placeholder/reparse types و parent rename.
- اثبات اینکه victim بیرون root در هیچ سناریو تغییر نمی‌کند.

### Repository identity and concurrency

- دو installer process هم‌زمان روی یک worktree.
- recovery هم‌زمان با installer.
- installer روی دو linked worktree از یک common git dir.
- `git switch`, `git reset` (فقط در fixture تست)، `git checkout` و تغییر index توسط process مستقل در تمام state boundaries.
- تغییر HEAD بین آخرین guard و final state write.
- تست‌کننده باید ثابت کند در هر mismatch، backup/candidate محفوظ و خروجی CLI non-zero/structured conflict است.

### Visibility and user workflow

- concurrent reader در زمان ساخت Candidate باید فقط original یا Candidate کامل را ببیند؛ original نباید mixed state داشته باشد.
- Candidate تا `READY_FOR_OWNER` در UI surface نشود.
- بعد از ready، GitHub Desktop Candidate را نشان دهد و Owner بتواند diff را ببیند و local commit انجام دهد.
- هیچ commit/push/PR/merge/release توسط Installer انجام نشود.

## H2. Platform matrix

| Platform | الزام تست | نکته |
|---|---|---|
| Linux ext4 | `openat2`, `renameat2`, dirfd traversal, crash tests | process crash و VM power loss جدا |
| macOS APFS | `openat`/`renameat` semantics و path race | Linux `openat2`/`renameat2` در دسترس نیستند؛ adapter جدا لازم است |
| Windows NTFS | handle traversal, reparse point, `SetFileInformationByHandle`, share modes, lock and recovery | Windows-only test واقعی ضروری |
| Network filesystem | فقط در صورت پشتیبانی رسمی | NFS/SMB semantics ممکن است با local FS فرق کند؛ یا explicit unsupported |
| Python | دقیقاً `>=3.12,<3.13` مطابق `pyproject.toml` | Python 3.13 نتیجهٔ Python 3.12 نیست |
| Git | نسخهٔ minimum و GitHub Desktop bundled Git | رفتار worktree و file operations واقعی Desktop باید تأیید شود |

## H3. Acceptance gates

1. **Gate 1 — Design:** invariantها و threat model تصویب شوند؛ فرض «no external writers during staging» صریح باشد یا isolation جایگزینش شود.
2. **Gate 2 — Package:** همهٔ production-path crash/concurrency tests در Linux و Windows pass؛ هر unsupported FS fail-closed.
3. **Gate 3 — Exact baseline:** disposable checkout دقیق commit؛ Installer/Worktree creation؛ full diff و file inventory؛ Bridge tests.
4. **Gate 4 — Operational Windows:** Python 3.12، GitHub Desktop bundled Git، Tkinter و Candidate workflow کامل.
5. **Gate 5 — Owner acceptance:** diff review و local commit دستی؛ بدون push/publish در qualification.

---

# I. پاسخ صریح به پرسش‌های طراحی

### آیا همین architecture فعلی می‌تواند تمام invariants را تضمین کند؟

خیر، اگر فرض کنیم GitHub Desktop، Editor یا process خارجی می‌توانند هم‌زمان تغییر ایجاد کنند. Journal/Backup می‌تواند process-crash recovery را خوب پوشش دهد، اما ownership continuity، conditional mutation، containment و commit serializability را فقط با path snapshot، file ID و lock داخلی تضمین نمی‌کند.

### آیا با حذف writerهای خارجی می‌توان آن را حفظ کرد؟

بخش زیادی از خطر کاهش می‌یابد. اگر یک maintenance window واقعی ایجاد شود، external writers متوقف باشند، directory/handle operations امن شوند و backup/Journal durability رعایت شود، transaction فعلی می‌تواند راهکار متناسبی باشد. اما «به Owner بگوییم Desktop را ببند» اثبات فنی exclusion نیست؛ این یک precondition عملیاتی است و باید شفاف و قابل بررسی باشد.

### آیا Candidate Worktree architecture باید عوض شود؟

خیر. آن بخش دقیقاً ابزار مفیدی برای جداسازی checkout است. پیشنهاد این است که همین الگوی Worktree از مرحلهٔ Mission Apply به مرحلهٔ source-transform installation نیز تعمیم داده شود؛ نه اینکه Candidate runtime بازطراحی شود.

### آیا multi-file atomicity در Working Tree عادی ممکن است؟

با ۱۵ path مستقل و APIهای معمول rename، اتمیک بودن کل مجموعه فراهم نمی‌شود. می‌توان با staging/rollback آن را قابل‌بازیابی کرد، ولی mixed state در طول عملیات باقی می‌ماند. برای visibility اتمیک، نسخه باید در محل جدا ساخته و با یک reference/root switch فعال شود؛ یا checkout زندهٔ Owner در طول عملیات غیرقابل‌دسترسی/غیرقابل‌تغییر باشد.

### آیا Hash + inode + lock کافی است؟

خیر. Hash محتوا را می‌شناسد؛ file ID object را فقط تا وقتی continuity آن object برقرار است؛ lock فقط participantهای همکار را؛ path string نیز namespace را دوباره resolve می‌کند. برای ownership باید object زنده/anchor داشته باشیم؛ برای containment باید عملیات handle-relative باشد؛ برای concurrency باید writers متوقف/هماهنگ یا mutation به شیوه‌ای انجام شود که object displaced را حفظ کند.

---

# جمع‌بندی نهایی

**ریشهٔ مسئله، تلاش برای اجرای یک transaction چندفایلی روی یک Working Tree زنده و مشترک است، در حالی که Journal فقط وضعیت را ثبت می‌کند و application lock فقط بخشی از actorها را هماهنگ می‌کند.**

v0.4.0 از نظر write-ahead journaling و process-crash recovery نسبت به نسخه‌های قبلی پیشرفت کرده است. اما تا وقتی operation روی pathهایی انجام می‌شود که دیگر processها می‌توانند آن‌ها را تغییر دهند، سه مفهوم مخلوط می‌مانند: نام path، هویت object و مالکیت transaction. از این اختلاط، FND-06/10/11/12 بیرون می‌آیند. verify و commit نیز به‌علت نبود exclusion/activation واحد به FND-07/13/14 منتهی می‌شوند.

**پیشنهاد هدف:** source-transform را در یک Patch Candidate Worktree خصوصی بساز؛ تمام transformations، verify و tests را همان‌جا انجام بده؛ تنها پس از `READY_FOR_OWNER` آن را در GitHub Desktop عرضه کن. در کنار آن، Journal/Backup/terminal marker فعلی را نگه دار، ولی filesystem adapter را به عملیات directory-handle-relative و platform-specific ارتقا بده. Conflict یا metadata ambiguity باید candidate را quarantine کند، نه اینکه با حدس فایل کاربر را overwrite/delete کند.

این طرح تنها وقتی قابل قبول است که isolation تا زمان ready واقعی باشد و Owner با worktree/branch خودکار برای این نصب موافق باشد. پس از ready، کنترل به Owner منتقل می‌شود؛ Bridge نباید candidate را به‌صورت خودکار commit، push، merge یا منتشر کند.

## منابع پلتفرمی

- Linux `openat2(2)`: https://www.man7.org/linux/man-pages/man2/openat2.2.html — `dirfd`-relative lookup و `RESOLVE_BENEATH`, `RESOLVE_NO_SYMLINKS`, `RESOLVE_NO_MAGICLINKS`.
- Microsoft `CreateFileW`: https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew — sharing modes و `FILE_FLAG_OPEN_REPARSE_POINT`.
- Microsoft `FILE_RENAME_INFO`: https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_rename_info — rename نسبت به `RootDirectory` handle و replace-if-exists semantics.
- Microsoft `SetFileInformationByHandle`: https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-setfileinformationbyhandle — mutation از طریق file handle.
- Microsoft `ReplaceFileW`: https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-replacefilew — replacement با optional backup و رفتارهای failure.
- Linux `rename(2)`: https://man7.org/linux/man-pages/man2/rename.2.html — `renameat()` directory-relative naming, `RENAME_EXCHANGE` و `RENAME_NOREPLACE`؛ همچنین محدودیت cross-mount و رفتار ویژهٔ NFS.