# **Contract Errata — Final Hybrid Lifecycle Closure**



Design contract remains closed

Errata only



این الحاقیه معماری مصوب را تغییر نمی‌دهد. Linked Worktree برای Mission Candidate و Standalone Repository برای Patch Candidate همچنان مبنای قطعی هستند. هدف این Errata فقط بستن چهار ابهام اجرایی و تبدیل آن‌ها به شروط قابل‌ممیزی و Regression Test است.

## **۱. قاعدهٔ قطعی Recovery در Patch Candidate**

مهم‌ترین ابهام، تشخیص تفاوت میان «Handoff هنوز رخ نداده»، «Handoff رخ داده و ثبت شده» و «Handoff رخ داده اما ثبت پایدار آن ناقص مانده» است.

برای این منظور، سه مدرک مستقل لازم است:

- **Handoff Intent:** پیش از فعال‌سازی، با شناسهٔ Candidate و هویت Directory مبدأ ثبت و پایدار شده است.
- **Handoff Marker:** داخل Candidate قرار گرفته و شناسه، هویت مورد انتظار و digest قرارداد Candidate را نگه می‌دارد.
- **Handoff Receipt:** پس از موفقیت Rename و تأیید هویت مقصد، خارج از Repository و به‌صورت durable ثبت می‌شود.

صرف وجود Intent، Marker یا نام مسیر به‌تنهایی اثبات‌کنندهٔ Handoff موفق نیست.

| وضعیت پس از Restart                                           | شواهد پایدار                                                                     | وضعیت بازیابی                                                     |
| ------------------------------------------------------------- | -------------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| `HANDOFF_PENDING` و فقط Staging موجود است                     | Intent معتبر؛ Marker و هویت Staging منطبق؛ مقصد موجود نیست                       | پس از بررسی مجدد، ادامهٔ Activation مجاز است.                     |
| Ready موجود است و با هویت Staging ثبت‌شده و Marker منطبق است  | Rename انجام شده؛ Candidate همان Directory مورد انتظار است                       | `OWNER_OWNED` قابل بازسازی است؛ بدون Rollback یا Cleanup.         |
| Ready موجود است، اما هویت یا Marker منطبق نیست                | مالکیت مسیر قابل اثبات نیست                                                      | `QUARANTINED`؛ مسیر دست‌نخورده می‌ماند.                           |
| هر دو مسیر غایب‌اند و Receipt موفق وجود دارد                  | Handoff قبلاً با موفقیت ثبت شده است                                              | `OWNER_REMOVED`؛ هیچ Candidateای خودکار ساخته یا بازیابی نمی‌شود. |
| هر دو مسیر غایب‌اند، اما فقط Intent وجود دارد                 | ممکن است Rename انجام شده و Candidate پیش از ثبت Receipt حذف یا جابه‌جا شده باشد | `HANDOFF_UNKNOWN`؛ نه Retry خودکار و نه Recreate.                 |
| هر دو مسیر وجود دارند یا دو نسخه با شناسهٔ یکسان ادعا می‌شوند | شواهد متناقض یا تکثیرشده                                                         | `QUARANTINED`؛ هیچ‌کدام حذف یا جایگزین نمی‌شوند.                  |

**تعریف دقیق&#x20;**`OWNER_REMOVED`**:** Repository دیگر در مسیر مدیریت‌شدهٔ Ready وجود ندارد، در حالی که Receipt موفق Handoff موجود است. این وضعیت می‌تواند ناشی از حذف یا جابه‌جایی توسط Owner باشد؛ نبود مسیر به‌تنهایی علت دقیق آن را ثابت نمی‌کند. در هر دو حالت، Bridge حق بازسازی Candidate در آن مسیر را ندارد.

اگر Receipt هنوز ثبت نشده و هر دو مسیر غایب باشند، حتی اگر Owner واقعاً Repository را پس از Rename حذف کرده باشد، Bridge نمی‌تواند آن اتفاق را از Crash قبل از Rename تفکیک کند؛ وضعیت صحیح `HANDOFF_UNKNOWN` است.

این تفکیک از نتیجه‌گیری نادرست دربارهٔ مالکیت جلوگیری می‌کند. همچنین با اصل مصوب حفظ Candidate و ممنوعیت Cleanup خودکار پس از Handoff سازگار است.

## **۲. Mission Candidate: مرز مالکیت از ابتدای&#x20;**`REGISTERING`

### **۲.۱ اصل الزام‌آور**

`REGISTERING` باید **پیش از اولین فراخوانی‌ای که ممکن است Git را تغییر دهد** به‌صورت durable ثبت شود. از این لحظه:

```
cleanup_prohibited = true
```

این پرچم تا پایان عمر Candidate برقرار می‌ماند. ثبت `REGISTERING` مجوز شروع عملیات نیست؛ فقط یک Intent پایدار است که مشخص می‌کند هر اثر بعدی باید با شواهد مستقل بررسی شود.

### **۲.۲ Preconditions قبل از اولین Git Mutation**

پیش از اجرای `git worktree add`، Bridge باید همهٔ موارد زیر را بررسی و در Journal ثبت کند:

| سطح                | پیش‌شرط و مدرک لازم                                                                                                             |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------- |
| Source Repository  | هویت Canonical Root، شناسهٔ Git Directory و Common Directory، Object Format، `HEAD`، Branch Ref و Commit/Tree مورد انتظار       |
| Source State       | Fingerprint ایندکس، وضعیت Tracked/Untracked/Ignored، وضعیت Merge و Rebase، و کنترل Flagهای `assume-unchanged` و `skip-worktree` |
| Candidate Path     | هویت Parent Directory، نبود Symlink/Junction/Reparse Point، و اثبات اینکه مسیر مقصد از قبل متعلق به Repository دیگری نیست       |
| Git References     | نبود Branch اختصاصی Candidate و نبود Worktree Registration با مسیر یا شناسهٔ متناظر                                             |
| Git Administration | Snapshot از فهرست Worktreeها و Metadata مرتبط در Common Directory                                                               |
| Execution          | Git executable مشخص، محیط پاک‌سازی‌شده و Effective Configuration تأییدشده                                                       |
| Durable Intent     | `candidate_id`، Branch Ref مورد انتظار، Commit پایه، مسیر، شناسهٔ عملیات و `cleanup_prohibited=true` ثبت و پایدار شده باشد      |

نام Branch باید مختص Candidate و غیرقابل‌حدس‌زدن در محدودهٔ عملیاتی باشد؛ ایجاد آن باید با رفتار create-only انجام شود. استفاده از `-B` یا هر دستور Resetکنندهٔ Branch ممنوع است. Git در حالت `-b` ایجاد Branch موجود را نمی‌پذیرد، در حالی که `-B` می‌تواند آن را بازنشانی کند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-worktree Documentation



### **۲.۳ کنترل هر Mutation**

هر عملیات تغییردهندهٔ Bridge پس از ورود به `REGISTERING` باید با این ترتیب اجرا شود:

1. قفل داخلی Bridge گرفته شود؛ این قفل صرفاً از تداخل چند نمونهٔ Bridge جلوگیری می‌کند.
2. هویت Source، Common Directory و Candidate Path دوباره بررسی شود.
3. Branch Ref، Worktree Registration، `HEAD`، Index و Inventory فایل‌ها با Snapshot و آخرین وضعیت مورد انتظار مقایسه شوند.
4. Effective Git Configuration دوباره ارزیابی شود.
5. فقط در صورت انطباق کامل، همان Mutation مشخص اجرا شود.
6. نتیجهٔ عملیات و اثرات Git با شواهد مستقل بررسی و سپس در Journal ثبت شود.

قفل داخلی Bridge، GitHub Desktop یا Git خارجی را متوقف نمی‌کند. بنابراین اختلافی که بین دو بررسی ایجاد شود، باید موجب توقف عملیات و `REVIEW_REQUIRED` شود؛ نه تلاش برای اصلاح خودکار آن.

### **۲.۴ Crash یا فعالیت خارجی حین Registration**

| وضعیت پس از Restart                                                                                                | شواهد                                                                                                       | رفتار الزامی                                                                         |
| ------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| Child Process هنوز با همان Process Identity فعال است                                                               | PID همراه با زمان/شناسهٔ ایجاد Process با Intent منطبق است                                                  | عملیات دوم اجرا نشود؛ وضعیت فعلی فقط پایش شود.                                       |
| Process پایان یافته و هیچ اثر Git یا تغییر مسیر ایجاد نشده است                                                     | Branch غایب، Registration غایب، Candidate Path همچنان با هویت ثبت‌شده خالی و Source Snapshot بدون تغییر است | شروع مجدد فقط پس از اجرای مجدد تمام Preconditions مجاز است.                          |
| Branch ایجاد شده، ولی Registration ناقص است                                                                        | Branch OID، مسیر، Metadata یا `.git` pointer ناقص یا متناقض است                                             | `REVIEW_REQUIRED`؛ تمام آثار حفظ شوند.                                               |
| Registration کامل به نظر می‌رسد، ولی موفقیت Process پیش از Crash به‌صورت durable ثبت نشده است                      | ممکن است فرمان کامل شده باشد، اما نتیجهٔ معتبر در Journal نیست                                              | صرفاً از روی شکل ظاهری Branch و مسیر، مالکیت Bridge بازسازی نشود؛ `REVIEW_REQUIRED`. |
| فرمان با Exit Code موفق ثبت شده است                                                                                | Outcome پایدار است و تمام Branch/Worktree/HEAD/Index/Source postconditionها دقیقاً منطبق‌اند                | `REGISTERED` قابل بازسازی است.                                                       |
| Git یا GitHub Desktop در زمان Registration وضعیت Branch، Source، Index، مسیر یا Common Directory را تغییر داده است | اختلاف در Snapshot یا هویت‌ها                                                                               | `REVIEW_REQUIRED`؛ توقف تمام Mutationهای بعدی.                                       |

به‌ویژه، **قطع‌شدن&#x20;**`git worktree add`**&#x20;معادل شکست بدون اثر نیست**. این فرمان می‌تواند Branch و Metadata مربوط به Worktree را ایجاد کند، در حالی که عملیات کلی هنوز کامل نشده باشد. Worktreeها علاوه بر Working Directory، اطلاعات مدیریتی مشترک با Repository اصلی دارند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-worktree Documentation



### **۲.۵ محدودیت Cleanup و Rollback**

از `REGISTERING` به بعد:

- `git worktree remove`، `git worktree prune`، `git branch -D`، `git reset --hard`، `git clean -fdx` و حذف Directory مربوط به Candidate برای Recovery خودکار ممنوع‌اند.
- اگر مالکیت Bridge بر Branch، Registration یا فایل مشخصی اثبات نشود، همان شیء بدون تغییر حفظ می‌شود.
- Rollback محدودِ تغییرات Apply فقط وقتی مجاز است که Journal ثابت کند تمام تغییرات مورد نظر متعلق به همان Transaction هستند و هیچ تغییر مستقل خارجی در محدودهٔ آن‌ها رخ نداده است.
- این Rollback مجوز Discard کردن Worktree یا Candidate نیست.
- در نسخهٔ اول، برای Registration ناقص، حتی در صورت تشخیص برخی آثار Bridge، پاک‌سازی خودکار Git Administration انجام نمی‌شود؛ مسیر امن، حفظ وضعیت و ارجاع به Review است.

## **۳. Effective Git Configuration Isolation**

### **۳.۱ اصل اجرایی**

**پاک‌سازی Environment به‌تنهایی اثبات نمی‌کند Git با Configuration امن اجرا شده است.**

Git تنظیمات را از چند Scope می‌خواند: System، Global، Local، Worktree و Command. همچنین `include` و `includeIf` می‌توانند تنظیمات فایل‌های دیگری را وارد Configuration مؤثر کنند. `-c` و `GIT_CONFIG_COUNT` در Scope فرمان قرار می‌گیرند؛ اما وجود مقادیر Local را به‌خودی‌خود حذف نمی‌کنند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-config Documentation+1



بنابراین Bridge باید سه لایهٔ مستقل اعمال کند:

1. ساخت Environment کنترل‌شده برای هر Git subprocess.
2. اعمال Overrideهای صریح در Command Scope.
3. خواندن و ممیزی Effective Configuration واقعی همان subprocess و Fail-Closed در برابر تنظیمات ناسازگار.

### **۳.۲ Environment کنترل‌شده**

Git subprocess نباید Environment والد را مستقیماً دریافت کند. Bridge باید Environment جدیدی بر اساس Allowlist بسازد.

| متغیر یا گروه                                                                          | رفتار                                                                                    |
| -------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| `GIT_DIR`، `GIT_WORK_TREE`، `GIT_COMMON_DIR`                                           | حذف از Environment والد؛ محل Repository از مسیر و ساختار تأییدشده تعیین شود.             |
| `GIT_INDEX_FILE`، `GIT_OBJECT_DIRECTORY`، `GIT_ALTERNATE_OBJECT_DIRECTORIES`           | حذف؛ Git نباید Index یا Object Store ناخواسته‌ای را استفاده کند.                         |
| `GIT_CONFIG_PARAMETERS`، `GIT_CONFIG_COUNT`، `GIT_CONFIG_KEY_*`، `GIT_CONFIG_VALUE_*`  | تمام مقادیر ورودی حذف شوند؛ هیچ Configuration تزریق‌شده‌ای از Process والد پذیرفته نشود. |
| `GIT_CONFIG_GLOBAL`                                                                    | به فایل خالی و کنترل‌شده اشاره کند.                                                      |
| `GIT_CONFIG_SYSTEM` و `GIT_CONFIG_NOSYSTEM`                                            | System Configuration غیرفعال باشد.                                                       |
| `HOME` و `XDG_CONFIG_HOME`                                                             | به مسیر موقت و کنترل‌شده اختصاص یابند.                                                   |
| `GIT_TRACE*` و متغیرهای کنترل Trace                                                    | از Environment والد منتقل نشوند.                                                         |
| `GIT_EXTERNAL_DIFF`، `GIT_ASKPASS`، `SSH_ASKPASS`، `GIT_SSH*` و متغیرهای Prompt/Helper | حذف شوند؛ عملیات Bridge نباید به این مسیرهای اجرایی وابسته باشد.                         |
| `PATH`                                                                                 | محدود به مسیرهای موردنیاز و مورداعتماد باشد؛ Git executable با مسیر مشخص اجرا شود.       |

Git مستند کرده است که متغیرهایی مانند `GIT_DIR`، `GIT_WORK_TREE`، `GIT_INDEX_FILE` و `GIT_OBJECT_DIRECTORY` می‌توانند نحوهٔ تشخیص Repository یا محل داده‌های آن را تغییر دهند؛ حذف آن‌ها از Environment والد ضروری است.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-rev-parse Documentation+1



### **۳.۳ تنظیمات Command-Scope اجباری**

این تنظیمات باید برای هر Git subprocess مرتبط با Bridge، به‌صورت صریح و در Command Scope اعمال و سپس از داخل همان محیط تأیید شوند:

| تنظیم                 | مقدار/رفتار الزامی                             | هدف                                           |
| --------------------- | ---------------------------------------------- | --------------------------------------------- |
| `core.hooksPath`      | مسیر یک Directory خالی و اختصاصی Bridge        | جلوگیری از اجرای Repository Hooks             |
| `core.fsmonitor`      | `false`                                        | جلوگیری از اجرای fsmonitor hook/daemon        |
| `core.attributesFile` | فایل Attributes خالی و اختصاصی                 | جلوگیری از اعمال Global Attributes کنترل‌نشده |
| `core.autocrlf`       | `false`                                        | جلوگیری از تبدیل ضمنی مستقل از قرارداد        |
| `core.eol`            | مقدار کنترل‌شده بر اساس Platform و قرارداد EOL | قابل‌پیش‌بینی بودن Checkout                   |
| `core.safecrlf`       | `true`                                         | جلوگیری از تبدیل ناسازگار Line Ending         |
| `core.untrackedCache` | `false`                                        | جلوگیری از اتکا به Cache قبلی برای Inventory  |
| Pager                 | با `--no-pager` غیرفعال                        | جلوگیری از اجرای Pager خارجی                  |
| Prompt و Editor       | در عملیات Bridge استفاده نشوند؛ Prompt غیرفعال | جلوگیری از توقف تعاملی یا اجرای برنامهٔ جانبی |

Git Hooks می‌توانند برنامه‌های اجرایی باشند و `core.hooksPath` محل آن‌ها را کنترل می‌کند؛ بنابراین تغییر Scope فرمان، نه دست‌کاری `.git/hooks` یا تنظیمات Repository، روش صحیح برای محدود کردن Hookهای Bridge است.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

githooks Documentation+1



**شرط نسخهٔ Git:** مقدار Boolean برای `core.fsmonitor` در Gitهای قدیمی‌تر از 2.35.2 ممکن است به‌عنوان نام Hook تفسیر شود. بنابراین نسخهٔ حداقلی پشتیبانی‌شده برای این قرارداد باید `Git >= 2.36.0` باشد و Regression Test اجرای واقعی fsmonitor نیز الزامی است.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-config Documentation+1



### **۳.۴ تنظیمات ممنوع یا نیازمند رد صریح**

Override چند گزینهٔ شناخته‌شده کافی نیست. Bridge باید Effective Configuration و Attributes را نیز بررسی کند و موارد زیر را Fail-Closed رد کند:

| مورد                                                                         | سیاست                                                                                                                             |
| ---------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `include.path` و `includeIf.*.path` در Local/Worktree Config                 | رد در Mission، مگر اینکه پیاده‌سازی بتواند تمام منابع را ممیزی و در طول عملیات ثابت نگه دارد؛ قرارداد v1 این انعطاف را نمی‌پذیرد. |
| `filter.*.clean`، `filter.*.smudge` و `filter.*.process`                     | رد؛ هیچ Filter خارجی مجاز نیست.                                                                                                   |
| Attribute مؤثر `filter` روی فایل‌های Candidate                               | رد؛ حتی اگر در آن لحظه Driver تعریف نشده باشد.                                                                                    |
| `working-tree-encoding` و `ident`                                            | رد برای حفظ قابلیت پیش‌بینی و تطبیق دقیق Working Tree Bytes.                                                                      |
| Diff Driver خارجی، `diff.external` و `textconv`                              | رد؛ عملیات Bridge نباید آن‌ها را اجرا کند.                                                                                        |
| Custom Merge Driver و `merge.*.driver`                                       | رد؛ Merge خارجی در عملیات Bridge پشتیبانی نمی‌شود.                                                                                |
| `credential.helper`، `core.askPass`، SSH Command و Remote Helper             | عملیات Bridge مجاز به Network Fetch/Push یا Credential Acquisition نیست.                                                          |
| `core.worktree` یا تنظیمات ناسازگار با هویت Git Directory و Common Directory | رد؛ Git نباید به Repository یا Worktree دیگری هدایت شود.                                                                          |
| Gitlink/Submodule و Submodule Recursion                                      | رد در Candidate؛ نه Checkout و نه اجرای Update خارجی مجاز نیست.                                                                   |
| Git Hookهای محلی و Global                                                    | در عملیات Bridge با `core.hooksPath` اختصاصی Override می‌شوند؛ اجرای Hookهای اصلی Repository مجاز نیست.                           |

علت رد Filter صرفاً احتیاط نظری نیست: Git می‌تواند هنگام Checkout یا Check-in، دستورات Clean، Smudge و Process را اجرا کند. همچنین Diff Attribute می‌تواند یک Diff Driver خارجی یا Text Conversion را فعال کند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

gitattributes Documentation+3



در مقابل، Attributes داخلی `text` و `eol` برای Line Ending، و `export-subst` برای رفتار Git Archive، در چارچوب پشتیبانی قبلی مجاز می‌مانند. مقدار مؤثر Attributes برای تمام مسیرهای فایل باید با `git check-attr` و در همان محیط کنترل‌شده بررسی شود. در v1، هر Attribute دیگری که در قرارداد قبلی صریحاً پشتیبانی نشده است باید رد شود.

### **۳.۵ اثبات Effective Configuration در Process واقعی**

هر Git subprocess باید از یک Wrapper مشترک استفاده کند که:

- Git executable و آرگومان‌های ثابت و شناخته‌شده را اجرا کند؛ `shell=True` و Command String ساخته‌شده از ورودی Repository ممنوع است.
- Environment پاک‌سازی‌شده و Command-Scope Overrides را به همان Process تحویل دهد.
- پیش از Mutation، Effective Configuration را با همان Environment و همان `-c`ها بخواند.
- منبع و Scope گزینه‌های مؤثر را ثبت کند؛ مقادیر حساس Remote URL یا اطلاعات Credential در Logها افشا نشوند.
- پس از Mutation، تنظیمات و هویت‌های بحرانی را دوباره بررسی کند.

فرمان ممیزی باید از نظر Environment و Command-Scope همانند Process اصلی اجرا شود؛ برای نمونه:

```
git --no-pager -c ... config --includes --show-origin --show-scope --null --list
```

تنها اجرای یک `git config` جداگانه با Environment معمول کاربر، شاهد معتبر برای Process عملیاتی نیست. استفاده از `--show-origin` و `--show-scope` برای تشخیص منشأ و Scope تنظیمات لازم است.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-config Documentation+1



### **۳.۶ تفاوت الزام‌آور Patch و Mission**

| موضوع                           | Patch Candidate                                                        | Mission Candidate                                                                         |
| ------------------------------- | ---------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| نوع Repository                  | Standalone؛ `.git` و Common Directory مستقل                            | Linked Worktree؛ متصل به Common Directory منبع                                            |
| Repository-Level Config         | از ابتدا با Config کنترل‌شده و Allowlist ساخته می‌شود                  | Config مشترک و از قبل موجود است؛ قابل بازنویسی توسط Bridge نیست                           |
| Global/System Config            | غیرفعال و جایگزین‌شده با فایل‌های خالی                                 | دقیقاً همین سیاست                                                                         |
| Local Includes                  | نباید از Source به Candidate منتقل شوند                                | باید کشف و رد شوند                                                                        |
| Hooks و fsmonitor               | Hook Path اختصاصی خالی و fsmonitor غیرفعال                             | همان Override در هر subprocess؛ Config مشترک منبع دست‌نخورده می‌ماند                      |
| Filters و Attributes            | فقط Allowlist Attributes؛ هیچ Filter خارجی                             | بررسی `.gitattributes`، `.git/info/attributes` و Effective Config منبع؛ رد موارد ناسازگار |
| Object Store و References       | مستقل؛ بدون Alternate، Shared Common Directory یا Remote عملیات Bridge | عمداً مشترک؛ این اشتراک بخشی از ماهیت Linked Worktree است                                 |
| نتیجهٔ تغییر تنظیمات حین عملیات | عدم انطباق با Config کنترل‌شده → `QUARANTINED`                         | عدم انطباق یا تغییر Config مشترک → `REVIEW_REQUIRED`                                      |

در Patch، Repository تازه از Bundle خودبسنده ساخته می‌شود؛ Configuration منبع کپی نمی‌شود و Template ورودی Git نیز باید خالی و کنترل‌شده باشد. در Mission، چنین جداسازی‌ای ممکن نیست، زیرا Linked Worktree با Repository اصلی بخشی از Metadata و References را به اشتراک می‌گذارد.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-worktree Documentation+1



نتیجهٔ مهم: **Patch دارای Configuration Isolation قوی‌تر است؛ Mission دارای Execution Guard و Configuration Audit است، نه Isolation کامل Repository.** Bridge نباید ادعا کند تنظیمات محلی یا تغییرات هم‌زمان همان کاربر را به‌طور مطلق غیرقابل‌اجرا کرده است.

## **۴. تکمیل State Machine و Recovery در Patch Candidate**

### **۴.۱ Transition Table**

`BUNDLE_PERSISTED` حالت ورودی قطعی برای ایجاد Candidate است. انتقال به `ALLOCATING` باید خودکار و تنها پس از تأیید مجدد Bundle انجام شود.

| از                     | به                  | شرط انتقال                                                                                                                        |
| ---------------------- | ------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `BUNDLE_PERSISTED`     | `ALLOCATING`        | Digest Bundle، Commit OID، Tree OID و Self-Containment مجدداً معتبر باشند؛ Staging و Ready با شناسهٔ Candidate قبلی موجود نباشند. |
| `ALLOCATING`           | `CLONING`           | Intent تخصیص پایدار شده و Staging Directory با No-Replace ایجاد و هویت آن ثبت شده باشد.                                           |
| `CLONING`              | `CLONED_UNVERIFIED` | Bundle در Repository تازه Import شده باشد؛ هنوز تأیید نهایی Object Closure و Metadata انجام نشده است.                             |
| `CLONED_UNVERIFIED`    | `BRANCH_READY`      | Commit/Tree و Closure معتبر باشند؛ Repository مستقل، Branch محلی صحیح و بدون Upstream ساخته شده باشد.                             |
| `BRANCH_READY`         | `TRANSFORMING`      | Branch، `HEAD`، Index پایه و Config معتبر باشند؛ Manifest تغییرات مورد انتظار پایدار باشد.                                        |
| `TRANSFORMING`         | `TRANSFORMED`       | تمام تغییرات مورد انتظار کامل شده و هیچ مسیر اضافه، حذف ناخواسته یا تغییر خارج از Manifest وجود نداشته باشد.                      |
| `TRANSFORMED`          | `VERIFYING`         | عملیات تغییردهنده تمام شده؛ فرآیند Verification مستقل آغاز شود.                                                                   |
| `VERIFYING`            | `READY_STAGED`      | Expected Tree، Working Tree Bytes، Git Metadata و هویت مسیر همگی منطبق باشند؛ Attestation پایدار شود.                             |
| `READY_STAGED`         | `HANDOFF_PENDING`   | Revalidation فوری موفق باشد؛ Intent و Marker مربوط به Handoff ثبت و پایدار شوند.                                                  |
| `HANDOFF_PENDING`      | `OWNER_OWNED`       | Rename اتمیک No-Replace موفق باشد و Post-Activation Verification هویت مقصد را تأیید کند؛ Receipt پایدار ثبت شود.                  |
| `OWNER_OWNED`          | `OWNER_ACTIVE`      | فقط در صورت وجود شاهد مثبت از بازشدن واقعی Repository توسط Owner؛ شروع Process یا موفقیت CLI به‌تنهایی کافی نیست.                 |
| `OWNER_OWNED`          | `OWNER_REMOVED`     | Receipt موفق وجود داشته باشد و Repository دیگر در مسیر مدیریت‌شدهٔ Ready نباشد.                                                   |
| هر حالت پیش از Handoff | `QUARANTINED`       | Candidate موجود است، اما هویت، Tree، Bytes، Metadata یا شواهد مالکیت متناقض یا ناقص است.                                          |
| `HANDOFF_PENDING`      | `HANDOFF_UNKNOWN`   | نتیجهٔ Activation قابل اثبات نیست و هیچ مدرک کافی برای بازسازی موفقیت یا شکست وجود ندارد.                                         |

`OWNER_ACTIVE` در نسخهٔ اول صرفاً یک وضعیت قابل‌گسترش است. اجرای `github <path>` تنها نشان می‌دهد تلاش برای Launch انجام شده یا Process مربوطه شروع شده است؛ اثبات نمی‌کند Owner واقعاً Repository را در GitHub Desktop باز کرده است. بنابراین در v1، موفقیت CLI نباید `OWNER_ACTIVE` تولید کند.

### **۴.۲ Recovery Table برای تمام وضعیت‌ها**

| وضعیت durable پیش از Crash | بررسی هنگام Restart                                                                          | تصمیم                                                                                          |
| -------------------------- | -------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| `BUNDLE_PERSISTED`         | Digest و Bundle Closure معتبر؛ مسیرهای Candidate خالی                                        | انتقال به `ALLOCATING`. Bundle نامعتبر، حفظ و `QUARANTINED` می‌شود.                            |
| `ALLOCATING`               | Staging غایب، Ready غایب، هیچ Directory یا Repository دیگری با همان هویت وجود ندارد          | ایجاد مجدد Staging با No-Replace مجاز است.                                                     |
| `ALLOCATING`               | Staging با هویت ثبت‌شده و Marker دقیق موجود و خالی است                                       | انتقال به `CLONING` مجاز است.                                                                  |
| `ALLOCATING`               | Staging دارای محتوای غیرمنتظره یا هویت متفاوت است                                            | `QUARANTINED`؛ حذف یا بازنویسی نشود.                                                           |
| `CLONING`                  | Import ناقص یا Repository نیمه‌ساخته است                                                     | Staging حفظ و `QUARANTINED` شود؛ Candidate تازه از Bundle سالم و با Generation جدید ساخته شود. |
| `CLONED_UNVERIFIED`        | Commit، Tree، Object Closure و استقلال Git Metadata کامل و منطبق است                         | `BRANCH_READY` قابل بازسازی است، مشروط به ثبت شواهد کامل.                                      |
| `CLONED_UNVERIFIED`        | آبجکت ناقص، Alternate، Common Directory مشترک یا Config ناخواسته مشاهده می‌شود               | `QUARANTINED`.                                                                                 |
| `BRANCH_READY`             | Branch Ref، `HEAD`، Commit پایه، Index و عدم وجود Upstream منطبق است                         | ادامه به `TRANSFORMING` مجاز است.                                                              |
| `BRANCH_READY`             | Branch یا Metadata تغییر کرده یا Branch اضافهٔ غیرمنتظره وجود دارد                           | `QUARANTINED`.                                                                                 |
| `TRANSFORMING`             | همهٔ مسیرهای خروجی دقیقاً با Manifest و Expected Tree کامل منطبق‌اند و آثار جانبی وجود ندارد | `TRANSFORMED` با اتکا به شواهد کامل قابل بازسازی است.                                          |
| `TRANSFORMING`             | خروجی ناقص، اضافی یا متفاوت است                                                              | `QUARANTINED`؛ هیچ Rollback خودکاری اجرا نشود.                                                 |
| `TRANSFORMED`              | Manifest، Expected Tree و Baseline Index/HEAD معتبر است                                      | انتقال به `VERIFYING`.                                                                         |
| `VERIFYING`                | Verification قبلاً به‌طور کامل انجام شده و Attestation معتبر و Durable موجود است             | `READY_STAGED` قابل بازسازی است.                                                               |
| `VERIFYING`                | Attestation ناقص یا منقضی است، اما Candidate هنوز بدون تغییر و هویت آن معتبر است             | اجرای مجدد Verification فقط‌خواندنی مجاز است؛ در غیر این صورت `QUARANTINED`.                   |
| `READY_STAGED`             | Candidate هنوز دقیقاً با Attestation منطبق است                                               | Revalidation و ورود به `HANDOFF_PENDING` مجاز است.                                             |
| `READY_STAGED`             | هرگونه Drift وجود دارد                                                                       | `QUARANTINED`؛ Candidate اصلاح نمی‌شود.                                                        |
| `HANDOFF_PENDING`          | فقط Staging موجود است و هویت، Marker و Attestation منطبق‌اند                                 | Activation مجدد فقط پس از Revalidation مجاز است.                                               |
| `HANDOFF_PENDING`          | Ready با همان Directory Identity و Marker تأییدشده موجود است                                 | Handoff موفق از شواهد پایدار قابل بازسازی است؛ `OWNER_OWNED`.                                  |
| `HANDOFF_PENDING`          | Ready موجود است ولی هویت یا Marker متفاوت است                                                | `QUARANTINED`.                                                                                 |
| `HANDOFF_PENDING`          | هر دو مسیر غایب و Receipt موفق وجود ندارد                                                    | `HANDOFF_UNKNOWN`.                                                                             |
| `OWNER_OWNED`              | Ready موجود و هویت درست است                                                                  | Bridge فقط می‌تواند وضعیت را بخواند؛ تغییر محتوا ممنوع است.                                    |
| `OWNER_OWNED`              | Ready غایب و Receipt موفق موجود است                                                          | `OWNER_REMOVED`؛ Candidate بازسازی نشود.                                                       |
| `OWNER_ACTIVE`             | Repository دیگر در مسیر مدیریت‌شده نیست                                                      | `OWNER_REMOVED`؛ بدون Recreate.                                                                |
| `OWNER_REMOVED`            | مسیر مدیریت‌شده غایب است                                                                     | حالت Terminal؛ هیچ Retry یا Recreate خودکاری مجاز نیست.                                        |
| `HANDOFF_UNKNOWN`          | شواهد جدید و مستقل برای اثبات وضعیت وجود ندارد                                               | حالت Terminal برای Automation؛ فقط Owner می‌تواند آن را حل کند.                                |
| `QUARANTINED`              | هرگونه شواهد جدید بدون تصمیم Owner                                                           | هیچ Mutation خودکاری انجام نشود.                                                               |

### **۴.۳ قواعد بازسازی State از شواهد**

State فقط وقتی قابل بازسازی است که مجموعهٔ شواهد زیر با هم منطبق باشد:

- Journal با Sequence Monotonic، Checksum معتبر، `candidate_id`، `generation_id` و Transition Intent.
- Source Commit/Tree و Bundle Digest ثبت‌شده.
- Expected Manifest و Expected Tree Digest.
- هویت Directory و Volume/File ID ثبت‌شده، همراه با Marker اختصاصی Candidate.
- Git Metadata و Branch/HEAD/Index در وضعیت مورد انتظار.
- عدم وجود مسیر اضافه، Reparse Point، فایل خارج از Manifest یا تغییر غیرمنتظره.
- برای Handoff موفق، تطبیق Ready Directory با Staging Identity ثبت‌شده و Marker؛ یا وجود Receipt موفق Durable.

**وجود فایل Journal بدون انطباق با شواهد فایل‌سیستم کافی نیست.** همچنین File ID یا Inode به‌تنهایی جایگزین Marker و تطبیق محتوا نیست؛ سابقهٔ مسئلهٔ Inode Reuse و خطر تشخیص اشتباه فایل مستقل همچنان معتبر است.

`HANDOFF_UNKNOWN` برای نبود شواهد کافی دربارهٔ خود رویداد Handoff است؛ `QUARANTINED` برای وجود Candidate یا ساختاری است که شواهد آن خراب، متناقض یا غیرقابل‌اعتماد شده است. هیچ‌کدام اجازهٔ Cleanup یا بازنویسی نمی‌دهند.

## **۵. Final Verification تا Handoff: بستن پنجرهٔ Race**

### **۵.۱ ترتیب اجباری**

`READY_STAGED` یک Attestation زمان‌مند است، نه تضمین ثابت ماندن Candidate. پیش از Activation، Bridge باید Verification را دوباره اجرا کند؛ اما این بررسی جای Post-Activation Verification را نمی‌گیرد.

ترتیب دقیق:

1. بازکردن و نگه‌داشتن Handleهای لازم برای Candidate، Staging Parent و Ready Parent.
2. تأیید هویت Directory، Volume، مسیرهای والد و نبود Symlink/Junction/Reparse Point.
3. بررسی Git Metadata و استقلال Repository.
4. محاسبهٔ Expected Tree و تأیید Index پایه.
5. تطبیق Working Tree Bytes با Materialization مستقل Expected Tree.
6. ثبت Attestation نهایی، Handoff Intent و Marker به‌صورت Durable.
7. اجرای Atomic No-Replace Rename در همان Volume.
8. بازکردن مسیر Ready و اجرای تمام Post-Activation Checks.
9. ثبت Handoff Receipt و وضعیت `OWNER_OWNED`.
10. فقط در صورت موفقیت کامل این بررسی‌ها، تلاش برای Launch خودکار GitHub Desktop.

Rename در Linux باید با `renameat2(..., RENAME_NOREPLACE)` و Path Resolution محدودشده به Directory Handle انجام شود. `RENAME_NOREPLACE` در صورت وجود مقصد باید شکست بخورد و پشتیبانی آن به Filesystem وابسته است؛ `openat2` نیز باید برای محدودکردن Resolution به Root مورد اعتماد و رد Symlinkها استفاده شود.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://www.man7.org\&sz=32)

Linux manual page+1



در Windows، عملیات باید با Directory Handleهای تأییدشده و `SetFileInformationByHandle` همراه با `FILE_RENAME_INFO` انجام شود؛ `ReplaceIfExists=FALSE` الزامی است و `RootDirectory` باید Handle والد مقصد باشد. هویت File باید با Volume Serial Number و File ID مقایسه شود.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+2



### **۵.۲ پنج سطح مستقل Post-Activation Verification**

| سطح کنترل                         | آزمون دقیق بعد از Rename                                                                                                                                                                                                                            | در صورت عدم انطباق                                                                                                                                         |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **۱. Directory Identity**         | Ready به همان Directory Object اشاره کند که پیش از Rename Handle آن گرفته شده بود؛ Volume/File ID، Parent Identity و عدم Reparse Point تأیید شود؛ Staging اصلی دیگر همان Object را در مسیر قبلی نداشته باشد.                                        | اگر API موفقیت Rename را قطعی گزارش کرده باشد، Handoff رخ داده است: `OWNER_OWNED` با وضعیت سلامت `REVIEW_REQUIRED`. هیچ جابه‌جایی معکوس یا حذف انجام نشود. |
| **۲. Candidate Git Metadata**     | `.git`، Git Directory، Common Directory، Object Format، Branch، `HEAD`، Ref OID، Index و Config Fingerprint با مشخصات Standalone Candidate منطبق باشند؛ Alternate Object Store یا Shared Common Directory وجود نداشته باشد.                         | `OWNER_OWNED` با `REVIEW_REQUIRED`؛ Launch خودکار Desktop متوقف شود.                                                                                       |
| **۳. Expected Tree**              | Temporary Index مستقل از Working Tree با Source Tree پایه و Manifest تغییرات ساخته شود؛ `git write-tree` دقیقاً Expected Tree OID را تولید کند؛ Expected Map شامل تمام Added/Modified/Deleted Pathها، Modeها و Object Typeها تطبیق داده شود.        | `OWNER_OWNED` با `REVIEW_REQUIRED`؛ هیچ Index یا Working Tree اصلاح نشود.                                                                                  |
| **۴. Working Tree Bytes**         | تمام فایل‌های واقعی با Materialization مستقل Expected Tree و قواعد کنترل‌شدهٔ EOL مقایسه شوند؛ Digest بایت، نوع، اندازه، Mode و Inventory مسیرها منطبق باشد؛ فایل اضافه، Reparse Point، Symlink، ADS ناخواسته یا محتوای غیرمنتظره وجود نداشته باشد. | `OWNER_OWNED` با `REVIEW_REQUIRED`؛ محتوای متغیر دست‌نخورده بماند.                                                                                         |
| **۵. Owner Handoff Registration** | پس از موفقیت Rename و Post-Checks، Receipt مستقل شامل Candidate ID، Handoff Token، Directory Identity، Expected Tree Digest، Working Tree Digest، Metadata Digest و زمان تأیید پایدار شود.                                                          | اگر Receipt ثبت نشد، مالکیت به عقب برنمی‌گردد؛ Recovery باید از Marker، Identity و مسیرها استفاده کند. نبود شواهد کافی به `HANDOFF_UNKNOWN` منتهی می‌شود.  |

### **۵.۳ رفتار قطعی در برابر تغییر بین Verification و Rename**

اگر Candidate پس از Final Attestation ولی پیش از موفقیت Rename توسط Git خارجی، ویرایشگر یا GitHub Desktop تغییر کند، نتیجهٔ Post-Activation Verification تعیین‌کننده است:

| تغییر مشاهده‌شده پس از Rename                      | رفتار Bridge                                                                                                 |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| تغییر محتوا یا اضافه/حذف فایل                      | `OWNER_OWNED` با `REVIEW_REQUIRED`؛ بدون Restore یا حذف فایل                                                 |
| تغییر `HEAD`، Branch Ref یا Index                  | `OWNER_OWNED` با `REVIEW_REQUIRED`؛ بدون Reset                                                               |
| تغییر `.git/config`، Git Directory یا Object Store | `OWNER_OWNED` با `REVIEW_REQUIRED`؛ بدون بازسازی Metadata                                                    |
| اختلاف Expected Tree یا Working Tree Bytes         | `OWNER_OWNED` با `REVIEW_REQUIRED`؛ بدون اصلاح محتوا                                                         |
| تغییر هویت Ready Directory یا جایگزینی مسیر        | عدم انطباق هویت ثبت شود؛ هیچ شیء ناشناخته‌ای پاک یا جایگزین نشود                                             |
| موفقیت Rename، ولی شکست Post-Check                 | Handoff باطل نمی‌شود؛ Owner مالک مسیر است، Bridge فقط وضعیت را گزارش می‌کند و Desktop را خودکار باز نمی‌کند. |

**قاعدهٔ غیرقابل‌مذاکره:** موفقیت Rename مرز انتقال کنترل به Owner است. شکست Verification پس از آن، مجوز Rollback، انتقال Repository به مسیر Quarantine، حذف آن یا بازنویسی آن را ایجاد نمی‌کند.

### **۵.۴ تضمین، Attestation و محدودیت Race**

| ویژگی                                                                    | سطح تضمین                                                                     |
| ------------------------------------------------------------------------ | ----------------------------------------------------------------------------- |
| عدم جایگزینی Ready موجود هنگام Activation                                | تضمین عملیاتی در صورت پشتیبانی واقعی Filesystem از No-Replace و رد مقصد موجود |
| انتقال اتمیک Namespace در همان Volume                                    | تضمین وابسته به OS و Filesystem و آزمون عملی آن                               |
| پیوستگی هویت Directory در زمان Rename                                    | با Handle و Volume/File ID قابل بررسی است                                     |
| تطبیق Expected Tree، Git Metadata و Working Tree Bytes                   | Attestation در لحظهٔ Verification                                             |
| ثابت ماندن Candidate پس از Post-Check                                    | تضمین نمی‌شود                                                                 |
| جلوگیری مطلق از ویرایش هم‌زمان توسط Process هم‌سطح کاربر                 | تضمین نمی‌شود                                                                 |
| Atomicity بین Rename، تمام فایل‌های Candidate، Journal و Handoff Receipt | تضمین نمی‌شود؛ Recovery باید Crash Window را پوشش دهد                         |

اگر Process دیگری پس از آخرین Post-Check و قبل یا حین Launch محتوا را تغییر دهد، Bridge نمی‌تواند با یک Attestation قدیمی آن تغییر را منتفی اعلام کند. همین‌طور تغییری که انجام و قبل از Post-Check کاملاً بازگردانده شود ممکن است قابل مشاهده نباشد. برای جلوگیری قطعی از چنین Writerهایی، OS Isolation یا مکانیزم Quiescence واقعی لازم است؛ قرارداد فعلی چنین ادعایی ندارد.

## **۶. Exact Implementation Obligations**

موارد زیر شروط پذیرش پیاده‌سازی‌اند، نه پیشنهادهای اختیاری.

| شناسه | الزام اجرایی                                                                          | معیار پذیرش                                                                                             |
| ----- | ------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| IM-01 | Journal پایدار، نسخه‌دار، Checksumدار و دارای Sequence Monotonic برای هر دو Lifecycle | Restart هیچ Transition ثبت‌شده‌ای را بدون مدرک معکوس نکند.                                              |
| IM-02 | Bundle مستقل و قابل‌تأیید                                                             | Repository مقصد بدون اتکا به Source Object Store ساخته و `fsck` شود.                                    |
| IM-03 | Candidate Directory با No-Replace ساخته و هویت آن ثبت شود                             | مسیر موجود یا جایگزین‌شده هرگز Overwrite نشود.                                                          |
| IM-04 | Patch Git Config با Allowlist ساخته شود                                               | هیچ Config منبع، Template یا Alternate ناخواسته وارد نشود.                                              |
| IM-05 | Mission `REGISTERING` پیش از Git Mutation پایدار شود                                  | Crash یا Process Termination بدون وضعیت Review حل‌نشده نماند.                                           |
| IM-06 | Mission Branch و Worktree Postcondition مستقل داشته باشند                             | وجود Branch به‌تنهایی معادل Registration موفق نباشد.                                                    |
| IM-07 | هیچ Candidate Discard خودکاری از `REGISTERING` به بعد انجام نشود                      | تست‌ها عدم اجرای `worktree remove`، `prune`، `branch -D` و حذف Candidate را در Recovery تأیید کنند.     |
| IM-08 | تمام Git Processها از Wrapper یکسان عبور کنند                                         | Environment، `-c`ها و Effective Configuration واقعی هر عملیات قابل ممیزی باشد.                          |
| IM-09 | Hooks، fsmonitor، Filters و External Driverها کنترل شوند                              | Sentinel Processها در تست‌های واقعی اجرا نشوند.                                                         |
| IM-10 | Attributes و EOL به‌صورت قابل‌پیش‌بینی مدیریت شوند                                    | Expected Working Tree Bytes با Materialization مستقل منطبق باشند.                                       |
| IM-11 | Rename فقط با No-Replace و Handle/Path امن انجام شود                                  | Fail-Closed در نبود پشتیبانی OS/Filesystem؛ بدون Copy/Delete Fallback.                                  |
| IM-12 | Post-Activation Verification مستقل از Pre-Activation باشد                             | تغییر بین دو مرحله شناسایی و به Review تبدیل شود.                                                       |
| IM-13 | Receipt مستقل و پایدار پس از Handoff ثبت شود                                          | Crash در بازهٔ Rename تا Receipt به `OWNER_OWNED`، `OWNER_REMOVED` یا `HANDOFF_UNKNOWN` صحیح منتهی شود. |
| IM-14 | رفتار پس از Handoff Read-Only بماند                                                   | هیچ Rollback، Cleanup، Rewrite یا Recreate خودکار روی Candidate Owner-Owned رخ ندهد.                    |
| IM-15 | Launch GitHub Desktop از Lifecycle مالکیت جدا باشد                                    | شکست Launch هرگز Handoff را باطل نکند؛ نبود Candidate پیش از Launch به `OWNER_REMOVED` منتهی شود.       |

## **۷. Regression Test Matrix**

این تست‌ها باید در سطح Git واقعی، Filesystem واقعی و Process Termination اجرا شوند؛ Mock کردن صرف Git یا شبیه‌سازی Rename برای پذیرش کافی نیست.

### **۷.۱ Patch Candidate Lifecycle و Recovery**

| Test ID  | سناریو                                                                             | نتیجهٔ الزامی                                                                 |
| -------- | ---------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| `PC-R01` | `BUNDLE_PERSISTED` معتبر، بدون Staging یا Ready                                    | انتقال به `ALLOCATING` و ایجاد Candidate با مسیر No-Replace                   |
| `PC-R02` | Crash پس از ثبت `ALLOCATING` و قبل از ساخت Directory                               | Retry تخصیص فقط با همان Intent و بررسی مجدد مسیرها                            |
| `PC-R03` | Crash هنگام Import Bundle                                                          | Staging ناقص حفظ و `QUARANTINED`؛ Generation جدید برای ساخت مجدد              |
| `PC-R04` | Bundle دارای Commit یا Tree متفاوت با Snapshot                                     | توقف؛ عدم ورود به `BRANCH_READY`                                              |
| `PC-R05` | Repository مقصد دارای Object Alternate یا Common Directory مشترک                   | `QUARANTINED`                                                                 |
| `PC-R06` | Branch Ref از قبل وجود دارد                                                        | ایجاد Branch متوقف شود؛ Branch موجود تغییر نکند                               |
| `PC-R07` | Crash حین Transform با خروجی کامل و دقیقاً منطبق با Manifest                       | امکان بازسازی `TRANSFORMED` از شواهد کامل                                     |
| `PC-R08` | Crash حین Transform با فایل ناقص، اضافه یا محتوای متفاوت                           | `QUARANTINED`؛ بدون Rollback یا Cleanup                                       |
| `PC-R09` | Crash حین Verification با Candidate سالم و Attestation کامل                        | بازسازی `READY_STAGED`                                                        |
| `PC-R10` | Crash در `HANDOFF_PENDING` پیش از Rename، Staging سالم و Ready غایب                | Revalidation و امکان Retry Activation                                         |
| `PC-R11` | Crash بلافاصله پس از Rename و قبل از ثبت Receipt؛ Ready با Identity و Marker منطبق | بازسازی `OWNER_OWNED`                                                         |
| `PC-R12` | Owner، Candidate را پس از Receipt موفق و قبل از Launch حذف کند                     | `OWNER_REMOVED`؛ هیچ Recreate یا Launch انجام نشود                            |
| `PC-R13` | هر دو مسیر Staging و Ready غایب، Receipt موفق موجود                                | `OWNER_REMOVED`؛ مسیر دوباره ساخته نشود                                       |
| `PC-R14` | هر دو مسیر غایب، فقط Intent موجود                                                  | `HANDOFF_UNKNOWN`؛ Retry یا Recreate خودکار ممنوع                             |
| `PC-R15` | Ready موجود، اما Directory Identity یا Marker متفاوت                               | `QUARANTINED`؛ Ready جایگزین یا حذف نشود                                      |
| `PC-R16` | Candidate در وضعیت `OWNER_OWNED` پس از Handoff توسط Owner تغییر کند                | Bridge فقط Drift را گزارش کند؛ محتوای Owner تغییر نکند                        |
| `PC-R17` | Owner Candidate را از مسیر Managed جابه‌جا کند                                     | `OWNER_REMOVED` از Managed Path، با علت «حذف یا انتقال نامشخص»؛ بدون Recreate |

### **۷.۲ Mission Candidate Registration Guard**

| Test ID  | سناریو                                                                        | نتیجهٔ الزامی                                                                          |
| -------- | ----------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `MC-R01` | قطع Process پس از ثبت `REGISTERING` ولی پیش از اجرای Git                      | هیچ Git Mutation رخ نداده؛ Retry فقط پس از بررسی کامل Snapshot                         |
| `MC-R02` | قطع Process وسط `git worktree add` قبل از ایجاد Branch                        | عدم وجود تغییرات باید اثبات شود؛ در غیر این صورت `REVIEW_REQUIRED`                     |
| `MC-R03` | قطع Process پس از ایجاد Branch و پیش از ثبت Worktree                          | Branch حفظ شود؛ بدون Delete یا Reset                                                   |
| `MC-R04` | قطع Process پس از ایجاد Worktree Registration و پیش از ثبت Outcome            | `REVIEW_REQUIRED`؛ Registration حفظ شود                                                |
| `MC-R05` | فرمان موفق، Outcome پایدار، Crash قبل از ثبت `REGISTERED`                     | با تأیید تمام Postconditionها، بازسازی `REGISTERED`                                    |
| `MC-R06` | فرمان موفق به نظر می‌رسد، اما Exit Outcome پایدار ثبت نشده است                | صرفاً بر اساس وجود Branch و Worktree، `REGISTERED` اعلام نشود                          |
| `MC-R07` | GitHub Desktop هم‌زمان Branch یا Source HEAD را تغییر دهد                     | Drift شناسایی شود؛ تمام Mutationهای Bridge متوقف شوند                                  |
| `MC-R08` | Git خارجی Candidate Index یا Working Tree را در زمان Registration تغییر دهد   | `REVIEW_REQUIRED`؛ محتوا حفظ شود                                                       |
| `MC-R09` | Process خارجی همان Branch Ref اختصاصی را قبل از Bridge ایجاد کند              | فرمان create-only شکست بخورد؛ Ref موجود تغییر یا حذف نشود                              |
| `MC-R10` | جایگزینی Candidate Path با Symlink/Junction/Reparse Point پیش از Mutation     | Fail-Closed؛ هیچ فایل خارج از Root تغییر نکند                                          |
| `MC-R11` | Candidate `.git` pointer و Git Worktree Admin Registration با هم منطبق نباشند | `REVIEW_REQUIRED`                                                                      |
| `MC-R12` | وجود Lock File مربوط به Git خارجی یا GitHub Desktop                           | Lock File حذف نشود؛ Bridge منتظر یا متوقف شود                                          |
| `MC-R13` | ابهام مالکیت در Registration ناقص                                             | هیچ `worktree remove`، `prune`، `branch -D`، `reset --hard` یا حذف Directory اجرا نشود |
| `MC-R14` | Rollback تغییرات Apply با Journal کامل و بدون External Drift                  | فقط تغییرات اثبات‌شدهٔ همان Transaction قابل Rollback باشند؛ Candidate حذف نشود        |

### **۷.۳ Effective Git Configuration Isolation**

این دسته باید واقعاً Git را با Configهای مخرب آزمایش کند؛ فقط بررسی مقادیر فایل‌های تنظیمات کافی نیست.

| Test ID   | سناریو                                                                                         | نتیجهٔ الزامی                                                                                 |
| --------- | ---------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `CFG-R01` | System Config حاوی Hook یا fsmonitor مخرب                                                      | System Config در Process مؤثر نباشد؛ Sentinel اجرا نشود                                       |
| `CFG-R02` | Global Config حاوی تنظیمات مخرب و Include                                                      | Global Config و Includeهای آن بارگذاری نشوند                                                  |
| `CFG-R03` | Parent Environment حاوی `GIT_DIR`، `GIT_INDEX_FILE`، `GIT_COMMON_DIR` و `GIT_OBJECT_DIRECTORY` | تمام متغیرهای تزریقی حذف شوند؛ Repository هدف اشتباه انتخاب نشود                              |
| `CFG-R04` | Parent Environment دارای `GIT_CONFIG_PARAMETERS`، `GIT_CONFIG_COUNT` و Key/Valueهای تزریقی     | هیچ تنظیم تزریقی به Child Process منتقل نشود                                                  |
| `CFG-R05` | Local Config دارای `core.hooksPath` مخرب                                                       | Command-Scope Override مشاهده‌شده در Process واقعی اعمال شود؛ Hook اجرا نشود                  |
| `CFG-R06` | Local Config دارای `core.fsmonitor` مخرب                                                       | مقدار مؤثر `false` باشد؛ Sentinel اجرا نشود                                                   |
| `CFG-R07` | Local Config دارای Hook Path و Hookهای واقعی در `.git/hooks`                                   | هر دو مسیر Hook غیرفعال بمانند                                                                |
| `CFG-R08` | Filter دارای `clean` یا `smudge` خارجی                                                         | عملیات قبل از اجرای Filter رد شود؛ Sentinel اجرا نشود                                         |
| `CFG-R09` | Filter دارای Long-Running `process`                                                            | عملیات Fail-Closed؛ Process اجرا نشود                                                         |
| `CFG-R10` | Global Attributes دارای `filter`، در حالی که Repository `.gitattributes` آن را ندارد           | Global Attributes اعمال نشوند                                                                 |
| `CFG-R11` | `.gitattributes`، `.git/info/attributes` یا منبع مؤثر دیگر دارای Filter Attribute              | Candidate قبل از Mutation رد شود                                                              |
| `CFG-R12` | Repository Local Config دارای `include.path` یا `includeIf`                                    | Mission به دلیل Include کنترل‌نشده Fail-Closed شود                                            |
| `CFG-R13` | Diff External، Custom Diff Driver یا Textconv مخرب                                             | Bridge عملیات ناسازگار را رد کند؛ Sentinel اجرا نشود                                          |
| `CFG-R14` | Custom Merge Driver مخرب                                                                       | عملیات ناسازگار رد شود؛ Driver اجرا نشود                                                      |
| `CFG-R15` | Credential Helper یا Remote Helper مخرب                                                        | عملیات Bridge هیچ Helper یا Network Command اجرا نکند                                         |
| `CFG-R16` | Git Version قدیمی‌تر از حداقل مورد حمایت                                                       | پیش از Mutation رد شود                                                                        |
| `CFG-R17` | Git Version حداقل مورد حمایت و `core.fsmonitor=false` در Command Scope                         | اجرای واقعی `git status` بدون اجرای Sentinel                                                  |
| `CFG-R18` | ثبت Effective Config با `--show-origin --show-scope`                                           | System/Global خالی، Command Overrides حاضر، Local/Worktree Config ممیزی‌شده                   |
| `CFG-R19` | تغییر Local Config بین Preflight و Critical Mutation                                           | عدم انطباق شناسایی و عملیات متوقف شود                                                         |
| `CFG-R20` | `.gitattributes` دارای `* text=auto` و `SOURCE.txt export-subst`                               | Conversion بایت‌ها با قرارداد EOL منطبق؛ `export-subst` در Checkout تغییر ناخواسته ایجاد نکند |
| `CFG-R21` | اجرا روی Patch Candidate و Mission Candidate با Source Config یکسان                            | Patch Config مستقل باشد؛ Mission Config مشترک فقط ممیزی و Command-Scope Override شود          |

در تست‌های `CFG-R01` تا `CFG-R21`، باید Environment واقعی تحویل‌شده به Git و خروجی Effective Configuration داخل همان Process ثبت و بررسی شود. در کنار آن، Sentinelهای Hook، fsmonitor، Filter، Diff، Merge و Helper باید وجود خارجی داشته باشند تا ثابت شود اجرا نشده‌اند؛ صرفاً مشاهدهٔ `false` در فایل Config کافی نیست.

### **۷.۴ Final Verification و Handoff**

| Test ID  | سناریو                                                                   | نتیجهٔ الزامی                                                                         |
| -------- | ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------- |
| `HO-R01` | Rename موفق، Ready همان Directory Identity را دارد                       | Receipt ثبت و `OWNER_OWNED` تثبیت شود                                                 |
| `HO-R02` | Ready از قبل وجود دارد                                                   | No-Replace شکست بخورد؛ مقصد موجود Overwrite نشود                                      |
| `HO-R03` | محتوا بعد از Final Verification و قبل از Rename تغییر کند                | Post-Activation Byte Verification Drift را تشخیص دهد؛ `OWNER_OWNED + REVIEW_REQUIRED` |
| `HO-R04` | Candidate `HEAD` یا Branch Ref در همان پنجره تغییر کند                   | Git Metadata Verification Drift را تشخیص دهد                                          |
| `HO-R05` | Index در پنجرهٔ Race تغییر کند                                           | Base Index Fingerprint/Tree نامنطبق تشخیص داده شود                                    |
| `HO-R06` | Working Tree Bytes تغییر کند ولی Expected Tree ثابت باشد                 | اختلاف Working Tree مستقل از Tree شناسایی شود                                         |
| `HO-R07` | Expected Tree تغییر کند ولی بخشی از Working Tree ظاهراً یکسان باقی بماند | Expected Tree Digest نامنطبق تشخیص داده شود                                           |
| `HO-R08` | `.git/config` یا Common Directory در Candidate تغییر کند                 | Git Metadata Verification شکست بخورد؛ بدون Rewrite                                    |
| `HO-R09` | File ID مقصد با Staging Identity متفاوت باشد، با وجود موفقیت Rename      | Handoff ثبت‌شده حفظ شود؛ وضعیت Review Required و Launch متوقف شود                     |
| `HO-R10` | Source Staging Path پس از Rename توسط Process خارجی دوباره ساخته شود     | مسیر جدید حذف نشود؛ با Candidate اصلی اشتباه گرفته نشود                               |
| `HO-R11` | Crash بلافاصله پیش از Native Rename                                      | Recovery از Intent و مسیرها استفاده کند؛ Handoff بی‌دلیل موفق اعلام نشود              |
| `HO-R12` | Crash بلافاصله پس از Native Rename و قبل از Receipt                      | تطبیق Ready Identity و Marker؛ بازسازی `OWNER_OWNED` فقط با شواهد کافی                |
| `HO-R13` | Owner پس از Handoff و پیش از Desktop Launch Candidate را حذف کند         | `OWNER_REMOVED`؛ عدم Launch و عدم Recreate                                            |
| `HO-R14` | Owner پس از Handoff Candidate را تغییر دهد                               | هیچ Cleanup، Rollback یا Overwrite اجرا نشود                                          |
| `HO-R15` | یک Writer بعد از Post-Check محتوا را تغییر دهد                           | تست باید نشان دهد Attestation قبلی مانع تغییر بعدی نمی‌شود؛ عدم ادعای ضمانت غیرواقعی  |
| `HO-R16` | Linux Filesystem از `RENAME_NOREPLACE` پشتیبانی نکند                     | Activation غیرفعال؛ Copy/Delete Fallback ممنوع                                        |
| `HO-R17` | Windows Directory دارای Reparse Point یا ADS غیرمجاز باشد                | Fail-Closed و عدم Activation                                                          |
| `HO-R18` | Windows Destination روی Volume متفاوت باشد                               | Activation رد شود؛ Copy به‌عنوان جایگزین Rename انجام نشود                            |

## **۸. Traceability به Design Closure مصوب**

این Errata فقط ابهام‌های اجرای قرارداد قبلی را می‌بندد و جایگزین یا بازنگری آن نیست.

| بخش Design Closure مصوب                              | پوشش در این Errata                                                                                                  | شواهد و تست‌های اصلی           |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- | ------------------------------ |
| **A. Source Snapshot and Recovery**                  | شروع Patch Lifecycle از `BUNDLE_PERSISTED`، اعتبار Bundle، بازسازی State و تفکیک `HANDOFF_UNKNOWN` از `QUARANTINED` | `PC-R01` تا `PC-R17`           |
| **B. Mission Candidate External Modification Guard** | Preconditions قبل از Git Mutation، کنترل `REGISTERING`، Crash Recovery، عدم Cleanup خودکار و بررسی فعالیت خارجی     | `MC-R01` تا `MC-R14`           |
| **C. Windows Verification and Activation**           | Directory/File Identity، Reparse Point، No-Replace Rename و Post-Activation Checks                                  | `HO-R01` تا `HO-R18`           |
| **D. FND-10 تا FND-14 Dispositions**                 | حفظ رویکرد عدم اتکا به Path یا Inode منفرد؛ عدم ادعای Atomicity یا Lock غیرواقعی؛ بررسی مجدد پیش از و پس از Handoff | `MC-R13`، `HO-R03` تا `HO-R15` |
| **E. Patch Candidate State Machine**                 | Transition کامل از Bundle تا Owner Ownership و وضعیت‌های Terminal                                                   | تمام `PC-R*`                   |
| **F. Remote Policy and GitHub Desktop Launch**       | حفظ Repository مستقل، Remote صرفاً در صورت اعتبار، پشتیبانی از Local Commit، جدایی Launch از Handoff و عدم Recreate | `PC-R12`، `PC-R13`، `HO-R13`   |

تصمیم‌های Owner که در Design Closure پذیرفته شده‌اند بدون تغییر باقی می‌مانند:

- نبود Remote معتبر مانع ساخت Patch Candidate محلی نیست.
- هیچ Remote یا مقصد Publication حدس زده نمی‌شود.
- هیچ Push، Merge، PR یا Release خودکاری انجام نمی‌شود.
- پس از Handoff موفق، Bridge برای بازکردن GitHub Desktop تلاش می‌کند؛ شکست Launch مالکیت را باطل نمی‌کند.
- Bridge پس از Handoff حق Rollback یا حذف Candidate را ندارد.

## **۹. محدودیت‌های وابسته به پیاده‌سازی و Qualification**

این موارد باید صریحاً در گزارش مهندسی و تست نهایی باقی بمانند:

**۱. هم‌زمانی Processهای هم‌سطح کاربر:** قفل Bridge مانع فعالیت GitHub Desktop، ویرایشگر یا Git خارجی نمی‌شود. Preflight و Postflight می‌توانند بسیاری از تغییرات را تشخیص دهند، اما Race را به‌طور مطلق حذف نمی‌کنند. اگر Threat Model شامل Process مخرب با همان OS User باشد، OS-level Isolation لازم است.

**۲. پشتیبانی Filesystem:** در Linux باید قابلیت `openat2` و `RENAME_NOREPLACE` در Kernel و Filesystem واقعی بررسی شود. در Windows، رفتار Rename مبتنی بر Handle و No-Replace باید روی Filesystem پشتیبانی‌شده Qualification شود. در صورت نبود قابلیت موردنیاز، Handoff نباید با روش جایگزین Copy/Delete انجام شود.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://man7.org\&sz=32)

Linux manual page+2



**۳. دوام در برابر Power Loss:** موفقیت Atomic Rename به‌تنهایی تضمین نمی‌کند تمام داده‌ها، Metadata و Receipt پس از قطع برق Durable باقی بمانند. این موضوع باید از Durability ثبت فایل‌ها، Journal و Parent Directory جداگانه آزموده شود. برای Windows هنوز نباید بدون Qualification واقعی NTFS/Storage چنین تضمینی اعلام کرد.

**۴. Git Configuration در Mission:** Local/Worktree Config بخشی از Repository مشترک است. Overrideهای Command Scope و ممیزی Effective Config اجرای ناخواستهٔ بسیاری از مسیرهای خارجی را کنترل می‌کنند؛ اما تغییر هم‌زمان Config توسط Process دیگر همچنان یک محدودیت است. این سطح از محافظت معادل OS Security Isolation نیست.

**۵. تشخیص حذف در برابر جابه‌جایی:** پس از Receipt موفق، نبود Candidate در Managed Path به `OWNER_REMOVED` منتهی می‌شود. اگر Owner آن را به محل دیگری منتقل کرده باشد، Bridge لزوماً محل جدید را نمی‌داند؛ بنابراین این وضعیت نباید ادعا کند که حذف فیزیکی قطعی اثبات شده است. مهم‌تر از علت، ممنوعیت Recreate خودکار است.

**۶. Qualification واقعی Platform:** پذیرش نهایی باید روی Git پشتیبانی‌شده، Linux Filesystem واقعی، Windows واقعی، NTFS و سناریوهای Reparse/ADS انجام شود. تست Linux به‌تنهایی برای ادعای Windows Safety کافی نیست. همچنین تست Candidate Source-Transform باید روی Baseline دقیق `78cf41866b11bb9d18804b8e66c988fcbd6241a5` انجام شود؛ تست روی نسخهٔ مشابه یا Source بازسازی‌شده جایگزین آن نیست.

## **۱۰. وضعیت نهایی قرارداد**

**معماری Hybrid**

Approved · Unchanged

**Contract Errata**

Defined

**Patch State/Recovery**

Specified

**Mission Registration Guard**

Specified

**Effective Git Configuration**

Specified

**Handoff Race Controls**

Specified

**Engineering Implementation**

Not Started / Not Authorized

**Linux/Windows Qualification**

Pending

**نتیجه:** با این Errata، چهار ابهام مطرح‌شده در سطح قرارداد اجرایی بسته شده‌اند. محدودیت‌های باقی‌مانده، از جنس Qualification و محدودیت‌های ذاتی هم‌زمانی و Filesystem هستند؛ آن‌ها تصمیم معماری جدیدی نمی‌طلبند.

گام بعدی همان‌طور که Owner تعیین کرده است، **Review این Errata و سپس صدور Engineering Mission با Scope محدود به پیاده‌سازی و Regression Test همین الزامات** است. در این مرحله هیچ کدی تولید نشده و هیچ Repository، Branch، Worktree، Commit، PR یا Release تغییری نکرده است.