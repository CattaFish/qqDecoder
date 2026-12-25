# qqDecoder

主人好喵！欢迎来到 qqDecoder~ 这是一个挂在 GitHub Actions 上的腾讯 QQ 自动监控小工具，用来盯各渠道的新版本、抓客户端识别码（SubID）、顺手把官方 Android 包反编译出来做 DEX 差异对比并发布到 Releases 喵！

- GitHub 仓库：[CattaFish/qqDecoder](https://github.com/CattaFish/qqDecoder)
- 更新消息来源：[@qq_updatelog](https://t.me/s/qq_updatelog)

---

## 项目简介

qqDecoder 会定时去扫 Telegram 更新频道和各大应用市场，发现新包（或者版本号没变但悄悄换了包）就自动下载拆解、提取 SubID 更新进 `data/` 里的 JSON 字典；如果碰到官方 Android 新包，还会自动唤起反编译工作流，用 Twinflame 做语义 Diff、用 JADX 出 Java 源码，最后统一挂到 GitHub Releases。

---

## 怎么工作

- **多渠道轮询**：每天定时去查 TG 频道和 11 个应用商店/分发渠道。判断更新不光看版本号，还会比对下载直链——版本变大要抓，版本号没变但直链变了（静默换包）也抓，比本地最高记录还旧的直接跳过，省得遇到商店撤包回滚重复下载。
- **下载与拆解**：按目标域名自动配上合适的 `Referer`、Android 下载器 UA 和 `-4`（强制走 IPv4），绕开常见防盗链和坏 IPv6 节点。支持 `.apk`、`.ipa`、`.exe`、`.dmg`、`.deb`、`.rpm`、`.AppImage`，下回来按格式解包提取 SubID：
  - Android：调 `aapt` 读 `AndroidManifest.xml`，拿手机端（`AppSetting_params`）和平板端（`AppSetting_params_pad`）的 9 位 SubID 与构建号。
  - iOS：读 `Info.plist`，再扫脱壳 Mach-O 二进制抓成对的 SubID。
  - 桌面端（Windows / macOS / Linux）：翻里面的 `major.node`（或其他 `.node`）找 `QQAppId/` 或 `537` 开头的 9 位号。
- **数据写入与编译**：提取成功后以原子写入的方式追加到 `data/qq_subid_map.json`（同时留一份 `.bak`），再由 `scripts/subid_compiler.py` 编译成轻量字典 `data/subid.json`，方便下游（比如 QQNT-Patcher）直接读取。各渠道的水位线文件只有真正提取成功了才更新，中途挂掉下次会自动重试。
- **DEX 语义 Diff**：只给官方 Android 包跑，不用全量逐字节硬比 Smali。先把新旧 DEX 压成指纹用 Twinflame 做混淆语义对齐（产出的 `dex_fingerprint.tfr` 会顺手上传到 Release，下一轮直接复用，省掉重复构建指纹的时间），再按 `report.json` 只把真正改动的类交给 Baksmali（关闭调试信息与 accessor 注释，按 64 KB 动态分批）生成精简的 `diff_output.zip`。像 `jen/jd.smali` 这类短路径混淆类都会保留，只排掉 `androidx`/`kotlin`/`okhttp` 等标准三方库和合成类；同时出现在新增和删除列表里的非短混淆同名类（通常是大改跌破阈值或兄弟类抢位），会自动捞回 `modified/` 并加上 `RECOVERED_` 前缀。
- **JADX 反编译与算力调度**：GitHub Actions 机器盘大小不固定，跑之前会先清掉用不到的预装工具、挑剩余空间最大的分区，留出 16 GB 安全垫后再动态开最高 64 GB 的 Swap，并把 JADX 堆内存最高拉到 60 GB，尽量不让大包 OOM。JDK 目前用 `setup-java@v5` + `microsoft` 发行版。

---

## 支持渠道

### 官方渠道
- **Telegram [@qq_updatelog](https://t.me/s/qq_updatelog)**：覆盖 Android / Windows / macOS / Linux，正式版和 `#Beta` 分开记水位线；解析时会自动过滤空文本/零宽字符的幽灵残留链接，有多个候选链接时按“版本号是否匹配正文 / 是否标了官网 / 是否为 `.deb`”择优。

### 厂商应用市场
- **小米**：APM 私有协议签名与下载调度。
- **OPPO / 一加 / realme**：双 Salt 动态签名并穿透 302 换取真实 CDN 直链。
- **vivo**：`port/package` 结构化接口。
- **华为**：HiSpace 客户端接口。
- **荣耀**：独立 HmacSHA256 签名与下载调度。
- **三星**：Galaxy Store 国区 ODC XML 协议，自动把易出问题的域名洗成 `imtt.dd.qq.com`。

### 第三方分发与 iOS
- **腾讯应用宝**：微下载页面解析直链。
- **豌豆荚（PP 助手）**：详情页解析普通下载链接。
- **应用汇**：客户端原生移动 API。
- **百度手机助手**：因为百度详情页 `docid` 会随版本变，所以会先搜 `mobile.baidu.com/search?w=QQ` 动态定位最新 `docid`，再抓详情页校验包名。
- **苹果 App Store**：查 iTunes API 拿版本号，再通过 ARMConverter 申请脱壳 IPA 直链（需要配置 `ARMCONVERTER_SESSION`）。

---

## 产物说明

每次 `decompile.yml` 跑完发到 GitHub Releases（Beta 版统一用 `v<版本号>-Beta` 并标为 Pre-release），附件一般包含这些：

- `java_output.zip`：JADX 反编译出来的 Java 源码包。
- `dex_archive.zip`：这版 APK 里提取出来的全部 `classes*.dex`。
- `dex_fingerprint.tfr`：Twinflame 预编译的二进制指纹，下个版本对比时直接复用。
- `diff_output.zip`：精简后的差异包，里面有：
  - `modified/`：语义修改类的单文件 `.diff`（改名对齐的带 `RENAMED_` 前缀，从删/增交集捞回的非短混淆同名类带 `RECOVERED_` 前缀）。
  - `modified_all_index.tsv`：全部修改类的索引（含 `magnitude`、`match_distance`、`anchored`、`confidence`、`source`）。
  - `renamed_modified.tsv`：改名且有逻辑修改的新旧类名对照表。
  - `removed_classes.txt` / `added_classes.txt`：纯移除和纯新增的类名清单（不再往 zip 里塞几十万份完整 smali）。
  - `same_name_collision_obfuscated.txt`：短混淆名（≤2 字符）同时出现在删/增里的碰撞清单，没强行凑对。
  - `stats.json`：本轮统计数字。
- `diff_mapping.txt`：Twinflame 基于保留 `SourceFile` 属性生成的反混淆映射。
- `report.json`：Twinflame 输出的完整 schema v3 报告。

---

## 怎么部署

### 1. 打开工作流写入权限
工作流需要自动往仓库提交 `data/` 更新、发 Release 以及唤起后续任务：
1. 打开仓库 **Settings** -> **Actions** -> **General**。
2. 拉到底部 **Workflow permissions**，选 **Read and write permissions**。
3. 勾选 **Allow GitHub Actions to create and approve pull requests**，点 **Save**。

### 2. 配置 Secrets（按需，不配只影响对应功能）
在 **Settings** -> **Secrets and variables** -> **Actions** 里添加：
- `TDL_SESSION_BASE64`：Telegram `tdl` 登录会话的 base64，跑历史回溯或拉 TG 备份链接时用。
- `ARMCONVERTER_SESSION`：ARMConverter 的 `session` Cookie，不配（或过期报 `401`）只会跳过 App Store 渠道，不影响其他市场。
- `SCRAPER_API_KEY`：百度手机助手直连被拦时的代理兜底，平时直连正常的话不用配。

---

## 常用工作流

- **`daily_qq_monitor.yml`（Daily QQ Monitor & SubID Sync）**：每天北京时间早上 8:00（UTC 0:00）自动跑一轮，扫完 TG 和 11 个渠道后把 `data/` 推回 `main`（遇到并发冲突会自动切到最新 `origin/main` 重跑增量合入，避免把 JSON 合并坏）。检测到官方 Android 新包就自动触发 `decompile.yml`。
- **`decompile.yml`（Auto Decompile & Twinflame DEX Diff QQ APK）**：反编译与 Twinflame DEX Diff 主流程，带 `concurrency` 锁防止并发打架。手动触发常用参数：
  - `apk_url` / `version_short` / `is_beta`：留空会自动扫频道；如果队列里有多个未处理版本，发完这一版会自动接力触发下一轮。
  - `decompile_all`：是否把整个 APK 的 DEX 全量反编译成 Java 源码。
  - `max_smali_diff`：最多给多少个语义修改类生成 Smali Diff（默认 `20000`，当个保险丝防超大版本跑爆，超出时完整列表仍会写进 `modified_all_index.tsv`）。
- **`test-extract-appid.yml`**：手动丢一个安装包直链（`.apk/.exe/.dmg/.deb/.rpm/.AppImage`）进去，快速提取 SubID 并入库。
- **`crawl_all_2025.yml`**：按起始日期回溯扫 TG 历史消息补库，快到运行时限会写 `data/.has_more` 并自动唤起下一次接力。
- **`test_download_ipa.yml` / `test-apkhound-diff.yml`**：用来单独测试脱壳 IPA 下载和 APKHound 混淆 Diff 的实验工作流。

另外本地想检查数据库有没有格式错配或断崖倒退，直接在根目录跑：
```bash
python check_database.py
```

---

## 项目结构

```text
qqDecoder/
├── .github/workflows/
│   ├── daily_qq_monitor.yml    # 定时监控全渠道更新并联动反编译
│   ├── decompile.yml           # JADX 反编译 + Twinflame DEX Diff + 发 Release
│   ├── test-extract-appid.yml  # 手动单包提取 SubID 入库
│   ├── crawl_all_2025.yml      # 历史消息批量回溯与断点接力
│   ├── test_download_ipa.yml   # iOS 脱壳 IPA 下载与扫描测试
│   └── test-apkhound-diff.yml  # APKHound 混淆 Diff 压测（实验）
├── scripts/
│   ├── channels/               # 各渠道探测脚本
│   │   ├── __init__.py
│   │   ├── telegram.py         # TG 官方更新频道（过滤空文本幽灵链接）
│   │   ├── appstore.py         # 苹果 App Store + ARMConverter
│   │   ├── yingyongbao.py      # 腾讯应用宝
│   │   ├── wandoujia.py        # 豌豆荚（PP 助手）
│   │   ├── xiaomi.py           # 小米应用商店
│   │   ├── oppo.py             # OPPO / 一加 / realme
│   │   ├── vivo.py             # vivo 应用商店
│   │   ├── huawei.py           # 华为应用市场
│   │   ├── honor.py            # 荣耀应用市场
│   │   ├── samsung.py          # 三星应用商店
│   │   ├── appchina.py         # 应用汇
│   │   └── baidu.py            # 百度手机助手（搜索页动态定位 docid）
│   ├── daily_monitor.py        # 每日增量监控调度入口
│   ├── extractor.py            # 全平台下载、解包与 SubID 提取
│   ├── subid_compiler.py       # 编译运行时字典 data/subid.json
│   ├── build_subid_database.py # 历史全量回溯流水线
│   └── audit_database.py       # 简易数据库审计脚本
├── data/
│   ├── qq_subid_map.json       # 全量原始 SubID 记录
│   ├── subid.json              # 编译后的轻量运行时字典
│   └── *_latest_version.txt    # 各渠道版本与直链水位线
├── check_database.py           # 数据库健康度体检脚本
├── latest_version.txt          # decompile.yml 独立扫描时的最新直链记录
├── scan_files.py               # 扫描合并工程文件脚本
└── README.md
```

---

## 鸣谢

- [@qq_updatelog](https://t.me/s/qq_updatelog)：持续整理最新的 QQ 更新日志和下载直链
- [Twinflame](https://github.com/ankorio/twinflame) / [CattaFish/twinflame](https://github.com/CattaFish/twinflame)：DEX 结构语义对比引擎
- [AppMarket](https://github.com/HSSkyBoy/AppMarket)：应用市场接口与签名算法参考
- [JADX](https://github.com/skylot/jadx)：DEX 到 Java 源码反编译工具
- [Baksmali / Smali](https://github.com/baksmali/smali)：按需反编译 Smali 字节码

---

## 免责声明

本项目仅供个人学习、系统安全研究和逆向技术交流使用，请勿用于任何商业用途或侵犯第三方合法权益的场景，由此产生的后果由使用者自行承担。
