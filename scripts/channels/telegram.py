# -*- coding: utf-8 -*-
import re
import requests
from bs4 import BeautifulSoup
from extractor import validate_date_str

TG_CHANNEL_URL = "https://t.me/s/qq_updatelog"

VALID_PACKAGE_EXTENSIONS = (".apk", ".exe", ".dmg", ".pkg", ".deb", ".rpm", ".appimage", ".ipa")
VALID_PACKAGE_DOMAINS = ("qq.com", "myapp.com", "gtimg.cn", "gtimg.com")

# 支持 9.3.85 / 9.3.85.43095 / 9.3.85(43095) / 9.3.85 (43095) / 3.2.25-43095 / 3.2.25_43095
VER_TOKEN = r"([0-9]+(?:\.[0-9]+)+(?:\s*\([0-9]+\)|[-_][0-9]{4,6})?)"
ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]+")


def clean_link_text(text: str) -> str:
    """剔除零宽字符和首尾空白，过滤 Telegram 模板残留的隐形空链接"""
    return ZERO_WIDTH_RE.sub("", text or "").strip()


def clean_version_str(v_str: str) -> str:
    if not v_str:
        return ""
    s = str(v_str).strip()
    m4 = re.match(r"^(\d+\.\d+\.\d+)\s*[-._(]\s*(\d{4,6})\)?$", s)
    if m4:
        return f"{m4.group(1)}.{m4.group(2)}"
    s = re.sub(r"\s*\([^)]*\)", "", s).strip()
    return s


def extract_explicit_4part_ver(url: str) -> str:
    """提取直链文件名中显式出现的 4 段版本号（仅认点号或短横线连接，避免误抓日期）"""
    if not url:
        return ""
    fname = url.split("?")[0].split("/")[-1]
    m4 = re.search(r"(\d+\.\d+\.\d+)[.-](\d{4,6})", fname)
    if m4:
        return f"{m4.group(1)}.{m4.group(2)}"
    return ""


def normalize_arch_from_link(a_txt: str, href: str, platform: str = "") -> str:
    t_low = a_txt.lower()
    h_low = href.lower()

    if any(k in t_low for k in ["arm64", "aarch64", "arm"]) or any(k in h_low for k in ["arm64", "aarch64", "_arm"]):
        return "Arm"
    if any(k in t_low for k in ["x64", "amd64", "x86_64", "64位"]) or any(k in h_low for k in ["amd64", "x86_64", "_x64"]):
        return "X64"
    if any(k in t_low for k in ["x86", "ia32", "i386", "32位"]) or any(k in h_low for k in ["i386", "_x86"]):
        return "X86"
    if "loongarch" in t_low or "loong64" in t_low or "loongarch" in h_low or "loong64" in h_low:
        return "LoongArch"
    if "mips" in t_low or "mips" in h_low:
        return "Mips"
    if platform == "macOS" or any(k in t_low for k in ["dmg", "pkg"]):
        return "Universal"
    if platform == "Linux" and any(k in t_low for k in ["deb", "rpm", "appimage"]):
        return "X64"

    return "Package"


def get_recent_messages(limit: int = 5):
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        resp = requests.get(TG_CHANNEL_URL, headers=headers, timeout=30)
        if resp.status_code != 200:
            print(f"[TG 监控] 无法连接到 Telegram 频道: HTTP {resp.status_code}")
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        msg_divs = [
            div for div in soup.find_all("div", class_="tgme_widget_message")
            if div.get("data-post") and "/" in div.get("data-post")
        ]
        if not msg_divs:
            return []

        selected_divs = msg_divs[-limit:] if len(msg_divs) > limit else msg_divs
        messages = []
        for m in selected_divs:
            time_elem = m.find("time")
            raw_date = time_elem["datetime"][:10] if time_elem else None
            date_str = validate_date_str(raw_date) or "Unknown"
            text_elem = m.find("div", class_="tgme_widget_message_text")
            if not text_elem:
                continue

            messages.append({
                "post_id": m.get("data-post"),
                "date": date_str,
                "html": str(text_elem),
                "text": text_elem.get_text(),
            })
        return messages
    except Exception as e:
        print(f"[TG 监控] 抓取频道消息异常: {e}")
        return []


def is_telegram_beta_message(text: str, html: str) -> bool:
    t_clean = text.strip()
    h_low = html.lower()

    if re.search(r"[#＃](?:Beta|Little_Beta)\b", t_clean, re.IGNORECASE):
        return True
    if "%23beta" in h_low or "%23little_beta" in h_low:
        return True
    first_line = t_clean.splitlines()[0] if t_clean.splitlines() else ""
    if re.search(r"\bbeta\b", first_line, re.IGNORECASE):
        return True
    if re.search(r"[#＃](?:体验版|内测|灰度)\b", t_clean):
        return True

    return False


def parse_single_message_tasks(msg: dict):
    text = msg["text"]
    html = msg["html"]
    date = msg["date"]
    post_id = msg["post_id"]

    is_beta = is_telegram_beta_message(text, html)

    win_ver, mac_ver, linux_ver, android_ver = "", "", "", ""
    m_win = re.search(rf"Windows(?:\s+QQ(?:_NT)?)?\s*[:：]?\s*{VER_TOKEN}", text, re.IGNORECASE)
    if m_win:
        win_ver = m_win.group(1)

    m_mac = re.search(rf"Mac(?:OS)?(?:\s+QQ(?:_NT)?)?\s*[:：]?\s*{VER_TOKEN}", text, re.IGNORECASE)
    if m_mac:
        mac_ver = m_mac.group(1)

    m_linux = re.search(rf"Linux(?:\s+QQ(?:_NT)?)?\s*[:：]?\s*{VER_TOKEN}", text, re.IGNORECASE)
    if m_linux:
        linux_ver = m_linux.group(1)

    for m_a in re.finditer(
        rf"QQ(?:_NT)?(?:\s*(?:Android|Phone|Mobile|安卓|手机版?))?\s*[:：]?\s*{VER_TOKEN}",
        text,
        re.IGNORECASE,
    ):
        pos = m_a.start()
        prefix = text[max(0, pos - 20):pos].lower()
        if not any(k in prefix for k in ["windows", "mac", "linux"]):
            android_ver = m_a.group(1)
            break

    if not android_ver:
        m_andr_only = re.search(rf"(?:Android|安卓)\s*[:：]?\s*{VER_TOKEN}", text, re.IGNORECASE)
        if m_andr_only:
            android_ver = m_andr_only.group(1)

    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if lines:
        m_top = re.search(rf"^{VER_TOKEN}", lines[0])
        if m_top:
            extracted_v = m_top.group(1)
            if re.search(r"(?<![a-zA-Z])Windows(?![a-zA-Z])", text, re.IGNORECASE) and not win_ver:
                win_ver = extracted_v
            elif re.search(r"(?<![a-zA-Z])(?:MacOS|Mac)(?![a-zA-Z])", text, re.IGNORECASE) and not mac_ver:
                mac_ver = extracted_v
            elif re.search(r"(?<![a-zA-Z])Linux(?![a-zA-Z])", text, re.IGNORECASE) and not linux_ver:
                linux_ver = extracted_v
            elif not android_ver:
                android_ver = extracted_v

    win_ver = clean_version_str(win_ver)
    mac_ver = clean_version_str(mac_ver)
    linux_ver = clean_version_str(linux_ver)
    android_ver = clean_version_str(android_ver)

    if ("#QQ_NT_Linux" in text) or (linux_ver and not (win_ver or mac_ver or android_ver)):
        current_platform = "Linux"
    elif ("#QQ_NT_MacOS" in text) or (mac_ver and not (win_ver or linux_ver or android_ver)):
        current_platform = "macOS"
    elif ("#QQ_NT_Phone" in text) or ("#QQ_Android" in text) or (android_ver and not (win_ver or mac_ver or linux_ver)):
        current_platform = "Android"
    else:
        current_platform = "Windows"

    is_single_android = bool(
        ("#QQ_NT_Phone" in text or "#QQ_Android" in text)
        and not (win_ver or mac_ver or linux_ver)
    )

    tasks_by_arch = {}  # arch_key -> (score_tuple, task_obj)
    in_backup_section = False

    for line in re.split(r"<br\s*/?>|\n", html):
        line_soup = BeautifulSoup(line, "html.parser")
        line_text = line_soup.get_text().strip()
        line_a_tags = line_soup.find_all("a", href=True)
        if not line_text and not line_a_tags:
            continue

        has_non_tg_link = any(
            clean_link_text(a.get_text())
            and a.get("href", "").startswith(("http://", "https://"))
            and "t.me/" not in a["href"]
            and "telegram.me/" not in a["href"]
            and "备份" not in clean_link_text(a.get_text())
            for a in line_a_tags
        )
        if ("官网" in line_text or "下载" in line_text) and ("备份" not in line_text or has_non_tg_link):
            in_backup_section = False
        elif "备份" in line_text and not has_non_tg_link:
            in_backup_section = True

        if not is_single_android:
            if re.search(r"(?<![a-zA-Z])Windows(?![a-zA-Z])", line_text, re.IGNORECASE) and (
                win_ver or "下载" in line_text or line_text.startswith(("-", "•")) or len(line_text) < 30
            ):
                current_platform = "Windows"
            elif re.search(r"(?<![a-zA-Z])(?:MacOS|Mac)(?![a-zA-Z])", line_text, re.IGNORECASE) and (
                mac_ver or "下载" in line_text or line_text.startswith(("-", "•")) or len(line_text) < 30
            ):
                current_platform = "macOS"
            elif re.search(r"(?<![a-zA-Z])Linux(?![a-zA-Z])", line_text, re.IGNORECASE) and (
                linux_ver or "下载" in line_text or line_text.startswith(("-", "•")) or len(line_text) < 30
            ):
                current_platform = "Linux"
            elif re.search(r"(?<![a-zA-Z])(?:Android|Phone)(?![a-zA-Z])", line_text, re.IGNORECASE):
                current_platform = "Android"

        if not line_a_tags:
            continue

        for a in line_a_tags:
            href = a["href"].strip()
            a_txt = clean_link_text(a.get_text())

            # 核心修复：跳过空文本/零宽字符残留的幽灵链接
            if not a_txt:
                continue
            if not href.startswith(("http://", "https://")):
                continue
            if "t.me/" in href or "telegram.me/" in href or in_backup_section or "备份" in a_txt:
                continue

            href_clean = href.split("?")[0].lower()
            is_valid_ext = any(href_clean.endswith(ext) for ext in VALID_PACKAGE_EXTENSIONS)
            is_valid_domain = any(domain in href.lower() for domain in VALID_PACKAGE_DOMAINS)
            if not (is_valid_ext or is_valid_domain):
                continue

            target_plat = current_platform
            if ".apk" in href_clean or "android" in href.lower():
                target_plat = "Android"
            elif ".exe" in href_clean:
                target_plat = "Windows"
            elif ".dmg" in href_clean or ".pkg" in href_clean:
                target_plat = "macOS"
            elif any(href_clean.endswith(ext) for ext in [".deb", ".rpm", ".appimage"]):
                target_plat = "Linux"

            msg_ver = (
                win_ver if target_plat == "Windows"
                else mac_ver if target_plat == "macOS"
                else linux_ver if target_plat == "Linux"
                else android_ver
            )

            if not msg_ver or msg_ver == "Unknown":
                continue

            url_ver = extract_explicit_4part_ver(href)
            if not url_ver:
                ver_matches_msg = 1
                final_ver = msg_ver
            elif len(re.findall(r"\d+", msg_ver)) == 3:
                ver_matches_msg = 1 if url_ver.startswith(msg_ver + ".") else 0
                final_ver = url_ver
            else:
                ver_matches_msg = 1 if url_ver == msg_ver else 0
                final_ver = url_ver

            target_arch = normalize_arch_from_link(a_txt, href, target_plat)
            arch_key = (target_plat, target_arch)
            has_official_label = 1 if ("官网" in a_txt or "下载" in a_txt) else 0
            is_deb = 1 if (".deb" in href_clean or "deb" in a_txt.lower()) else 0
            cand_score = (ver_matches_msg, has_official_label, is_deb)

            task_obj = {
                "platform": target_plat,
                "arch": target_arch,
                "version": final_ver,
                "date": date,
                "url": href,
                "official_url": href,
                "is_beta": is_beta,
                "channel": "官方",
                "post_id": post_id,
            }

            if arch_key not in tasks_by_arch or cand_score > tasks_by_arch[arch_key][0]:
                tasks_by_arch[arch_key] = (cand_score, task_obj)

    if ("Android", "Package") not in tasks_by_arch and android_ver:
        naked_urls = re.findall(r'https?://[a-zA-Z0-9_.-]*(?:qq\.com|myapp\.com)[^"\';\s<>]+\.apk[^"\';\s<>]*', text)
        for nu in naked_urls:
            nu_clean = nu.strip()
            ver_final = extract_explicit_4part_ver(nu_clean) or android_ver
            tasks_by_arch[("Android", "Package")] = (
                (1, 0, 0),
                {
                    "platform": "Android",
                    "arch": "Package",
                    "version": ver_final,
                    "date": date,
                    "url": nu_clean,
                    "official_url": nu_clean,
                    "is_beta": is_beta,
                    "channel": "官方",
                    "post_id": post_id,
                },
            )
            break

    return [t for _, t in tasks_by_arch.values()]


def get_telegram_tasks(*args, **kwargs):
    limit = kwargs.get("limit", 5)
    messages = get_recent_messages(limit=limit)
    if not messages:
        print("[TG 监控] 近期无有效消息。")
        return []

    print(f"[TG 监控] 检索到线上最新增量消息 {len(messages)} 条 (范围: {messages[0]['post_id']} -> {messages[-1]['post_id']})")
    all_tasks = []
    for msg in messages:
        tasks = parse_single_message_tasks(msg)
        all_tasks.extend(tasks)

    return all_tasks
