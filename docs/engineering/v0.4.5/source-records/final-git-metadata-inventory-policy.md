# **Final Implementation Clarification — Git Metadata Inventory Policy**



Hybrid Architecture — Unchanged

Metadata Policy — Defined



این سیاست یک تکمیل اجرایی برای قراردادهای پذیرفته‌شده است. Lifecycle جدیدی معرفی نمی‌کند و هیچ تغییری در Marker Contract یا Canonical State Registry نمی‌دهد.

اصل بنیادین:

**Git Metadata Inventory یک فهرست ثابت از نام فایل‌های مجاز نیست؛ یک Inventory کامل، همراه با مالکیت هر مدخل، منشأ ایجاد، بازهٔ مجاز تغییر و وضعیت Lifecycle است.**

بنابراین یک فایل Git-managed صرفاً به دلیل اینکه Git آن را ایجاد کرده، مجاز تلقی نمی‌شود. باید عملیات مجاز ایجادکنندهٔ آن مشخص باشد و وضعیت نهایی با شواهد آن عملیات تطبیق کند.

# **۱. Normative Git Metadata Inventory Policy**

## **۱.۱ سه نوع مالکیت**

هر مدخل Git Metadata باید دقیقاً در یکی از این طبقات قرار گیرد:

| طبقه                                  | مالک                | قواعد                                                                                          |
| ------------------------------------- | ------------------- | ---------------------------------------------------------------------------------------------- |
| Stable Git Metadata                   | Git Repository      | وجود، محتوا و تغییرات طبق Snapshot و قرارداد Git بررسی می‌شوند.                                |
| Git-Generated / Transaction-Temporary | Git subprocess مشخص | فقط در محدودهٔ عملیات ثبت‌شده مجاز است؛ باقی‌ماندن آن پس از پایان عملیات نیازمند Recovery است. |
| Bridge-Owned Metadata                 | Bridge              | فقط Namespace اختصاصی Bridge و فایل‌های صریحاً تعریف‌شده، مانند Handoff Marker، مجازند.        |

هیچ مدخل ناشناخته‌ای به دلیل قرارگرفتن زیر `.git`، Git-owned تلقی نمی‌شود.

همچنین Journal و Handoff Receipt خارج از Git Directory و در فضای پایدار Bridge قرار می‌گیرند؛ بنابراین جزء Git Metadata Inventory نیستند.

## **۱.۲ دسته‌بندی Canonical Metadata**

برای Patch Candidate، ساختار پایه بر اساس Files Reference Backend تعریف می‌شود. در نسخهٔ اول، Reftable Backend، Shared Common Directory و Git Worktree اضافی در Patch Candidate پشتیبانی نمی‌شوند.

| دسته                           | نمونه‌ها                                                       | مالک           | سیاست                                                                            |
| ------------------------------ | -------------------------------------------------------------- | -------------- | -------------------------------------------------------------------------------- |
| Repository Identity            | `.git/`، `HEAD`، `config`، `description`                       | Git            | باید با Repository مستقل و Snapshot پایه منطبق باشند.                            |
| Index                          | `index` و ساختارهای مرتبط                                      | Git            | محتوای منطقی Index باید با Tree مورد انتظار مطابقت داشته باشد.                   |
| References                     | `refs/heads/`، `packed-refs`                                   | Git            | فقط Referenceهای مورد انتظار مجازند.                                             |
| Reflogs                        | `logs/HEAD`، `logs/refs/heads/`                                | Git            | فقط تغییرات ناشی از عملیات ثبت‌شده پذیرفته می‌شوند.                              |
| Object Database                | `objects/`، `objects/pack/`، Loose Objects                     | Git            | Object Closure باید کامل باشد؛ Alternate ممنوع است.                              |
| Repository Information         | `info/exclude`، `info/refs` و سایر فایل‌های `info/`            | Git            | فقط موارد موجود در Baseline یا خروجی عملیات صریح مجازند.                         |
| Git Operation State            | `FETCH_HEAD`، `ORIG_HEAD`، `MERGE_HEAD`، `REBASE_HEAD` و مشابه | Git            | در عملیات Bridge محدودیت مشخص دارند؛ وجودشان باید با Operation Policy تطبیق کند. |
| Git Lock Files                 | `index.lock`، `config.lock`، `packed-refs.lock` و Ref Lockها   | Git subprocess | فقط هنگام عملیات فعال و ثبت‌شده مجازند.                                          |
| Object Transaction Temporaries | `tmp_obj_*`، `tmp_pack_*`                                      | Git subprocess | فقط در عملیات Object Import یا Pack فعال مجازند.                                 |
| Bridge Metadata                | `.git/bridge-meta/patch-candidate/handoff-marker.v1.json`      | Bridge         | دقیقاً مطابق Marker Contract پذیرفته می‌شود؛ فایل اضافه یا جایگزین ممنوع است.    |

Git، References، Packed References، Object Database، Index و Reflogs را در مسیرهای مشخصی از Git Directory نگهداری می‌کند؛ همچنین در Repositoryهای دارای چند Worktree، بخشی از این داده‌ها می‌تواند در Common Directory مشترک باشد. قرارداد Standalone Patch باید این اشتراک را رد کند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

gitrepository-layout Documentation+2



### **قواعد مهم برای فایل‌های مشخص**

| مدخل                                                                       | پیش از Handoff                                                                                                                                                                         |
| -------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `index.lock`                                                               | فقط حین Git subprocess ثبت‌شده‌ای که مجاز به نوشتن Index است؛ پس از پایان subprocess نباید باقی بماند.                                                                                 |
| `config.lock`                                                              | فقط حین ایجاد یا تغییر کنترل‌شدهٔ `config` در عملیات مجاز؛ بعد از تکمیل آن عملیات باید غایب باشد.                                                                                      |
| `packed-refs`                                                              | فایل Stable Git است؛ وجود آن مجاز است، اما Referenceهای داخل آن باید با Reference Set مورد انتظار تطبیق کنند.                                                                          |
| `packed-refs.lock`                                                         | فقط حین عملیات صریح ثبت‌شدهٔ تغییر Packed References؛ در نسخهٔ اول Bridge عملیات `pack-refs` خودکار اجرا نمی‌کند.                                                                      |
| `FETCH_HEAD`                                                               | در Patch Candidate پیش از Handoff باید غایب باشد. Import Bundle باید با روشی انجام شود که آن را ایجاد نکند؛ در صورت استفاده از `git fetch`، گزینهٔ `--no-write-fetch-head` الزامی است. |
| `ORIG_HEAD`                                                                | در تمام مراحل Bridge پیش از Handoff باید غایب باشد؛ Bridge نباید عملیات Reset، Merge یا Rebase اجرا کند.                                                                               |
| `logs/`                                                                    | فقط Reflogهای `HEAD` و Branch اختصاصی Candidate مجازند؛ محتوای آن‌ها باید با انتقال‌های Reference ثبت‌شده تطبیق کند.                                                                   |
| `objects/`                                                                 | Loose Objectها و Packهای کامل و معتبر مجازند؛ Object موقت فقط هنگام Import/Pack فعال پذیرفته می‌شود.                                                                                   |
| `objects/info/alternates`                                                  | در Patch Candidate همیشه ممنوع است.                                                                                                                                                    |
| `objects/info/http-alternates`                                             | در Patch Candidate همیشه ممنوع است.                                                                                                                                                    |
| `objects/pack/*.pack` و `*.idx`                                            | Packهای کامل و جفت‌شده پس از Import مجازند؛ Pack ناقص یا فایل موقت باقی‌مانده پس از عملیات، معتبر نیست.                                                                                |
| `objects/pack/*.keep`، `*.promisor`، Cruft/Multi-Pack Index و Commit-Graph | در v1 بدون Operation Profile صریح مجاز نیستند؛ وجود غیرمنتظره موجب Quarantine است.                                                                                                     |
| `shallow` و `shallow.lock`                                                 | ممنوع؛ Bundle مورد استفاده باید کامل و Self-Contained باشد.                                                                                                                            |
| `MERGE_HEAD`، `REBASE_HEAD`، `CHERRY_PICK_HEAD` و `sequencer/`             | در تمام مراحل Bridge پیش از Handoff ممنوع‌اند.                                                                                                                                         |
| `worktrees/`، `gitdir` و `commondir`                                       | به‌عنوان نشانهٔ Sharing یا Worktree اضافی در Patch Candidate ممنوع‌اند.                                                                                                                |

Git Fetch به‌طور معمول اطلاعات Referenceهای دریافت‌شده را در `FETCH_HEAD` می‌نویسد؛ `--no-write-fetch-head` این رفتار را غیرفعال می‌کند. بنابراین این الزام یک انتخاب اجرایی مشخص برای جلوگیری از Metadata ناخواسته است، نه یک استثنای دلخواه.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-fetch Documentation+1



`ORIG_HEAD` نیز توسط برخی عملیات تغییر اساسی HEAD، مانند Reset و Merge، ثبت می‌شود؛ ممنوعیت این عملیات در Bridge باعث می‌شود وجود آن در Candidate پیش از Handoff نشانهٔ Drift یا Operation خارج از قرارداد باشد.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-reset Documentation+2



## **۱.۳ روش تشخیص Git-Generated از Unexpected**

تشخیص صرفاً بر مبنای نام فایل یا پسوند `.lock` مجاز نیست.

برای هر Git subprocess، Bridge باید یک **Operation Record** پایدار داشته باشد که شامل این داده‌هاست:

- `operation_id`
- Candidate ID و Generation ID
- Operation Type
- Git Executable و Version
- Command Argument Digest
- Environment/Configuration Policy ID
- Process Identity شامل PID و Process Creation Identity
- Process Group یا معادل کنترل‌شدهٔ Process Descendants
- Snapshot Inventory قبل از عملیات
- فهرست Pathهای مجاز برای تغییر
- Lock و Temporary File Patternهای مجاز
- Expected Postconditions
- Exit Outcome و زمان پایان Process

Git Lock Fileها معمولاً برای ایجاد تغییر اتمیک استفاده می‌شوند: Git فایل Lock را به‌شکل Exclusive ایجاد می‌کند و پس از نوشتن، آن را به نام نهایی منتقل می‌کند. API داخلی Git نیز برای پاک‌کردن Lockهای ایجادشده هنگام خروج عادی Process طراحی شده است؛ اما قطع ناگهانی Process ممکن است آثار باقی‌مانده ایجاد کند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://github.com\&sz=32)

GitHub+1



بنابراین:

**فایل موقت فقط وقتی مجاز است که هم Operation Record معتبر داشته باشد و هم Process مربوطه، با هویت ثبت‌شده، واقعاً در حال اجرا باشد.**

پس از پایان Process، تمام فایل‌های پایدار باید دوباره بررسی شوند. فقط خروج موفق Process کافی نیست؛ Expected Postconditions نیز باید برقرار باشند.

## **۱.۴ سیاست Inventory Snapshot**

در هر نقطهٔ کنترل، Bridge باید Inventory را بدون Follow کردن Symlinkها و Reparse Pointها استخراج کند.

برای هر Entry حداقل موارد زیر ثبت شود:

```
relative_path
metadata_category
owner_class
filesystem_object_type
file_identity
volume_identity
size
content_digest
semantic_validation_result
lifecycle_state
operation_id
permitted_mutation_scope
```

برای Entryهایی که ساختار معنایی دارند، بررسی فقط با Hash انجام نمی‌شود:

- Referenceها با نام Ref و OID مؤثر بررسی می‌شوند.
- `packed-refs` با Reference Set واقعی مقایسه می‌شود.
- Reflogها با Ref و Transitionهای مورد انتظار بررسی می‌شوند.
- Index با Entryها، Modeها، Object OIDها و Extensionهای مجاز ارزیابی می‌شود.
- Object Database با Full Object Closure و بررسی سلامت Git ارزیابی می‌شود.
- Marker با File ID، Digest و Journal تطبیق داده می‌شود.

هر Entry باید در یکی از وضعیت‌های زیر قرار گیرد:

`STABLE_EXPECTED`، `OPERATION_IN_FLIGHT`، `OPERATION_COMPLETED`، `INTERRUPTED_ARTIFACT` یا `UNEXPECTED`.

Inventory کامل فقط وقتی معتبر است که وضعیت نهایی همهٔ Entryها قابل توضیح باشد.

# **۲. State-Specific Metadata Rules**

هیچ State جدیدی اضافه نمی‌شود. این جدول صرفاً سیاست Inventory را به Canonical State Registry قبلی متصل می‌کند.

| State               | Metadata مجاز و قواعد                                                                                                                                                               |
| ------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `BUNDLE_PERSISTED`  | Bundle مستقل و معتبر است؛ Candidate Git Directory هنوز وجود ندارد. هر Repository موجود در مسیر تخصیص، نیازمند بررسی هویت و احتمالاً Quarantine است.                                 |
| `ALLOCATING`        | Directory Staging می‌تواند ایجاد شده باشد؛ قبل از شروع Git Creation، Git Metadata نباید وجود داشته باشد.                                                                            |
| `CLONING`           | Git Creation و Import در حال انجام‌اند. Config، HEAD، Index، References، Objects و Lock/Temporary Files فقط مطابق Operation Record فعال پذیرفته می‌شوند.                            |
| `CLONED_UNVERIFIED` | عملیات Import کامل شده است؛ Lock و Temporary File باقی‌مانده مجاز نیست. Inventory کامل پایه ساخته می‌شود، اما صحت Baseline هنوز تأیید نشده است.                                     |
| `BASELINE_VERIFIED` | تمام Stable Metadata، Reference Set، Object Closure و Repository Independence تأیید و Snapshot آن ثبت شده است.                                                                      |
| `BRANCH_READY`      | ایجاد Branch اختصاصی با Operation Record مجاز است. تغییر مورد انتظار می‌تواند شامل HEAD، Branch Ref، Index و Reflogهای مرتبط باشد. پس از تکمیل عملیات، Inventory جدید تثبیت می‌شود. |
| `TRANSFORMING`      | تغییرات مجاز فقط در Working Tree و Bridge Transaction Data انجام می‌شوند. Git Metadata نباید تغییر کند.                                                                             |
| `TRANSFORMED`       | Git Metadata باید با Snapshot قبلی منطبق بماند؛ نصب Marker در مسیر Canonical تنها تغییر Bridge-Owned مجاز است.                                                                      |
| `VERIFYING`         | تمام Git Commands فقط‌خواندنی‌اند؛ Index Refresh/Optional Locking باید غیرفعال شود. Git Metadata، Marker و Working Tree مستقل بررسی می‌شوند.                                        |
| `READY_STAGED`      | Git Metadata در وضعیت Quiescent و Stable است؛ هیچ Lock یا Temporary Artifact مجاز نیست.                                                                                             |
| `HANDOFF_PENDING`   | هیچ Git Metadata Mutation مجاز نیست؛ فقط Activation و ثبت شواهد Handoff خارج از Candidate انجام می‌شود.                                                                             |
| `OWNER_OWNED`       | کنترل Git Metadata به Owner منتقل شده است؛ Bridge دیگر Inventory سخت‌گیرانهٔ Pre-Handoff را اعمال نمی‌کند.                                                                          |
| `OWNER_ACTIVE`      | همان سیاست Owner-Owned؛ فعالیت Git نباید با Recovery تخریبی Bridge مواجه شود.                                                                                                       |
| `OWNER_REMOVED`     | Terminal؛ Bridge حق بازسازی یا دست‌کاری Metadata ندارد.                                                                                                                             |
| `HANDOFF_UNKNOWN`   | فقط بررسی شواهد خواندنی؛ هیچ Lock یا Metadata مشکوکی حذف نمی‌شود.                                                                                                                   |
| `QUARANTINED`       | Metadata به‌صورت Forensic حفظ می‌شود؛ هیچ Cleanup یا Repair خودکاری مجاز نیست.                                                                                                      |

# **۳. Recovery Policy برای عملیات ناقص**

## **۳.۱ قاعدهٔ مشترک**

Recovery فقط زمانی مجاز است که مالکیت آثار و نتیجهٔ عملیات با شواهد پایدار قابل‌اثبات باشند.

اگر Git Operation قطع شده و آثار آن باقی مانده است، Bridge نباید فرض کند فایل Lock متعلق به همان Process یا هنوز بلااستفاده است.

**هیچ Lock File، Reference Lock، Pack Temporary یا Metadata ناشناخته‌ای به‌صورت خودکار حذف نمی‌شود.**

| وضعیت کشف‌شده                                                                              | رفتار Recovery                                                                             |
| ------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------ |
| Git subprocess هنوز فعال است و Operation Record منطبق است                                  | Recovery صبر می‌کند؛ Process دوم اجرا نمی‌کند و Inventory را به‌عنوان نهایی اعلام نمی‌کند. |
| Process پایان یافته و Operation Outcome موفق و Durable است؛ تمام Postconditionها منطبق‌اند | State بعدی طبق Canonical Registry قابل بازسازی است.                                        |
| Process متوقف شده و `index.lock` باقی مانده است                                            | `INTERRUPTED_ARTIFACT`؛ فایل حفظ می‌شود؛ Candidate وارد `QUARANTINED` می‌شود.              |
| Process متوقف شده و `config.lock` باقی مانده است                                           | همان رفتار؛ هیچ حذف یا جایگزینی.                                                           |
| Process متوقف شده و Ref Lock یا `packed-refs.lock` باقی مانده است                          | Refها و Lockها حفظ می‌شوند؛ Quarantine.                                                    |
| Process متوقف شده و `tmp_pack_*` یا `tmp_obj_*` باقی مانده است                             | Pack/Object موقت حفظ می‌شود؛ Import ناقص تلقی می‌شود؛ Quarantine.                          |
| `packed-refs` تغییر کرده ولی Operation Record معتبر نیست                                   | Drift؛ Quarantine.                                                                         |
| `FETCH_HEAD` یا `ORIG_HEAD` قبل از Handoff مشاهده شود                                      | Drift؛ Quarantine.                                                                         |
| فایل Metadata اضافه شده اما در Operation Allowlist نیست                                    | Unexpected؛ Quarantine.                                                                    |
| فایل Stable Metadata حذف یا جایگزین شده است                                                | Quarantine؛ هیچ Restore خودکاری انجام نمی‌شود.                                             |
| Lock File بدون Process فعال وجود دارد ولی Operation Record موفق است                        | نتیجهٔ عملیاتی متناقض است؛ Quarantine، نه حذف Lock.                                        |

در صورت Import ناقص، می‌توان یک Generation تازه از Bundle معتبر ساخت؛ ولی Generation قبلی باید حفظ شود و از بین بردن آثار آن نیازمند تصمیم صریح Owner خواهد بود.

## **۳.۲ رفتار ویژهٔ&#x20;**`packed-refs`

`packed-refs` یک Representation معتبر برای References است و نباید به‌صورت یک Temporary File تلقی شود. Git ممکن است Referenceها را در این فایل ذخیره کند و Referenceهای جدید را نیز در ساختار Loose `refs/` نگه دارد. بنابراین بررسی فقط پوشهٔ `refs/heads` کامل نیست.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-pack-refs Documentation+1



قواعد:

- در Baseline، حضور یا عدم حضور آن ثبت شود.
- اگر وجود دارد، تمام Referenceهای مؤثر آن بررسی شوند.
- تغییر محتوای آن فقط در یک Operation ثبت‌شدهٔ مجاز پذیرفته شود.
- در نسخهٔ اول Bridge، `pack-refs` خودکار اجرا نمی‌شود.
- Recovery پس از Crash آن را بازنویسی یا حذف نمی‌کند.
- وجود نسخهٔ جدید `packed-refs` همراه با Referenceهای Loose نباید به‌تنهایی دلیل فساد تلقی شود؛ Reference Set مؤثر باید تحلیل شود.

# **۴. تغییرات Metadata حین Git Operation**

Inventory در حین عملیات زنده، یک Snapshot نهایی و معتبر محسوب نمی‌شود.

سه مرحلهٔ کنترل تعریف می‌شود:

1. **Pre-Operation Snapshot**

   وضعیت Metadata پیش از Git Mutation ثبت می‌شود؛ تمام Lockها و فایل‌های موقت قبلی باید غایب باشند.
2. **Operation In Flight**

   فقط تغییراتی مجازند که Operation Profile مشخص کرده و Git subprocess واقعی ایجاد کرده است. Inventory به حالت `OPERATION_IN_FLIGHT` می‌رود و تا پایان Process نهایی تلقی نمی‌شود.
3. **Post-Operation Reconciliation**

   پس از پایان کامل Process و Descendants، Metadata دوباره پیمایش می‌شود. تمام تغییرات باید با Expected Postconditions و Operation Record تطبیق داشته باشند. سپس Snapshot جدید تثبیت می‌شود.

اگر در این پنجره فعالیت خارجی مشاهده شود:

- تغییر یک Entry خارج از Operation Allowlist موجب توقف و Quarantine می‌شود.
- ایجاد Lock یا Temporary File توسط Process ناشناس پذیرفته نمی‌شود.
- حذف Entry یا تغییر هویت آن موجب Quarantine می‌شود.
- حتی اگر Git Command با Exit Code صفر پایان یافته باشد، Drift خارجی نادیده گرفته نمی‌شود.

قفل داخلی Bridge جایگزین این کنترل‌ها نیست و Git خارجی یا GitHub Desktop را متوقف نمی‌کند.

# **۵. Ownership Boundary پس از Handoff**

Owner Ownership Begins

پس از موفقیت Native Rename و Post-Activation Verification و ثبت Handoff Receipt، سیاست Metadata از Pre-Handoff Integrity Enforcement به Owner-Owned Repository Policy تغییر می‌کند.

این تغییر حیاتی است:

**Metadataهایی که قبل از Handoff می‌توانستند Drift غیرمجاز محسوب شوند، بعد از Handoff می‌توانند خروجی مشروع عملیات عادی Owner باشند.**

| Metadata                 | قبل از Handoff                                        | پس از Handoff                                                           |
| ------------------------ | ----------------------------------------------------- | ----------------------------------------------------------------------- |
| `index` و `index.lock`   | فقط در Operation ثبت‌شده                              | تغییر عادی Git مجاز                                                     |
| `config` و `config.lock` | فقط در محدودهٔ تغییر کنترل‌شده                        | Owner می‌تواند Config را تغییر دهد                                      |
| `packed-refs`            | فقط در Operation مجاز                                 | تغییر عادی Reference Packing مجاز                                       |
| `FETCH_HEAD`             | باید غایب باشد                                        | Fetch عادی Owner می‌تواند آن را ایجاد یا تغییر دهد                      |
| `ORIG_HEAD`              | باید غایب باشد                                        | Reset، Merge یا Rebase توسط Owner می‌تواند آن را ایجاد یا تغییر دهد     |
| `logs/`                  | فقط HEAD و Branch مورد انتظار و Transitionهای ثبت‌شده | Reflogهای عادی Owner مجاز                                               |
| Loose/Pack Objects       | فقط Closure و Transaction مجاز                        | Git می‌تواند Object جدید تولید، Pack یا حذف کند                         |
| `refs/`                  | فقط Branchهای مجاز                                    | Branch/Tag/Remote Referenceهای Owner مجاز                               |
| Git Lock Files           | فقط هنگام Bridge subprocess معتبر                     | Lockهای عملیات عادی Owner بخشی از فعالیت مشروع Git هستند                |
| Handoff Marker           | عضو Bridge Metadata Inventory                         | تغییر یا حذف آن باید قابل مشاهده باشد، اما مالکیت Owner را باطل نمی‌کند |

پس از Handoff:

1. Bridge نباید Candidate را به‌دلیل تغییر عادی Git Metadata، `QUARANTINED` کند.
2. Recovery نباید `index.lock`، `config.lock`، Ref Lock یا فایل موقت Git را حذف کند.
3. Bridge نباید Index، HEAD، Config، References، Reflogs یا Object Database را بازگردانی کند.
4. Bridge نباید Marker را بازسازی کند.
5. حذف یا جابه‌جایی Candidate از Managed Ready Path طبق Receipt موفق به `OWNER_REMOVED` منتهی می‌شود؛ حتی اگر Owner پیش از آن Git Metadata را تغییر داده باشد.
6. Handoff Ownership با تغییر Metadata پس از آن از بین نمی‌رود.

Marker همچنان قابل بررسی است، اما پس از Handoff دیگر مبنای مجوز Mutation یا اعتبارسنجی اجباری Git Metadata برای Bridge نیست.

# **۶. Regression Criteria**

این تست‌ها باید روی Git واقعی و Processهای واقعی اجرا شوند. شبیه‌سازی فایل Lock به‌تنهایی برای پذیرش کافی نیست.

| Test ID  | سناریو                                                                                 | نتیجهٔ مورد انتظار                                                                           |
| -------- | -------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| `GI-R01` | ایجاد `index.lock` توسط Git Process ثبت‌شده هنگام نوشتن Index                          | در حالت In Flight پذیرفته شود؛ پس از پایان عملیات غایب باشد.                                 |
| `GI-R02` | باقی‌ماندن `index.lock` پس از قطع Process                                              | Interrupted Artifact؛ Quarantine؛ بدون حذف                                                   |
| `GI-R03` | ایجاد `index.lock` توسط Process ناشناس                                                 | Unexpected؛ توقف و Quarantine                                                                |
| `GI-R04` | تغییر `config.lock` هنگام Config Creation ثبت‌شده                                      | پذیرفته شود؛ Final `config` با Expected Config تطبیق کند.                                    |
| `GI-R05` | باقی‌ماندن `config.lock` بعد از Crash                                                  | حفظ و Quarantine؛ بدون Overwrite                                                             |
| `GI-R06` | حضور معتبر `packed-refs` با Reference Set مورد انتظار                                  | پذیرفته شود.                                                                                 |
| `GI-R07` | تغییر `packed-refs` بدون Operation Record                                              | Drift؛ Quarantine                                                                            |
| `GI-R08` | وجود `packed-refs.lock` بدون عملیات Reference Packing مجاز                             | Quarantine؛ بدون حذف                                                                         |
| `GI-R09` | ایجاد `FETCH_HEAD` در حین Bridge Bundle Import با `--no-write-fetch-head`              | نباید رخ دهد؛ رخداد موجب Quarantine می‌شود.                                                  |
| `GI-R10` | وجود `FETCH_HEAD` در Candidate پیش از Handoff                                          | Quarantine                                                                                   |
| `GI-R11` | ایجاد `FETCH_HEAD` پس از Handoff توسط Owner Fetch                                      | پذیرفته؛ مالکیت حفظ شود.                                                                     |
| `GI-R12` | ایجاد `ORIG_HEAD` پس از عملیات Reset خارجی پیش از Handoff                              | Quarantine؛ بدون Reset یا حذف خودکار                                                         |
| `GI-R13` | ایجاد `ORIG_HEAD` پس از Handoff توسط Owner                                             | پذیرفته؛ مالکیت حفظ شود.                                                                     |
| `GI-R14` | ایجاد Reflog مربوط به HEAD/Branch هنگام Branch Creation ثبت‌شده                        | پذیرفته شود؛ OID Transitionها تطبیق کنند.                                                    |
| `GI-R15` | ایجاد Reflog برای Branch نامرتبط قبل از Handoff                                        | Unexpected; Quarantine                                                                       |
| `GI-R16` | تغییر Reflog توسط Owner پس از Handoff                                                  | پذیرفته شود.                                                                                 |
| `GI-R17` | Import کامل و ایجاد Packهای `.pack` و `.idx` معتبر                                     | پذیرفته شود؛ Object Closure برقرار باشد.                                                     |
| `GI-R18` | Crash و باقی‌ماندن `tmp_pack_*`                                                        | حفظ و Quarantine؛ بدون Cleanup                                                               |
| `GI-R19` | Crash و باقی‌ماندن `tmp_obj_*`                                                         | حفظ و Quarantine                                                                             |
| `GI-R20` | ایجاد `objects/info/alternates` پیش از Handoff                                         | Quarantine                                                                                   |
| `GI-R21` | تغییر `index` حین Transform، با اینکه قرارداد آن را ثابت نگه می‌دارد                   | Drift؛ Quarantine                                                                            |
| `GI-R22` | حذف `HEAD` یا `config` پیش از Handoff                                                  | Quarantine؛ بدون بازسازی خودکار                                                              |
| `GI-R23` | جایگزینی `packed-refs` با فایل جدید دارای محتوای یکسان ولی File Identity متفاوت        | اختلاف هویت شناسایی شود؛ Operation Record لازم است؛ در غیر این صورت Quarantine               |
| `GI-R24` | Git Process ثبت‌شده موفق است ولی Postconditionهای Reference با نتیجه تطبیق ندارند      | Quarantine؛ Exit Code به‌تنهایی کافی نیست.                                                   |
| `GI-R25` | Owner پس از Handoff یک Commit ایجاد کند و Index، HEAD، refs، logs و Objects تغییر کنند | همهٔ تغییرات مشروع پذیرفته شوند؛ Bridge آن‌ها را پاک یا بازنویسی نکند.                       |
| `GI-R26` | Owner پس از Handoff عملیات Fetch، Reset، Rebase و Branch Creation انجام دهد            | Metadata تغییر کند، اما Ownership معتبر باقی بماند.                                          |
| `GI-R27` | باقی‌ماندن Lock File پس از Crash در حالت `OWNER_OWNED`                                 | Bridge آن را حذف نکند و Recovery تخریبی انجام ندهد.                                          |
| `GI-R28` | حذف یا تغییر Handoff Marker پس از Handoff                                              | Integrity Issue قابل گزارش باشد؛ `OWNER_OWNED` حفظ شود؛ Marker بازسازی نشود.                 |
| `GI-R29` | Restart هنگام `CLONING` با Pack نهایی کامل ولی Operation Outcome نامشخص                | بدون Postconditionهای کامل State بازسازی نشود؛ Candidate حفظ و در صورت ابهام Quarantine شود. |
| `GI-R30` | Restart هنگام `BRANCH_READY` با Ref و Reflog منطبق، اما بدون Lock یا Artifact ناقص     | `BRANCH_READY` فقط با تطبیق کامل Operation Record قابل بازسازی باشد.                         |

# **۷. Traceability و اتصال به قرارداد مصوب**

این سیاست به بخش‌های قبلاً پذیرفته‌شده متصل است، بدون اینکه State یا Architecture جدیدی ایجاد کند.

| بخش پذیرفته‌شده                                    | تکمیل این Policy                                                              |
| -------------------------------------------------- | ----------------------------------------------------------------------------- |
| Patch Candidate Standalone Repository              | Git Metadata باید مستقل باشد؛ Common Directory و Alternate ممنوع‌اند.         |
| Source Bundle و Baseline Verification              | Object Store، Reference Set و Metadata پس از Import باید کامل Inventory شوند. |
| `BASELINE_VERIFIED`                                | Snapshot پایهٔ Git Metadata در این State تثبیت می‌شود.                        |
| `BRANCH_READY`                                     | تغییرات Branch/HEAD/Index/Reflog باید به Operation ثبت‌شده متصل باشند.        |
| `TRANSFORMING`                                     | Git Metadata ثابت می‌ماند؛ Transform فقط روی Working Tree مجاز است.           |
| `TRANSFORMED` و Marker Contract                    | Marker تنها Bridge-Owned Metadata مجاز و یک عضو صریح Inventory است.           |
| `VERIFYING` و `READY_STAGED`                       | Inventory کامل و Quiescent باید با Baseline و Operation History تطبیق کند.    |
| `HANDOFF_PENDING`                                  | هیچ Git Metadata Mutation جدیدی مجاز نیست.                                    |
| `OWNER_OWNED` و `OWNER_ACTIVE`                     | Git Metadata تحت کنترل Owner قرار می‌گیرد؛ تغییرات عادی Git پذیرفته می‌شوند.  |
| `OWNER_REMOVED`، `HANDOFF_UNKNOWN` و `QUARANTINED` | هیچ Recovery تخریبی یا Candidate Recreate انجام نمی‌شود.                      |

# **۸. محدودیت‌های باقی‌مانده**

سه محدودیت باید در Engineering Qualification صریحاً حفظ شوند:

**۱. Git Version و Storage Backend:** پیاده‌سازی v1 باید Ref Storage مشخص و پشتیبانی‌شده را تثبیت کند. Reftable یا ساختارهای جدید Metadata بدون Qualification و Operation Profile جدید پذیرفته نمی‌شوند.

**۲. Processهای خارجی در زمان Pre-Handoff:** اگر Process دیگری بتواند هم‌زمان همان Repository را تغییر دهد، Bridge نمی‌تواند صرفاً با اتکا به Lock File تشخیص دهد آن تغییر متعلق به عملیات مجاز است. ثبت Process Identity، بررسی کامل Inventory و توقف در برابر Writer ناشناس الزامی است؛ تضمین OS Isolation همچنان وجود ندارد.

**۳. تغییرات پس از Handoff:** Bridge دیگر مالک Repository نیست. پس از موفقیت Handoff، Integrity Policy فقط برای تشخیص وضعیت مالکیت و گزارش‌های صریح به‌کار می‌رود؛ نه برای محدودکردن عملیات Git Owner.

## **وضعیت نهایی قرارداد**

**Hybrid Architecture**

Closed · Unchanged

**Handoff Marker Contract**

Accepted · Unchanged

**Canonical State Registry**

Accepted · Unchanged

**Git Metadata Inventory Policy**

Defined

**Regression Criteria**

Specified

**Engineering Implementation**

Not Authorized

**Actual Git/OS Qualification**

Pending

**نتیجهٔ نهایی:** اکنون سیاست Metadata در سه موقعیت از هم تفکیک شده است: Pre-Handoff Integrity، Recovery عملیات ناقص Bridge، و Post-Handoff Owner Activity. فایل‌های Git-generated دیگر نه با نامشان خودکار مجازند و نه صرفاً به دلیل وجودشان حذف می‌شوند؛ مشروعیت آن‌ها به Operation Record، Lifecycle State و Postconditionها وابسته است.

معماری Hybrid، Marker Contract و State Registry بدون تغییر باقی مانده‌اند. این پاسخ صرفاً سیاست Metadata Inventory را تکمیل می‌کند و Engineering Mission صادر نمی‌شود. هیچ کد، Repository، Branch، Worktree، Commit، PR یا Release ایجاد یا تغییر نکرده است.