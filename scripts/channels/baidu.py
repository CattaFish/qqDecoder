# -*- coding: utf-8 -*-
import json
import os
import re
import time
import urllib.parse
import requests
from bs4 import BeautifulSoup
from extractor import validate_date_str

BAIDU_SEARCH_URL = "https://mobile.baidu.com/search?w=QQ"
BAIDU_FALLBACK_URL = "https://mobile.baidu.com/item?docid=5016045026"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 14; Mobile) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Referer": "https://mobile.baidu.com/",
}


def unescape_url(raw_url: str) -> str:
    return (
        str(raw_url or "")
        .replace(r"\u002F", "/")
        .replace(r"\u002f", "/")
        .replace(r"\/", "/")
        .strip()
    )


def ver_tuple(ver_str: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(ver_str or "")))


def parse_baidu_date(raw_date) -> str:
    if raw_date is None:
        return None
    s = str(raw_date).strip()
    if s.isdigit() and len(s) >= 10:
        try:
            ts = int(s)
            if ts > 1e12:
                ts //= 1000
            return validate_date_str(time.strftime("%Y-%m-%d", time.localtime(ts)))
        except Exception:
            pass
    return validate_date_str(s)


def fetch_page_html(target_url: str):
    """双通道请求：先直连，失败时自动调用 ScraperAPI 代理重试"""
    try:
        resp = requests.get(target_url, headers=DEFAULT_HEADERS, timeout=15)
        if resp.status_code == 200 and len(resp.text) > 1000:
            return resp.text
        print(f"[百度监控] 直连返回异常: HTTP {resp.status_code} | len={len(resp.text)} | url={target_url}")
    except Exception as e:
        print(f"[百度监控] 直连请求异常 ({target_url}): {e}")

    api_key = os.environ.get("SCRAPER_API_KEY", "").strip()
    if api_key:
        print(f"[百度监控] 直连受阻，正在调用 ScraperAPI 代理重试: {target_url}")
        try:
            proxy_url = f"http://api.scraperapi.com?api_key={api_key}&url={urllib.parse.quote(target_url, safe='')}"
            resp = requests.get(proxy_url, timeout=30)
            if resp.status_code == 200 and len(resp.text) > 1000:
                print("[百度监控] ScraperAPI 代理重试成功！")
                return resp.text
            print(f"[百度监控] ScraperAPI 返回状态码: {resp.status_code}")
        except Exception as e:
            print(f"[百度监控] ScraperAPI 请求异常: {e}")
    else:
        print("[百度监控] 未配置 SCRAPER_API_KEY，跳过代理重试。")

    return None


def extract_initial_state(html_text: str):
    """用 raw_decode 安全提取 window.__INITIAL_STATE__，免疫结尾分号与同标签后续 JS"""
    anchor = "window.__INITIAL_STATE__"
    idx = html_text.find(anchor)
    if idx == -1:
        return None
    start_json = html_text.find("{", idx)
    if start_json == -1:
        return None
    try:
        decoder = json.JSONDecoder()
        obj, _ = decoder.raw_decode(html_text, start_json)
        return obj
    except Exception as e:
        print(f"[百度监控] 解析 window.__INITIAL_STATE__ 异常: {e}")
        return None


def find_all_qq_nodes(node, out: list):
    """递归收集所有属于 com.tencent.mobileqq 的字典节点"""
    if isinstance(node, dict):
        if node.get("package") == "com.tencent.mobileqq":
            out.append(node)
        for v in node.values():
            find_all_qq_nodes(v, out)
    elif isinstance(node, list):
        for it in node:
            find_all_qq_nodes(it, out)


def extract_node_fields(node: dict) -> dict:
    ver = str(node.get("versionname") or node.get("versionNum") or node.get("version") or "").strip()
    raw_date = node.get("updatetime") or node.get("appUpdateDate") or node.get("buildtime")
    cand_url = unescape_url(
        node.get("download_url") or node.get("downloadUrl") or node.get("shouzhuDownloadUrl") or ""
    )
    if cand_url and "gdown.baidu.com" not in cand_url:
        cand_url = ""
    if "9197c4deaac0b93a3df17edf7d05969e" in cand_url:
        cand_url = ""

    docid = str(node.get("docid") or node.get("docId") or "").strip()
    pid = str(node.get("pid") or node.get("packageId") or "").strip()
    return {
        "version": ver,
        "date": parse_baidu_date(raw_date),
        "download_url": cand_url,
        "docid": docid if docid.isdigit() else "",
        "pid": pid if pid.isdigit() else "",
    }


def pick_best_qq_info(nodes: list, require_download: bool = False):
    candidates = [extract_node_fields(n) for n in nodes]
    if require_download:
        candidates = [c for c in candidates if c["download_url"]]
    if not candidates:
        return None
    candidates.sort(
        key=lambda c: (
            1 if c["download_url"] else 0,
            ver_tuple(c["version"]),
            1 if c["pid"] else 0,
            1 if c["docid"] else 0,
        ),
        reverse=True,
    )
    return candidates[0]


def get_baidu_info():
    """获取百度手机助手 QQ 的版本信息与真实普通下载直链（动态定位最新 pid/docid）"""
    print("[百度监控] 正在通过搜索页动态定位 QQ 最新条目...")
    search_html = fetch_page_html(BAIDU_SEARCH_URL)
    target_url = None
    html_text = None

    if search_html:
        state = extract_initial_state(search_html)
        if state:
            qq_nodes = []
            find_all_qq_nodes(state, qq_nodes)
            best = pick_best_qq_info(qq_nodes, require_download=False)
            if best:
                print(
                    f"[百度监控] 搜索页命中 com.tencent.mobileqq: ver={best['version'] or '未知'} "
                    f"| pid={best['pid'] or '无'} | docid={best['docid'] or '无'} "
                    f"| 直链={'有' if best['download_url'] else '无'}"
                )
                if best["version"] and best["download_url"]:
                    return {
                        "version": best["version"],
                        "date": best["date"] or time.strftime("%Y-%m-%d"),
                        "download_url": best["download_url"],
                        "channel": "百度",
                    }
                if best["pid"]:
                    target_url = f"https://mobile.baidu.com/item?pid={best['pid']}"
                elif best["docid"]:
                    target_url = f"https://mobile.baidu.com/item?docid={best['docid']}"
            else:
                print("[百度监控] 搜索页状态树未发现 com.tencent.mobileqq 节点")
        else:
            print("[百度监控] 搜索页未发现 window.__INITIAL_STATE__（可能为纯 CSR 或拦截页）")

        if not target_url:
            norm_search = unescape_url(search_html)
            m_pkg = re.search(
                r'com\.tencent\.mobileqq.{0,500}?(pid|docid)["\']?\s*[:=]\s*["\']?(\d{5,})',
                norm_search,
                re.DOTALL,
            )
            if m_pkg:
                target_url = f"https://mobile.baidu.com/item?{m_pkg.group(1)}={m_pkg.group(2)}"

    if target_url:
        print(f"[百度监控] 正在抓取动态定位的详情页: {target_url}")
        html_text = fetch_page_html(target_url)
    else:
        print(f"[百度监控] 搜索动态定位未命中，回退抓取默认详情页: {BAIDU_FALLBACK_URL}")
        html_text = fetch_page_html(BAIDU_FALLBACK_URL)

    if not html_text:
        print("[百度监控] 获取详情页内容失败")
        return None

    version = None
    date_str = None
    download_url = None

    # 方案 A: 从 window.__INITIAL_STATE__ 精确抽取版本号最高的 com.tencent.mobileqq 节点
    state_json = extract_initial_state(html_text)
    if state_json:
        qq_nodes = []
        find_all_qq_nodes(state_json, qq_nodes)
        best = pick_best_qq_info(qq_nodes, require_download=True) or pick_best_qq_info(qq_nodes, require_download=False)
        if best:
            version = best["version"] or None
            date_str = best["date"]
            download_url = best["download_url"] or None

    # 方案 B: 文本与反斜杠归一化正则兜底
    if not version or not download_url:
        soup = BeautifulSoup(html_text, "html.parser")
        text_content = soup.get_text()

        if not version:
            m_ver = re.search(r"版本[：:\s]*\s*([0-9]+(?:\.[0-9]+)+)", text_content)
            if m_ver:
                version = m_ver.group(1).strip()

        if not date_str:
            m_date = re.search(r"更新时间[：:\s]*\s*([0-9]{4}[-/][0-9]{1,2}[-/][0-9]{1,2})", text_content)
            if m_date:
                date_str = parse_baidu_date(m_date.group(1))

        if not download_url:
            norm_html = unescape_url(html_text)
            cand_matches = re.findall(
                r"https?://gdown\.baidu\.com/appcenter/pkg/upload/[a-f0-9]{32}(?:\?prodid=\d+)?",
                norm_html,
            )
            for cleaned in cand_matches:
                if "9197c4deaac0b93a3df17edf7d05969e" not in cleaned:
                    download_url = cleaned
                    break

    if not date_str:
        date_str = time.strftime("%Y-%m-%d")

    if not version or not download_url:
        print(f"[百度监控] 解析异常: 版本={version}, 下载URL={download_url}")
        return None

    return {
        "version": version,
        "date": date_str,
        "download_url": unescape_url(download_url),
        "channel": "百度",
    }
