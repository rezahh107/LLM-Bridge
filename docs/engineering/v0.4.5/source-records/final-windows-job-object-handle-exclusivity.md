# **Final Narrow Clarification — Windows Job Object Handle Exclusivity**



Implementation Policy — Defined

Hybrid Architecture — Unchanged



یک نکتهٔ مهم در قرارداد قبلی نیاز به اصلاح دقیق دارد: **Windows ACL هویت امنیتی را کنترل می‌کند، نه هویت یک Process مشخص را.** بنابراین محدودکردن Job Object به User SID یا Logon SID به‌تنهایی ثابت نمی‌کند که فقط Process مربوط به Bridge قادر به بازکردن آن است.

راهکار نهایی، Job Object نام‌دار با نام تصادفی، ACL محدود، Handle غیرقابل‌ارث‌بری و یک مرز اعتماد صریح برای Processهای هم‌هویت است.

## **۱. تصمیم قطعی: Named Job Object با Handle Ownership کنترل‌شده**

### **۱.۱ مرز Threat Model**

دو دسته رفتار را تفکیک می‌کنیم:

| نوع Process                                                | وضعیت در Threat Model                                                                                                     |
| ---------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| Processهای سایر کاربران و سایر Logon Sessionها             | خارج از محدودهٔ اعتماد؛ باید با ACL از دسترسی به Job Object محروم شوند.                                                   |
| برنامه‌های عادی تحت همان Windows User و همان Logon Session | وجودشان پذیرفته است، اما فرض می‌شود برای تصاحب Handle، خواندن حافظهٔ Bridge یا دسترسی به اطلاعات خصوصی آن اقدام نمی‌کنند. |
| Process مخرب یا Compromised تحت همان User و Logon Session  | صریحاً خارج از Threat Model این قرارداد است.                                                                              |

این مرزبندی محدودیت واقعی Windows را منعکس می‌کند: Processهای یک User می‌توانند Security Context مشترک داشته باشند و مجوزهای `PROCESS_DUP_HANDLE` نیز در صورت دسترسی به Process Object امکان تکثیر Handle را فراهم می‌کنند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+1



بنابراین:

**این طراحی در برابر Processهای خارج از Security Boundary محافظت می‌کند، ولی Security Isolation در برابر Process مخرب با همان هویت امنیتی ایجاد نمی‌کند.**

اگر روزی تهدید Process مخرب هم‌هویت به محدودهٔ پروژه اضافه شود، این سیاست به‌تنهایی کافی نخواهد بود و به مرز امنیتی مستقل OS نیاز خواهد داشت. این موضوع در Scope فعلی قرار ندارد.

### **۱.۲ نحوهٔ ایجاد Job Object**

برای هر Git Operation یک Job Object مستقل ایجاد می‌شود.

نام پیشنهادی:

```
Local\LLMBridge.Job.<256-bit-random-id>
```

الزامات:

- نام برای هر Operation تازه و تصادفی باشد.
- Namespace از نوع `Local\` باشد؛ نه نام ثابت مشترک.
- اگر `CreateJobObjectW` با `ERROR_ALREADY_EXISTS` مواجه شد، Handle حاصل نباید استفاده شود؛ نام جدید تولید شود.
- نام فقط در Bridge Journal پایدار و در دسترس Recovery باشد.
- Job Name در Command Line، Git Environment، Log عمومی یا Processهای Child افشا نشود.

انتخاب Job Object نام‌دار ضروری است؛ چون Recovery باید پس از Restart بتواند با `OpenJobObjectW` همان Job را بازیابی و وضعیت Processهای عضو آن را بررسی کند. Windows فقط Job Objectهای نام‌دار را از طریق این API قابل بازکردن می‌داند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+1



### **۱.۳ ACL و مجوزهای دسترسی**

Security Descriptor هنگام `CreateJobObjectW` به‌صورت صریح تعیین می‌شود:

| Principal         | دسترسی                                            |
| ----------------- | ------------------------------------------------- |
| Current Logon SID | `JOB_OBJECT_QUERY`، `SYNCHRONIZE`، `READ_CONTROL` |
| SYSTEM            | دسترسی مدیریتی موردنیاز                           |
| سایر Principalها  | بدون دسترسی                                       |

ACEهای غیرضروری و Inherited ACEهای ناخواسته نباید وجود داشته باشند.

Process سازنده، Handle اولیه را با دسترسی مدیریتی لازم دریافت می‌کند. در Recovery، Bridge فقط Handle موردنیاز برای Query و Synchronization را باز می‌کند.

توجه: Logon SID نیز یک هویت مشترک برای Processهای همان Logon Session است، نه یک شناسهٔ منحصربه‌فرد برای Bridge. در نتیجه این ACL یک مرز بین Sessionها ایجاد می‌کند، نه بین Processهای همان Session.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+1



### **۱.۴ سیاست Handle Ownership**

قواعد زیر اجباری‌اند:

1. Bridge در هر Operation فقط یک Handle عملیاتی Job را نگهداری می‌کند.
2. Handle از ابتدا Non-Inheritable ساخته شود؛ `SECURITY_ATTRIBUTES.bInheritHandle=FALSE`.
3. `HANDLE_FLAG_INHERIT` نیز صریحاً غیرفعال و بررسی شود.
4. `DuplicateHandle` برای تکثیر Job Handle در Process دیگر استفاده نشود.
5. Git Process با `bInheritHandles=FALSE` ایجاد شود.
6. اگر انتقال بعضی Handleهای I/O لازم باشد، فقط Handleهای مشخص و ضروری از طریق Explicit Handle List منتقل شوند؛ Job Handle هرگز در آن فهرست نباشد.
7. Job Membership از طریق `PROC_THREAD_ATTRIBUTE_JOB_LIST` اعمال شود؛ این کار به معنی تحویل یک Job Handle قابل‌استفاده به Git Process نیست.
8. Child Processهای معمولی ایجادشده با `CreateProcess` عضو همان Job می‌شوند؛ Breakaway مجاز نیست و مسیرهایی مانند `Win32_Process.Create` که از این عضویت خودکار مستثنا هستند، در عملیات Bridge ممنوع‌اند.&#x20;

   [image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

   Microsoft Learn+2



برای هر Job، `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` فعال می‌شود و هر دو Flag مربوط به Breakaway غیرفعال می‌مانند.

**نتیجه:** هیچ Child عادی Git از طریق Inheritance، Handle مربوط به Job را دریافت نمی‌کند؛ اما همچنان در Job عضو خواهد بود.

### **۱.۵ محدودیت باقی‌ماندهٔ Handle Exclusivity**

این طراحی جلوی سناریوهای زیر را می‌گیرد:

- دسترسی Processهای سایر کاربران یا Sessionها؛
- به‌ارث‌رسیدن تصادفی Job Handle به Git؛
- تکثیر عمدی Handle توسط خود Bridge؛
- بازکردن تصادفی Job Objectهای متعلق به عملیات‌های دیگر با نام مشترک.

اما جلوی یک Process مخرب تحت همان Logon SID را که بتواند نام Job را به دست آورد یا با مجوز `PROCESS_DUP_HANDLE` به Bridge دسترسی پیدا کند، به‌طور مطلق نمی‌گیرد.

نام تصادفی، عدم افشای Job Name و حفاظت فایل Journal این ریسک را در برابر Processهای عادی و غیرمخرب کاهش می‌دهد؛ جایگزین Security Isolation در برابر Process هم‌هویت مخرب نیست.

## **۲. ثبت پایدار Lifecycle مربوط به Job**

برای اینکه Recovery بتواند عدم وقوع Process Launch را از پایان Process Tree تفکیک کند، این Operation Evidenceها باید به ترتیب ثبت شوند.

این‌ها **Operation Record هستند، نه State جدید Candidate**.

| Record                        | زمان ثبت                                  | اطلاعات الزامی                                                     |
| ----------------------------- | ----------------------------------------- | ------------------------------------------------------------------ |
| `JOB_CREATE_INTENT`           | قبل از CreateJobObject                    | Operation ID، Job Name، Security Policy ID                         |
| `JOB_CREATED`                 | پس از ایجاد و تنظیم Job                   | Job Name، DACL Fingerprint، Job Limits، زمان ایجاد                 |
| `PROCESS_CREATE_INTENT`       | بلافاصله قبل از CreateProcess             | Command Digest، Executable، Job ID                                 |
| `ROOT_CREATED_SUSPENDED`      | پس از CreateProcess موفق                  | PID، Process Creation Time، Thread Handle Identity، Job Membership |
| `ROOT_RESUME_INTENT`          | قبل از ResumeThread                       | Process Identity و Operation ID                                    |
| `ROOT_RESUMED`                | پس از ResumeThread موفق                   | Resume Outcome                                                     |
| `LAUNCH_GATE_CLOSED`          | پس از پایان امکان Launch جدید توسط Bridge | وضعیت بسته‌شدن Launch Gate                                         |
| `VERIFY_PROCESS_TREE_DRAINED` | پس از تأیید پایان کل Process Tree         | Job Identity، Process Outcome، ActiveProcesses و شواهد کامل        |

Journal باید پیش از هر فراخوانی حساس Durable شود.

به‌ویژه:

- بدون `JOB_CREATED`، اجرای Git ممنوع است.
- بدون `PROCESS_CREATE_INTENT`، فراخوانی CreateProcess ممنوع است.
- قبل از `ROOT_CREATED_SUSPENDED`، ResumeThread ممنوع است.
- پس از `LAUNCH_GATE_CLOSED`، هیچ Root Process جدیدی برای همان Operation ایجاد نمی‌شود.

این ترتیب برای بستن فاصله‌های Crash میان API Call و ثبت Journal ضروری است.

## **۳. Recovery و تشخیص وضعیت Job**

Recovery باید Job را با نام ثبت‌شده در Journal و از طریق `OpenJobObjectW` بررسی کند.

نتیجهٔ Open نباید به دو حالت سادهٔ «موجود/ناموجود» تقلیل یابد؛ کد خطا و هویت Security نیز مهم است.

### **۳.۱ Recovery Decision Table**

| وضعیت Job                                                           | شواهد Journal                                                      | طبقه‌بندی                  | رفتار الزامی                                                                                                   |
| ------------------------------------------------------------------- | ------------------------------------------------------------------ | -------------------------- | -------------------------------------------------------------------------------------------------------------- |
| Job غایب                                                            | `PROCESS_CREATE_INTENT` ثبت نشده است                               | `NO_PROCESS_LAUNCHED`      | هیچ Git Process ایجاد نشده است؛ Operation می‌تواند بدون Process Reconciliation خاتمه یابد.                     |
| Job غایب                                                            | `ROOT_CREATED_SUSPENDED` موجود است                                 | `JOB_DRAINED_AFTER_LAUNCH` | با فرض Handle Ownership معتبر و KILL_ON_CLOSE، Job پس از پایان تمام Processهای عضو از بین رفته است.            |
| Job غایب                                                            | `PROCESS_CREATE_INTENT` هست، اما `ROOT_CREATED_SUSPENDED` ثبت نشده | `LAUNCH_OUTCOME_UNKNOWN`   | ممکن است CreateProcess موفق شده و قبل از ثبت Journal، Bridge متوقف شده باشد. هیچ خروجی عملیات پذیرفته نمی‌شود. |
| Job موجود و `ActiveProcesses > 0`                                   | Job Identity و Security معتبر است                                  | `JOB_ACTIVE`               | Reconciliation ممنوع؛ Recovery باید تا صفرشدن ActiveProcesses صبر کند.                                         |
| Job موجود و `ActiveProcesses == 0`                                  | هویت، DACL، Flags و Launch Records معتبرند                         | `JOB_DRAINED`              | Reconciliation مجاز است؛ نتیجهٔ عملیات فقط در صورت وجود Durable Outcome قابل‌قبول است.                         |
| Job موجود ولی `ERROR_ACCESS_DENIED`                                 | دسترسی قابل‌تأیید نیست                                             | `JOB_ACCESS_UNKNOWN`       | آن را Job غایب تلقی نکن؛ Reconciliation ممنوع.                                                                 |
| Job موجود، اما DACL، Owner، Name یا Security Fingerprint متفاوت است | هویت Job نامطمئن است                                               | `JOB_OWNERSHIP_UNKNOWN`    | هیچ عملیات مدیریتی یا Reconciliation انجام نشود.                                                               |
| خطای Open غیر از Not Found یا Access Denied                         | علت قابل‌اثبات نیست                                                | `JOB_OWNERSHIP_UNKNOWN`    | Fail-Closed و حفظ اطلاعات.                                                                                     |

### **۳.۲ چرا نبود Job می‌تواند مدرک پایان Processها باشد؟**

Windows رفتار مشخصی برای `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` دارد:

- بسته‌شدن آخرین Handle موجب Termination Processهای عضو Job می‌شود.
- Job Object پس از پایان Processهای وابسته از بین می‌رود.

بنابراین، با فرض معتبر بودن انحصار Handleها، Job نام‌دار پس از Crash Bridge می‌تواند یکی از دو وضعیت داشته باشد:

1. هنوز وجود دارد، چون Processهای عضو آن در حال Termination هستند.
2. دیگر وجود ندارد، چون تمام Processهای عضو پایان یافته‌اند.

این رفتار در مستندات رسمی Job Objects توضیح داده شده است.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+1



### **۳.۳ چرا&#x20;**`PROCESS_CREATE_INTENT`**&#x20;اهمیت دارد؟**

فرض کن Bridge این ترتیب را اجرا کند:

```
Write PROCESS_CREATE_INTENT
        ↓
CreateProcessW
        ↓
Write ROOT_CREATED_SUSPENDED
```

اگر Crash بین دو مرحلهٔ آخر اتفاق بیفتد، Recovery می‌داند که فراخوانی CreateProcess ممکن بوده است، ولی نمی‌داند API موفق شده یا نه.

حتی اگر Job در Restart وجود نداشته باشد، نباید ادعا کند Git اصلاً Launch نشده است.

در این حالت:

- Processهای احتمالی قبلی دیگر زنده نیستند؛ نبود Job با فرض Handle Ownership معتبر این موضوع را تأیید می‌کند.
- اما نتیجهٔ Git Operation قابل‌اعتماد نیست.
- Workspace قبلی Verification نباید برای پذیرش نتیجه استفاده شود.
- Verification باید با Operation ID جدید در Workspace تازه تکرار شود.

این قاعده جلوی ایجاد False Success را می‌گیرد.

## **۴. آیا&#x20;**`ActiveProcesses == 0`**&#x20;برای Completion کافی است؟**

Sufficient Under the Defined Trust Boundary

بله، اما فقط با رعایت تمام شروط زیر:

1. Job Object همان Job ثبت‌شده در Journal باشد.
2. Security Descriptor و DACL با Expected Policy منطبق باشند.
3. `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` فعال باشد.
4. Breakaway Flagها غیرفعال باشند.
5. هیچ Process خارج از Bridge مجوز Assign کردن Process به Job را نداشته باشد.
6. تمام Child Processهای پشتیبانی‌شده از `CreateProcess` و عضویت خودکار Job استفاده کنند.
7. مسیرهای Process Creation خارج از Job ممنوع باشند.
8. Bridge Launch Gate را بسته باشد.
9. تنها Handle مجاز، Handle تحت مالکیت Bridge یا Recovery مطابق این Policy باشد.
10. `ActiveProcesses` از همان Job Handle تأییدشده Query شده باشد.

Windows امکان دریافت Accounting Information مربوط به Job را از طریق `QueryInformationJobObject` فراهم می‌کند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+1



در این شرایط، صفر بودن ActiveProcesses یعنی هیچ Process عضو Job باقی نمانده است. چون Breakaway و Process Assignment خارجی مجاز نیستند، دیگر Process فعالی وجود ندارد که بتواند به‌عنوان بخشی از همان Process Tree ادامه دهد.

اما `ActiveProcesses == 0` به‌تنهایی اثبات‌کنندهٔ این موارد نیست:

- اینکه Git اصلاً اجرا شده است؛
- اینکه Git با موفقیت پایان یافته است؛
- اینکه نتیجهٔ مورد انتظار تولید شده است؛
- اینکه Process مخرب هم‌هویت هیچ فعالیت خارجی مستقلی انجام نداده است.

این موارد باید با Launch Records، Root Exit Status و Expected Postconditions جداگانه بررسی شوند.

## **۵. شواهد لازم برای&#x20;**`VERIFY_PROCESS_TREE_DRAINED`

ثبت این Record تنها وقتی مجاز است که مجموعهٔ شواهد زیر کامل باشد:

| Evidence            | شرط پذیرش                                                                                                                    |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| Operation Identity  | Operation ID و Job Name با Journal منطبق باشند.                                                                              |
| Job Creation        | `JOB_CREATED` ثبت شده و Job تازه، نه یک Job از قبل موجود، بوده باشد.                                                         |
| Security Descriptor | DACL و Owner با Expected Security Policy تطبیق کنند.                                                                         |
| Job Limits          | KILL_ON_JOB_CLOSE فعال و Breakaway غیرفعال باشد.                                                                             |
| Handle Policy       | سیاست تک‌Handle، عدم Inheritance و عدم Duplication رعایت شده باشد.                                                           |
| Launch Gate         | هیچ CreateProcess جدیدی برای همان Operation امکان‌پذیر نباشد.                                                                |
| Root Process        | اگر ایجاد شده، Process Handle آن Signaled باشد و PID/Creation Time با Journal منطبق باشند.                                   |
| Job Accounting      | `ActiveProcesses == 0` در Query مستقیم از Job تأیید شده باشد.                                                                |
| Process Outcome     | Root Exit Status و نتیجهٔ عملیات با Expected Outcome تطبیق داشته باشد؛ در صورت نامعلوم بودن، فقط Drain ثبت شود، نه Success.  |
| Recovery State      | اگر Bridge Restart شده، Job توسط `OpenJobObjectW` و همان Security Policy تأیید شده یا طبق قواعد عدم وجود Job بررسی شده باشد. |

برای Processی که اصلاً Launch نشده است، نباید `VERIFY_PROCESS_TREE_DRAINED` ثبت شود؛ Record مناسب `NO_PROCESS_LAUNCHED` است.

این دو مفهوم عمداً جدا باقی می‌مانند:

- **No Process Launched:** هیچ Git Process ایجاد نشده است.
- **Process Tree Drained:** Git Process ایجاد شده یا احتمال ایجاد آن وجود داشته، اما هیچ Process عضوی باقی نمانده است.

Drain شدن به‌تنهایی موفقیت Verification را ثابت نمی‌کند.

## **۶. Regression Tests**

| Test ID  | سناریو                                                                             | نتیجهٔ مورد انتظار                                                                                      |
| -------- | ---------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| `JO-R01` | ایجاد Job Object با نام تصادفی و ACL مصوب                                          | Job تازه ساخته و Security Descriptor تأیید شود.                                                         |
| `JO-R02` | برخورد نام با Job موجود (`ERROR_ALREADY_EXISTS`)                                   | Job موجود هرگز پذیرفته نشود؛ نام جدید تولید شود.                                                        |
| `JO-R03` | Process از User یا Logon Session دیگر تلاش به OpenJobObject کند                    | Access Denied                                                                                           |
| `JO-R04` | Process عادی هم‌هویت بدون اطلاع از Job Name اجرا شود                               | هیچ Handle یا نام Job به آن تحویل داده نشده باشد.                                                       |
| `JO-R05` | بررسی محدودیت Process-level exclusivity با Helper هم‌هویت که عمداً نام Job را دارد | محدودیت ACL به‌درستی مستند شود؛ آزمون نشان دهد ACL نمی‌تواند Processهای هم‌هویت را از یکدیگر تفکیک کند. |
| `JO-R06` | بررسی Job Handle در Git Child Process                                              | Handle از طریق Inheritance منتقل نشده باشد.                                                             |
| `JO-R07` | Git Child Process ایجاد Descendant کند                                             | تمام Descendantهای `CreateProcess` عضو همان Job باشند.                                                  |
| `JO-R08` | تلاش Child برای Breakaway                                                          | عملیات شکست بخورد یا Process خارج از Job ایجاد نشود.                                                    |
| `JO-R09` | Job ایجاد شده، اما `PROCESS_CREATE_INTENT` ثبت نشده است                            | پس از Restart، `NO_PROCESS_LAUNCHED`.                                                                   |
| `JO-R10` | Crash پس از `PROCESS_CREATE_INTENT` و قبل از ثبت Root                              | `LAUNCH_OUTCOME_UNKNOWN`؛ نتیجه پذیرفته نشود.                                                           |
| `JO-R11` | Crash پس از ثبت Root و پیش از Resume                                               | Job با KILL_ON_JOB_CLOSE پاک‌سازی Process را آغاز کند؛ Recovery تا Drain کامل صبر کند.                  |
| `JO-R12` | Crash پس از Resume و هنگام فعالیت Child                                            | Job در زمان Termination موجود و Active باشد؛ Reconciliation اجرا نشود.                                  |
| `JO-R13` | Job پس از خاتمه تمام Processها دیگر وجود نداشته باشد                               | با Root Creation Evidence، `JOB_DRAINED_AFTER_LAUNCH`.                                                  |
| `JO-R14` | Job موجود و ActiveProcesses صفر باشد                                               | پس از تأیید هویت و Launch Gate، Drain ثبت شود.                                                          |
| `JO-R15` | Job با Access Denied باز شود                                                       | `JOB_ACCESS_UNKNOWN`؛ Not Found تلقی نشود.                                                              |
| `JO-R16` | Job موجود با DACL یا Owner غیرمنتظره                                               | `JOB_OWNERSHIP_UNKNOWN`؛ بدون Reconciliation                                                            |
| `JO-R17` | Bridge دو Handle به یک Job باز نگه دارد                                            | نقض Handle Policy شناسایی شود؛ پذیرش Qualification شکست بخورد.                                          |
| `JO-R18` | Bridge عمداً Job Handle را Duplicate کند                                           | Regression Test باید شکست طراحی را تشخیص دهد.                                                           |
| `JO-R19` | Job Handle با `HANDLE_FLAG_INHERIT` فعال ساخته شود                                 | Creation Validation شکست بخورد.                                                                         |
| `JO-R20` | `TerminateJobObject` اجرا شود اما Processها هنوز زنده باشند                        | Drain ثبت نشود تا `ActiveProcesses == 0`.                                                               |

Test `JO-R05` عمداً محدودیت امنیتی را پنهان نمی‌کند؛ باید نشان دهد که این قرارداد ادعای Process-Level Isolation در برابر Process هم‌هویت ندارد.

## **۷. محدودیت‌های Platform Qualification**

این موارد باید پیش از اعلام Windows Qualification بررسی شوند:

- Job Object نام‌دار در `Local\` Namespace و رفتار آن پس از Bridge Crash؛
- ACL و Security Descriptor واقعی روی Windows هدف؛
- عدم وجود Handle Inheritance در Git Process و Descendantها؛
- عضویت خودکار Processهای ایجادشده با `CreateProcess`؛
- عدم امکان Breakaway؛
- مشاهدهٔ `ActiveProcesses` و Accounting Information؛
- بازکردن Job پس از Crash و تشخیص صحیح Not Found در برابر Access Denied؛
- اجرای سناریوهای Nested Job و محدودیت‌های محیطی میزبان؛
- رفتار در برابر Processهای دیگر تحت همان User؛
- Crash واقعی Bridge در فاصله‌های بین Journal Commit و Win32 API Call.

اگر Windows نتواند Job را با Security Policy مورد انتظار بسازد، یا Process Completion به‌صورت قابل‌اعتماد قابل‌اثبات نباشد، Git Operation نباید اجرا شود یا نباید به مرحلهٔ Reconciliation برسد.

## **۸. وضعیت نهایی قرارداد**

**Hybrid Architecture**

Closed · Unchanged

**Windows Job Object Direction**

Accepted

**Handle Ownership Policy**

Defined

**Crash / Recovery Classification**

Defined

**Process Completion Evidence**

Defined

**Same-User Malicious Process Isolation**

Explicitly Excluded

**Windows Runtime Qualification**

Pending

**Engineering Mission**

Not Issued

**نتیجهٔ نهایی:** سیاست Handle Ownership اکنون صریح است: Job Object نام‌دار و تصادفی است، ACL آن به Logon Session محدود می‌شود، Handle به Git Child منتقل نمی‌شود و Bridge تنها مالک عملیاتی آن است. در عین حال ادعای غیرواقعی «ACL باعث Process-Level Exclusivity می‌شود» نداریم؛ Process مخرب با همان Security Identity خارج از Threat Model باقی می‌ماند.

این Clarification هیچ Lifecycle، Marker، Metadata Policy یا تصمیم معماری قبلی را تغییر نمی‌دهد. صدور Engineering Mission همچنان منوط به تصمیم Owner است.

هیچ کد یا Repository تغییر نکرده و هیچ Branch، Worktree، Commit، PR یا Release ایجاد نشده است.