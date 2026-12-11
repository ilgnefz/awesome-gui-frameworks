#!/usr/bin/env python3
"""校验源文件与三语文案，改完任何 JSON 后跑一遍：

    python scripts/build_data.py && python scripts/validate_data.py

检查项：
  - 骨架：data/languages/*.json 的必填结构字段、语言/框架 id 唯一、
          URL/repo/颜色格式、图标文件名须真实存在于 assets/icons/ 且大小写一致、
          每条至少有一个渲染方式标签、
          license 为字符串或数组（多个用 / 连接，留空则前台显示「未知」）、
          status 仅限 archived / beta
  - 生成物：data/frameworks.json 必须与源文件合并排序结果一致（防止忘记重新构建）
  - 文案：三份 i18n 文件可解析、locale 字段正确、UI 键集合一致、
          标签/分组文案覆盖骨架里的全部 id 且非空（语言分区只有名称，不需要文案）；
          框架介绍允许留空，留空时卡片上不显示介绍段落
  - 文案文件不应出现结构字段（链接、标签 id、颜色），避免重复维护
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from build_data import build_skeleton, normalize_license
from icon_tone import find_icon

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
LANG_DIR = DATA_DIR / "languages"
I18N_DIR = DATA_DIR / "i18n"
ICON_DIR = ROOT / "assets" / "icons"
LOCALES = ["zh-CN", "zh-TW", "en"]

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
URL = re.compile(r"^https?://", re.I)
ICON_FILE = re.compile(r"^[A-Za-z0-9_.\-]+\.(svg|png|jpe?g|gif|webp|ico)$", re.I)
STATUS_VALUES = ("archived", "beta")

errors: list[str] = []
warnings: list[str] = []


def read_json(path: Path, required: bool = True):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if required:
            errors.append(f"缺少文件：{path.relative_to(ROOT)}")
    except json.JSONDecodeError as exc:
        errors.append(f"{path.relative_to(ROOT)} 不是合法 JSON：{exc}")
    return None


def main() -> int:
    try:
        skeleton = build_skeleton()
    except (SystemExit, OSError, ValueError) as exc:
        errors.append(f"无法读取语言源文件：{exc}")
        skeleton = None
    tags = read_json(DATA_DIR / "tags.json")

    if skeleton is not None:
        generated_path = DATA_DIR / "frameworks.json"
        if not generated_path.is_file():
            errors.append("缺少生成物 data/frameworks.json，请先运行 python scripts/build_data.py")
        else:
            generated = read_json(generated_path, required=False)
            if generated is not None and generated != skeleton:
                errors.append("data/frameworks.json 与源文件合并结果不一致，请重新运行 python scripts/build_data.py")

    if skeleton is None or tags is None:
        print("\n".join(errors))
        return 1

    # ---------- 骨架 ----------
    for path in sorted(LANG_DIR.glob("*.json")):
        doc = read_json(path)
        if doc is not None and str(doc.get("id", "")) != path.stem:
            errors.append(f"{path.relative_to(ROOT)} 的 id 应与文件名一致：{path.stem}")
    meta = skeleton.get("meta", {})
    if meta.get("repo") and not URL.match(meta["repo"]):
        errors.append("meta.repo 必须是 http(s):// 开头")
    if not meta.get("updated"):
        warnings.append("meta.updated 为空")

    tag_defs = tags.get("tags", {})
    group_ids = {g.get("id") for g in tags.get("groups", [])}
    render_tags = {tid for tid, d in tag_defs.items() if d.get("group") == "render"}
    if not render_tags:
        errors.append("tags.json 里没有任何 render 分组标签，无法区分 webview / native / 自绘")
    for tid, definition in tag_defs.items():
        if not definition.get("color") or not HEX.match(definition["color"]):
            errors.append(f"标签 {tid} 缺少合法的 color（#RRGGBB）")
        if definition.get("group") not in group_ids:
            errors.append(f"标签 {tid} 引用了未定义的分组 {definition.get('group')}")
        for forbidden in ("label", "description"):
            if forbidden in definition:
                errors.append(f"标签 {tid} 的 {forbidden} 应放在 i18n 文案里，不要写在 tags.json")

    languages = skeleton.get("languages", [])
    if not isinstance(languages, list) or not languages:
        errors.append("frameworks.json 的 languages 必须是非空数组")

    seen_lang_ids: set[str] = set()
    all_lang_ids = {str(lang.get("id", "")).strip() for lang in languages}
    # 同一个 id 允许出现在多个语言文件里（多语言框架各存一份真实条目）
    seen_fw_ids: dict[str, str] = {}
    duplicates: dict[str, dict] = {}
    fw_languages: dict[str, set[str]] = {}
    fw_ids: list[str] = []
    total = 0
    with_repo = 0
    with_icon = 0
    with_local_icon = 0
    with_license = 0
    multi_license = 0
    multi_language = 0

    for language in languages:
        lang_name = language.get("name", "<未命名语言>")
        lang_id = str(language.get("id", "")).strip()
        if not lang_id:
            errors.append(f"语言 {lang_name} 缺少 id")
        elif lang_id in seen_lang_ids:
            errors.append(f"语言 id 重复：{lang_id}")
        seen_lang_ids.add(lang_id)
        if language.get("color") and not HEX.match(language["color"]):
            errors.append(f"语言 {lang_name} 的 color 必须是 #RRGGBB")
        if "description" in language:
            errors.append(f"语言 {lang_name} 的 description 应放在 i18n 文案里")

        items = language.get("frameworks", [])
        if not isinstance(items, list) or not items:
            errors.append(f"语言 {lang_name} 的 frameworks 必须是非空数组")
            continue
        for fw in items:
            fid = str(fw.get("id", "")).strip()
            name = str(fw.get("name", "")).strip()
            where = f"[{lang_name}] {name or fid or '<未命名框架>'}"
            # 统计只按框架首次出现的那份算，避免多语言副本把数字放大
            first_copy = bool(fid) and fid not in fw_ids
            # 旧的多语言写法已经废弃：不再有镜像字段，直接把条目写进对应语言文件
            for stale in ("languages", "primaryLanguage"):
                if stale in fw:
                    errors.append(f"{where} 不应再写 {stale}，请把同一框架作为真实条目写进各语言文件")
            if not fid:
                errors.append(f"{where} 缺少稳定 id（文案靠它对齐）")
            elif fid in seen_fw_ids:
                # 多语言框架在多份文件里各存一份：关键字段必须一致，避免卡片在不同分区长得不一样
                other = seen_fw_ids[fid]
                before = duplicates[fid]
                for field in ("name", "homepage", "repo", "icon", "status"):
                    if str(fw.get(field) or "") != str(before.get(field) or ""):
                        errors.append(f"{where} 的 {field} 与「{other}」里的同一框架不一致")
                if normalize_license(fw.get("license")) != normalize_license(before.get("license")):
                    errors.append(f"{where} 的 license 与「{other}」里的同一框架不一致")
                if sorted(map(str, fw.get("tags") or [])) != sorted(map(str, before.get("tags") or [])):
                    errors.append(f"{where} 的 tags 与「{other}」里的同一框架不一致")
            if fid:
                seen_fw_ids.setdefault(fid, lang_name)
                duplicates.setdefault(fid, fw)
                fw_languages.setdefault(fid, set()).add(lang_id)
                if fid not in fw_ids:
                    fw_ids.append(fid)
                    total += 1
            if not name:
                errors.append(f"{where} 缺少 name")
            elif not any(ch.isupper() for ch in name[:3]):
                first_alpha = next((ch for ch in name if ch.isalpha()), "")
                if first_alpha and first_alpha.islower():
                    warnings.append(f"{where} 名称首字母应大写：{name}")
            if "description" in fw:
                errors.append(f"{where} 的 description 应放在 i18n 文案里")

            homepage = str(fw.get("homepage") or "").strip()
            if homepage and not URL.match(homepage):
                errors.append(f"{where} 的 homepage 必须以 http(s):// 开头")
            if not homepage and not str(fw.get("repo") or "").strip():
                # 官网留空是常态（很多项目官网就是仓库页），真没有链接才值得提醒
                warnings.append(f"{where} 既没有 homepage 也没有 repo")

            repo = str(fw.get("repo") or "").strip()
            if repo:
                if not (REPO.match(repo) or URL.match(repo)):
                    errors.append(f"{where} 的 repo 应为 GitHub 的 owner/name，或其他平台的完整 http(s) URL：{repo}")
                elif first_copy:
                    with_repo += 1
                    if URL.match(repo):
                        warnings.append(f"{where} 用的是非 GitHub 仓库，只做跳转，不会显示 Star")
            elif first_copy:
                warnings.append(f"{where} 没有 repo，不会显示仓库按钮与 Star")

            # 官网就是仓库页时留空：卡片上已经有仓库按钮，再放一个是重复链接
            if homepage and repo and REPO.match(repo):
                page = homepage.rstrip("/").casefold()
                if page in {f"https://github.com/{repo}".casefold(),
                            f"http://github.com/{repo}".casefold(),
                            f"https://www.github.com/{repo}".casefold()}:
                    errors.append(f"{where} 的 homepage 与 repo 是同一个页面，应该留空")

            icon = str(fw.get("icon") or "").strip()
            if icon:
                if first_copy:
                    with_icon += 1
                if not (URL.match(icon) or ICON_FILE.match(icon)):
                    errors.append(f"{where} 的 icon 应为 http(s) 链接或图标文件名")
                elif ICON_FILE.match(icon):
                    path = find_icon(ICON_DIR, icon)
                    if path is None:
                        errors.append(f"{where} 的 icon 写的是 {icon}，但 assets/icons/ 里没有这个文件")
                    elif path.name != icon:
                        errors.append(f"{where} 的 icon 写成 {icon}，实际文件名是 {path.name}"
                                      f"（大小写要一致，部署到 Linux 会 404）")
                    elif first_copy:
                        with_local_icon += 1

            tone = fw.get("iconTone")
            if tone is not None and str(tone).strip().lower() not in ("light", "dark", "none"):
                errors.append(f"{where} 的 iconTone 只能填 light / dark，或写 none 关掉自动翻转（不写则由构建推断）")

            # 源文件里可以写数组或 "A + B"，build_data.py 会把它们统一成 "A + B"
            license_value = fw.get("license")
            if isinstance(license_value, str):
                license_text = license_value.strip()
            elif isinstance(license_value, list):
                license_text = " / ".join(str(part).strip() for part in license_value if str(part).strip())
            elif license_value is None:
                license_text = ""
            else:
                license_text = ""
                errors.append(f"{where} 的 license 应为字符串或数组，例如 MIT / Apache-2.0 / [\"GPL-2.0\", \"Classpath Exception\"]")
            if not license_text:
                warnings.append(f"{where} 没有 license，卡片会显示「未知」")
            elif first_copy:
                with_license += 1
                if len(license_text.split(" / ")) > 1:
                    multi_license += 1

            status = str(fw.get("status") or "").strip()
            if status and status not in STATUS_VALUES:
                errors.append(f"{where} 的 status 只能是 {' / '.join(STATUS_VALUES)}，实际为 {status}")

            fw_tags = fw.get("tags")
            if not isinstance(fw_tags, list) or not fw_tags:
                errors.append(f"{where} 的 tags 必须是非空数组")
                continue
            for tag in fw_tags:
                if tag not in tag_defs:
                    errors.append(f"{where} 使用了未定义的标签 {tag}")
            if render_tags and not any(t in render_tags for t in fw_tags):
                errors.append(f"{where} 缺少 render 分组标签（webview / native / self-rendered / browser / hybrid）")

    multi_language = sum(1 for langs in fw_languages.values() if len(langs) > 1)

    # ---------- 文案 ----------
    ui_keysets: dict[str, set[str]] = {}
    no_desc: dict[str, int] = {}
    for locale in LOCALES:
        path = I18N_DIR / f"{locale}.json"
        doc = read_json(path)
        if doc is None:
            continue
        if doc.get("locale") != locale:
            errors.append(f"{path.name} 的 locale 字段应为 {locale}，实际为 {doc.get('locale')}")
        for section in ("meta", "frameworks", "tags", "groups", "ui"):
            if not isinstance(doc.get(section), dict):
                errors.append(f"{path.name} 缺少 {section} 对象")
        ui = doc.get("ui", {})
        ui_keysets[locale] = set(ui)
        if not ui:
            errors.append(f"{path.name} 的 ui 字典为空")
        for key, value in ui.items():
            if not str(value).strip():
                errors.append(f"{path.name} 的 ui.{key} 为空")
        for field in ("title", "subtitle", "description"):
            if not str(doc.get("meta", {}).get(field, "")).strip():
                errors.append(f"{path.name} 缺少 meta.{field}")

        for section, expected in (("frameworks", fw_ids),
                                  ("tags", list(tag_defs)), ("groups", list(group_ids))):
            section_doc = doc.get(section, {})
            missing = [key for key in expected if not str(section_doc.get(key, "")).strip()]
            extra = [key for key in section_doc if key not in expected]
            if section == "frameworks":
                # 框架介绍是可选的：留空只做统计，卡片上不显示介绍段落
                if missing:
                    no_desc[locale] = len(missing)
            elif missing:
                errors.append(f"{path.name} 的 {section} 缺少 {len(missing)} 条文案：{missing[:6]}{'…' if len(missing) > 6 else ''}")
            if extra:
                warnings.append(f"{path.name} 的 {section} 有 {len(extra)} 个多余 key：{extra[:5]}")

        for tid, value in doc.get("tags", {}).items():
            if isinstance(value, dict):
                for field in ("label", "description"):
                    if not str(value.get(field, "")).strip():
                        errors.append(f"{path.name} 的 tags.{tid}.{field} 为空")
                for field in ("group", "color"):
                    if field in value:
                        errors.append(f"{path.name} 的 tags.{tid} 不应包含结构字段 {field}")
            elif not str(value).strip():
                errors.append(f"{path.name} 的 tags.{tid} 为空")

    if len(ui_keysets) == len(LOCALES):
        baseline = ui_keysets[LOCALES[0]]
        for locale, keys in ui_keysets.items():
            if keys != baseline:
                diff_missing = sorted(baseline - keys)
                diff_extra = sorted(keys - baseline)
                errors.append(f"{locale}.json 的 UI 键与 zh-CN 不一致：缺 {diff_missing} 多 {diff_extra}")

    print(f"骨架：语言 {len(languages)} · 框架 {total} · 有 GitHub 仓库 {with_repo} · 有图标 {with_icon}"
          f"（本地 {with_local_icon}） · 有许可 {with_license}（多许可 {multi_license}） · 多语言 {multi_language}")
    print(f"文案：{len(ui_keysets)}/{len(LOCALES)} 个语言 · UI 键 {len(ui_keysets.get('zh-CN', set()))} 个")
    if no_desc:
        detail = " · ".join(f"{locale} {count}" for locale, count in no_desc.items())
        print(f"介绍：留空 {sum(no_desc.values())} 处（{detail}），这些卡片不显示介绍段落")
    for warning in warnings:
        print("  ⚠ " + warning)
    if errors:
        print(f"\n发现 {len(errors)} 个错误：")
        for error in errors:
            print("  ✗ " + error)
        return 1
    print("✓ 数据校验通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
