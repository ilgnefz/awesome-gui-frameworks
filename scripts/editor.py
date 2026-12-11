#!/usr/bin/env python3
"""本地新增条目的可视化编辑器（只用标准库，不引入依赖）。

    python scripts/editor.py            # 打开 http://127.0.0.1:8765
    python scripts/editor.py --port 9000 --no-open

界面支持简体中文 / 繁体中文 / English 三语切换，服务端返回的校验消息也会跟着变。

一次提交会同时写入多处，省得手工改漏文件：
  - data/languages/<语言>.json   勾选的每个语言文件都追加一份框架条目（按名排序）
  - data/i18n/zh-CN.json         frameworks.<id> 介绍
  - data/i18n/zh-TW.json         同上
  - data/i18n/en.json            同上
随后自动跑 build_data.py 与 validate_data.py；校验不通过会把所有改过的文件还原。

多语言框架在选中的每个语言文件里各存一份真实条目，不在条目上写 languages 字段。

介绍可以留空：只写了其中一种语言时，会把它复制到另外两种；三种都空则卡片上不显示介绍。

许可支持多选：可写下拉里已有的，也可直接输入；多个用「 / 」连接保存（MIT / Apache-2.0）。

去重（区分大小写前先做归一化，忽略大小写与符号）：
  - id / name / repo 重复 → 直接拒绝
  - name 高度相似、homepage 相同 → 提示但允许提交
"""
from __future__ import annotations

import argparse
import copy
import difflib
import json
import re
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from build_data import normalize_license

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
LANG_DIR = DATA_DIR / "languages"
I18N_DIR = DATA_DIR / "i18n"
ICON_DIR = ROOT / "assets" / "icons"
LOCALES = ["zh-CN", "zh-TW", "en"]

ID_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
URL_RE = re.compile(r"^https?://", re.I)
ICON_RE = re.compile(r"^[A-Za-z0-9_.\-]+\.(svg|png|jpe?g|gif|webp|ico)$", re.I)
STATUS_VALUES = ("", "archived", "beta")

_write_lock = threading.Lock()

# ---------------------------------------------------------------- 服务端文案
# 界面切语言时，返回给页面的错误 / 提示也要跟着换：键 → (zh-CN, zh-TW, en)
LOCALE_INDEX = {"zh-CN": 0, "zh-TW": 1, "en": 2}
MSG = {
    # 语言分区
    "lang_missing": ("请至少选择一个语言分区", "請至少選擇一個語言分區", "Pick at least one language section"),
    "lang_unknown": ("语言分区不存在：{list}", "語言分區不存在：{list}", "Unknown language section: {list}"),
    "multi_lang": ("多语言：同一条目分别写进 {list} 的语言文件", "多語言：同一條目分別寫進 {list} 的語言檔",
                   "Multi-language: the same entry goes into the files for {list}"),
    # 名称 / id
    "name_capitalized": ("名称首字母已大写：{before} → {after}", "名稱首字母已大寫：{before} → {after}",
                         "Name capitalised: {before} → {after}"),
    "name_empty": ("名称不能为空", "名稱不能為空", "Name is required"),
    "id_empty": ("id 不能为空（客户端会自动从名称推导）", "id 不能為空（客戶端會自動從名稱推導）",
                 "id is required (the page derives it from the name)"),
    "id_format": ("id 只能用小写字母、数字和连字符，且不能以连字符开头或结尾",
                  "id 只能用小寫字母、數字和連字號，且不能以連字號開頭或結尾",
                  "id allows lowercase letters, digits and hyphens, and cannot start or end with a hyphen"),
    "id_taken": ("id「{id}」已被 {name} 占用（{lang}）", "id「{id}」已被 {name} 佔用（{lang}）",
                 "id \"{id}\" is already used by {name} ({lang})"),
    "name_dup": ("名称「{name}」与已有条目重复：{other}（{lang}）", "名稱「{name}」與既有條目重複：{other}（{lang}）",
                 "Name \"{name}\" duplicates {other} ({lang})"),
    "name_similar": ("名称与 {other}（{lang}）相似度 {pct}，确认不是同一个项目再提交",
                     "名稱與 {other}（{lang}）相似度 {pct}，確認不是同一個專案再提交",
                     "Name is {pct} similar to {other} ({lang}); make sure it is a different project"),
    # 链接
    "homepage_scheme": ("官网必须以 http(s):// 开头", "官網必須以 http(s):// 開頭", "Homepage must start with http(s)://"),
    "homepage_is_repo": ("官网就是 GitHub 仓库页，已留空（卡片上已有仓库按钮）",
                         "官網就是 GitHub 倉庫頁，已留空（卡片上已有倉庫按鈕）",
                         "Homepage is the GitHub repo page, so it was left blank (the card already has a repo button)"),
    "homepage_same": ("官网与 {name}（{lang}）相同", "官網與 {name}（{lang}）相同",
                      "Homepage matches {name} ({lang})"),
    "repo_format": ("仓库要写 GitHub 的 owner/repo（如 tauri-apps/tauri），或其他平台的完整 http(s) URL",
                    "倉庫要寫 GitHub 的 owner/repo（例如 tauri-apps/tauri），或其他平台的完整 http(s) URL",
                    "Repo must be GitHub's owner/repo (e.g. tauri-apps/tauri) or a full http(s) URL for other hosts"),
    "repo_taken": ("仓库 {repo} 已被 {name}（{lang}）使用", "倉庫 {repo} 已被 {name}（{lang}）使用",
                   "Repo {repo} is already used by {name} ({lang})"),
    "repo_external": ("非 GitHub 仓库：卡片显示对应平台的仓库按钮，不显示 Star",
                      "非 GitHub 倉庫：卡片顯示對應平台的倉庫按鈕，不顯示 Star",
                      "Non-GitHub repo: the card shows that platform's repo button without stars"),
    # 标签 / 状态 / 许可 / 图标
    "tag_unknown": ("未知标签：{list}", "未知標籤：{list}", "Unknown tags: {list}"),
    "tag_empty": ("至少选一个标签", "至少選一個標籤", "Pick at least one tag"),
    "tag_render": ("渲染方式里至少选一个（webview / native / self-rendered / browser / hybrid）",
                   "渲染方式裡至少選一個（webview / native / self-rendered / browser / hybrid）",
                   "Pick at least one rendering tag (webview / native / self-rendered / browser / hybrid)"),
    "no_platform": ("没有勾选目标平台，卡片上不会显示运行平台", "沒有勾選目標平台，卡片上不會顯示執行平台",
                    "No target platform selected, so the card will not list platforms"),
    "status_invalid": ("状态只能是 空 / archived / beta", "狀態只能是 空 / archived / beta",
                       "Status must be empty / archived / beta"),
    "license_empty": ("许可留空，卡片上会显示「未知」", "授權留空，卡片上會顯示「未知」",
                      "Licence left empty, the card shows \"unknown\""),
    "license_multi": ("多个许可用「 / 」连接，会写成「{text}」，卡片上合成一个徽章",
                      "多個授權以「 / 」連接，會寫成「{text}」，卡片上合成一個徽章",
                      "Multiple licences are joined with \" / \" as \"{text}\" on a single badge"),
    "icon_format": ("图标要填 http(s) 链接或图片文件名（放在 assets/icons/ 下）",
                    "圖示要填 http(s) 連結或圖檔名稱（放在 assets/icons/ 下）",
                    "Icon must be an http(s) URL or an image filename inside assets/icons/"),
    "icon_missing": ("assets/icons/ 里没有 {icon}，卡片会退回占位字母", "assets/icons/ 裡沒有 {icon}，卡片會退回佔位字母",
                     "assets/icons/ has no {icon}, the card falls back to a placeholder letter"),
    # 介绍
    "desc_copied": ("介绍只写了 {source}，已自动复制给 {target}", "介紹只寫了 {source}，已自動複製給 {target}",
                    "Only {source} had a description, so it was copied to {target}"),
    "desc_empty": ("三份介绍都留空，卡片上不会显示介绍段落", "三份介紹都留空，卡片上不會顯示介紹段落",
                   "All three descriptions are empty, so the card shows no paragraph"),
    # 写入结果
    "change_append": ("追加 {name} 并重新排序", "追加 {name} 並重新排序", "append {name} and re-sort"),
    "change_i18n": ("frameworks.{id}", "frameworks.{id}", "frameworks.{id}"),
    "done": ("{name} 已写入 {count} 个文件，构建与校验通过", "{name} 已寫入 {count} 個檔案，建置與校驗通過",
             "{name} was written to {count} files; build and validation passed"),
    "build_failed": ("构建或校验失败：\n{detail}", "建置或校驗失敗：\n{detail}",
                     "Build or validation failed:\n{detail}"),
    "no_output": ("{name} 退出码 {code}，没有任何输出", "{name} 結束碼 {code}，沒有任何輸出",
                  "{name} exited with code {code} and printed nothing"),
    "unknown_reason": ("未知原因", "未知原因", "unknown reason"),
    "bad_json": ("请求不是合法 JSON：{detail}", "請求不是合法 JSON：{detail}", "Request is not valid JSON: {detail}"),
    "unknown_api": ("未知接口", "未知介面", "Unknown endpoint"),
}


def T(locale: str, key: str, **kw) -> str:
    """按界面语言取一条消息，并替换 {占位符}。"""
    text = MSG[key][LOCALE_INDEX.get(locale, 0)]
    for name, value in kw.items():
        text = text.replace("{" + name + "}", str(value))
    return text


def pick_locale(value) -> str:
    """只接受 data/i18n 支持的三种语言，其他一律回落到简体中文。"""
    text = str(value or "").strip()
    if text in LOCALE_INDEX:
        return text
    lowered = text.lower()
    if lowered.startswith("zh") and ("tw" in lowered or "hant" in lowered):
        return "zh-TW"
    if lowered.startswith("en"):
        return "en"
    return "zh-CN"


# ---------------------------------------------------------------- 读取数据
def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, doc: dict) -> None:
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sort_key(name: str, identifier: str) -> tuple[str, str]:
    """与 build_data.py 完全一致的排序键（'#' 排在字母与 + 之后）。"""
    return (name.casefold().replace("#", "\uffff"), identifier)


def load_languages() -> list[dict]:
    return [read_json(p) for p in sorted(LANG_DIR.glob("*.json"))]


def normalize(text: str) -> str:
    """去重用的归一化：小写、去掉空格与符号。"""
    return re.sub(r"[^0-9a-z]+", "", str(text).casefold())


def capitalize_first(name: str) -> str:
    """首字母大写；已在前 3 个字符里出现大写（wxWidgets / .NET MAUI / NW.js 这类品牌写法）则不动。"""
    if any(ch.isupper() for ch in name[:3]):
        return name
    for index, ch in enumerate(name):
        if ch.isalpha():
            return name[:index] + ch.upper() + name[index + 1:]
    return name


def state(locale: str = "zh-CN") -> dict:
    """按界面语言返回编辑器需要的快照（标签与分组名称走 data/i18n/<locale>.json）。"""
    locale = pick_locale(locale)
    tags_doc = read_json(DATA_DIR / "tags.json")
    i18n_path = I18N_DIR / f"{locale}.json"
    i18n = read_json(i18n_path if i18n_path.is_file() else I18N_DIR / "zh-CN.json")
    languages = load_languages()
    frameworks = []
    licenses: dict[str, int] = {}
    # 每个语言文件存自己的真实条目，条数直接数即可
    lang_counts = {str(l.get("id", "")): len(l.get("frameworks", [])) for l in languages}
    seen: dict[str, dict] = {}
    for language in languages:
        lang_id = str(language.get("id", ""))
        for fw in language.get("frameworks", []):
            fid = str(fw.get("id", ""))
            if fid in seen:
                # 同一个框架出现在多门语言里：编辑器去重检查只需要一条
                if lang_id not in seen[fid]["languages"]:
                    seen[fid]["languages"].append(lang_id)
                continue
            item = {
                "id": fid,
                "name": fw.get("name", ""),
                "repo": fw.get("repo", ""),
                "homepage": fw.get("homepage", ""),
                "tags": fw.get("tags", []),
                "languages": [lang_id],
                "language": lang_id,
                "languageName": language.get("name", ""),
            }
            seen[fid] = item
            frameworks.append(item)
            # 下拉里列的就是条目上写的整串许可，「GPL-2.0 + Classpath Exception」保持完整
            lic = normalize_license(fw.get("license"))
            if lic:
                licenses[lic] = licenses.get(lic, 0) + 1
    groups = [{"id": g["id"], "name": i18n.get("groups", {}).get(g["id"], {}).get("name", g["id"]),
               "hint": i18n.get("groups", {}).get(g["id"], {}).get("hint", "")}
              for g in tags_doc.get("groups", [])]
    tag_list = []
    for tid, definition in tags_doc.get("tags", {}).items():
        copy = i18n.get("tags", {}).get(tid, {})
        tag_list.append({
            "id": tid, "group": definition.get("group", ""), "color": definition.get("color", ""),
            "label": copy.get("label", tid), "description": copy.get("description", ""),
        })
    icons = sorted(p.name for p in ICON_DIR.glob("*") if p.is_file() and ICON_RE.match(p.name)) if ICON_DIR.is_dir() else []
    return {
        "languages": [{"id": l.get("id", ""), "name": l.get("name", ""),
                       "count": lang_counts.get(str(l.get("id", "")), 0)} for l in languages],
        "groups": groups,
        "tags": tag_list,
        "frameworks": frameworks,
        "locales": LOCALES,
        "locale": locale,
        "icons": icons,
        "licenses": [{"value": k, "count": v} for k, v in sorted(licenses.items(), key=lambda kv: (-kv[1], kv[0]))],
        "repo": read_json(DATA_DIR / "meta.json").get("repo", ""),
    }


# ---------------------------------------------------------------- 校验
def clean(payload: dict) -> dict:
    def text(key: str) -> str:
        return str(payload.get(key) or "").strip()

    tags = payload.get("tags")
    descriptions = payload.get("descriptions") or {}
    # 前端传的是 licenses 数组；手工调接口传 license 字符串也兼容
    licenses = payload.get("licenses")
    # 语言可以多选：传数组；只传一个 language 字符串也兼容
    raw_langs = payload.get("languages")
    if isinstance(raw_langs, list):
        ordered = []
        for item in raw_langs:
            lang_id = str(item or "").strip()
            if lang_id and lang_id not in ordered:
                ordered.append(lang_id)
    else:
        single = text("language")
        ordered = [single] if single else []
    return {
        "languages": ordered,
        "language": ordered[0] if ordered else "",
        "id": text("id").lower(),
        "name": text("name"),
        "homepage": text("homepage"),
        "repo": text("repo"),
        "tags": [str(t).strip() for t in tags if str(t).strip()] if isinstance(tags, list) else [],
        "license": normalize_license(licenses if isinstance(licenses, list) else payload.get("license")),
        "status": text("status"),
        "icon": text("icon"),
        "descriptions": {loc: str(descriptions.get(loc) or "").strip() for loc in LOCALES},
    }


def validate(payload: dict, snap: dict | None = None, locale: str = "zh-CN") -> tuple[dict, list[str], list[str]]:
    """返回 (清洗后的数据, 错误列表, 提示列表)。消息按界面语言输出。"""
    locale = pick_locale(locale)
    data = clean(payload)
    snap = snap or state(locale)
    errors: list[str] = []
    notes: list[str] = []

    languages = {l["id"]: l for l in snap["languages"]}
    if not data["languages"]:
        errors.append(T(locale, "lang_missing"))
    else:
        unknown = [lid for lid in data["languages"] if lid not in languages]
        if unknown:
            errors.append(T(locale, "lang_unknown", list=", ".join(unknown)))
        elif len(data["languages"]) > 1:
            names = [languages[lid]["name"] for lid in data["languages"]]
            notes.append(T(locale, "multi_lang", list=" / ".join(names)))

    fixed_name = capitalize_first(data["name"])
    if fixed_name != data["name"]:
        notes.append(T(locale, "name_capitalized", before=data["name"], after=fixed_name))
        data["name"] = fixed_name
    if not data["name"]:
        errors.append(T(locale, "name_empty"))
    if not data["id"]:
        errors.append(T(locale, "id_empty"))
    elif not ID_RE.match(data["id"]):
        errors.append(T(locale, "id_format"))

    existing = snap["frameworks"]
    by_id = {fw["id"]: fw for fw in existing}
    if data["id"] in by_id:
        other = by_id[data["id"]]
        errors.append(T(locale, "id_taken", id=data["id"], name=other["name"], lang=other["languageName"]))

    norm_name = normalize(data["name"])
    name_hits = [fw for fw in existing if normalize(fw["name"]) == norm_name]
    for hit in name_hits:
        errors.append(T(locale, "name_dup", name=data["name"], other=hit["name"], lang=hit["languageName"]))
    if not name_hits and norm_name:
        similar = [(difflib.SequenceMatcher(None, norm_name, normalize(fw["name"])).ratio(), fw)
                   for fw in existing if len(normalize(fw["name"])) > 2]
        for ratio, fw in sorted(similar, key=lambda item: -item[0])[:3]:
            if ratio >= 0.86:
                notes.append(T(locale, "name_similar", other=fw["name"], lang=fw["languageName"],
                               pct=f"{ratio:.0%}"))

    if data["homepage"] and not URL_RE.match(data["homepage"]):
        errors.append(T(locale, "homepage_scheme"))
    if data["homepage"] and REPO_RE.match(data["repo"] or ""):
        page = data["homepage"].rstrip("/").casefold()
        if page in {f"https://github.com/{data['repo']}".casefold(),
                    f"http://github.com/{data['repo']}".casefold(),
                    f"https://www.github.com/{data['repo']}".casefold()}:
            notes.append(T(locale, "homepage_is_repo"))
            data["homepage"] = ""
    if data["homepage"]:
        same = [fw for fw in existing if fw["homepage"].rstrip("/").casefold() == data["homepage"].rstrip("/").casefold()]
        if same:
            notes.append(T(locale, "homepage_same", name=same[0]["name"], lang=same[0]["languageName"]))

    if data["repo"]:
        if not (REPO_RE.match(data["repo"]) or URL_RE.match(data["repo"])):
            errors.append(T(locale, "repo_format"))
        else:
            same = [fw for fw in existing if fw["repo"].casefold() == data["repo"].casefold()]
            if same:
                errors.append(T(locale, "repo_taken", repo=data["repo"], name=same[0]["name"],
                                lang=same[0]["languageName"]))
            elif URL_RE.match(data["repo"]):
                notes.append(T(locale, "repo_external"))

    tag_defs = {t["id"]: t for t in snap["tags"]}
    unknown = [t for t in data["tags"] if t not in tag_defs]
    if unknown:
        errors.append(T(locale, "tag_unknown", list=", ".join(unknown)))
    chosen = [tag_defs[t] for t in data["tags"] if t in tag_defs]
    if not chosen:
        errors.append(T(locale, "tag_empty"))
    elif not any(t["group"] == "render" for t in chosen):
        errors.append(T(locale, "tag_render"))
    if chosen and not any(t["group"] == "platform" for t in chosen):
        notes.append(T(locale, "no_platform"))

    if data["status"] not in STATUS_VALUES:
        errors.append(T(locale, "status_invalid"))
    if not data["license"]:
        notes.append(T(locale, "license_empty"))
    elif len(data["license"].split(" / ")) > 1:
        notes.append(T(locale, "license_multi", text=data["license"]))
    if data["icon"] and not (URL_RE.match(data["icon"]) or ICON_RE.match(data["icon"])):
        errors.append(T(locale, "icon_format"))
    elif data["icon"] and not URL_RE.match(data["icon"]) and data["icon"] not in snap["icons"]:
        notes.append(T(locale, "icon_missing", icon=data["icon"]))

    # 介绍可以留空：只填一种时复制给另外两种；三种都空则卡片上不显示介绍
    filled = [loc for loc in LOCALES if data["descriptions"][loc]]
    if filled:
        baseline = data["descriptions"][filled[0]]
        blank = [loc for loc in LOCALES if not data["descriptions"][loc]]
        for loc in blank:
            data["descriptions"][loc] = baseline
        if blank:
            notes.append(T(locale, "desc_copied", source=filled[0], target=" / ".join(blank)))
    else:
        notes.append(T(locale, "desc_empty"))

    return data, errors, notes


# ---------------------------------------------------------------- 写入
def apply_framework(data: dict, locale: str = "zh-CN") -> list[dict]:
    """把同一条目写进勾选的每个语言文件 + 三份文案；校验失败则原样还原。"""
    locale = pick_locale(locale)
    lang_paths = [LANG_DIR / f"{lid}.json" for lid in data["languages"]]
    targets = lang_paths + [I18N_DIR / f"{loc}.json" for loc in LOCALES]
    backups = {path: path.read_text(encoding="utf-8") for path in targets}
    changes: list[dict] = []

    try:
        entry = {"id": data["id"], "name": data["name"]}
        if data["homepage"]:
            entry["homepage"] = data["homepage"]
        if data["repo"]:
            entry["repo"] = data["repo"]
        entry["tags"] = data["tags"]
        entry["license"] = data["license"]
        if data["status"]:
            entry["status"] = data["status"]
        entry["icon"] = data["icon"]
        for lang_path in lang_paths:
            language = json.loads(backups[lang_path])
            language["frameworks"].append(copy.deepcopy(entry))
            language["frameworks"].sort(key=lambda fw: sort_key(str(fw.get("name", "")), str(fw.get("id", ""))))
            write_json(lang_path, language)
            changes.append({"file": str(lang_path.relative_to(ROOT)),
                            "what": T(locale, "change_append", name=data["name"])})

        for loc in LOCALES:
            path = I18N_DIR / f"{loc}.json"
            doc = json.loads(backups[path])
            doc.setdefault("frameworks", {})[data["id"]] = data["descriptions"][loc]
            write_json(path, doc)
            changes.append({"file": str(path.relative_to(ROOT)), "what": T(locale, "change_i18n", id=data["id"])})

        build = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_data.py")],
                               cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        check = subprocess.run([sys.executable, str(ROOT / "scripts" / "validate_data.py")],
                               cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        log = "\n".join(part for part in ((build.stdout or "").strip(), (check.stdout or "").strip(),
                                          (build.stderr or "").strip(), (check.stderr or "").strip()) if part)
        if build.returncode != 0 or check.returncode != 0:
            detail = log or "\n".join(
                T(locale, "no_output", name=name, code=proc.returncode)
                for name, proc in (("build_data.py", build), ("validate_data.py", check))
                if proc.returncode != 0
            )
            raise RuntimeError(T(locale, "build_failed", detail=detail or T(locale, "unknown_reason")))
        return changes
    except Exception:
        for path, content in backups.items():
            path.write_text(content, encoding="utf-8")
        # 生成物同步回滚
        subprocess.run([sys.executable, str(ROOT / "scripts" / "build_data.py")],
                       cwd=ROOT, capture_output=True, text=True)
        raise


# ---------------------------------------------------------------- 服务
class Handler(BaseHTTPRequestHandler):
    server_version = "awesome-gui-editor/1.0"

    def log_message(self, fmt: str, *args) -> None:  # 静音访问日志
        pass

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, doc: dict) -> None:
        self._send(status, json.dumps(doc, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        path, _, query = self.path.partition("?")
        if path in ("/", "/index.html"):
            page = (Path(__file__).parent / "editor.html").read_text(encoding="utf-8")
            self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path.startswith("/api/state"):
            locale = pick_locale(parse_qs(query).get("locale", [""])[0])
            try:
                self._json(200, {"ok": True, "state": state(locale)})
            except Exception as exc:  # 数据文件坏了也要让页面能开
                self._json(500, {"ok": False, "error": str(exc)})
            return
        self._send(404, b"not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError as exc:
            self._json(400, {"ok": False, "errors": [T("zh-CN", "bad_json", detail=exc)]})
            return

        locale = pick_locale(payload.get("locale"))

        if self.path == "/api/check":
            data, errors, notes = validate(payload, locale=locale)
            self._json(200, {"ok": not errors, "data": data, "errors": errors, "notes": notes})
            return

        if self.path == "/api/add":
            with _write_lock:
                try:
                    data, errors, notes = validate(payload, locale=locale)
                    if errors:
                        self._json(400, {"ok": False, "errors": errors, "notes": notes})
                        return
                    changes = apply_framework(data, locale)
                    self._json(200, {"ok": True, "data": data, "notes": notes, "changes": changes,
                                     "message": T(locale, "done", name=data["name"], count=len(changes))})
                except Exception as exc:  # 回滚后把真实原因返回
                    self._json(500, {"ok": False, "errors": [str(exc)], "rolledBack": True})
            return

        self._json(404, {"ok": False, "errors": [T(locale, "unknown_api")]})


def main() -> int:
    parser = argparse.ArgumentParser(description="本地新增 GUI 框架条目的可视化编辑器")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"编辑器已启动：{url}    （Ctrl+C 退出）")
    if not args.no_open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
