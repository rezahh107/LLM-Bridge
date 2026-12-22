# **Final Technical Clarification — Expected Tree Computation and Metadata Integrity**



Hybrid Architecture — Unchanged

Implementation Decision — Defined



## **۱. تصمیم قطعی: Isolated Verification Object Database**

راهکار انتخابی، **Temporary Index همراه با Isolated Temporary Object Database** است.

`git write-tree` همچنان روش محاسبهٔ Expected Tree باقی می‌ماند؛ اما Object Database اصلی Patch Candidate در زمان `VERIFYING` نباید توسط عملیات Verification تغییر کند.

این راهکار با قرارداد قبلی سازگار است و نیازی به تغییر در Candidate Lifecycle، Marker Contract یا Metadata Inventory Policy ندارد.

### **۱.۱ چرا این روش؟**

سه راهکار مطرح‌شده:

| راهکار                                                       | ارزیابی                                                                                                                              | تصمیم         |
| ------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------ | ------------- |
| Isolated Temporary Object Database                           | استفاده از موتور واقعی Git با جداکردن محل نوشتن Objectها از Object Database اصلی                                                     | **انتخاب شد** |
| مجازکردن Objectهای Verification در Candidate Object Database | Candidate Metadata را در `VERIFYING` تغییر می‌دهد و Recovery و مالکیت Objectها را پیچیده می‌کند                                      | رد شد         |
| محاسبهٔ کاملاً Non-Mutating با ساخت دستی Tree Object         | از نظر فنی امکان‌پذیر است، اما مستلزم پیاده‌سازی مستقل Serialization و ترتیب‌دهی Git Tree است و تکرار منطق Git را وارد Bridge می‌کند | انتخاب نشد    |

Git دو رفتار موردنیاز این تصمیم را پشتیبانی می‌کند: `git write-tree` از Index یک Tree Object ایجاد می‌کند؛ `git hash-object` نیز بدون `-w` فقط Object ID را محاسبه می‌کند و Object را نمی‌نویسد.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-write-tree Documentation+1



همچنین Git صریحاً امکان تعیین Primary Object Directory و Alternate Object Directories را دارد. Objectهای جدید در Alternate نوشته نمی‌شوند؛ Alternate صرفاً برای یافتن Objectهای موجود استفاده می‌شود.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git Documentation



بنابراین لازم نیست Candidate Object Database را برای محاسبات Verification تغییر دهیم.

### **۱.۲ ساختار دقیق Verification Workspace**

برای هر تلاش Verification، یک Workspace مستقل در فضای خصوصی Bridge ایجاد می‌شود:

```
<BRIDGE_PRIVATE_DATA>/
└── verification/
    └── <candidate-id>/
        └── <verification-id>/
            ├── operation.json
            ├── expected-manifest.json
            ├── index
            └── objects/
                ├── info/
                └── [loose object directories]
```

این Directory:

- خارج از Candidate Root است.
- خارج از Candidate Git Directory است.
- با No-Replace و هویت Directory ثبت‌شده ساخته می‌شود.
- Object Database مستقل دارد.
- Temporary Index مستقل دارد.
- فقط به Object Database اصلی Candidate به‌عنوان Alternate دسترسی خواندنی دارد.
- Inventory اختصاصی خودش را دارد؛ هیچ فایل آن از Inventory واقعی Candidate مستثنا نمی‌شود.

### **۱.۳ تنظیمات Git Process در VERIFYING**

هر Git subprocess مربوط به Expected Tree باید Environment زیر را دریافت کند:

```
GIT_DIR=<verified-candidate-git-dir>
GIT_WORK_TREE=<candidate-root>

GIT_INDEX_FILE=<verification-workspace>/index
GIT_OBJECT_DIRECTORY=<verification-workspace>/objects
GIT_ALTERNATE_OBJECT_DIRECTORIES=<candidate-git-dir>/objects
```

تمام مقادیر Environment ورودی که این مسیرها یا Configuration را تغییر می‌دهند حذف می‌شوند. مسیر Alternate فقط شامل Object Database تأییدشدهٔ Candidate است.

سه قاعدهٔ اجباری:

1. Candidate Object Database فقط برای Object Lookup استفاده می‌شود.
2. تمام Objectهای جدید Verification در Primary Object Database موقت نوشته می‌شوند.
3. هیچ Git Command دیگری با Environment عادی یا Object Directory پیش‌فرض اجرا نمی‌شود.

همچنین Candidate باید پیش از شروع Verification فاقد `objects/info/alternates` و هرگونه Alternate غیرمجاز باشد. Object Database موقت نیز نباید Alternate پنهان یا ورودی دیگری داشته باشد.

### **۱.۴ ترتیب دقیق محاسبهٔ Expected Tree**

`BASELINE_VERIFIED` منبع قطعی Tree مبنا باقی می‌ماند.

ترتیب:

1. ثبت `VERIFY_TREE_INTENT` در Journal.
2. ایجاد Workspace و Temporary Index.
3. اجرای `git read-tree <baseline-tree>` روی Temporary Index.
4. برای هر فایل Added یا Modified، محاسبه و نوشتن Blob از Expected Output Bytes با `git hash-object -w --path=<path> --stdin` در Temporary Object Database.
5. ثبت OID و Mode هر Blob در Temporary Index با `git update-index --index-info` یا عملیات معادل.
6. اعمال حذف‌ها فقط بر Temporary Index.
7. اجرای `git write-tree` با همان Temporary Index و Temporary Object Database.
8. ثبت Expected Tree OID.
9. بررسی کامل Object Closure، نوع و محتوای Objectها.
10. ثبت Object Inventory و Verification Result در Journal.

در `hash-object`، گزینهٔ `--path` قواعد Attributes و تبدیل‌های مجاز مسیر را اعمال می‌کند؛ اما Filter خارجی همچنان طبق قرارداد قبلی ممنوع است. ورودی این محاسبه باید Expected Output Bytes مستقل از Working Tree نهایی باشد، نه محتوایی که صرفاً از Candidate خوانده شده است.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-hash-object Documentation



`git read-tree` نیز Index را از Tree مشخص‌شده می‌سازد؛ با استفاده از `GIT_INDEX_FILE`، این تغییر به Temporary Index محدود می‌شود.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-read-tree Documentation



### **۱.۵ تضمین یکپارچگی**

| موضوع                             | الزام                                                                       |
| --------------------------------- | --------------------------------------------------------------------------- |
| Candidate Primary Object Database | در VERIFYING بدون تغییر باقی بماند.                                         |
| Candidate Index                   | بدون تغییر باقی بماند.                                                      |
| Candidate References و Reflogs    | بدون تغییر باقی بمانند.                                                     |
| Candidate Git Configuration       | بدون تغییر باقی بماند.                                                      |
| Verification Object Database      | تمام Objectهای آن Inventory و بررسی شوند.                                   |
| Verification Temporary Index      | هویت و محتوای آن کنترل شود؛ پس از پایان عملیات Lock باقی‌مانده نداشته باشد. |
| Alternate Object Database         | فقط Candidate ODB تأییدشده؛ بدون Alternate اضافی                            |
| Expected Tree                     | از Baseline و Expected Manifest قابل بازتولید باشد.                         |

پس از اتمام محاسبه، Candidate Object Database قبل و بعد از Verification به‌صورت مستقل Inventory می‌شود. هر تغییر مشاهده‌شده، حتی اگر با Expected Tree تطبیق داشته باشد، بدون Operation مجاز مربوط، Drift محسوب می‌شود.

این کنترل محدود به Object Database نیست؛ کل Candidate Git Metadata همچنان تابع Metadata Inventory Policy قبلی خواهد بود.

### **۱.۶ استقلال و کامل‌بودن Verification Object Database**

Object Database موقت باید مانند یک Repository Artifact مستقل ممیزی شود.

الزامات:

- Object Format آن دقیقاً با Candidate برابر باشد.
- هر Object جدید با OID، Type، Size و محتوای واقعی ثبت شود.
- OID هر Object با Hash مجدد محتوای آن و Object Format بررسی شود.
- Tree نهایی با پیمایش تمام Entryها و بررسی Object Closure تأیید شود.
- تمام Objectهای ارجاع‌شده باید در یکی از دو محل وجود داشته باشند: Verification ODB یا Candidate ODB.
- Candidate ODB تنها Alternate مجاز باشد.
- Verification ODB نباید Pack یا Alternate ناخواسته داشته باشد؛ Git Automatic GC و Maintenance در این عملیات غیرفعال باشند.
- پس از اتمام، Inventory فیزیکی Verification ODB با فهرست Objectهای مورد انتظار تطبیق داده شود.

برای بررسی کامل Closure، استفاده از Git Object Inspection و `git fsck` در ترکیب با تطبیق OID، نوع و محتوا الزامی است. Objectهایی که از Baseline قرض گرفته شده‌اند باید از Objectهایی که در Verification Workspace نوشته شده‌اند قابل‌تفکیک باشند.

**نکتهٔ مهم:** Expected Tree لازم نیست داخل Candidate ODB ذخیره شود. OID آن همراه با Manifest و شواهد Verification در Journal ثبت می‌شود. وجود همین OID و Objectهای موقت برای بازتولید نتیجه کافی است.

### **۱.۷ بازتولید مستقل Expected Tree**

ورودی‌های محاسبه باید ثابت و Durable باشند:

- Baseline Commit OID و Tree OID؛
- Object Format؛
- Expected Output Manifest؛
- محتوای دقیق فایل‌های مورد انتظار؛
- Mode و Path هر Entry؛
- نسخهٔ قواعد Attributes و EOL؛
- نسخهٔ Git و Policy اجرای Verification.

با این ورودی‌ها، اجرای مجدد محاسبه در یک Workspace تازه باید دقیقاً همان Expected Tree OID را تولید کند.

در نتیجه، اگر Workspace قبلی از دست برود یا Recovery آن را غیرقابل‌اعتماد تشخیص دهد، محاسبه از Baseline و Expected Manifest دوباره انجام می‌شود؛ نه با اتکا به Objectهای ناقص باقی‌مانده.

### **۱.۸ بازیابی پس از Crash در Verification**

برای این فعالیت، Operation Statusهای Journal تعریف می‌شوند. این‌ها **Candidate State جدید نیستند** و Canonical State Registry را تغییر نمی‌دهند.

```
VERIFY_TREE_INTENT
        ↓
VERIFY_WORKSPACE_READY
        ↓
VERIFY_PROCESS_RUNNING
        ↓
VERIFY_PROCESS_TREE_DRAINED
        ↓
VERIFY_TREE_RESULT_DURABLE
```

رفتار Recovery:

| وضعیت کشف‌شده                                                        | رفتار                                                                                                                                                 |
| -------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| Crash قبل از ایجاد Workspace                                         | Workspace جدید با Verification ID جدید ساخته شود.                                                                                                     |
| Crash پس از ایجاد Workspace و قبل از اجرای Git                       | Workspace قبلی بررسی و حفظ شود؛ محاسبه با Workspace جدید انجام شود.                                                                                   |
| Crash حین `read-tree`، `hash-object`، `update-index` یا `write-tree` | تا تأیید پایان Process Tree هیچ Reconciliation انجام نشود؛ سپس Workspace قبلی به‌عنوان Interrupted Artifact حفظ و محاسبه در Workspace تازه تکرار شود. |
| Process Tree پایان یافته، اما نتیجهٔ عملیات در Journal Durable نیست  | خروجی قبلی پذیرفته نشود؛ محاسبهٔ جدید انجام شود.                                                                                                      |
| نتیجه و Object Inventory با موفقیت Durable شده‌اند                   | Recovery می‌تواند نتیجه را با بررسی مجدد OID، Closure و Candidate Inventory بپذیرد.                                                                   |
| Candidate Object Database در Verification تغییر کرده است             | Candidate `QUARANTINED`؛ Verification ODB جایگزین یا Restore خودکار انجام نشود.                                                                       |
| Workspace موقت تغییر کرده یا فایل ناشناخته دارد                      | Workspace حفظ و Quarantine شود؛ از آن برای تولید نتیجه استفاده نشود.                                                                                  |

Workspaceهای ناموفق هرگز روی هم نوشته نمی‌شوند و Reuse نمی‌شوند.

Workspace موفق تا ثبت Handoff Receipt حفظ می‌شود. پس از `OWNER_OWNED`، حذف Workspace فقط وقتی مجاز است که هویت و Inventory آن دقیقاً با مدارک Bridge تطبیق داشته باشد و هیچ Process مرتبط فعالی باقی نمانده باشد. اگر Ownership Workspace مبهم باشد، Workspace حفظ می‌شود.

## **۲. Process Completion Qualification**

Windows — Job Object Containment

مشکل اصلی این است که خروج Git Process اصلی لزوماً به معنی پایان Child Processها نیست.

برای نمونه ممکن است Git Process خارج شده باشد، اما یک Child Process هنوز روی Object Database، Temporary Index یا فایل Lock کار کند. در آن وضعیت، شروع Post-Operation Reconciliation زودهنگام است.

### **۲.۱ تعریف عمومی Process Completion**

یک Git Operation تنها زمانی Complete است که:

1. Root Process خارج شده باشد و Exit Status آن قابل‌خواندن باشد.
2. تمام Descendant Processهایی که در محدودهٔ Operation قرار دارند، خارج شده باشند.
3. هیچ Launch جدیدی متعلق به آن Operation در حال انجام یا قابل‌انجام نباشد.
4. Process Containment Supervisor پایان کل Process Tree را تأیید کرده باشد.
5. پس از این تأیید، Post-Operation Reconciliation اجرا شود.

`WaitForSingleObject` روی Process اصلی فقط خروج همان Process را تأیید می‌کند؛ برای Descendantها کافی نیست. در Windows، حتی `TerminateProcess` نیز غیرهم‌زمان است و برای اثبات پایان باید منتظر Signal شدن Process Handle ماند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+1



### **۲.۲ مکانیزم اجباری Windows**

راهکار مصوب پیاده‌سازی، **Windows Job Object مستقل برای هر Git Operation** است.

#### **الف) ایجاد Job**

برای هر Operation:

- یک Job Object با نام یکتای مبتنی بر Operation ID ساخته شود.
- ACL آن به Principal مجاز محدود شود.
- Job Handle غیرقابل‌ارث‌بری باشد.
- Job دارای `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` باشد.
- `JOB_OBJECT_LIMIT_BREAKAWAY_OK` و `JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK` فعال نباشند.
- Job Object Name و شناسهٔ Operation پیش از اجرای Git به‌صورت Durable در Journal ثبت شوند.

با بسته‌شدن آخرین Handle یک Job دارای `KILL_ON_JOB_CLOSE`، Processهای عضو Job برای Termination هدف‌گذاری می‌شوند. خود Job تا پایان Processهای وابسته باقی می‌ماند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+1



#### **ب) ایجاد Process بدون پنجرهٔ Escape**

در Windows 10 و جدیدتر، روش الزامی این است:

1. ایجاد `STARTUPINFOEX`.
2. افزودن `PROC_THREAD_ATTRIBUTE_JOB_LIST` برای Job Object اختصاصی.
3. اجرای Git با `CreateProcessW` و پرچم `CREATE_SUSPENDED`.
4. تأیید عضویت Root Process در Job با `IsProcessInJob`.
5. ثبت Process Identity در Journal.
6. اجرای `ResumeThread`.

`PROC_THREAD_ATTRIBUTE_JOB_LIST` امکان تخصیص Process به Job هنگام ایجاد آن را فراهم می‌کند و در Windows 10 و Windows Server 2016 به بعد پشتیبانی شده است. `CREATE_SUSPENDED` نیز تضمین می‌کند Thread اصلی تا قبل از Resume اجرا نشود.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+1



استفاده از الگوی معمول `CreateProcess` و سپس تلاش برای Assign کردن Process پس از شروع اجرا، روش پیش‌فرض این قرارداد نیست؛ زیرا یک پنجرهٔ زمانی قبل از عضویت در Job ایجاد می‌کند.

اگر ساختار `PROC_THREAD_ATTRIBUTE_JOB_LIST`، ایجاد Process یا تأیید عضویت موفق نباشد، Git نباید اجرا شود. Fallback بدون Containment مجاز نیست.

#### **ج) Containment فرزندان**

Windows به‌طور پیش‌فرض Processهایی را که اعضای Job با `CreateProcess` ایجاد می‌کنند، به همان Job مرتبط می‌کند؛ مگر اینکه تنظیمات Breakaway اجازهٔ خروج بدهند. همچنین `Win32_Process.Create` یک استثنای مهم است و Child آن به‌طور خودکار وارد Job نمی‌شود.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn



بنابراین:

- هیچ Breakaway مجاز نیست.
- تمام Git Child Processهای مورد پشتیبانی باید از مسیرهای متعارف Process Creation تحت Job باقی بمانند.
- Hook، Filter، Credential Helper، Remote Helper و سایر Execution Pathهای خارجی که قبلاً ممنوع شده‌اند همچنان ممنوع‌اند.
- استفاده از Process Creation مسیرهایی مانند `Win32_Process.Create` در عملیات Bridge مجاز نیست.
- اگر یک Child Process خارج از Job ایجاد شود یا قابلیت Containment اثبات نشود، Operation قابل Reconciliation نخواهد بود.

این محدودیت به‌ویژه مهم است: Job Object صرفاً با مشاهدهٔ Root Process نمی‌تواند وجود Process خارج از Job را رد کند. بنابراین محدودکردن مسیرهای اجرای Child Process بخشی از Qualification است.

#### **د) اثبات پایان Process Tree**

بعد از اجرای Git:

1. منتظر Signaled شدن Root Process Handle می‌مانیم.
2. Exit Code آن ثبت می‌شود.
3. با `QueryInformationJobObject` و `JobObjectBasicAccountingInformation` مقدار `ActiveProcesses` خوانده می‌شود.
4. تا وقتی این مقدار صفر نشده، Post-Operation Reconciliation ممنوع است.
5. پس از صفرشدن آن، Process Launch Gate بسته و مجدداً وضعیت Job بررسی می‌شود.
6. تنها وقتی Root Process خارج شده و Job هیچ Process فعال عضو ندارد، `VERIFY_PROCESS_TREE_DRAINED` یا وضعیت معادل آن برای Operation ثبت می‌شود.

`ActiveProcesses` تعداد Processهای فعلی عضو Job را گزارش می‌کند و با خروج و آزادشدن Referenceهای Process کاهش می‌یابد.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+1



پیام `JOB_OBJECT_MSG_ACTIVE_PROCESS_ZERO` می‌تواند به‌عنوان Wake-up Notification استفاده شود؛ اما شرط نهایی، Query مجدد وضعیت Job است، نه صرفاً دریافت پیام.

اگر Timeout رخ دهد:

- `TerminateJobObject` می‌تواند برای توقف کل Job درخواست شود.
- سپس باید پایان Processها دوباره تأیید شود.
- خود موفقیت `TerminateJobObject` به‌معنی پایان همهٔ Processها نیست؛ Termination می‌تواند غیرهم‌زمان باشد.&#x20;

  [image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

  Microsoft Learn+1



اگر Process Tree همچنان قابل‌تأیید نباشد، هیچ Reconciliation انجام نمی‌شود و Candidate در State فعلی، یعنی `VERIFYING`، باقی می‌ماند. نتیجهٔ Verification قابل‌قبول نیست و انتقال به `READY_STAGED` ممنوع است.

### **۲.۳ Recovery پس از Crash خود Bridge**

Job Object Name پیش از اجرای Git در Journal ثبت می‌شود.

اگر Bridge هنگام اجرای Git بسته یا Crash کند:

- آخرین Handle اختصاصی Job بسته می‌شود.
- `KILL_ON_JOB_CLOSE` Termination اعضای Job را آغاز می‌کند.
- Recovery با همان Job Object Name تلاش می‌کند Job باقی‌مانده را باز کند.
- تا زمانی که Job عضو فعال دارد، Reconciliation ممنوع است.
- اگر Job وجود نداشته باشد، با فرض اینکه تنها Handleهای مجاز همان Handleهای Bridge بوده‌اند و هیچ Process خارج‌شده‌ای وجود نداشته، تمام اعضای آن قبلاً پایان یافته‌اند.
- حتی در این حالت، اگر `VERIFY_TREE_RESULT_DURABLE` ثبت نشده باشد، خروجی قبلی پذیرفته نمی‌شود و Verification از ابتدا در Workspace جدید انجام می‌شود.

اگر Job به دلیل ACL، خطای سیستم یا ناتوانی در مشاهده، قابل‌بررسی نباشد، وضعیت Process Completion نامعلوم باقی می‌ماند و Recovery حق دست‌کاری Workspace یا Candidate را ندارد.

## **۳. Regression و Qualification Criteria**

### **۳.۱ Expected Tree Isolation**

| Test ID  | سناریو                                                   | نتیجهٔ الزامی                                                          |
| -------- | -------------------------------------------------------- | ---------------------------------------------------------------------- |
| `ET-R01` | اجرای `read-tree` با Temporary Index                     | Index اصلی Candidate بدون تغییر بماند.                                 |
| `ET-R02` | اجرای `hash-object -w` برای فایل جدید                    | Blob فقط در Verification ODB نوشته شود.                                |
| `ET-R03` | اجرای `write-tree` با Temporary Index و ODB موقت         | Tree Objectها فقط در Verification ODB ایجاد شوند.                      |
| `ET-R04` | Candidate دارای Baseline Blob موجود در ODB اصلی          | Blob از Alternate خوانده شود؛ Candidate ODB تغییر نکند.                |
| `ET-R05` | Hash کردن محتوای فایل با `--path` و Attributes کنترل‌شده | OID با قواعد EOL و Attributes مصوب منطبق باشد؛ Filter خارجی اجرا نشود. |
| `ET-R06` | حذف Path از Expected Tree                                | فقط Temporary Index تغییر کند؛ Index Candidate ثابت بماند.             |
| `ET-R07` | تغییر `GIT_OBJECT_DIRECTORY` توسط Environment والد       | متغیر والد حذف و مسیر Verification ODB در Git واقعی تأیید شود.         |
| `ET-R08` | تزریق Alternate Object Directory اضافی                   | عملیات رد شود.                                                         |
| `ET-R09` | Candidate ODB دارای `objects/info/alternates`            | Baseline پیش از Verification نامعتبر شود.                              |
| `ET-R10` | تکرار محاسبه در دو Workspace مستقل                       | Expected Tree OID در هر دو اجرا یکسان باشد.                            |
| `ET-R11` | دست‌کاری یک Object در Verification ODB                   | Object Integrity Verification شکست بخورد.                              |
| `ET-R12` | ایجاد فایل ناشناخته در Verification ODB                  | Workspace Inventory mismatch؛ نتیجه پذیرفته نشود.                      |
| `ET-R13` | تغییر Candidate ODB هم‌زمان با Verification              | Candidate Drift شناسایی و Verification رد شود.                         |
| `ET-R14` | اجرای Automatic GC/Maintenance در Verification           | هیچ Maintenance خودکاری فعال نشود.                                     |

### **۳.۲ Crash Recovery Tests**

| Test ID  | سناریو                                                 | نتیجهٔ الزامی                                                     |
| -------- | ------------------------------------------------------ | ----------------------------------------------------------------- |
| `ET-R15` | Crash هنگام `read-tree`                                | Workspace قبلی حفظ و محاسبه مجدداً در Workspace تازه انجام شود.   |
| `ET-R16` | Crash هنگام نوشتن Blob                                 | Blob ناقص به Candidate منتقل نشود.                                |
| `ET-R17` | Crash هنگام `write-tree`                               | Tree ناقص مبنای READY نشود؛ محاسبه مجدد انجام شود.                |
| `ET-R18` | Crash بعد از Tree Creation و قبل از Durable Result     | خروجی قبلی پذیرفته نشود؛ محاسبه مستقل دوباره انجام شود.           |
| `ET-R19` | Crash پس از Durable Result و Process Drain             | Recovery بتواند OID و Inventory را مستقل بررسی و نتیجه را بپذیرد. |
| `ET-R20` | باقی‌ماندن Temporary Index Lock                        | Workspace قبلی حفظ شود؛ Lock حذف یا استفاده مجدد نشود.            |
| `ET-R21` | تغییر فایل Workspace توسط Process ناشناس               | Workspace قرنطینه شود؛ Candidate دست‌نخورده باقی بماند.           |
| `ET-R22` | Candidate ODB تغییر کرده ولی Verification ODB سالم است | Candidate Quarantine؛ Verification ODB موجب پذیرش نتیجه نشود.     |

### **۳.۳ Windows Process Containment Tests**

| Test ID  | سناریو                                                                    | نتیجهٔ الزامی                                                                                              |
| -------- | ------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `PR-R01` | Git Process با `PROC_THREAD_ATTRIBUTE_JOB_LIST` ایجاد شود                 | Root قبل از Resume عضو Job باشد.                                                                           |
| `PR-R02` | ایجاد Process با Job Assignment ناموفق باشد                               | Git اصلاً اجرا نشود.                                                                                       |
| `PR-R03` | Git، Child و Grandchild با `CreateProcess` ایجاد کنند                     | تمام Descendantها عضو همان Job باشند.                                                                      |
| `PR-R04` | Root خارج شود ولی Child همچنان فعال باشد                                  | Post-Operation Reconciliation اجرا نشود؛ `ActiveProcesses > 0`                                             |
| `PR-R05` | Root و تمام Descendantها خارج شوند                                        | `ActiveProcesses == 0` و Process Tree Drain ثبت شود.                                                       |
| `PR-R06` | Child تلاش کند با `CREATE_BREAKAWAY_FROM_JOB` خارج شود                    | ایجاد Process خارج از Job مجاز نباشد.                                                                      |
| `PR-R07` | Job با `KILL_ON_JOB_CLOSE` ایجاد و Bridge Crash کند                       | Termination اعضای Job آغاز شود؛ Recovery تا Drain کامل صبر کند.                                            |
| `PR-R08` | Crash بعد از ایجاد Job و قبل از Launch                                    | Recovery وضعیت Job را بررسی کند؛ هیچ Process یا Workspace مبهمی پاک نشود.                                  |
| `PR-R09` | Crash بلافاصله پس از CreateProcess و قبل از ثبت Root Identity             | Job Name و Job Membership برای Recovery قابل‌بررسی باشند؛ اگر نتیجه نامشخص است، Verification پذیرفته نشود. |
| `PR-R10` | Parent Git خارج شود و Child با فایل Object فعال بماند                     | Reconciliation تا خروج Child متوقف بماند.                                                                  |
| `PR-R11` | `TerminateJobObject` موفق اعلام شود ولی Processها هنوز در حال خاتمه باشند | عملیات هنوز Complete محسوب نشود.                                                                           |
| `PR-R12` | Job Query شکست بخورد یا Job غیرقابل‌دسترسی باشد                           | Process Completion نامعلوم؛ بدون Reconciliation.                                                           |
| `PR-R13` | Job Object Completion Notification دریافت نشود                            | Polling و Query وضعیت Job همچنان پایان را به‌درستی تشخیص دهد.                                              |
| `PR-R14` | اجرا روی Windows میزبان دارای محدودیت Nested Job                          | یا عضویت و Containment کامل تأیید شود، یا اجرای Git Fail-Closed شود.                                       |

### **۳.۴ شرط پذیرش Platform**

این مکانیزم تا زمانی که روی Windows واقعی آزمایش نشده، Qualified محسوب نمی‌شود.

حداقل qualification باید شامل موارد زیر باشد:

- Windows 10/11 و نسخهٔ Git پشتیبانی‌شده؛
- Process Tree حداقل سه‌سطحی؛
- Child طولانی‌عمر پس از خروج Root؛
- Crash واقعی Bridge در نقاط مختلف Create/Resume/Termination؛
- بررسی Job Membership و `ActiveProcesses`؛
- عدم وجود Git Child Process خارج از Job؛
- آزمون در شرایطی که خود Bridge در یک Job Object دیگر اجرا شده است؛
- آزمون Timeout و `TerminateJobObject`؛
- آزمون Recovery پس از Restart.

برای Linux نیز اصل Process Completion برقرار است: `wait` کردن Root یا PID اصلی به‌تنهایی کافی نیست. Process Supervisor باید پایان تمام Descendantهای تحت کنترل را تأیید کند؛ Process Group بدون کنترل امکان جداشدن فرزندان، به‌تنهایی مدرک کافی برای Completion نیست. جزئیات پیاده‌سازی Linux در این Errata تغییر نمی‌کند.

## **۴. اتصال به قراردادهای پذیرفته‌شده و Scope**

این Clarification فقط رابطهٔ Expected Tree، Metadata Integrity و Process Completion را تکمیل می‌کند.

| قرارداد پذیرفته‌شده                                             | وضعیت پس از این Clarification                                       |
| --------------------------------------------------------------- | ------------------------------------------------------------------- |
| Hybrid Architecture                                             | بدون تغییر                                                          |
| Mission Candidate Linked Worktree                               | بدون تغییر                                                          |
| Patch Candidate Standalone Repository                           | بدون تغییر                                                          |
| Patch Candidate Lifecycle                                       | بدون تغییر                                                          |
| `BASELINE_VERIFIED` و Canonical State Registry                  | بدون تغییر                                                          |
| Handoff Marker Contract                                         | بدون تغییر                                                          |
| Git Metadata Inventory Policy                                   | بدون تغییر؛ Verification Workspace دارای Inventory مستقل است        |
| `VERIFYING` Git Metadata immutability                           | حفظ شده؛ Candidate ODB و سایر Metadata اصلی Bridge-mutated نمی‌شوند |
| Expected Tree Computation با Temporary Index و `git write-tree` | حفظ شده؛ Object Writes به ODB موقت منتقل شده‌اند                    |
| Owner Handoff Boundary                                          | بدون تغییر                                                          |
| Recovery و عدم Cleanup مبهم                                     | حفظ شده                                                             |

**نتیجهٔ فنی:** اکنون محاسبهٔ Expected Tree با Metadata Immutability تناقضی ندارد. Git همچنان Tree را به روش استاندارد خودش می‌سازد، اما تمام Writeها در Object Database جداگانه و تحت Inventory مستقل انجام می‌شوند. همچنین پایان Git Command دیگر با خروج Process اصلی اشتباه گرفته نمی‌شود؛ Process Tree باید تحت Containment کنترل‌شده پایان یافته باشد.

**Expected Tree / Metadata Consistency**

Defined

**Verification ODB Isolation**

Selected

**Recovery of Interrupted Verification**

Defined

**Windows Job Object Qualification**

Specified

**Actual Platform Tests**

Pending

**Engineering Mission**

Not Issued

این پاسخ هیچ کدی تولید یا اجرا نکرده و هیچ Repository، Branch، Worktree، Commit، PR یا Release تغییر نکرده است. معماری و قراردادهای قبلی همچنان بسته و بدون تغییر باقی می‌مانند. تصمیم برای صدور Engineering Mission با Owner است.