# **Design Closure — Hybrid Candidate Lifecycle**



Hybrid Architecture: Design Direction Confirmed

Implementation Not Authorized



تصمیم معماری را می‌توان بست. با این حال، برای اینکه این تصمیم واقعاً قابل‌پیاده‌سازی باشد، باید سه قرارداد را دقیق‌تر از تحلیل قبلی تعریف کنیم:

1. Source Identity باید از وضعیت متغیر Branch جدا باشد.
2. Patch Candidate باید به یک Repository مستقل و قابل‌بازیابی تبدیل شود، نه صرفاً یک پوشهٔ Clone شده.
3. Handoff باید یک نقطهٔ مشخص و قابل‌بازیابی داشته باشد که بعد از آن Bridge دیگر اجازهٔ عملیات مخرب روی Candidate را نداشته باشد.

پیشنهاد نهایی من استفاده از **Immutable Source Pin + Standalone Patch Repository + Complete-Tree Verification + Atomic Directory Handoff** است.

در Mission Candidate هیچ بازطراحی بنیادی انجام نمی‌دهیم.

# **۱. قرارداد نهایی Source Identity و Dirty Source**

## **۱.۱. هویت Source**

Source Identity نباید صرفاً نام Branch باشد.

Branch یک Reference متغیر است؛ Commit یک Object با شناسهٔ مشخص است.

بنابراین هویت Source را این‌طور تعریف می‌کنیم:

**Source Identity Record**

| Field                   | معنا                                     |
| ----------------------- | ---------------------------------------- |
| `source_repository_id`  | هویت Repository مبدأ                     |
| `source_git_common_dir` | Git metadata location مبدأ، برای شناسایی |
| `object_format`         | `sha1` یا `sha256`                       |
| `source_ref`            | نام Branch در زمان Snapshot              |
| `source_commit`         | Commit OID کامل                          |
| `source_tree`           | Tree OID کامل                            |
| `snapshot_id`           | شناسهٔ یکتای Snapshot                    |
| `source_remote`         | Remote metadata ثبت‌شده در Snapshot      |
| `dirty_state`           | نتیجهٔ بررسی Working Tree و Index        |
| `source_bundle_sha256`  | Hash فایل انتقال مستقل                   |

**مرجع اصلی صحت،&#x20;**`source_commit`**&#x20;و&#x20;**`source_tree`**&#x20;هستند.**

`source_ref` برای provenance و گزارش به Owner ثبت می‌شود، نه برای تعیین مجدد Source در زمان Clone.

برای Target پروژهٔ فعلی:

`78cf41866b11bb9d18804b8e66c988fcbd6241a5`

همان Source HEAD مورد تأیید باقی می‌ماند.

## **۱.۲. اگر Owner پس از Snapshot، Branch را تغییر دهد**

فرض کنیم:

```
Snapshot:
    branch = main
    commit  = A
    tree    = TA

After Snapshot:
    Owner switches to feature-x
    HEAD    = B
```

نتیجه:

- Patch Candidate همچنان باید از `A` ساخته شود.
- استفاده از HEAD جدید `B` ممنوع است.
- نام Branch نباید باعث Resolve مجدد Source شود.
- اگر `A` دیگر قابل دسترسی نباشد، عملیات باید متوقف شود؛ جایگزینی با Commit جدید مجاز نیست.

در نتیجه، تغییر Branch پس از Snapshot، هویت Snapshot را تغییر نمی‌دهد.

## **۱.۳. حفظ Commit در برابر GC**

این قسمت را در پیشنهاد قبلی باید دقیق‌تر می‌کردم.

فقط ثبت SHA کافی نیست؛ چون Git ممکن است Object غیرقابل‌دسترسی را بعداً Garbage Collect کند.

راه‌حل پیشنهادی من یک **Immutable Source Bundle** است که هنگام ایجاد Source Snapshot ساخته می‌شود.

چرخهٔ پیشنهادی:

\#chatgpt-mermaid-\_r_373\_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:14px;fill:rgb(237, 237, 237);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-\_r_373\_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-\_r_373\_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-\_r_373\_ .error-icon{fill:rgb(48, 48, 48);}#chatgpt-mermaid-\_r_373\_ .error-text{fill:rgb(237, 237, 237);stroke:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_373\_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-\_r_373\_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-\_r_373\_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-\_r_373\_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-\_r_373\_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-\_r_373\_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-\_r_373\_ .marker{fill:rgb(175, 175, 175);stroke:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_373\_ .marker.cross{stroke:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_373\_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:14px;}#chatgpt-mermaid-\_r_373\_ p{margin:0;}#chatgpt-mermaid-\_r_373\_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_373\_ .cluster-label text{fill:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_373\_ .cluster-label span{color:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_373\_ .cluster-label span p{background-color:transparent;}#chatgpt-mermaid-\_r_373\_ .label text,#chatgpt-mermaid-\_r_373\_ span{fill:rgb(237, 237, 237);color:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_373\_ .node rect,#chatgpt-mermaid-\_r_373\_ .node circle,#chatgpt-mermaid-\_r_373\_ .node ellipse,#chatgpt-mermaid-\_r_373\_ .node polygon,#chatgpt-mermaid-\_r_373\_ .node path{fill:rgb(5, 18, 40);stroke:rgb(111, 144, 197);stroke-width:1px;}#chatgpt-mermaid-\_r_373\_ .rough-node .label text,#chatgpt-mermaid-\_r_373\_ .node .label text,#chatgpt-mermaid-\_r_373\_ .image-shape .label,#chatgpt-mermaid-\_r_373\_ .icon-shape .label{text-anchor:middle;}#chatgpt-mermaid-\_r_373\_ .node .katex path{fill:#000;stroke:#000;stroke-width:1px;}#chatgpt-mermaid-\_r_373\_ .rough-node .label,#chatgpt-mermaid-\_r_373\_ .node .label,#chatgpt-mermaid-\_r_373\_ .image-shape .label,#chatgpt-mermaid-\_r_373\_ .icon-shape .label{text-align:center;}#chatgpt-mermaid-\_r_373\_ .node.clickable{cursor:pointer;}#chatgpt-mermaid-\_r_373\_ .root .anchor path{fill:rgb(175, 175, 175)!important;stroke-width:0;stroke:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_373\_ .arrowheadPath{fill:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_373\_ .edgePath .path{stroke:rgb(175, 175, 175);stroke-width:1px;}#chatgpt-mermaid-\_r_373\_ .flowchart-link{stroke:rgb(175, 175, 175);fill:none;}#chatgpt-mermaid-\_r_373\_ .edgeLabel{background-color:rgb(0, 0, 0);text-align:center;}#chatgpt-mermaid-\_r_373\_ .edgeLabel p{background-color:rgb(0, 0, 0);}#chatgpt-mermaid-\_r_373\_ .edgeLabel rect{opacity:0.5;background-color:rgb(0, 0, 0);fill:rgb(0, 0, 0);}#chatgpt-mermaid-\_r_373\_ .labelBkg{background-color:rgba(0, 0, 0, 0.5);}#chatgpt-mermaid-\_r_373\_ .cluster rect{fill:rgb(48, 48, 48);stroke:rgba(255, 255, 255, 0.15);stroke-width:1px;}#chatgpt-mermaid-\_r_373\_ .cluster text{fill:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_373\_ .cluster span{color:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_373\_ div.mermaidTooltip{position:absolute;text-align:center;max-width:200px;padding:2px;font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:12px;background:rgb(48, 48, 48);border:1px solid rgba(255, 255, 255, 0.15);border-radius:2px;pointer-events:none;z-index:100;}#chatgpt-mermaid-\_r_373\_ .flowchartTitleText{text-anchor:middle;font-size:18px;fill:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_373\_ rect.text{fill:none;stroke-width:0;}#chatgpt-mermaid-\_r_373\_ .icon-shape,#chatgpt-mermaid-\_r_373\_ .image-shape{background-color:rgb(0, 0, 0);text-align:center;}#chatgpt-mermaid-\_r_373\_ .icon-shape p,#chatgpt-mermaid-\_r_373\_ .image-shape p{background-color:rgb(0, 0, 0);padding:2px;}#chatgpt-mermaid-\_r_373\_ .icon-shape .label rect,#chatgpt-mermaid-\_r_373\_ .image-shape .label rect{opacity:0.5;background-color:rgb(0, 0, 0);fill:rgb(0, 0, 0);}#chatgpt-mermaid-\_r_373\_ .label-icon{display:inline-block;height:1em;overflow:visible;vertical-align:-0.125em;}#chatgpt-mermaid-\_r_373\_ .node .label-icon path{fill:currentColor;stroke:revert;stroke-width:revert;}#chatgpt-mermaid-\_r_373\_ .node .neo-node{stroke:rgb(111, 144, 197);}#chatgpt-mermaid-\_r_373\_ [data-look="neo"].node rect,#chatgpt-mermaid-\_r_373\_ [data-look="neo"].cluster rect,#chatgpt-mermaid-\_r_373\_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-\_r_373\_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_373\_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-\_r_373\_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-\_r_373\_-gradient);stroke-width:1px;}#chatgpt-mermaid-\_r_373\_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_373\_ [data-look="neo"].node .neo-line path{stroke:rgb(111, 144, 197);filter:none;}#chatgpt-mermaid-\_r_373\_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-\_r_373\_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_373\_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-\_r_373\_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-\_r_373\_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_373\_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-\_r_373\_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_373\_ .node text{font-size:14px;font-weight:600;letter-spacing:normal;fill:rgb(111, 144, 197);}#chatgpt-mermaid-\_r_373\_ .edgeLabels text{font-size:13px;font-weight:600;letter-spacing:-0.08px;fill:rgb(111, 144, 197);}#chatgpt-mermaid-\_r_373\_ .node tspan[font-weight="normal"],#chatgpt-mermaid-\_r_373\_ .edgeLabels tspan[font-weight="normal"]{font-weight:600;}#chatgpt-mermaid-\_r_373\_ .edgeLabel .label rect{opacity:1;rx:13px;ry:13px;fill:rgb(0, 0, 0);stroke:rgb(111, 144, 197);stroke-width:1px;}#chatgpt-mermaid-\_r_373\_ .node rect,#chatgpt-mermaid-\_r_373\_ .node circle,#chatgpt-mermaid-\_r_373\_ .node ellipse,#chatgpt-mermaid-\_r_373\_ .node polygon,#chatgpt-mermaid-\_r_373\_ .node path{fill:rgb(5, 18, 40);stroke:rgba(255, 255, 255, 0.1);stroke-width:1px;}#chatgpt-mermaid-\_r_373\_ .node rect{rx:16px;ry:16px;}#chatgpt-mermaid-\_r_373\_ .mermaid-decision .label-container{fill:rgb(0, 0, 0);stroke:rgb(111, 144, 197);stroke-dasharray:2,2;}#chatgpt-mermaid-\_r_373\_ .edgePaths .flowchart-link{stroke:rgb(175, 175, 175);stroke-width:1px;stroke-linecap:round;stroke-linejoin:round;}#chatgpt-mermaid-\_r_373\_ .marker{fill:rgb(175, 175, 175);stroke:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_373\_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}Read selected HEAD and treeVerify clean sourceCreate temporary pin refVerify HEAD and Index againCreate full Git bundleVerify bundle and pinned refImport into an emptytemporary repositoryVerify commit, tree and objectclosurePersist bundle in Bridge-ownedstorageDelete temporary pin usingexact-OID check

برای مثال، Reference موقت:

```
refs/bridge/pins/<snapshot-id>
```

این Ref به Commit دقیق Snapshot اشاره می‌کند.

سپس یک Bundle کامل از تاریخچهٔ قابل‌دسترسی از همان Ref ایجاد می‌شود.

مستندات Git تأیید می‌کنند که Bundle ساخته‌شده از یک Revision کامل، Objectهای قابل‌دسترسی از آن را حمل می‌کند و می‌تواند بدون نیاز به Repository اصلی در یک Repository خالی استفاده شود.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-bundle Documentation+1



پس از Verify موفق Bundle و اثبات وجود Commit و Tree دقیق در Repository آزمایشی مستقل، Reference موقت قابل حذف است.

اگر برنامه وسط این فرآیند متوقف شود:

- Pin باقی‌مانده حذف نمی‌شود مگر اینکه هویت و OID آن دقیقاً تأیید شود.
- Bundle ناقص به‌عنوان Source معتبر پذیرفته نمی‌شود.
- Bundle کامل از Repository اصلی مستقل می‌شود.
- Branch change یا GC بعدی دیگر نمی‌تواند Objectهای داخل Bundle را از بین ببرد.

**نکته:** این Pin یک تغییر موقت در Git metadata مبدأ است، نه تغییر فایل‌های Working Tree، Index یا Commitهای Owner. باید با شناسهٔ Snapshot ثبت شود و فقط همان Reference ایجادشده توسط Bridge قابل حذف باشد.

در صورت غیرقابل‌استفاده بودن Source Repository به‌علت shallow history، partial clone، missing object یا alternates ناقص، ساخت Bundle کامل باید Fail شود.

## **۱.۴. سیاست Dirty Source**

در این بخش پیشنهاد می‌کنم سخت‌گیر باشیم.

Patch Candidate قرار نیست تغییرات Commit‌نشدهٔ Owner را حدس بزند یا به‌صورت ضمنی انتخاب کند.

بنابراین وضعیت مبدأ باید بررسی شود:

| نوع وضعیت                       | رفتار                                 |
| ------------------------------- | ------------------------------------- |
| Unstaged tracked modification   | توقف                                  |
| Staged modification             | توقف                                  |
| Tracked deletion                | توقف                                  |
| Merge conflict / unmerged index | توقف                                  |
| Non-ignored untracked file      | توقف                                  |
| Submodule تغییرکرده             | توقف                                  |
| Ignored user-created file       | شناسایی و گزارش؛ پیش‌فرض توقف         |
| Known generated cache           | فقط با allowlist مستند، قابل چشم‌پوشی |
| Clean committed source          | ادامه                                 |

بررسی باید شامل این موارد باشد:

- تفاوت `HEAD` با Index؛
- تفاوت Index با Working Tree؛
- فایل‌های untracked؛
- فایل‌های ignored؛
- Submodule status؛
- وضعیت Merge/Rebase/Cherry-pick.

`git status --porcelain=v2 -z` برای پردازش ماشین مناسب است؛ اما ignored files فقط در صورت درخواست با `--ignored` نشان داده می‌شوند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-status Documentation



سیاست دقیق من:

**هیچ فایل محلی Owner حذف، Stash، Reset یا پاک‌سازی نمی‌شود.**

فایل‌های ignored نیز باید شناسایی شوند. فقط Cacheهای شناخته‌شده و allowlisted می‌توانند از شرط توقف مستثنا باشند؛ آن‌ها هم هرگز به Patch Candidate منتقل نمی‌شوند.

این سخت‌گیری از آن جهت منطقی است که Patch Candidate از Commit ساخته می‌شود، نه از Working Tree دلخواه.

اگر Owner بخواهد تغییرات محلی بخشی از Source باشند، باید ابتدا آن‌ها را در یک Commit ثبت کند یا Source Snapshot جدیدی با هویت متفاوت بسازد.

### **رفتار در تغییرات هم‌زمان**

در Snapshot:

1. HEAD و Tree ثبت می‌شوند.
2. Dirty scan انجام می‌شود.
3. Pin ساخته می‌شود.
4. وضعیت HEAD، Index و Working Tree دوباره بررسی می‌شود.
5. Bundle ساخته و مستقل بودن آن تأیید می‌شود.

اگر تغییر هم‌زمان مشاهده شود، Capture متوقف می‌شود.

البته هیچ Git application-level lock نمی‌تواند نوشتن هم‌زمان توسط Editor را مطلقاً متوقف کند. تضمین ما این است که Snapshot بر اساس Commit دقیق و تغییرناپذیر ساخته می‌شود و Original را تغییر نمی‌دهد؛ نه اینکه بتوانیم تمام تغییرات هم‌زمان یک Editor را در لحظهٔ وقوع قفل کنیم.

# **۲. قرارداد Repository مستقل و Git Remote**

## **۲.۱. ساخت Repository مستقل**

روش پیشنهادی:

**ساخت Repository خالی و Fetch از Source Bundle؛ نه Clone مستقیم از Local Working Repository.**

چرخه:

```
Empty staging directory
        |
        v
git init
        |
        v
fetch exact pinned ref from bundle
        |
        v
create local branch automatically
        |
        v
checkout exact source commit
```

این تفاوت مهم است.

در Local Clone معمولی Git ممکن است از Hardlink برای Objectها استفاده کند. گزینهٔ `--shared` نیز به Object Database مبدأ وابستگی ایجاد می‌کند. این دو برای هدف استقلال Candidate مناسب نیستند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

git-clone Documentation+1



Bundle این وابستگی را حذف می‌کند.

شرایط پذیرش Repository:

| مشخصه                     | شرط                         |
| ------------------------- | --------------------------- |
| `.git`                    | Directory مستقل             |
| Git Common Directory      | همان Repository Candidate   |
| Object Database           | مستقل                       |
| `objects/info/alternates` | نباید وجود داشته باشد       |
| Shallow Repository        | ممنوع در نسخهٔ اول          |
| Shared Worktree           | ممنوع                       |
| Shared Branch Refs        | ممنوع                       |
| Source Index              | مستقل                       |
| Repository Config         | مستقل                       |
| Git Hooks                 | کنترل‌شده                   |
| Remote Local Path         | ممنوع به‌عنوان Origin نهایی |

برای Candidateهای Standalone هیچ Git common directory مشترکی با Repository Owner نباید وجود داشته باشد.

## **۲.۲. Branch Candidate**

نام پیشنهادی:

```
bridge/patch-candidate/<candidate-id>
```

مثلاً:

```
bridge/patch-candidate/7f82c19a
```

ویژگی‌ها:

- ایجاد خودکار توسط Bridge؛
- قرارگرفته روی Source Commit دقیق؛
- Checkout خودکار همان Branch؛
- بدون upstream؛
- بدون tracking Branch خارجی؛
- بدون Push خودکار.

Owner نباید Branch را دستی بسازد یا بین Branchها جابه‌جا شود.

## **۲.۳. Remote اولیه**

اینجا باید از حدس زدن جلوگیری کنیم.

هنگام Source Snapshot، Bridge اطلاعات Remote را ثبت می‌کند.

سیاست پیشنهادی:

1. اگر `origin` مبدأ دارای HTTPS یا SSH معتبر باشد، همان Remote می‌تواند در Candidate بازسازی شود.
2. اگر Remote مبدأ Local Path، Relative Path یا `file://` باشد، آن را به‌عنوان Origin Candidate کپی نمی‌کنیم.
3. `origin` جدید نباید به پوشهٔ Original Repository اشاره کند.
4. URLهای دارای Credential تعبیه‌شده نباید به شکل متن خام در Snapshot یا گزارش ذخیره شوند.
5. اگر `origin` وجود ندارد یا مقصد Push/F​etch مبهم است، Candidate بدون Remote باقی می‌ماند.
6. Bridge نباید Remote دیگری مانند `upstream` را بدون قرارداد صریح به‌عنوان مقصد Publish انتخاب کند.

در صورت وجود Remote معتبر:

```
remote.origin.url = canonical network fetch URL
```

و در صورت وجود Push URL معتبر و جداگانه، آن نیز طبق پیکربندی مبدأ نگهداری می‌شود.

اما Candidate branch نباید upstream دریافت کند.

در نتیجه، Commit محلی ممکن است، ولی Publish تا اقدام صریح Owner آغاز نمی‌شود.

**چرا Remote بدون Upstream؟**

چون وجود Origin به معنی مجوز Push نیست.

این دو مفهوم باید مستقل بمانند:

- Remote configuration: مقصد بالقوهٔ تبادل.
- Publication authorization: تصمیم صریح Owner.

اگر Origin قابل‌اعتماد نداریم، Repository همچنان قابل Review و Commit است؛ فقط برای Publish باید Owner مقصد را خودش تنظیم کند.

## **۲.۴. GitHub Desktop**

GitHub Desktop امکان بازکردن یک Local Repository از طریق Command Line را پشتیبانی می‌کند.

فرمان مستندشده روی Windows:

```
github "C:\Path\To\PatchCandidate"
```

روی macOS نیز ابزار Command Line با نصب ابزار GitHub Desktop در دسترس قرار می‌گیرد.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://docs.github.com\&sz=32)

GitHub Docs+1



پس رابط Patch Candidate می‌تواند بعد از Handoff، Repository مستقل را با مسیر مشخص باز کند.

در این مدل:

- Candidate از قبل Branch معتبر دارد.
- GitHub Desktop همان Repository را باز می‌کند.
- Owner Diff را بررسی می‌کند.
- Owner Commit محلی انجام می‌دهد.
- Push فقط با دستور یا اقدام صریح Owner صورت می‌گیرد.

در صورت نبود CLI، راه جایگزین GitHub Desktop قابلیت Add Local Repository است.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://docs.github.com\&sz=32)

GitHub Docs



بازکردن خودکار از مسیر CLI باید در نسخه‌های هدف GitHub Desktop واقعاً آزمایش شود؛ مستندات وجود Command را تأیید می‌کنند، اما تضمین نمی‌کنند که همهٔ نصب‌ها و تنظیمات کاربر دقیقاً یک رفتار داشته باشند.

# **۳. قرارداد Complete-Tree Verification برای Windows**

این قسمت نیازمند سخت‌گیری بیشتری است؛ چون Git Tree و Windows Filesystem دقیقاً یک مدل نام‌گذاری و فایل ندارند.

در Baseline دقیق v0.4.4، فایل `.gitattributes` بررسی‌شده شامل این قواعد است:

```
* text=auto
SOURCE.txt export-subst
```

یعنی Line Ending normalization برای فایل‌های متنی فعال است. همچنین در این Commit فایل `.gitmodules` یافت نشد.

مرجع: [`.gitattributes` در Baseline v0.4.4](https://github.com/rezahh107/LLM-Bridge/blob/78cf41866b11bb9d18804b8e66c988fcbd6241a5/.gitattributes?utm_source=chatgpt.com)

این وضعیت برای Baseline فعلی ساده است، اما قرارداد باید Branchهای دیگر و Sourceهای آینده را نیز در نظر بگیرد.

## **۳.۱. Path Compatibility**

پیش از Checkout، تمام Pathهای موجود در Git Tree بررسی شوند.

| موضوع                      | قرارداد                                    |
| -------------------------- | ------------------------------------------ |
| Case-insensitive collision | رد                                         |
| Unicode path collision     | رد در صورت برخورد در مدل نام‌گذاری Windows |
| File/Directory collision   | رد                                         |
| Absolute path              | رد                                         |
| `..` traversal             | رد                                         |
| Reserved device names      | رد                                         |
| Trailing dot/space         | رد                                         |
| Colon و ADS syntax         | رد                                         |
| Invalid Win32 characters   | رد                                         |

برای مثال، این دو Path در Windows عادی نباید هم‌زمان پذیرفته شوند:

```
README.md
Readme.md
```

همچنین موارد زیر باید رد شوند:

```
CON
NUL.txt
COM1
LPT¹
folder.
folder 
```

طبق مستندات Windows، این نام‌ها و موارد مشابه در قواعد نام‌گذاری Windows غیرقابل‌استفاده یا Alias محسوب می‌شوند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+1



بررسی صرفاً با `casefold()` کافی نیست؛ پیاده‌سازی باید رفتار Windows case-insensitive path comparison را روی NTFS واقعی آزمایش کند.

## **۳.۲. Symlink و Junction**

سیاست پیشنهادی نسخهٔ اول:

Fail Closed

- Git Symlink با mode `120000`: رد.
- Submodule Gitlink با mode `160000`: رد، مگر اینکه پشتیبانی recursive pinning اضافه شود.
- Filesystem Symlink: رد.
- Directory Junction: رد.
- هر نوع Reparse Point ناشناخته: رد.
- Cloud placeholder یا سایر Reparse Pointها: رد تا زمانی که پشتیبانی صریح آزموده شود.

Windows Junction از طریق Reparse Point پیاده‌سازی می‌شود و می‌تواند به Directory در Volume دیگری نیز اشاره کند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+1



بنابراین کنترل باید بر اساس Handle و Reparse Tag باشد، نه فقط بررسی نام مسیر یا `Path.is_symlink()`.

پیشنهاد Platform Adapter:

- `CreateFileW` با `FILE_FLAG_OPEN_REPARSE_POINT`
- `FILE_FLAG_BACKUP_SEMANTICS` برای Directory Handle
- بررسی `FILE_ATTRIBUTE_REPARSE_POINT`
- دریافت Reparse Tag
- جلوگیری از Traversal به Reparse Point
- حفظ Handleهای Parent Directory در عملیات حساس

اگر ابزار نتواند یک Parent Directory را با اطمینان باز و بررسی کند، عملیات باید متوقف شود.

## **۳.۳. NTFS Alternate Data Streams**

Git Tree فقط نام و محتوای اصلی File را مدل می‌کند؛ ADS را در Git Blob ذخیره نمی‌کند.

بنابراین وجود یک Stream مخفی ممکن است در Hash معمولی فایل دیده نشود.

در Windows باید از این APIها برای بررسی استفاده شود:

- `FindFirstStreamW`
- `FindNextStreamW`

این APIها Streamهای `::$DATA` و Named Streamها را قابل شناسایی می‌کنند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+1



قرارداد:

- Default unnamed data stream مجاز.
- هر Named Data Stream غیرمنتظره رد.
- Bridge هیچ ADSی را خودکار حذف نکند.
- Candidate با ADS ناشناخته Ready نشود.

این سیاست ممکن است با `Zone.Identifier` یا برخی ابزارهای امنیتی برخورد کند. در چنین شرایطی Candidate باید Retryable یا Quarantined شود؛ حذف بی‌سروصدا مجاز نیست.

## **۳.۴. Git File Mode**

Windows ACL یا Read-only Attribute معادل Git Executable Bit نیست.

Git معمولاً File Modeهایی مانند زیر را نگهداری می‌کند:

| Git mode | معنا                   |
| -------- | ---------------------- |
| `100644` | Regular non-executable |
| `100755` | Regular executable     |
| `120000` | Symlink                |
| `160000` | Gitlink/Submodule      |

برای v1، Symlink و Gitlink رد می‌شوند.

File Mode باید از Expected Git Tree یا Index کنترل‌شده گرفته شود، نه از NTFS ACL به‌تنهایی.

اگر Patch جدیدی نیازمند Mode `100755` باشد، باید آن Mode به‌صورت صریح در Patch Manifest تعریف و در Git Index Candidate ثبت شود.

فرض‌کردن اینکه Windows حتماً Executable Bit مورد انتظار را مثل Linux بازسازی می‌کند، صحیح نیست.

## **۳.۵. Line Ending و&#x20;**`core.autocrlf`

در Baseline فعلی:

```
* text=auto
```

Git Line Endingها را هنگام Check-in و Checkout بر اساس Attributeها و پیکربندی Git تبدیل می‌کند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://git-scm.com\&sz=32)

gitattributes Documentation+1



بنابراین بررسی Hash خام فایل در Working Tree لزوماً با Hash Git Blob برابر نیست.

قرارداد پیشنهادی:

- `core.autocrlf` به‌صورت کنترل‌شده تنظیم شود.
- `core.eol` برای Windows به‌صورت صریح تعیین شود.
- Global/System Git Config هنگام Build کنترل شود.
- Content Filterهای خارجی پیش‌فرض رد شوند.
- فقط Line Ending conversionهای استاندارد و شناخته‌شده پذیرفته شوند.
- Hash مورد انتظار در Git Blob domain تعریف شود.
- Working Tree bytes جداگانه بررسی شوند.
- هر تبدیلی که Git هنگام Stage کردن حذف یا تغییر می‌دهد، باید قبل از Handoff قابل تشخیص باشد.

### **Git Hooks و Clean/Smudge Filters**

برای ساخت Candidate:

- Template Directory کنترل‌شده باشد.
- Hookهای محیط کاربر به‌صورت خودکار اجرا نشوند.
- `core.hooksPath` در عملیات داخلی به مسیر کنترل‌شده اشاره کند.
- هر Custom Filter تعریف‌شده در `.gitattributes` شناسایی شود.
- Filter ناشناخته یا اجرایی رد شود.
- `GIT_DIR`، `GIT_WORK_TREE`، `GIT_INDEX_FILE`، `GIT_OBJECT_DIRECTORY` و سایر متغیرهای محیطی حساس پاک‌سازی شوند.

این سیاست به معنی غیرفعال‌کردن دائمی Hookهای Owner در زمان Commit نیست. کنترل محدود به عملیات Build و Verification است؛ پس از Handoff، Repository باید بتواند از ابزارهای عادی Owner استفاده کند.

## **۳.۶. Git Index در برابر Working Tree Bytes**

Complete-Tree Verification باید سه سطح را جدا بررسی کند:

1. Baseline Commit Tree
2. Candidate Index
3. Candidate Working Tree

معیار پذیرش:

- HEAD دقیقاً روی Source Commit باشد.
- Index با حالت مورد انتظار Candidate سازگار باشد.
- Working Tree فقط تغییرات تعریف‌شده در Patch Manifest را داشته باشد.
- تمام Added/Modified/Deleted paths بررسی شوند.
- هیچ فایل اضافهٔ غیرمنتظره وجود نداشته باشد.
- فایل‌های ignored یا generated غیرمنتظره باقی نمانده باشند.
- Git mode و Blob identity مطابق انتظار باشند.

برای اثبات خروجی کامل می‌توان از یک Temporary Index مستقل برای محاسبهٔ Expected Tree استفاده کرد، بدون اینکه Index اصلی Candidate بی‌دلیل تغییر کند.

# **۴. Activation: Rename، Durability و Handoff سه مفهوم جدا**

این موضوع باید در قرارداد نهایی کاملاً تفکیک شود.

## **۴.۱. Namespace Atomicity**

Atomic Rename به این معنی است که تغییر نام در Namespace به شکل یک Operation انجام می‌شود؛ نه اینکه محتویات چند فایل با هم به‌صورت یک تراکنش اتمیک تغییر کنند.

بنابراین:

```
.staging/<id>
      |
      | atomic directory rename
      v
.ready/<id>
```

Candidate باید از ابتدا و تا انتها روی یک Filesystem/Volume قرار داشته باشد.

هیچ Copy/Delete fallback مجاز نیست.

## **۴.۲. Durability**

Atomicity با Durability متفاوت است.

برای Linux:

- File contentها و metadataهای لازم synchronize شوند.
- Directory entryهای staging پایدار شوند.
- Directory Rename انجام شود.
- Parent Directoryهای مبدأ و مقصد fsync شوند.
- از `renameat2(..., RENAME_NOREPLACE)` استفاده شود.
- عملیات نسبت به Directory Descriptor و مسیر محدودشده انجام شود.

در Linux، `openat2()` با Resolution constraints و `renameat2()` با `RENAME_NOREPLACE` امکانات مناسبی برای محدودکردن Namespace و جلوگیری از جایگزینی مقصد فراهم می‌کنند.

برای سیستم‌هایی که این امکانات یا semantics لازم را ندارند، باید fail closed عمل شود.

برای Windows:

- File Handle و Directory Handle معتبر باز شوند.
- Parent Directoryها Reparse Point نباشند.
- از Rename-by-handle استفاده شود.
- مقصد با Replace-Existing خاموش باشد.
- `RootDirectory` به Handle مقصد اشاره کند.
- File/Directory ID پیش و پس از Rename بررسی شود.
- Handleهای حساس تا پایان عملیات باز بمانند.

`SetFileInformationByHandle` و `FILE_RENAME_INFO` امکان Rename نسبت به Directory Handle و رد مقصد موجود را فراهم می‌کنند.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://learn.microsoft.com\&sz=32)

Microsoft Learn+1



**محدودیت:** تضمین Power-Loss Durability در Windows و برای تمام Filesystemها از این طراحی به‌تنهایی نتیجه نمی‌شود. برای v1 باید NTFS محلی هدف باشد و Durability واقعی با Crash/Power-loss qualification مستقل سنجیده شود.

## **۴.۳. Ownership Transfer**

در Patch Candidate، نقطهٔ Handoff:

Successful no-replace Directory Rename

است.

نه ثبت Journal بعد از آن.

چرا؟

چون ممکن است Process دقیقاً پس از Rename و پیش از ثبت `OWNER_OWNED` متوقف شود.

در این لحظه Candidate در مسیر نهایی قرار گرفته و ممکن است Owner یا GitHub Desktop به آن دسترسی پیدا کرده باشد.

بنابراین Rename موفق، مرز انتقال مسئولیت است؛ Journal پس از آن فقط نتیجه را ثبت می‌کند.

### **قرارداد دقیق Recovery پس از Crash**

| Source | Destination | Evidence                          | تصمیم                                                 |
| ------ | ----------- | --------------------------------- | ----------------------------------------------------- |
| موجود  | غایب        | Source identity معتبر             | Handoff انجام نشده؛ قابل ادامه                        |
| غایب   | موجود       | Destination identity و token دقیق | Handoff انجام شده؛ Owner-owned                        |
| موجود  | موجود       | Destination هویت ناشناخته         | Conflict؛ هیچ حذف خودکاری                             |
| موجود  | موجود       | هر دو دارای ID متفاوت             | Quarantine؛ هیچ‌کدام حذف نشوند                        |
| غایب   | غایب        | اطلاعات Journal موجود             | وضعیت نامعلوم؛ بازیابی حدسی ممنوع                     |
| غایب   | موجود       | Destination identity نامطابق      | مسیر ممکن است به دادهٔ دیگری تعلق داشته باشد؛ عدم لمس |

در صورت موفقیت Rename ولی شکست Journal update، اجرای مجدد باید Final Directory را با شناسه و Ownership Marker تطبیق دهد.

اگر مطابقت دقیق برقرار باشد، وضعیت به `OWNER_OWNED` ارتقا می‌یابد.

اگر مطابقت قطعی نباشد، `HANDOFF_UNKNOWN` ثبت می‌شود و هیچ عملیات مخربی مجاز نیست.

### **بعد از Handoff**

قانون قطعی:

**Bridge هیچ‌گاه به‌صورت خودکار داخل&#x20;**`ready/<id>`**&#x20;عملیات حذف، Replace، Rollback، Reset یا Cleanup انجام نمی‌دهد.**

این ممنوعیت حتی اگر:

- فایل‌ها تغییر کرده باشند؛
- Candidate Commit جدید داشته باشد؛
- Branch تغییر کرده باشد؛
- Candidate ناقص یا ناسازگار به نظر برسد؛
- Owner آن را حذف کرده باشد.

Bridge می‌تواند وضعیت را گزارش کند؛ نمی‌تواند Repository Owner-owned را خودکار تعمیر یا بازسازی کند.

اگر Owner Candidate را حذف کند، Bridge فقط وضعیت `OWNER_REMOVED` را گزارش می‌کند. اگر مسیر دوباره با Directory دیگری ساخته شود، آن Directory به دلیل Identity mismatch متعلق به Candidate قبلی فرض نمی‌شود.

# **۵. State Machine نهایی Patch Candidate**

\#chatgpt-mermaid-\_r_3a1\_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:14px;fill:rgb(237, 237, 237);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-\_r_3a1\_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-\_r_3a1\_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-\_r_3a1\_ .error-icon{fill:rgb(48, 48, 48);}#chatgpt-mermaid-\_r_3a1\_ .error-text{fill:rgb(237, 237, 237);stroke:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3a1\_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-\_r_3a1\_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-\_r_3a1\_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-\_r_3a1\_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-\_r_3a1\_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-\_r_3a1\_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-\_r_3a1\_ .marker{fill:rgb(175, 175, 175);stroke:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_3a1\_ .marker.cross{stroke:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_3a1\_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:14px;}#chatgpt-mermaid-\_r_3a1\_ p{margin:0;}#chatgpt-mermaid-\_r_3a1\_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3a1\_ .cluster-label text{fill:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3a1\_ .cluster-label span{color:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3a1\_ .cluster-label span p{background-color:transparent;}#chatgpt-mermaid-\_r_3a1\_ .label text,#chatgpt-mermaid-\_r_3a1\_ span{fill:rgb(237, 237, 237);color:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3a1\_ .node rect,#chatgpt-mermaid-\_r_3a1\_ .node circle,#chatgpt-mermaid-\_r_3a1\_ .node ellipse,#chatgpt-mermaid-\_r_3a1\_ .node polygon,#chatgpt-mermaid-\_r_3a1\_ .node path{fill:rgb(5, 18, 40);stroke:rgb(111, 144, 197);stroke-width:1px;}#chatgpt-mermaid-\_r_3a1\_ .rough-node .label text,#chatgpt-mermaid-\_r_3a1\_ .node .label text,#chatgpt-mermaid-\_r_3a1\_ .image-shape .label,#chatgpt-mermaid-\_r_3a1\_ .icon-shape .label{text-anchor:middle;}#chatgpt-mermaid-\_r_3a1\_ .node .katex path{fill:#000;stroke:#000;stroke-width:1px;}#chatgpt-mermaid-\_r_3a1\_ .rough-node .label,#chatgpt-mermaid-\_r_3a1\_ .node .label,#chatgpt-mermaid-\_r_3a1\_ .image-shape .label,#chatgpt-mermaid-\_r_3a1\_ .icon-shape .label{text-align:center;}#chatgpt-mermaid-\_r_3a1\_ .node.clickable{cursor:pointer;}#chatgpt-mermaid-\_r_3a1\_ .root .anchor path{fill:rgb(175, 175, 175)!important;stroke-width:0;stroke:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_3a1\_ .arrowheadPath{fill:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_3a1\_ .edgePath .path{stroke:rgb(175, 175, 175);stroke-width:1px;}#chatgpt-mermaid-\_r_3a1\_ .flowchart-link{stroke:rgb(175, 175, 175);fill:none;}#chatgpt-mermaid-\_r_3a1\_ .edgeLabel{background-color:rgb(0, 0, 0);text-align:center;}#chatgpt-mermaid-\_r_3a1\_ .edgeLabel p{background-color:rgb(0, 0, 0);}#chatgpt-mermaid-\_r_3a1\_ .edgeLabel rect{opacity:0.5;background-color:rgb(0, 0, 0);fill:rgb(0, 0, 0);}#chatgpt-mermaid-\_r_3a1\_ .labelBkg{background-color:rgba(0, 0, 0, 0.5);}#chatgpt-mermaid-\_r_3a1\_ .cluster rect{fill:rgb(48, 48, 48);stroke:rgba(255, 255, 255, 0.15);stroke-width:1px;}#chatgpt-mermaid-\_r_3a1\_ .cluster text{fill:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3a1\_ .cluster span{color:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3a1\_ div.mermaidTooltip{position:absolute;text-align:center;max-width:200px;padding:2px;font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:12px;background:rgb(48, 48, 48);border:1px solid rgba(255, 255, 255, 0.15);border-radius:2px;pointer-events:none;z-index:100;}#chatgpt-mermaid-\_r_3a1\_ .flowchartTitleText{text-anchor:middle;font-size:18px;fill:rgb(237, 237, 237);}#chatgpt-mermaid-\_r_3a1\_ rect.text{fill:none;stroke-width:0;}#chatgpt-mermaid-\_r_3a1\_ .icon-shape,#chatgpt-mermaid-\_r_3a1\_ .image-shape{background-color:rgb(0, 0, 0);text-align:center;}#chatgpt-mermaid-\_r_3a1\_ .icon-shape p,#chatgpt-mermaid-\_r_3a1\_ .image-shape p{background-color:rgb(0, 0, 0);padding:2px;}#chatgpt-mermaid-\_r_3a1\_ .icon-shape .label rect,#chatgpt-mermaid-\_r_3a1\_ .image-shape .label rect{opacity:0.5;background-color:rgb(0, 0, 0);fill:rgb(0, 0, 0);}#chatgpt-mermaid-\_r_3a1\_ .label-icon{display:inline-block;height:1em;overflow:visible;vertical-align:-0.125em;}#chatgpt-mermaid-\_r_3a1\_ .node .label-icon path{fill:currentColor;stroke:revert;stroke-width:revert;}#chatgpt-mermaid-\_r_3a1\_ .node .neo-node{stroke:rgb(111, 144, 197);}#chatgpt-mermaid-\_r_3a1\_ [data-look="neo"].node rect,#chatgpt-mermaid-\_r_3a1\_ [data-look="neo"].cluster rect,#chatgpt-mermaid-\_r_3a1\_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-\_r_3a1\_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_3a1\_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-\_r_3a1\_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-\_r_3a1\_-gradient);stroke-width:1px;}#chatgpt-mermaid-\_r_3a1\_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_3a1\_ [data-look="neo"].node .neo-line path{stroke:rgb(111, 144, 197);filter:none;}#chatgpt-mermaid-\_r_3a1\_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-\_r_3a1\_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_3a1\_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-\_r_3a1\_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-\_r_3a1\_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_3a1\_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-\_r_3a1\_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-\_r_3a1\_ .node text{font-size:14px;font-weight:600;letter-spacing:normal;fill:rgb(111, 144, 197);}#chatgpt-mermaid-\_r_3a1\_ .edgeLabels text{font-size:13px;font-weight:600;letter-spacing:-0.08px;fill:rgb(111, 144, 197);}#chatgpt-mermaid-\_r_3a1\_ .node tspan[font-weight="normal"],#chatgpt-mermaid-\_r_3a1\_ .edgeLabels tspan[font-weight="normal"]{font-weight:600;}#chatgpt-mermaid-\_r_3a1\_ .edgeLabel .label rect{opacity:1;rx:13px;ry:13px;fill:rgb(0, 0, 0);stroke:rgb(111, 144, 197);stroke-width:1px;}#chatgpt-mermaid-\_r_3a1\_ .node rect,#chatgpt-mermaid-\_r_3a1\_ .node circle,#chatgpt-mermaid-\_r_3a1\_ .node ellipse,#chatgpt-mermaid-\_r_3a1\_ .node polygon,#chatgpt-mermaid-\_r_3a1\_ .node path{fill:rgb(5, 18, 40);stroke:rgba(255, 255, 255, 0.1);stroke-width:1px;}#chatgpt-mermaid-\_r_3a1\_ .node rect{rx:16px;ry:16px;}#chatgpt-mermaid-\_r_3a1\_ .mermaid-decision .label-container{fill:rgb(0, 0, 0);stroke:rgb(111, 144, 197);stroke-dasharray:2,2;}#chatgpt-mermaid-\_r_3a1\_ .edgePaths .flowchart-link{stroke:rgb(175, 175, 175);stroke-width:1px;stroke-linecap:round;stroke-linejoin:round;}#chatgpt-mermaid-\_r_3a1\_ .marker{fill:rgb(175, 175, 175);stroke:rgb(175, 175, 175);}#chatgpt-mermaid-\_r_3a1\_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}REQUESTEDSOURCE_PINNEDBUNDLE_VERIFIEDALLOCATINGCLONINGBASELINE_VERIFIEDBRANCH_READYTRANSFORMINGTRANSFORMEDVERIFYINGREADY_STAGEDQUARANTINEDHANDOFF_PENDINGOWNER_OWNEDOWNER_ACTIVEOWNER_REMOVEDPassFailNo-replace rename succeedsConflict / ambiguous

تفسیر وضعیت‌ها:

| State               | مالک Lifecycle          | Recovery                              |
| ------------------- | ----------------------- | ------------------------------------- |
| `REQUESTED`         | Bridge                  | بازسازی Intent                        |
| `SOURCE_PINNED`     | Bridge                  | ادامهٔ Bundle یا حفظ Pin              |
| `BUNDLE_VERIFIED`   | Bridge                  | استفاده از Bundle مستقل               |
| `ALLOCATING`        | Bridge                  | بررسی Slot و Identity                 |
| `CLONING`           | Bridge                  | حفظ یا ساخت مجدد Clone                |
| `BASELINE_VERIFIED` | Bridge                  | ادامهٔ Branch allocation              |
| `BRANCH_READY`      | Bridge                  | revalidation Branch و HEAD            |
| `TRANSFORMING`      | Bridge                  | Candidate ناقص؛ Rebuild یا Quarantine |
| `TRANSFORMED`       | Bridge                  | شروع Verification از ابتدا            |
| `VERIFYING`         | Bridge                  | اجرای مجدد Verification               |
| `READY_STAGED`      | Bridge                  | revalidate قبل از Handoff             |
| `HANDOFF_PENDING`   | Bridge تا موفقیت Rename | تشخیص Source/Destination              |
| `OWNER_OWNED`       | Owner                   | عدم Mutation توسط Bridge              |
| `OWNER_ACTIVE`      | Owner                   | عدم Mutation توسط Bridge              |
| `OWNER_REMOVED`     | Owner                   | گزارش غیبت                            |
| `QUARANTINED`       | بدون Owner قطعی         | حفظ Artifactها و عدم Cleanup          |

`READY_STAGED` به معنی مالکیت Owner نیست.

`OWNER_OWNED` از لحظهٔ موفقیت Activation Rename آغاز می‌شود.

# **۶. Mission Candidate: تفاوت READY و OWNER_OWNED**

این قسمت به‌هیچ‌وجه نباید باعث تغییر Lifecycle فعلی Mission Candidate شود.

اما یک واقعیت مهم باید پذیرفته شود:

**یک Linked Worktree از زمان ثبت در Git ممکن است برای GitHub Desktop و Git Processهای دیگر قابل کشف باشد.**

بنابراین Bridge نمی‌تواند ادعا کند Mission Candidate تا `READY_FOR_OWNER_REVIEW` از سایر Processها مخفی یا خصوصی است.

## **قرارداد اصلاحی پیشنهادی**

| State                    | معنا                                                                             |
| ------------------------ | -------------------------------------------------------------------------------- |
| `CREATING`               | Bridge در حال ساخت Candidate است                                                 |
| `REGISTERED`             | Branch یا Worktree registration ایجاد شده؛ Candidate بالقوه Owner-accessible است |
| `CREATED`                | اعتبارسنجی Candidate موفق شده                                                    |
| `APPLYING`               | Bridge مجاز به اعمال Mission است                                                 |
| `READY_FOR_OWNER_REVIEW` | Mission با موفقیت اعمال شده و Source اصلی بررسی شده است                          |
| `OWNER_OWNED`            | Owner صریحاً Candidate را تحویل گرفته است                                        |
| `REVIEW_REQUIRED`        | وضعیت مبهم؛ Candidate باید حفظ شود                                               |
| `CLEANUP_PENDING`        | فقط وضعیت‌های قبل از Owner exposure که Cleanup آن‌ها همچنان امن است              |

### **چه رویدادی Handoff را ایجاد می‌کند؟**

برای Mission Candidate:

- `READY_FOR_OWNER_REVIEW` یعنی Bridge کار خود را با موفقیت انجام داده؛ هنوز الزاماً Owner صریحاً آن را تحویل نگرفته است.
- رویداد `Open Candidate in GitHub Desktop / Take Ownership`، یک Handoff صریح محسوب می‌شود.
- Bridge ابتدا وضعیت `OWNER_OWNED` را به‌صورت پایدار ثبت می‌کند و سپس Desktop را باز می‌کند.

اما یک محدودیت مهم وجود دارد:

چون Worktree ممکن است پیش‌تر در GitHub Desktop قابل کشف شده باشد، Bridge باید از لحظهٔ `REGISTERED` هرگونه Automatic Discard یا Cleanup مخرب را ممنوع کند.

پس دو مرز داریم:

1. `REGISTERED`: پایان مجوز حذف خودکار.
2. `OWNER_OWNED`: پایان کامل مجوز Mutation توسط Bridge.

این تمایز هم از تغییرات ناخواستهٔ Owner جلوگیری می‌کند و هم وضعیت READY را از مالکیت واقعی جدا نگه می‌دارد.

### **Guard برای&#x20;**`discard_candidate()`

تابع موجود باید فقط در این شرایط اجازهٔ حذف داشته باشد:

- عملیات صریحاً توسط Owner درخواست شده باشد؛ یا
- Candidate هنوز هیچ Branch/Worktree Registration قابل‌مشاهده‌ای ایجاد نکرده باشد و تمام Artifactها با هویت عملیات قابل اثبات باشند.

پس از `REGISTERED`:

- Recovery خودکار حق حذف Worktree ندارد.
- Branch deletion خودکار ممنوع است.
- Candidate خراب به `REVIEW_REQUIRED` یا `QUARANTINED` می‌رود.
- حذف صریح توسط Owner یک عملیات مستقل خواهد بود.

این تغییر صرفاً یک Ownership Guard و Recovery Policy است؛ نه بازطراحی Mission Candidate.

# **۷. معیارهای پذیرش Linux و Windows**

این موارد باید مستقل ارزیابی شوند.

## **Linux**

| ID  | شرط پذیرش                                                          |
| --- | ------------------------------------------------------------------ |
| L01 | Source Pin دقیق و Bundle self-contained                            |
| L02 | Branch switch بعد از Snapshot روی Candidate اثر نگذارد             |
| L03 | GC مبدأ پس از Bundle verified، Objectهای Candidate را از بین نبرد  |
| L04 | Working Tree و Index کثیف، Capture را متوقف کند                    |
| L05 | Git common-dir و Object Database مستقل                             |
| L06 | هیچ `alternates` یا hardlink وابسته وجود نداشته باشد               |
| L07 | Branch Candidate خودکار و روی Commit دقیق ساخته شود                |
| L08 | Hookها و Custom Filterهای ناشناخته رد شوند                         |
| L09 | Complete-Tree Attestation تمام Pathها، Blobها و Modeها را پوشش دهد |
| L10 | Rename با `RENAME_NOREPLACE` و Directory Descriptor                |
| L11 | Destination موجود هیچ‌گاه جایگزین نشود                             |
| L12 | Crash بعد از Rename به OWNER_OWNED بازیابی شود                     |
| L13 | پس از Handoff هیچ Cleanup خودکار رخ ندهد                           |
| L14 | Directory fsync و Process/Power-loss behavior آزمایش شود           |

## **Windows**

| ID  | شرط پذیرش                                                    |
| --- | ------------------------------------------------------------ |
| W01 | Target Volume از نوع NTFS محلی باشد                          |
| W02 | Case-insensitive path collision شناسایی شود                  |
| W03 | Reserved names و trailing dot/space رد شوند                  |
| W04 | ADSهای ناشناخته شناسایی و رد شوند                            |
| W05 | Symlink، Junction و Reparse Point رد یا صریحاً پشتیبانی شوند |
| W06 | Rename بر پایهٔ Handle و بدون Replace-Existing انجام شود     |
| W07 | Parent Directory Handle تا پایان عملیات کنترل شود            |
| W08 | Git mode و Working Tree conversion مطابق Expected Tree باشد  |
| W09 | `core.autocrlf` و `.gitattributes` قابل پیش‌بینی باشند       |
| W10 | Git Hooks و External Filters کنترل شوند                      |
| W11 | Lock و Sharing Violationها Retryable باشند                   |
| W12 | Handoff پس از Crash در Windows قابل تشخیص باشد               |
| W13 | Candidate با GitHub Desktop واقعی باز شود                    |
| W14 | Local Commit توسط Owner بدون Push خودکار انجام شود           |

برای Windows، پشتیبانی از ReFS، SMB، OneDrive-mounted paths یا Filesystemهای غیرNTFS را تا زمان Qualification جداگانه اعلام نمی‌کنیم.

# **۸. مواردی که واقعاً هنوز باید آزمایش شوند**

این‌ها اکنون تصمیم معماری دارند، اما هیچ‌کدام صرفاً با تصمیم‌گیری اثبات نمی‌شوند.

| موضوع                   | شواهد لازم                                          |
| ----------------------- | --------------------------------------------------- |
| Source Pin و Bundle     | اجرای واقعی با تغییر Branch و Git GC                |
| Bundle independence     | بررسی Object Database مستقل و حذف مبدأ آزمایشی      |
| Dirty source detection  | تست تمام حالت‌های staged/unstaged/untracked/ignored |
| Remote propagation      | HTTPS، SSH، custom push URL و local path            |
| GitHub Desktop CLI      | بازکردن Repository مستقل روی Windows                |
| Branch creation         | بدون upstream و بدون Commit                         |
| Complete-tree           | Path collisions و unexpected files                  |
| Line endings            | LF/CRLF با `.gitattributes` واقعی                   |
| Filter handling         | Custom clean/smudge و hooks                         |
| ADS                     | Named Stream و Zone.Identifier                      |
| Junction                | Nested و parent junction                            |
| Handoff rename          | Crash در هر مرز                                     |
| Power Loss              | NTFS و Linux filesystemهای پشتیبانی‌شده             |
| Owner deletion          | حذف Candidate و جلوگیری از Recreate                 |
| Mission Ownership Guard | جلوگیری از discard بعد از Registration              |
| Post-handoff mutation   | ویرایش فوری و Commit Owner                          |

برای Baseline فعلی، `.gitattributes` ساده است و `.gitmodules` پیدا نشد؛ اما Source Branchهای دیگری که قرار است با قرارداد «شروع از هر Branch» کار کنند، باید جداگانه بررسی شوند.

به‌خصوص پشتیبانی از Git LFS، Submodule و Filterهای سفارشی در نسخهٔ اول نباید فرض گرفته شود.

**پیشنهاد من برای v1:**

- Submodule: رد.
- Git LFS pointer: رد تا زمانی که LFS object materialization پیاده‌سازی و آزمایش شود.
- Custom clean/smudge filter: رد.
- Standard text/eol conversion: پشتیبانی.
- Executable mode: فقط از طریق Git metadata و Expected Manifest.
- Symlink و Reparse Point: در Windows رد.

# **۹. تصمیم‌های باقی‌ماندهٔ Owner**

از نظر معماری، چهارچوب تصمیم‌ها بسته شده است. فقط یک موضوع محصولی نیازمند تعیین تکلیف نهایی است:

**وقتی Source Repository دارای Origin معتبر نیست یا فقط Remote محلی دارد، آیا Patch Candidate بدون Remote ساخته و تحویل داده شود؟**

پیشنهاد من: بله.

Candidate همچنان:

- Repository مستقل دارد؛
- Branch خودکار دارد؛
- قابل Review است؛
- Commit محلی می‌پذیرد.

فقط Publish تا زمانی که Owner Remote مناسب را تعیین کند امکان‌پذیر نیست.

این انتخاب از ساختن Remote اشتباه یا Push به مقصد ناخواسته جلوگیری می‌کند.

تصمیم دوم، اگرچه بیشتر UX است تا معماری، این است که بعد از موفقیت Handoff، Bridge به‌صورت خودکار `github <path>` را اجرا کند. پیشنهاد من اجرای خودکار آن در صورت در دسترس بودن CLI و نمایش مسیر در صورت نبود CLI است؛ بدون نیاز به Branch creation یا Branch switching دستی.

# **۱۰. Design Complete در برابر Implementation Complete**

این دو وضعیت باید در گزارش پروژه مستقل بمانند.

**Design Complete**

قابل اعلام

قرارداد Source Pin، Dirty Source، Standalone Repository، Remote، Branch، Complete-Tree Verification، Activation، Ownership و دو Lifecycle Mission/Patch تعریف شده‌اند.

**Implementation Complete**

هنوز محقق نشده

کد، State Machine، Platform Adapter، Journal، Handoff، UI، Integration و آزمون‌های واقعی هنوز باید پیاده‌سازی و Qualification شوند.

## **جمع‌بندی تصمیم معماری نهایی**

| بخش                     | تصمیم نهایی                               |
| ----------------------- | ----------------------------------------- |
| Mission Candidate       | Linked Worktree موجود                     |
| Main/Master Mission     | Candidate خودکار                          |
| Ordinary Branch Mission | Direct Apply موجود                        |
| Mission Protocol        | Protocol 3 بدون تغییر                     |
| Patch Source            | Commit و Tree دقیق                        |
| Source durability       | Temporary ref pin + self-contained Bundle |
| Dirty Source            | توقف امن                                  |
| Patch Repository        | Standalone و مستقل                        |
| Patch Branch            | خودکار، local-only و بدون upstream        |
| Remote                  | Origin معتبر و غیرمحلی؛ بدون حدس          |
| Transformation          | فقط در Staging Repository                 |
| Verification            | Complete-Tree + Git Metadata              |
| Activation              | No-replace directory rename               |
| Handoff                 | موفقیت Rename                             |
| Post-handoff            | عدم Rollback و Cleanup خودکار             |
| Publication             | فقط توسط Owner                            |

**حکم نهایی من: جهت Hybrid برای ادامهٔ طراحی بسته شده و از نظر معماری انتخاب مناسبی است.**

مهم‌ترین اصلاح نسبت به مدل‌های قبلی این است که Source Bundle، Baseline را از عمر Branch و Repository اصلی مستقل می‌کند؛ و Standalone Patch Repository، Git common metadata را از Mission Candidate جدا نگه می‌دارد.

در عین حال، Path containment، Durability، Windows Rename و رفتار پس از Handoff همچنان نیازمند مکانیزم و آزمون واقعی هستند. این‌ها را صرفاً با عنوان Standalone یا Atomic حل‌شده اعلام نمی‌کنیم.

در این مرحله هیچ کدی تولید یا تغییر نکرده، هیچ Repository یا Branch یا Worktree ساخته نشده و هیچ Engineering Mission صادر نشده است.

**نتیجه: Design Closure انجام شده؛ Implementation هنوز آغاز نشده است.**