# **Final Errata Clarification — Marker Integrity and Canonical State Registry**



Hybrid Architecture — Unchanged

Contract Clarification — Complete



این دو مورد را می‌توان بدون بازکردن معماری یا تغییر Lifecycle مصوب بست. تصمیم اصلی این اصلاحیه چنین است:

1. Handoff Marker یک فایل اختصاصی در **Git Metadata** است، نه Working Tree؛ اما از کنترل یکپارچگی مستثنا نمی‌شود و به‌صورت صریح در Metadata Inventory بررسی خواهد شد.
2. `BASELINE_VERIFIED` حفظ می‌شود و `CLONED_UNVERIFIED` مرحلهٔ مستقل قبل از آن خواهد بود. این دو State مترادف نیستند.

# **۱. Normative Handoff Marker Contract**

## **۱.۱ محل دقیق و نوع ذخیره‌سازی**

مسیر Canonical Marker:

```
<CANDIDATE_ROOT>/
└── .git/
    └── bridge-meta/
        └── patch-candidate/
            └── handoff-marker.v1.json
```

Git Metadata

Marker یک فایل Regular در Git Metadata مربوط به Repository مستقل Patch Candidate است.

این انتخاب چند الزام دارد:

- Repository باید Standalone باشد.
- `.git` باید یک Directory واقعی در Root Candidate باشد، نه یک Gitfile.
- Git Directory و Common Directory باید یکسان و مستقل از Source Repository باشند.
- مسیرهای Marker نباید Symlink، Junction یا Reparse Point داشته باشند.
- `bridge-meta` یک Namespace اختصاصی Bridge است. فایل یا Directory ناشناخته در این Namespace پذیرفته نمی‌شود.

Git امکان استفاده از `.git` به‌شکل فایل متنی حاوی `gitdir:` را نیز دارد؛ بنابراین صرف وجود نام `.git` برای اثبات محل Git Metadata کافی نیست. قرارداد حاضر صریحاً Directory واقعی را برای Patch Candidate الزام می‌کند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

gitrepository-layout Documentation+1



**Marker بخشی از Source Code، Git Tree یا Working Tree نیست.** بااین‌حال بخشی از Git Metadata است و باید در بررسی جامع Repository حساب شود.

## **۱.۲ ساختار منطقی Marker**

Marker از Canonical JSON با Schema نسخه‌دار تشکیل می‌شود.

فیلدهای الزامی:

| Field                               | معنا                                        |
| ----------------------------------- | ------------------------------------------- |
| `schema_version`                    | نسخهٔ قرارداد Marker                        |
| `candidate_id`                      | شناسهٔ یکتای Candidate                      |
| `generation_id`                     | شناسهٔ نسل ساخت Candidate                   |
| `handoff_token`                     | شناسهٔ تصادفی و یکتای این Handoff           |
| `source_bundle_sha256`              | Digest بستهٔ مستقل Source                   |
| `source_commit_oid`                 | Commit مبنا                                 |
| `source_tree_oid`                   | Tree مبنا                                   |
| `object_format`                     | نوع Object Format مخزن                      |
| `candidate_directory_identity`      | Volume/File ID یا معادل قابل‌اتکای Platform |
| `git_directory_identity`            | هویت Git Directory مستقل                    |
| `expected_head`                     | Branch و Commit مورد انتظار                 |
| `expected_index_tree_oid`           | Tree مورد انتظار Index واقعی                |
| `expected_output_tree_oid`          | Tree نهایی مورد انتظار Candidate            |
| `expected_worktree_manifest_sha256` | Digest فهرست کامل فایل‌های Working Tree     |
| `expected_config_policy_id`         | شناسهٔ نسخهٔ Configuration Policy           |
| `expected_metadata_policy_id`       | شناسهٔ نسخهٔ Metadata Inventory Policy      |

Manifest مربوط به Working Tree باید به‌صورت Canonical از تمام Pathها، نوع فایل، Mode، اندازه و Digest محتوای مورد انتظار تشکیل شود.

Marker هیچ وضعیت متغیر Lifecycle مانند `OWNER_OWNED` یا `OWNER_REMOVED` را نگه نمی‌دارد. چنین وضعیتی متعلق به Journal خارجی Bridge است. Marker پس از تثبیت نباید به‌روزرسانی یا بازنویسی شود.

این تفکیک جلوی یک مشکل مهم را می‌گیرد: تغییر State مالکیت نباید موجب تغییر Marker و در نتیجه تغییر موضوع Verification شود.

## **۱.۳ رابطهٔ Marker با Journal و Receipt**

سه مدرک باید مستقل و با یکدیگر منطبق باشند:

| مدرک                            | محل                                      | مسئولیت                                                            |
| ------------------------------- | ---------------------------------------- | ------------------------------------------------------------------ |
| Handoff Marker                  | داخل Git Metadata Candidate              | هویت و مشخصات مورد انتظار همان Candidate                           |
| Bridge Journal / Handoff Intent | خارج از Candidate، در فضای پایدار Bridge | ثبت Intent، هویت Marker، Digest، وضعیت و ترتیب Transitionها        |
| Handoff Receipt                 | خارج از Candidate، در فضای پایدار Bridge | ثبت قطعی انتقال مالکیت پس از Rename و Post-Activation Verification |

Journal حداقل باید این موارد را برای Marker ثبت کند:

- Candidate ID و Generation ID؛
- Handoff Token؛
- Path Canonical Marker؛
- SHA-256 دقیق بایت‌های Marker؛
- File ID و Volume مربوط به Marker؛
- هویت Git Directory و Candidate Directory؛
- Sequence ثبت `MARKER_DURABLE`.

Marker نیز باید تمام شناسه‌ها و Digestهای مورد انتظار Journal را تأیید کند.

**هیچ‌کدام از Marker، Journal یا Receipt به‌تنهایی مدرک کافی نیستند.** بازیابی فقط با تطبیق متقابل آن‌ها و بررسی مستقل Candidate مجاز است.

نکته: SHA-256 و File ID برای تشخیص تغییر و تطبیق شواهد هستند؛ آن‌ها در برابر Process مخربی که به تمام فایل‌های همان کاربر دسترسی دارد، تضمین امنیتی رمزنگاری‌شده ایجاد نمی‌کنند.

## **۱.۴ قرارداد Durable Installation**

Marker باید قبل از Final Verification نصب و تثبیت شود. ترتیب الزامی:

1. ساخت `MARKER_INSTALL_INTENT` در Journal با محتوای مورد انتظار، Digest و نام موقت یکتا.
2. ایجاد فایل موقت در همان Git Metadata Directory با Exclusive Create.
3. ثبت File ID فایل موقت در Journal، پیش از نوشتن کامل محتوا.
4. نوشتن Canonical JSON، Flush و `fsync` فایل یا معادل Platform.
5. بازخوانی فایل موقت، بررسی Schema، Digest و File ID.
6. انتقال فایل موقت به مسیر Canonical با Atomic No-Replace Rename.
7. Flush کردن Directoryهای مربوط و بررسی مجدد Parent Identity.
8. بازکردن Marker نهایی با روش No-Follow و بررسی مجدد محتوای Canonical، Digest، File ID و Volume.
9. ثبت `MARKER_DURABLE` در Journal.

فایل موقت در Namespace مشخص و یکتای Bridge قرار می‌گیرد و فقط هنگام `MARKER_INSTALL_INTENT` مجاز است. پس از تثبیت Marker، وجود هر فایل موقت اضافی در این Namespace ممنوع است.

اگر Process قبل از ثبت هویت فایل موقت متوقف شود و پس از Restart یک فایل موقت با هویت اثبات‌نشده پیدا شود، آن فایل نباید پاک یا جایگزین شود؛ وضعیت `QUARANTINED` خواهد بود.

اگر Crash پس از Rename و قبل از ثبت `MARKER_DURABLE` رخ دهد، Journal باید بتواند File ID و Digest از قبل ثبت‌شدهٔ فایل موقت را با فایل Canonical تطبیق دهد. فقط در صورت تطبیق کامل، Recovery مجاز است `MARKER_DURABLE` را بازسازی کند.

در Windows، Flush فایل و کنترل Directory Metadata باید در Qualification واقعی NTFS آزمایش شود؛ بدون آن نباید Durability در برابر Power Loss تضمین‌شده اعلام شود.

## **۱.۵ رابطهٔ Marker با چهار سطح Integrity Verification**

این بخش، ابهام مربوط به استثنای Marker را به‌طور صریح می‌بندد.

| سطح Verification                | Marker چگونه لحاظ می‌شود؟                                                                                                                             |
| ------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Expected Tree**               | Marker خارج از Git Tree است؛ در Expected Tree وارد نمی‌شود. هیچ فایل Working Tree دیگری نیز به‌خاطر Bridge-owned بودن از Expected Tree حذف نخواهد شد. |
| **Working Tree Bytes**          | Marker در Working Tree قرار ندارد؛ در مقایسهٔ بایت‌های Working Tree دخالت ندارد. تمام فایل‌های واقعی Working Tree همچنان باید دقیقاً بررسی شوند.      |
| **Working Tree Path Inventory** | Marker جزو Pathهای Working Tree نیست؛ اما Path مربوط به `.git` در Root باید به‌عنوان Metadata Directory با هویت مورد انتظار شناسایی شود.              |
| **Git Metadata Inventory**      | Marker به‌عنوان یک عضو صریح و اجباری Metadata Inventory ثبت و بررسی می‌شود. هیچ Exclusion کلی برای فایل‌های Bridge-owned وجود ندارد.                  |

بنابراین، Candidate دارای دو Inventory متصل به هم خواهد بود:

- **Working Tree Inventory:** تمام محتوای قابل‌مشاهده در Repository Root، به‌جز Git Metadata Directory که هویت آن جداگانه تأیید می‌شود.
- **Git Metadata Inventory:** تمام محتوای Git Directory، شامل Marker، Config، Index، HEAD، References و سایر داده‌های مورد انتظار Git.

این دو Inventory در کنار هم تمام محتوای Candidate را پوشش می‌دهند. Marker از کنترل خارج نشده است؛ فقط در طبقهٔ صحیح خود قرار گرفته است.

`Expected Tree` نیز همچنان مستقل از Working Tree Bytes محاسبه و بررسی می‌شود. بنابراین یکسان بودن Tree به‌تنهایی سلامت فایل‌های روی دیسک را اثبات نمی‌کند.

## **۱.۶ Marker در Recovery**

Marker صرفاً با حضور در مسیر Canonical معتبر شناخته نمی‌شود.

Recovery باید تمام موارد زیر را بررسی کند:

1. Marker در مسیر دقیق تعیین‌شده وجود داشته باشد.
2. Parent Directoryها و Git Directory همان هویت ثبت‌شده را داشته باشند.
3. Marker یک Regular File باشد؛ نه Symlink، Reparse Point یا فایل دارای ADS غیرمجاز.
4. File ID و Volume با مقدار ثبت‌شده در Journal مطابقت داشته باشند.
5. SHA-256 بایت‌های Marker با Journal منطبق باشد.
6. Schema و تمام فیلدهای اجباری معتبر باشند.
7. Candidate ID، Generation ID و Handoff Token با Journal تطبیق داشته باشند.
8. Source Bundle Digest، Commit و Tree با Snapshot ثبت‌شده منطبق باشند.
9. Expected Tree، Working Tree Manifest، Index و Git Metadata به‌صورت مستقل دوباره بررسی شوند.
10. وضعیت Handoff با Staging/Ready Directory Identity و Receipt تطبیق داشته باشد.

نتیجهٔ حالات غیرعادی:

| وضعیت Marker                                                                              | وضعیت Candidate         | تصمیم                                                      |
| ----------------------------------------------------------------------------------------- | ----------------------- | ---------------------------------------------------------- |
| Marker سالم و مطابق Journal                                                               | پیش از Handoff          | ادامهٔ Recovery پس از سایر بررسی‌ها                        |
| Marker غایب، قبل از `MARKER_DURABLE` و بدون فایل موقت مبهم                                | `TRANSFORMED`           | نصب Marker طبق Intent معتبر قابل‌ادامه است                 |
| Marker غایب، پس از `MARKER_DURABLE` و قبل از Handoff                                      | هر وضعیت پیش از Handoff | `QUARANTINED`؛ Marker دوباره ساخته نشود                    |
| Marker جایگزین شده، حتی با محتوای یکسان ولی File ID متفاوت                                | هر وضعیت                | `QUARANTINED`                                              |
| Marker موجود اما Digest متفاوت                                                            | هر وضعیت                | `QUARANTINED`                                              |
| Marker معتبر اما Working Tree یا Metadata تغییر کرده است                                  | پیش از Handoff          | `QUARANTINED`                                              |
| Marker پس از Handoff حذف یا تغییر یافته است                                               | `OWNER_OWNED`           | مالکیت حفظ؛ Integrity Issue گزارش شود؛ Marker بازسازی نشود |
| Marker حذف شده و Candidate نیز از Managed Ready Path خارج شده است، Receipt موفق وجود دارد | پس از Handoff           | `OWNER_REMOVED`؛ بدون Recreate                             |

**قاعدهٔ نهایی:** پس از `MARKER_DURABLE`، نبودن یا تغییر Marker هرگز مجوز بازسازی خودکار Marker نیست.

# **۲. Canonical Patch Candidate State Registry**

## **۲.۱ تصمیم دربارهٔ&#x20;**`BASELINE_VERIFIED`

Retained — Canonical

`BASELINE_VERIFIED` حذف یا Rename نمی‌شود.

این State همان مرحلهٔ تأیید مستقل Baseline است و باید بعد از `CLONED_UNVERIFIED` قرار بگیرد.

تفاوت معنایی:

| State               | معنا                                                                                                                                                            |
| ------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `CLONED_UNVERIFIED` | Import بستهٔ Bundle به Repository تازه انجام شده است؛ اما صحت Baseline، Closure آبجکت‌ها و استقلال Metadata هنوز تأیید نشده‌اند.                                |
| `BASELINE_VERIFIED` | Baseline به‌طور مستقل تأیید شده است: Commit، Tree، Object Closure، Object Format، استقلال Git Metadata و عدم وجود Alternate یا Shared Common Directory معتبرند. |

بنابراین:

```
CLONED_UNVERIFIED
        ↓
BASELINE_VERIFIED
        ↓
BRANCH_READY
```

`CLONED_UNVERIFIED` جایگزین `BASELINE_VERIFIED` نیست و `BASELINE_VERIFIED` نیز نباید برای توصیف یک Import صرفاً انجام‌شده استفاده شود.

## **۲.۲ Canonical State Registry**

این فهرست تنها رجیستری مجاز برای شناسه‌های Patch Candidate در نسخهٔ فعلی قرارداد است.

| Canonical State     | تعریف و شرط ورود                                                                                                                               | خروجی‌های مجاز                                  | Recovery و Classification                                                                                               |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `BUNDLE_PERSISTED`  | Bundle مستقل و Durable شده؛ Digest، Commit، Tree و Closure قبلاً تأیید شده‌اند.                                                                | `ALLOCATING`، `QUARANTINED`                     | اعتبار Bundle دوباره بررسی شود. غیرقابل‌اعتماد: Quarantine. غیرپایانی                                                   |
| `ALLOCATING`        | تخصیص Candidate و Staging با Intent پایدار آغاز شده است.                                                                                       | `CLONING`، `QUARANTINED`                        | Staging غایب و بدون آثار متناقض: Retry. Staging موجود باید Identity و محتوا را تطبیق دهد. غیرپایانی                     |
| `CLONING`           | Bundle در Repository مستقل در حال Import است.                                                                                                  | `CLONED_UNVERIFIED`، `QUARANTINED`              | Import ناقص یا مبهم: Quarantine؛ Import کامل با Outcome و آثار معتبر: بازسازی State بعدی. غیرپایانی                     |
| `CLONED_UNVERIFIED` | Repository ایجاد و Import انجام شده، ولی Baseline هنوز تأیید نشده است.                                                                         | `BASELINE_VERIFIED`، `QUARANTINED`              | Verification مستقل دوباره اجرا شود؛ بدون موفقیت نباید به Branch Creation رفت. غیرپایانی                                 |
| `BASELINE_VERIFIED` | Commit/Tree، Closure، استقلال Repository و Git Metadata پایه تأیید شده‌اند.                                                                    | `BRANCH_READY`، `QUARANTINED`                   | همهٔ شواهد Baseline دوباره بررسی شوند؛ اگر منطبق باشند State حفظ یا بازسازی می‌شود. غیرپایانی                           |
| `BRANCH_READY`      | Branch محلی صحیح ایجاد شده؛ `HEAD`، Index و Remote/Upstream Policy مطابق قراردادند.                                                            | `TRANSFORMING`، `QUARANTINED`                   | Branch/Ref/HEAD/Index و Configuration بررسی شوند؛ Drift: Quarantine. غیرپایانی                                          |
| `TRANSFORMING`      | عملیات Apply تغییرات مجاز آغاز شده است.                                                                                                        | `TRANSFORMED`، `QUARANTINED`                    | Manifest، خروجی و Transaction Evidence بررسی شوند. خروجی مبهم یا ناقص: Quarantine. غیرپایانی                            |
| `TRANSFORMED`       | Transform به پایان رسیده و Expected Tree و Manifest قابل محاسبه شده‌اند؛ Marker Installation باید تکمیل شود تا ورود به Verification مجاز باشد. | `VERIFYING`، `QUARANTINED`                      | اگر Marker Install Intent وجود دارد، فقط با Evidence دقیق آن را ادامه یا بازیابی کن؛ Marker مبهم: Quarantine. غیرپایانی |
| `VERIFYING`         | Marker Durable است؛ Expected Tree، Working Tree Bytes، Inventory، Git Metadata و Config در حال تأیید مستقل‌اند.                                | `READY_STAGED`، `QUARANTINED`                   | Attestation معتبر و تمام شواهد منطبق: بازسازی `READY_STAGED`. در غیر این صورت Quarantine. غیرپایانی                     |
| `READY_STAGED`      | Candidate کامل و Verified است؛ Handoff هنوز شروع نشده است.                                                                                     | `HANDOFF_PENDING`، `QUARANTINED`                | Final Revalidation اجرا شود؛ Drift یا Marker نامعتبر: Quarantine. غیرپایانی                                             |
| `HANDOFF_PENDING`   | Handoff Intent و Marker معتبر و Durable شده‌اند؛ Activation انجام‌شده یا در انتظار انجام است.                                                  | `OWNER_OWNED`، `HANDOFF_UNKNOWN`، `QUARANTINED` | Staging/Ready، Marker، Directory Identity و Receipt با هم تطبیق داده شوند. غیرپایانی                                    |
| `OWNER_OWNED`       | Rename و Post-Activation Verification موفق بوده و Receipt ثبت شده است. مالکیت در اختیار Owner است.                                             | `OWNER_ACTIVE`، `OWNER_REMOVED`                 | فقط Read-Only Audit؛ هیچ Mutation، Rollback یا Recreate. غیرپایانی                                                      |
| `OWNER_ACTIVE`      | شاهد مثبت و قابل‌اتکا از فعال‌شدن Repository توسط Owner وجود دارد.                                                                             | `OWNER_REMOVED`                                 | وضعیت Owner-owned حفظ شود؛ عدم وجود Managed Path به `OWNER_REMOVED` منجر شود. غیرپایانی                                 |
| `OWNER_REMOVED`     | Receipt موفق وجود دارد، اما Candidate دیگر در Managed Ready Path موجود نیست.                                                                   | ندارد                                           | حالت Terminal؛ هیچ Recreate یا Retry خودکار مجاز نیست.                                                                  |
| `HANDOFF_UNKNOWN`   | شواهد موجود برای اثبات موفقیت یا عدم موفقیت Handoff کافی نیستند.                                                                               | ندارد، مگر تصمیم صریح Owner برای Resolution     | Automation متوقف می‌شود؛ هیچ Activation مجدد یا Recreate خودکار مجاز نیست. Terminal برای Automation                     |
| `QUARANTINED`       | شواهد مالکیت، Marker، Content، Tree، Metadata یا Identity متناقض/نامعتبر هستند.                                                                | ندارد، مگر تصمیم صریح Owner برای Resolution     | تمام داده‌های قابل‌مشاهده حفظ می‌شوند؛ بدون Cleanup، Overwrite یا Rollback. Terminal برای Automation                    |

## **۲.۳ Transition Diagram نهایی**

\#chatgpt-mermaid-\_r_3r8\_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:14px;fill:rgb(237, 237, 237);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-\_r_3r8\_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-\_r_3r8\_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-\_r_3r8\_ .error-icon{fill:rgb(48, 48, 48);}#chatgpt-mermaid-\_r_3r8\_ .error-text{fill:rgb(237, 237, 237);stroke:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3r8\_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-\_r_3r8\_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-\_r_3r8\_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-\_r_3r8\_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-\_r_3r8\_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-\_r_3r8\_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-\_r_3r8\_ .marker{fill:rgb(175, 175, 175);stroke:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_3r8\_ .marker.cross{stroke:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_3r8\_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:14px;}#chatgpt-mermaid-\_r_3r8\_ p{margin:0;}#chatgpt-mermaid-\_r_3r8\_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3r8\_ .cluster-label text{fill:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3r8\_ .cluster-label span{color:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3r8\_ .cluster-label span p{background-color:transparent;}#chatgpt-mermaid-\_r_3r8\_ .label text,#chatgpt-mermaid-\_r_3r8\_ span{fill:rgb(237, 237, 237);color:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3r8\_ .node rect,#chatgpt-mermaid-\_r_3r8\_ .node circle,#chatgpt-mermaid-\_r_3r8\_ .node ellipse,#chatgpt-mermaid-\_r_3r8\_ .node polygon,#chatgpt-mermaid-\_r_3r8\_ .node path{fill:rgb(5, 18, 40);stroke:rgb(111, 144, 197);stroke-width:1px;}#chatgpt-mermaid-\_r_3r8\_ .rough-node .label text,#chatgpt-mermaid-\_r_3r8\_ .node .label text,#chatgpt-mermaid-\_r_3r8\_ .image-shape .label,#chatgpt-mermaid-\_r_3r8\_ .icon-shape .label{text-anchor:middle;}#chatgpt-mermaid-\_r_3r8\_ .node .katex path{fill:#000;stroke:#000;stroke-width:1px;}#chatgpt-mermaid-\_r_3r8\_ .rough-node .label,#chatgpt-mermaid-\_r_3r8\_ .node .label,#chatgpt-mermaid-\_r_3r8\_ .image-shape .label,#chatgpt-mermaid-\_r_3r8\_ .icon-shape .label{text-align:center;}#chatgpt-mermaid-\_r_3r8\_ .node.clickable{cursor:pointer;}#chatgpt-mermaid-\_r_3r8\_ .root .anchor path{fill:rgb(175, 175, 175)!important;stroke-width:0;stroke:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_3r8\_ .arrowheadPath{fill:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_3r8\_ .edgePath .path{stroke:rgb(175, 175, 175);stroke-width:1px;}#chatgpt-mermaid-\_r_3r8\_ .flowchart-link{stroke:rgb(175, 175, 175);fill:none;}#chatgpt-mermaid-\_r_3r8\_ .edgeLabel{background-color:rgb(0, 0, 0);text-align:center;}#chatgpt-mermaid-\_r_3r8\_ .edgeLabel p{background-color:rgb(0, 0, 0);}#chatgpt-mermaid-\_r_3r8\_ .edgeLabel rect{opacity:0.5;background-color:rgb(0, 0, 0);fill:rgb(0, 0, 0);}#chatgpt-mermaid-\_r_3r8\_ .labelBkg{background-color:rgba(0, 0, 0, 0.5);}#chatgpt-mermaid-\_r_3r8\_ .cluster rect{fill:rgb(48, 48, 48);stroke:rgba(255, 255, 255, 0.15);stroke-width:1px;}#chatgpt-mermaid-\_r_3r8\_ .cluster text{fill:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3r8\_ .cluster span{color:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3r8\_ div.mermaidTooltip{position:absolute;text-align:center;max-width:200px;padding:2px;font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:12px;background:rgb(48, 48, 48);border:1px solid rgba(255, 255, 255, 0.15);border-radius:2px;pointer-events:none;z-index:100;}#chatgpt-mermaid-\_r_3r8\_ .flowchartTitleText{text-anchor:middle;font-size:18px;fill:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3r8\_ rect.text{fill:none;stroke-width:0;}#chatgpt-mermaid-\_r_3r8\_ .icon-shape,#chatgpt-mermaid-\_r_3r8\_ .image-shape{background-color:rgb(0, 0, 0);text-align:center;}#chatgpt-mermaid-\_r_3r8\_ .icon-shape p,#chatgpt-mermaid-\_r_3r8\_ .image-shape p{background-color:rgb(0, 0, 0);padding:2px;}#chatgpt-mermaid-\_r_3r8\_ .icon-shape .label rect,#chatgpt-mermaid-\_r_3r8\_ .image-shape .label rect{opacity:0.5;background-color:rgb(0, 0, 0);fill:rgb(0, 0, 0);}#chatgpt-mermaid-\_r_3r8\_ .label-icon{display:inline-block;height:1em;overflow:visible;vertical-align:-0.125em;}#chatgpt-mermaid-\_r_3r8\_ .node .label-icon path{fill:currentColor;stroke:revert;stroke-width:revert;}#chatgpt-mermaid-\_r_3r8\_ .node .neo-node{stroke:rgb(111, 144, 197);}#chatgpt-mermaid-\_r_3r8\_ [data-look="neo"].node rect,#chatgpt-mermaid-\_r_3r8\_ [data-look="neo"].cluster rect,#chatgpt-mermaid-\_r_3r8\_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-\_r_3r8\_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_3r8\_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-\_r_3r8\_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-\_r_3r8\_-gradient);stroke-width:1px;}#chatgpt-mermaid-\_r_3r8\_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_3r8\_ [data-look="neo"].node .neo-line path{stroke:rgb(111, 144, 197);filter:none;}#chatgpt-mermaid-\_r_3r8\_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-\_r_3r8\_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_3r8\_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-\_r_3r8\_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-\_r_3r8\_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_3r8\_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-\_r_3r8\_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_3r8\_ .node text{font-size:14px;font-weight:600;letter-spacing:normal;fill:rgb(111, 144, 197);}#chatgpt-mermaid-\_r_3r8\_ .edgeLabels text{font-size:13px;font-weight:600;letter-spacing:-0.08px;fill:rgb(111, 144, 197);}#chatgpt-mermaid-\_r_3r8\_ .node tspan[font-weight="normal"],#chatgpt-mermaid-\_r_3r8\_ .edgeLabels tspan[font-weight="normal"]{font-weight:600;}#chatgpt-mermaid-\_r_3r8\_ .edgeLabel .label rect{opacity:1;rx:13px;ry:13px;fill:rgb(0, 0, 0);stroke:rgb(111, 144, 197);stroke-width:1px;}#chatgpt-mermaid-\_r_3r8\_ .node rect,#chatgpt-mermaid-\_r_3r8\_ .node circle,#chatgpt-mermaid-\_r_3r8\_ .node ellipse,#chatgpt-mermaid-\_r_3r8\_ .node polygon,#chatgpt-mermaid-\_r_3r8\_ .node path{fill:rgb(5, 18, 40);stroke:rgba(255, 255, 255, 0.1);stroke-width:1px;}#chatgpt-mermaid-\_r_3r8\_ .node rect{rx:16px;ry:16px;}#chatgpt-mermaid-\_r_3r8\_ .mermaid-decision .label-container{fill:rgb(0, 0, 0);stroke:rgb(111, 144, 197);stroke-dasharray:2,2;}#chatgpt-mermaid-\_r_3r8\_ .edgePaths .flowchart-link{stroke:rgb(175, 175, 175);stroke-width:1px;stroke-linecap:round;stroke-linejoin:round;}#chatgpt-mermaid-\_r_3r8\_ .marker{fill:rgb(175, 175, 175);stroke:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_3r8\_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}BUNDLE_PERSISTEDALLOCATINGCLONINGCLONED_UNVERIFIEDBASELINE_VERIFIEDBRANCH_READYTRANSFORMINGTRANSFORMEDVERIFYINGREADY_STAGEDHANDOFF_PENDINGOWNER_OWNEDOWNER_ACTIVEOWNER_REMOVEDHANDOFF_UNKNOWNQUARANTINEDIntegrity failure

تمام انتقال‌های عادی فقط در صورت ثبت Durable شواهد و رعایت شروط Entry مجازند.

`OWNER_ACTIVE` در رجیستری باقی می‌ماند، اما اجرای موفق CLI برای GitHub Desktop به‌تنهایی شرط ورود به آن نیست. تا وقتی سیگنال معتبر از فعال‌شدن Repository توسط Owner در دسترس نباشد، وضعیت باید `OWNER_OWNED` باقی بماند.

## **۲.۴ Mapping شناسه‌های قبلی به Registry Canonical**

| نام در اسناد قبلی   | نام Canonical                           | تصمیم                                                        |
| ------------------- | --------------------------------------- | ------------------------------------------------------------ |
| `REQUESTED`         | State خارج از Patch Candidate Lifecycle | مرحلهٔ Intake است؛ State ساخت Candidate نیست.                |
| `SOURCE_QUALIFIED`  | State خارج از Patch Candidate Lifecycle | متعلق به Source Snapshot است.                                |
| `BUNDLE_VERIFIED`   | State مستقل Candidate نیست              | شرط اعتبار ورودی `BUNDLE_PERSISTED` است.                     |
| `BUNDLE_PERSISTED`  | `BUNDLE_PERSISTED`                      | حفظ می‌شود.                                                  |
| `ALLOCATING`        | `ALLOCATING`                            | حفظ می‌شود.                                                  |
| `CLONING`           | `CLONING`                               | حفظ می‌شود.                                                  |
| `CLONED_UNVERIFIED` | `CLONED_UNVERIFIED`                     | حفظ و معنای آن دقیق می‌شود.                                  |
| `BASELINE_VERIFIED` | `BASELINE_VERIFIED`                     | حفظ می‌شود؛ بعد از `CLONED_UNVERIFIED`.                      |
| `BRANCH_READY`      | `BRANCH_READY`                          | حفظ می‌شود.                                                  |
| `TRANSFORMING`      | `TRANSFORMING`                          | حفظ می‌شود.                                                  |
| `TRANSFORMED`       | `TRANSFORMED`                           | حفظ می‌شود؛ نصب Marker پیش‌شرط ورود به Verification است.     |
| `VERIFYING`         | `VERIFYING`                             | حفظ می‌شود.                                                  |
| `READY_STAGED`      | `READY_STAGED`                          | حفظ می‌شود؛ Marker و تمام Integrity Checks باید معتبر باشند. |
| `HANDOFF_PENDING`   | `HANDOFF_PENDING`                       | حفظ می‌شود.                                                  |
| `OWNER_OWNED`       | `OWNER_OWNED`                           | حفظ می‌شود.                                                  |
| `OWNER_ACTIVE`      | `OWNER_ACTIVE`                          | حفظ می‌شود، با شرط شاهد مثبت Owner Activity.                 |
| `OWNER_REMOVED`     | `OWNER_REMOVED`                         | حفظ می‌شود و Terminal است.                                   |
| `HANDOFF_UNKNOWN`   | `HANDOFF_UNKNOWN`                       | حفظ می‌شود و Terminal برای Automation است.                   |
| `QUARANTINED`       | `QUARANTINED`                           | حفظ می‌شود و Terminal برای Automation است.                   |

# **۳. Updated Transition and Recovery References**

برای جلوگیری از اختلاف بین Errata قبلی و این نسخه، فقط این ارجاعات اصلاح می‌شوند:

| محل قرارداد قبلی                                    | اصلاح Canonical                                                                   |
| --------------------------------------------------- | --------------------------------------------------------------------------------- |
| Transition از `CLONED_UNVERIFIED` به `BRANCH_READY` | به دو انتقال `CLONED_UNVERIFIED → BASELINE_VERIFIED → BRANCH_READY` تفکیک می‌شود. |
| شروط ورود به `VERIFYING`                            | نصب و تثبیت Marker و ثبت `MARKER_DURABLE` به‌عنوان شرط اجباری اضافه می‌شود.       |
| Expected Tree Verification                          | Marker خارج از Tree است؛ Marker در Git Metadata Inventory بررسی می‌شود.           |
| Working Tree Inventory                              | هیچ استثنای Bridge-owned اضافه نمی‌شود؛ Marker در Metadata Inventory قرار دارد.   |
| Git Metadata Verification                           | فایل Canonical Marker و هویت آن جزئی از Expected Metadata Inventory است.          |
| Recovery در `VERIFYING`                             | Marker باید با Journal تطبیق کند؛ حضور تنها کافی نیست.                            |
| Recovery در `READY_STAGED`                          | Marker، File ID، Digest و تمام Attestationها دوباره تأیید می‌شوند.                |
| Recovery در `HANDOFF_PENDING`                       | تطبیق Marker با Intent، Staging/Ready Identity و Receipt لازم است.                |
| Recovery در `OWNER_OWNED`                           | Marker Drift فقط Review ایجاد می‌کند؛ عدم وجود Marker مجوز بازسازی نیست.          |
| Recovery در `OWNER_REMOVED`                         | Marker حتی اگر قبلاً معتبر بوده باشد، بهانه‌ای برای Recreate نیست.                |

اصل قبلی دربارهٔ Handoff همچنان پابرجاست: اگر Rename موفق باشد و Post-Activation Verification شکست بخورد، مالکیت به Owner منتقل شده و Bridge فقط می‌تواند وضعیت Review را ثبت کند؛ Rollback یا Cleanup مجاز نیست.

# **۴. Regression Tests — Marker Integrity and Canonical State**

## **۴.۱ Marker Tests**

| Test ID  | سناریو                                                           | نتیجهٔ الزامی                                                                                                  |
| -------- | ---------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| `MK-R01` | نصب Marker در مسیر Canonical                                     | Marker دقیقاً در Git Metadata Directory ثبت شود؛ هیچ فایل Marker در Working Tree ایجاد نشود.                   |
| `MK-R02` | بررسی Expected Tree                                              | Marker در Expected Tree دیده نشود؛ تمام فایل‌های واقعی Source/Output همچنان بررسی شوند.                        |
| `MK-R03` | بررسی Working Tree Inventory                                     | Marker خارج از Inventory فایل‌های Working Tree باشد؛ `.git` با هویت معتبر به‌عنوان Metadata Directory ثبت شود. |
| `MK-R04` | بررسی کامل Git Metadata Inventory                                | Marker صریحاً در Inventory باشد و هیچ فایل ناشناخته یا استثنای کلی Bridge-owned پذیرفته نشود.                  |
| `MK-R05` | دست‌کاری یک فایل واقعی Working Tree با نام مشابه Marker          | تغییر شناسایی شود؛ Marker نامعتبر یا مسیر مشابه نباید باعث Exclusion شود.                                      |
| `MK-R06` | Marker با بایت‌های متفاوت ولی طول یکسان                          | Digest mismatch و `QUARANTINED`                                                                                |
| `MK-R07` | جایگزینی Marker با فایل جدید دارای محتوای یکسان                  | تفاوت File ID شناسایی و `QUARANTINED`                                                                          |
| `MK-R08` | حذف Marker پس از `MARKER_DURABLE` و پیش از Handoff               | `QUARANTINED`؛ Marker بازسازی نشود.                                                                            |
| `MK-R09` | حذف Marker پس از `OWNER_OWNED` در حالی که Candidate موجود است    | مالکیت حفظ؛ Review Required؛ Marker بازسازی نشود.                                                              |
| `MK-R10` | تبدیل Marker به Symlink یا Reparse Point                         | Fail-Closed؛ عدم Activation                                                                                    |
| `MK-R11` | ساخت Marker اضافی در Namespace دیگر Git Metadata                 | Metadata Inventory mismatch و `QUARANTINED`                                                                    |
| `MK-R12` | وجود Marker موقت پس از Recovery                                  | فقط در صورت Intent و File Identity منطبق، بازیابی مجاز؛ فایل ناشناخته موجب Quarantine می‌شود.                  |
| `MK-R13` | Crash پس از Atomic Rename Marker و قبل از Journal Durable Record | تطبیق Marker نهایی با Intent، Digest و File ID؛ امکان بازسازی `MARKER_DURABLE` فقط در صورت انطباق کامل         |
| `MK-R14` | دست‌کاری Expected Tree در حالی که Marker بدون تغییر است          | مستقل از Marker، Expected Tree Verification باید شکست بخورد.                                                   |
| `MK-R15` | دست‌کاری Working Tree Bytes در حالی که Marker و Tree ثابت هستند  | Working Tree Verification باید شکست بخورد.                                                                     |
| `MK-R16` | Marker معتبر ولی Git Directory به Repository دیگری اشاره کند     | Marker پذیرفته نشود؛ استقلال Repository تأیید نشود.                                                            |
| `MK-R17` | Marker معتبر ولی Journal متعلق به Candidate دیگری باشد           | عدم تطبیق Candidate/Generation/Handoff Token؛ Quarantine                                                       |
| `MK-R18` | Candidate پس از Handoff و تغییر Marker، سپس حذف از Managed Path  | Receipt موفق و نبود Managed Path به `OWNER_REMOVED` منتهی شود؛ بدون Recreate                                   |

## **۴.۲ State Reconstruction Tests**

| Test ID  | سناریو                                                                   | نتیجهٔ الزامی                                                     |
| -------- | ------------------------------------------------------------------------ | ----------------------------------------------------------------- |
| `ST-R01` | Import کامل است ولی Baseline Verification انجام نشده                     | State برابر `CLONED_UNVERIFIED` باقی بماند.                       |
| `ST-R02` | Commit، Tree، Object Closure و استقلال Repository همگی تأیید شده‌اند     | انتقال به `BASELINE_VERIFIED`                                     |
| `ST-R03` | Restart از Journal دارای `BASELINE_VERIFIED` معتبر                       | حفظ یا بازسازی همان State؛ بازگشت به `CLONED_UNVERIFIED` ممنوع    |
| `ST-R04` | Baseline دارای Alternate Object Store یا Common Directory مشترک          | `QUARANTINED`؛ `BASELINE_VERIFIED` تولید نشود.                    |
| `ST-R05` | Crash پس از Marker Durable ولی پیش از تکمیل Verification                 | Recovery Marker و Candidate را بررسی و Verification را ادامه دهد. |
| `ST-R06` | Marker معتبر، اما Working Tree نامعتبر                                   | `QUARANTINED`؛ READY تولید نشود.                                  |
| `ST-R07` | Crash پس از تکمیل تمام Verificationها ولی پیش از ثبت `READY_STAGED`      | بازسازی State فقط با Attestation کامل و Marker معتبر              |
| `ST-R08` | دو Journal Record متناقض برای State یکسان                                | `QUARANTINED`                                                     |
| `ST-R09` | State اعلام‌شده در Journal جلوتر از شواهد واقعی است                      | State موفق اعلام نشود؛ Recovery Fail-Closed                       |
| `ST-R10` | State اعلام‌شده عقب‌تر است ولی شواهد کامل و Durable مرحلهٔ بعد وجود دارد | Reconstruction فقط با تطبیق تمام شواهد مستقل                      |
| `ST-R11` | هر دو مسیر Staging و Ready غایب، Receipt موفق موجود                      | `OWNER_REMOVED`؛ بدون Recreate                                    |
| `ST-R12` | هر دو مسیر غایب، Receipt موفق موجود نیست                                 | `HANDOFF_UNKNOWN`؛ بدون Recreate                                  |
| `ST-R13` | `OWNER_OWNED` و Marker حذف شده ولی Ready همچنان موجود است                | Owner Ownership حفظ؛ Review Required                              |
| `ST-R14` | تلاش Recovery برای عبور مستقیم `CLONED_UNVERIFIED → BRANCH_READY`        | Transition رد شود.                                                |

# **۵. تأیید عدم تغییر تصمیم‌های Owner و معماری**

تمام تصمیم‌های زیر بدون تغییر باقی می‌مانند.

| تصمیم مصوب                                                                                     | وضعیت           |
| ---------------------------------------------------------------------------------------------- | --------------- |
| Mission Candidate از Linked Worktree استفاده می‌کند                                            | حفظ شد          |
| Patch Candidate از Standalone Repository استفاده می‌کند                                        | حفظ شد          |
| Patch Candidate بدون Remote معتبر نیز قابل ساخت و استفاده محلی است                             | حفظ شد          |
| Remote مقصد حدس زده نمی‌شود                                                                    | حفظ شد          |
| Local Commit و Review مجاز است                                                                 | حفظ شد          |
| هیچ Push، Merge، PR یا Release خودکاری انجام نمی‌شود                                           | حفظ شد          |
| پس از Handoff موفق، Launch GitHub Desktop تلاش می‌شود                                          | حفظ شد          |
| شکست Launch مالکیت را باطل نمی‌کند                                                             | حفظ شد          |
| Candidate پس از `OWNER_OWNED` تحت Mutation، Rollback یا Cleanup خودکار Bridge قرار نمی‌گیرد    | حفظ شد          |
| `REGISTERING` در Mission Candidate مرز ممنوعیت خودکار Discard است                              | حفظ شد          |
| محدودیت‌های هم‌زمانی Processهای خارجی و Qualification واقعی Windows/Linux همچنان اعلام می‌شوند | حفظ شد          |
| `BASELINE_VERIFIED` در Canonical Registry باقی می‌ماند                                         | صریحاً تأیید شد |
| Marker به‌عنوان Git Metadata بررسی می‌شود، نه استثنا از Integrity Verification                 | صریحاً تثبیت شد |

## **وضعیت نهایی**

**Hybrid Architecture**

Closed · Unchanged

**Marker Contract**

Canonical

**Patch State Registry**

Canonical

**Recovery References**

Aligned

**Regression Criteria**

Specified

**Engineering Implementation**

Not Started / Not Authorized

**Actual Platform Qualification**

Pending

**جمع‌بندی نهایی:** `BASELINE_VERIFIED` حفظ شد؛ `CLONED_UNVERIFIED` به‌عنوان مرحلهٔ مقدماتی آن تثبیت شد. Marker نیز اکنون یک عضو صریح و قابل‌ممیزی Git Metadata است که از Expected Tree و Working Tree جدا می‌شود، اما از Integrity Verification کنار گذاشته نمی‌شود.

این دو ابهام اکنون در سطح قرارداد بسته شده‌اند. هیچ تصمیم معماری دیگری باز نیست. گام بعدی، Review نهایی Owner و صدور Engineering Mission محدود به همین قراردادهای بسته‌شده است.

هیچ کد یا Repository تغییر نکرده و هیچ Branch، Worktree، Commit، PR یا Release ایجاد نشده است.