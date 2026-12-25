# -*- coding: utf-8 -*-
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR))

from extractor import (
    download_target_file,
    extract_subids_and_version,
    extract_version_from_filename,
)
from subid_compiler import compile_subid_map_to_runtime_dict

from channels import (
    get_appchina_info,
    get_appstore_info,
    get_baidu_info,
    get_honor_info,
    get_huawei_info,
    get_oppo_info,
    get_samsung_info,
    get_telegram_tasks,
    get_vivo_info,
    get_wandoujia_info,
    get_xiaomi_info,
    get_yingyongbao_info,
)

sys.stdout.reconfigure(line_buffering=True)
sys.stderr.reconfigure(line_buffering=True)

DATA_FILE = Path("data/qq_subid_map.json")
BAK_FILE = Path("data/qq_subid_map.json.bak")
TEMP_DL = Path("temp_dl")
TEMP_EXTRACT = Path("temp_extracted")

TG_PLATFORM_VER_FILES = {
    "Android": Path("data/telegram_android_latest_version.txt"),
    "Windows": Path("data/telegram_windows_latest_version.txt"),
    "macOS": Path("data/telegram_macos_latest_version.txt"),
    "Linux": Path("data/telegram_linux_latest_version.txt"),
}

MARKET_CHANNELS = [
    ("AppStore", get_appstore_info, Path("data/appstore_latest_version.txt")),
    ("豌豆荚", get_wandoujia_info, Path("data/wandoujia_latest_version.txt")),
    ("应用宝", get_yingyongbao_info, Path("data/yingyongbao_latest_version.txt")),
    ("vivo", get_vivo_info, Path("data/vivo_latest_version.txt")),
    ("华为", get_huawei_info, Path("data/huawei_latest_version.txt")),
    ("OPPO", get_oppo_info, Path("data/oppo_latest_version.txt")),
    ("小米", get_xiaomi_info, Path("data/xiaomi_latest_version.txt")),
    ("荣耀", get_honor_info, Path("data/honor_latest_version.txt")),
    ("三星", get_samsung_info, Path("data/samsung_latest_version.txt")),
    ("应用汇", get_appchina_info, Path("data/appchina_latest_version.txt")),
    ("百度", get_baidu_info, Path("data/baidu_latest_version.txt")),
]


def strip_beta_tag(ver_str: str) -> str:
    """只剥离 -Beta 后缀，保留形如 3.2.25-43095 中的短横线构建号"""
    if not ver_str:
        return ""
    return re.sub(r"[-_\s]*beta\b.*$", "", str(ver_str), flags=re.IGNORECASE).strip()


def is_official_tg_item(item: dict) -> bool:
    ch = str(item.get("channel", "")).strip()
    return ch in ("", "官方")


def get_url_fingerprint(url: str, channel: str = "") -> str:
    if not url:
        return ""
    clean = url.strip()

    if "armconverter" in clean or channel == "AppStore":
        return clean.split("?")[0]

    if "appchina" in clean or channel == "应用汇":
        clean = re.sub(r"/\d{10,}/package_(\d+)\.\d+", r"/package_\1", clean)
        clean = re.sub(r"/\d{10,}/", "/", clean)
        return clean.split("?")[0]

    if "gdown.baidu.com" in clean or channel == "百度":
        return clean.split("?")[0]

    if "heytap" in clean or "oppo" in clean or channel == "OPPO":
        return clean.split("?")[0]

    return clean.split("?")[0]


def is_url_processed_for_version(
    fp: str,
    cur_ver: str,
    is_cur_beta: bool,
    processed_fp_versions: dict,
    processed_url_fps: set,
) -> bool:
    """仅当库中该链接已记录过 >= 当前版本的实体时才视为已入库；防止 vivo 等固定跳转链接把新版本直接跳过"""
    if fp not in processed_url_fps:
        return False
    rec_entries = processed_fp_versions.get(fp)
    if not rec_entries:
        return True

    p_cur = [int(x) for x in re.findall(r"\d+", strip_beta_tag(cur_ver))]
    if not p_cur:
        return True

    for rv, rv_is_beta in rec_entries:
        p_rv = [int(x) for x in re.findall(r"\d+", rv)]
        if not p_rv:
            continue
        if len(p_cur) >= 4:
            if len(p_rv) >= 4:
                if p_rv > p_cur or (p_rv == p_cur and (not rv_is_beta or is_cur_beta)):
                    return True
            elif p_rv[:3] > p_cur[:3]:
                return True
        else:
            k = min(len(p_cur), 3)
            if p_rv[:k] > p_cur[:k]:
                return True
            if p_rv[:k] == p_cur[:k] and (not rv_is_beta or is_cur_beta):
                return True
    return False


def is_newer_version(new_ver: str, old_ver: str, is_new_beta: bool = False, is_old_beta: bool = None) -> bool:
    if not old_ver:
        return True
    if not new_ver:
        return False

    if is_old_beta is None:
        is_old_beta = bool(re.search(r"beta", old_ver, re.IGNORECASE))
    is_new_b = bool(is_new_beta or re.search(r"beta", new_ver, re.IGNORECASE))

    v1_clean = strip_beta_tag(new_ver)
    v2_clean = strip_beta_tag(old_ver)
    p1 = [int(x) for x in re.findall(r"\d+", v1_clean)]
    p2 = [int(x) for x in re.findall(r"\d+", v2_clean)]

    if p1 == p2:
        return bool(is_old_beta and not is_new_b)

    for a, b in zip(p1, p2):
        if a > b:
            return True
        if a < b:
            return False

    if len(p1) >= 3 and len(p2) >= 3 and p1[:3] == p2[:3]:
        if is_old_beta and not is_new_b:
            return True

    return len(p1) > len(p2)


def sanitize_and_deduplicate_map(raw_map: dict) -> tuple[dict, int]:
    cleaned_map = {}
    purged_count = 0
    for s_id, val in raw_map.items():
        items = val if isinstance(val, list) else [val]
        unique_entities = {}
        for item in items:
            v = item.get("version", "").strip()
            p = item.get("platform", "").strip()
            a = item.get("arch", "").strip()
            c = item.get("channel", "").strip()
            url = item.get("source_url", "").strip()

            if "is_beta" not in item:
                item["is_beta"] = bool(
                    "-beta" in v.lower()
                    or "beta" in v.lower()
                )

            key = (p, a, c, v)
            if key not in unique_entities:
                unique_entities[key] = item
            else:
                purged_count += 1
                old_item = unique_entities[key]
                old_url = old_item.get("source_url", "")
                if "t.me/" in old_url and "t.me/" not in url:
                    unique_entities[key] = item
        cleaned_map[s_id] = list(unique_entities.values())
    return cleaned_map, purged_count


def save_database_and_runtime(subid_map: dict):
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp_file = DATA_FILE.with_suffix(".tmp")
    temp_file.write_text(json.dumps(subid_map, indent=2, ensure_ascii=False), encoding="utf-8")
    if DATA_FILE.exists():
        shutil.copy2(DATA_FILE, BAK_FILE)
    temp_file.replace(DATA_FILE)

    try:
        compiled_data = compile_subid_map_to_runtime_dict(subid_map)
        runtime_file = DATA_FILE.parent / "subid.json"
        temp_rt = runtime_file.with_suffix(".tmp")
        temp_rt.write_text(json.dumps(compiled_data, indent=2, ensure_ascii=False), encoding="utf-8")
        temp_rt.replace(runtime_file)
        print(f"[运行时同步] 已派生编译 data/subid.json (收录 {len(compiled_data)} 条)")
    except Exception as e:
        print(f"[警告] 编译运行时字典异常: {e}")


def get_platform_watermarks(plat: str, subid_map: dict) -> tuple[str, str, str, str, Path]:
    """
    返回 TG 官方频道双轨水位线：
    (overall_ver, overall_url, stable_ver, stable_url, v_file)
    """
    v_file = TG_PLATFORM_VER_FILES.get(plat, Path(f"data/{plat.lower()}_latest_version.txt"))
    rec_ver, rec_url = "", ""

    if v_file.exists():
        lines = [l.strip() for l in v_file.read_text(encoding="utf-8").splitlines() if l.strip()]
        if len(lines) >= 1:
            rec_ver = lines[0]
        if len(lines) >= 2:
            rec_url = lines[1]

    db_highest_ver = ""
    stable_ver, stable_url = "", ""

    if subid_map:
        for val in subid_map.values():
            for item in (val if isinstance(val, list) else [val]):
                if item.get("platform") == plat and is_official_tg_item(item) and item.get("version"):
                    raw_v = str(item.get("version", "")).strip()
                    is_b = bool(item.get("is_beta") or re.search(r"beta", raw_v, re.IGNORECASE))
                    pure_v = strip_beta_tag(raw_v)
                    cand_v = f"{pure_v}-Beta" if (is_b and not re.search(r"beta", pure_v, re.IGNORECASE)) else pure_v
                    cand_url = str(item.get("source_url", "")).strip()

                    if is_newer_version(cand_v, db_highest_ver):
                        db_highest_ver = cand_v
                    if not is_b and is_newer_version(pure_v, stable_ver, is_new_beta=False):
                        stable_ver = pure_v
                        stable_url = cand_url

    need_sync = False
    if db_highest_ver:
        if not rec_ver or is_newer_version(db_highest_ver, rec_ver):
            rec_ver = db_highest_ver
            need_sync = True
        elif (
            strip_beta_tag(db_highest_ver) == strip_beta_tag(rec_ver)
            and re.search(r"beta", db_highest_ver, re.IGNORECASE)
            and not re.search(r"beta", rec_ver, re.IGNORECASE)
            and (not stable_ver or strip_beta_tag(stable_ver) != strip_beta_tag(rec_ver))
        ):
            rec_ver = db_highest_ver
            need_sync = True

    if need_sync:
        v_file.parent.mkdir(parents=True, exist_ok=True)
        v_file.write_text(f"{rec_ver}\n{rec_url}\n", encoding="utf-8")

    if rec_ver and not re.search(r"beta", rec_ver, re.IGNORECASE):
        if is_newer_version(rec_ver, stable_ver, is_new_beta=False):
            stable_ver = rec_ver
            stable_url = rec_url

    return rec_ver, rec_url, stable_ver, stable_url, v_file


def main():
    pending_tasks = []
    versions_to_record = {}
    has_synced_watermark = False

    subid_map = {}
    purged_count = 0
    if DATA_FILE.exists():
        try:
            subid_map = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            subid_map, purged_count = sanitize_and_deduplicate_map(subid_map)
            if purged_count > 0:
                print(f"[自愈引擎] 已自动合并清理历史冗余记录: {purged_count} 条！立即持久化落盘...")
                save_database_and_runtime(subid_map)
        except Exception:
            subid_map = {}

    processed_url_fps = set()
    processed_fp_versions = {}
    official_url_fps = set()
    official_fp_versions = {}
    official_version_arches = {}

    for val in subid_map.values():
        for item in (val if isinstance(val, list) else [val]):
            u = item.get("source_url")
            p = item.get("platform")
            raw_v = str(item.get("version", "")).strip()
            v = strip_beta_tag(raw_v)
            is_b = bool(item.get("is_beta") or re.search(r"beta", raw_v, re.IGNORECASE))
            a = item.get("arch")
            ch = item.get("channel", "")
            is_tg_item = is_official_tg_item(item)

            if u:
                fp_u = get_url_fingerprint(u, ch)
                processed_url_fps.add(fp_u)
                if v:
                    processed_fp_versions.setdefault(fp_u, set()).add((v, is_b))
                if is_tg_item:
                    official_url_fps.add(fp_u)
                    if v:
                        official_fp_versions.setdefault(fp_u, set()).add((v, is_b))
            if p and v and a and is_tg_item:
                official_version_arches.setdefault((p, v), set()).add(a)

    # 1. 采集 Telegram 官方更新
    tg_tasks = get_telegram_tasks()
    seen_urls = set()

    for t in tg_tasks:
        plat = t["platform"]
        arch = t["arch"]
        cur_ver = t["version"]
        cur_url = t["url"]
        is_beta = t.get("is_beta", False)
        fp_cur = get_url_fingerprint(cur_url)

        if (
            is_url_processed_for_version(fp_cur, cur_ver, is_beta, official_fp_versions, official_url_fps)
            or cur_url in seen_urls
        ):
            print(f"[TG 监控 - {plat}] {arch} {cur_ver} (链接已在官方库中)，跳过。")
            continue

        overall_ver, overall_url, stable_ver, stable_url, tg_ver_file = get_platform_watermarks(plat, subid_map)

        if not is_beta:
            base_ver = stable_ver
            base_url = stable_url
            is_base_beta = False
        else:
            base_ver = overall_ver
            base_url = overall_url
            is_base_beta = bool(re.search(r"beta", base_ver, re.IGNORECASE))

        should_update = False
        update_reason = ""

        if not base_ver:
            should_update = True
            update_reason = "首次收录" if not is_beta else "首次收录 Beta"
        elif is_newer_version(cur_ver, base_ver, is_new_beta=is_beta, is_old_beta=is_base_beta):
            should_update = True
            update_reason = f"版本升级 ({base_ver} -> {cur_ver})"
        else:
            clean_cur = strip_beta_tag(cur_ver)
            clean_rec = strip_beta_tag(base_ver)
            p_cur = [int(x) for x in re.findall(r"\d+", clean_cur)]
            p_rec = [int(x) for x in re.findall(r"\d+", clean_rec)]

            known_arches = official_version_arches.get((plat, clean_cur), set())
            if not known_arches and len(p_cur) == 3 and len(p_rec) >= 3 and p_cur[:3] == p_rec[:3]:
                known_arches = official_version_arches.get((plat, clean_rec), set())

            fp_rec = get_url_fingerprint(base_url)

            is_arch_missing = (
                arch not in known_arches
                and not (plat == "Android" and arch == "Package" and ("Phone" in known_arches or "Pad" in known_arches))
            )

            if p_cur == p_rec and is_arch_missing:
                should_update = True
                update_reason = f"同版本新架构独立提取 ({arch})"
            elif len(p_cur) == 3 and len(p_rec) >= 3 and p_cur[:3] == p_rec[:3] and (not base_url or fp_cur != fp_rec):
                should_update = True
                update_reason = f"同主版本新直链构建 ({base_ver} -> {cur_ver})"
            elif p_cur == p_rec and base_url and fp_cur != fp_rec:
                should_update = True
                update_reason = "同版本直链变动 (静默换包)"
            else:
                print(f"[TG 监控 - {plat}] {arch} 线上版本 ({cur_ver}, Beta={is_beta}) <= 基准记录 ({base_ver})，跳过。")

        if should_update:
            print(f"[TG 监控 - {plat}] ★ 触发全量独立下载: [{update_reason}] -> {cur_url}")
            t["mark_channel_name"] = f"官方TG({plat})"
            t["mark_version_val"] = cur_ver
            t["mark_url_val"] = cur_url
            t["ver_file_path"] = tg_ver_file
            pending_tasks.append(t)
            seen_urls.add(cur_url)

    # 2. 十一大渠道应用市场比对
    for name, fetch_func, ver_file in MARKET_CHANNELS:
        recorded_ver = ""
        recorded_url = ""
        if ver_file.exists():
            lines = [l.strip() for l in ver_file.read_text(encoding="utf-8").splitlines() if l.strip()]
            if len(lines) >= 1:
                recorded_ver = lines[0]
            if len(lines) >= 2:
                recorded_url = lines[1]

        info = fetch_func()
        if not info:
            continue

        cur_ver = info["version"]
        cur_url = info["download_url"]
        target_plat = info.get("platform", "Android")
        fp_cur = get_url_fingerprint(cur_url, name)

        is_market_beta = bool(
            re.search(r"beta|内测|体验|preview|rc", cur_ver, re.IGNORECASE)
            or re.search(r"beta|内测|体验", cur_url, re.IGNORECASE)
        )

        print(f"[{name}监控] 线上版本: {cur_ver} | 本地记录版本: {recorded_ver or '无'} | Beta: {is_market_beta}")

        if is_url_processed_for_version(fp_cur, cur_ver, is_market_beta, processed_fp_versions, processed_url_fps):
            if not recorded_ver or is_newer_version(cur_ver, recorded_ver, is_new_beta=is_market_beta):
                ver_file.parent.mkdir(parents=True, exist_ok=True)
                ver_file.write_text(f"{cur_ver.strip()}\n{cur_url.strip()}\n", encoding="utf-8")
                has_synced_watermark = True
                print(f"[{name}监控] 安装包链接已在库中，已同步更新本地记录: {recorded_ver or '无'} -> {cur_ver}")
            else:
                print(f"[{name}监控] 安装包链接已在库中，无需下载。")
            continue

        should_update = False
        update_reason = ""

        p_cur = [int(x) for x in re.findall(r"\d+", strip_beta_tag(cur_ver))]
        p_rec = [int(x) for x in re.findall(r"\d+", strip_beta_tag(recorded_ver))] if recorded_ver else []
        is_same_version = (
            cur_ver == recorded_ver
            or (len(p_cur) > 0 and p_cur == p_rec)
            or (len(p_cur) == 3 and len(p_rec) >= 3 and p_cur[:3] == p_rec[:3])
        )

        if not recorded_ver:
            should_update = True
            update_reason = "首次收录"
        elif is_newer_version(cur_ver, recorded_ver, is_new_beta=is_market_beta):
            should_update = True
            update_reason = f"版本升级 ({recorded_ver} -> {cur_ver})"
        elif is_same_version:
            fp_rec = get_url_fingerprint(recorded_url, name)
            if recorded_url and fp_cur != fp_rec:
                should_update = True
                update_reason = "同版本静默换包 (直链变动)"
            elif not recorded_url:
                should_update = True
                update_reason = "未处理直链补全"
            else:
                print(f"[{name}监控] 版本与下载直链均一致，无需下载。")
        else:
            print(f"[{name}监控] 线上版本 ({cur_ver}) 落后于本地最高记录 ({recorded_ver})，跳过。")

        if should_update:
            print(f"[{name}监控] ★ 触发更新: [{update_reason}]！加入待处理任务。")
            pending_tasks.append({
                "platform": target_plat,
                "arch": "Package",
                "version": cur_ver,
                "date": info["date"],
                "url": cur_url,
                "is_beta": is_market_beta,
                "channel": name,
                "mark_channel_name": name,
                "mark_version_val": cur_ver,
                "mark_url_val": cur_url,
                "ver_file_path": ver_file,
            })

    # 3. 任务去重
    tasks_to_run = []
    queued_fps = set()
    for t in pending_tasks:
        ch_t = t.get("channel", "")
        fp_t = get_url_fingerprint(t["url"], ch_t)
        is_t_beta = bool(t.get("is_beta", False))
        if is_official_tg_item(t):
            already_processed = is_url_processed_for_version(
                fp_t, t["version"], is_t_beta, official_fp_versions, official_url_fps
            )
        else:
            already_processed = is_url_processed_for_version(
                fp_t, t["version"], is_t_beta, processed_fp_versions, processed_url_fps
            )

        if not already_processed and fp_t not in queued_fps:
            tasks_to_run.append(t)
            queued_fps.add(fp_t)
        elif already_processed:
            if t.get("ver_file_path") and t.get("mark_channel_name"):
                v_file = t["ver_file_path"]
                c_name = t["mark_channel_name"]
                c_ver = t["mark_version_val"]
                c_url = t["mark_url_val"]

                v_file.parent.mkdir(parents=True, exist_ok=True)
                v_file.write_text(f"{c_ver.strip()}\n{c_url.strip()}\n", encoding="utf-8")
                has_synced_watermark = True
                print(f"[水位线同步] {c_name} 安装包已在库中，已就地补齐本地记录文件: {c_ver}")

    github_output = os.environ.get("GITHUB_OUTPUT")

    if not tasks_to_run:
        print("[状态] 所有目标任务在此版本下的包体均已录入，无需下载任何文件。")
        if github_output:
            with open(github_output, "a", encoding="utf-8") as f:
                has_any_change = "true" if (has_synced_watermark or purged_count > 0) else "false"
                f.write(f"has_changes={has_any_change}\n")
                f.write("has_new_version=false\ntrigger_decompile=false\n")
        return

    print(f"\n[任务队列] 共有 {len(tasks_to_run)} 个独立安装包待全量下载提取！")
    has_android, android_info, android_decompile_tasks, has_subid_extracted = False, {}, [], False

    # 4. 执行全量下载、格式穿透与 SubID 抽取
    for idx, t in enumerate(tasks_to_run, 1):
        print(f"\n--- [{idx}/{len(tasks_to_run)}] 正在处理: {t['platform']} - {t['arch']} ({t.get('channel', '官方')}) ---")
        print(f"URL: {t['url']}")

        if TEMP_DL.exists():
            shutil.rmtree(TEMP_DL)
        TEMP_DL.mkdir()

        proc = download_target_file(t["url"], TEMP_DL)
        if proc is None or proc.returncode != 0:
            err_msg = (proc.stderr or "").strip()[:300] if proc else "超时或启动异常"
            rc = proc.returncode if proc else "N/A"
            print(f"[跳过] 下载失败 (rc={rc}): {err_msg}")
            shutil.rmtree(TEMP_DL, ignore_errors=True)
            continue

        dl_files = [f for f in TEMP_DL.rglob("*") if f.is_file() and not f.name.endswith(".tdl")]
        if not dl_files:
            print("[跳过] 下载未产出有效文件")
            shutil.rmtree(TEMP_DL, ignore_errors=True)
            continue

        downloaded_file = dl_files[0]
        fname = downloaded_file.name
        if len(re.findall(r"\d+", strip_beta_tag(t["version"]))) >= 4:
            base_ver = t["version"]
        else:
            base_ver = extract_version_from_filename(fname) or t["version"]

        if TEMP_EXTRACT.exists():
            shutil.rmtree(TEMP_EXTRACT)
        TEMP_EXTRACT.mkdir()

        try:
            lf = fname.lower()
            if lf.endswith(".deb"):
                subprocess.run(["dpkg-deb", "-x", str(downloaded_file), str(TEMP_EXTRACT)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif lf.endswith(".rpm"):
                subprocess.run(f"cd '{TEMP_EXTRACT}' && rpm2cpio '{downloaded_file.resolve()}' | cpio -idmv", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif lf.endswith(".appimage"):
                subprocess.run(["7z", "x", str(downloaded_file), f"-o{TEMP_EXTRACT}", "-y"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if not list(TEMP_EXTRACT.glob("**/major.node")) and not list(TEMP_EXTRACT.glob("**/*.node")):
                    downloaded_file.chmod(0o755)
                    subprocess.run(f"cd '{TEMP_EXTRACT}' && '{downloaded_file.resolve()}' --appimage-extract", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.run(["7z", "x", str(downloaded_file), f"-o{TEMP_EXTRACT}", "-y"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                hfs_candidates = list(TEMP_EXTRACT.glob("**/*.hfs")) + list(TEMP_EXTRACT.glob("**/*Apple_HFS*")) + list(TEMP_EXTRACT.glob("**/*hfs*"))
                hfs_files = [f for f in hfs_candidates if f.is_file()]
                if hfs_files:
                    subprocess.run(["7z", "x", str(hfs_files[0]), f"-o{TEMP_EXTRACT}", "-y"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            subid_pairs, plat, clean_ver = extract_subids_and_version(
                TEMP_EXTRACT, downloaded_file, t["arch"], base_ver, default_plat=t["platform"]
            )

            if subid_pairs:
                has_subid_extracted = True

                is_beta_flag = bool(t.get("is_beta", False))
                clean_ver = strip_beta_tag(clean_ver)
                if is_beta_flag:
                    clean_ver = f"{clean_ver}-Beta"

                for s_id, a_val in subid_pairs:
                    ch_label = t.get("channel", "官方")
                    print(f"[提取成功] 平台: {plat} | 架构: {a_val} | 版本: {clean_ver} | 渠道: {ch_label} | Beta: {is_beta_flag} | SubID: {s_id}")
                    new_item = {
                        "version": clean_ver, "platform": plat, "arch": a_val,
                        "date": t["date"], "source_url": t["url"], "channel": ch_label,
                        "is_beta": is_beta_flag,
                    }

                    if s_id not in subid_map:
                        subid_map[s_id] = [new_item]
                    else:
                        if isinstance(subid_map[s_id], dict):
                            subid_map[s_id] = [subid_map[s_id]]
                        exist_idx = -1
                        for i, ex in enumerate(subid_map[s_id]):
                            if (ex.get("platform") == plat and
                                ex.get("arch") == a_val and
                                ex.get("channel") == ch_label and
                                ex.get("version") == clean_ver):
                                exist_idx = i
                                break

                        if exist_idx >= 0:
                            subid_map[s_id][exist_idx] = new_item
                        else:
                            subid_map[s_id].append(new_item)

                if t.get("mark_channel_name"):
                    v_path = t["ver_file_path"]
                    cur_saved_ver = ""
                    if v_path in versions_to_record:
                        cur_saved_ver = versions_to_record[v_path][1]
                    elif v_path.exists():
                        existing_lines = [l.strip() for l in v_path.read_text(encoding="utf-8").splitlines() if l.strip()]
                        if existing_lines:
                            cur_saved_ver = existing_lines[0]

                    if not cur_saved_ver or not is_newer_version(cur_saved_ver, clean_ver):
                        versions_to_record[v_path] = (
                            t["mark_channel_name"],
                            clean_ver,
                            t["mark_url_val"]
                        )

                if plat == "Android" and t.get("channel") == "官方":
                    has_android = True
                    decompile_apk_url = t.get("official_url") or t["url"]
                    task_meta = {
                        "url": decompile_apk_url,
                        "version": clean_ver,
                        "is_beta": "true" if is_beta_flag else "false"
                    }
                    android_info = task_meta
                    if not any(x["url"] == decompile_apk_url and x["version"] == clean_ver for x in android_decompile_tasks):
                        android_decompile_tasks.append(task_meta)
        finally:
            shutil.rmtree(TEMP_DL, ignore_errors=True)
            shutil.rmtree(TEMP_EXTRACT, ignore_errors=True)

    if not has_subid_extracted:
        print("[状态] 本批次无有效新 SubID，取消落盘。")
        if github_output:
            with open(github_output, "a", encoding="utf-8") as f:
                has_any_change = "true" if (has_synced_watermark or purged_count > 0) else "false"
                f.write(f"has_changes={has_any_change}\n")
                f.write("has_new_version=false\ntrigger_decompile=false\n")
        return

    save_database_and_runtime(subid_map)

    for ver_path, (ch_name, ver_val, url_val) in versions_to_record.items():
        ver_path.parent.mkdir(parents=True, exist_ok=True)
        ver_path.write_text(f"{ver_val.strip()}\n{url_val.strip()}\n", encoding="utf-8")
        print(f"[版本记录] {ch_name}已更新: 版本={ver_val} | 直链已记录")

        if "telegram_android" in ver_path.name:
            compat_file = Path("data/telegram_latest_version.txt")
            compat_file.write_text(f"{ver_val.strip()}\n{url_val.strip()}\n", encoding="utf-8")

    print("\n[更新完毕] 所有新版本数据已追加写入 data/qq_subid_map.json")

    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write("has_changes=true\n")
            f.write("has_new_version=true\n")
            if has_android:
                f.write("trigger_decompile=true\n")
                f.write(f"android_apk_url={android_info.get('url', '')}\n")
                f.write(f"android_version={android_info.get('version', '')}\n")
                f.write(f"android_is_beta={android_info.get('is_beta', 'false')}\n")
                f.write(f"android_tasks_json={json.dumps(android_decompile_tasks, ensure_ascii=False)}\n")
            else:
                f.write("trigger_decompile=false\n")


if __name__ == "__main__":
    main()
