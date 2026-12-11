<!-- 中英文都留着，删掉不需要的那半就行 -->

## 改了什么

<!-- 例：Go 分区新增 Fyne；修正 Qt 的许可；补 Zig 的三语文案 -->

## 自查清单 / Checklist

- [ ] 本地跑过 `python scripts/build_data.py`，`data/frameworks.json` 的改动一起提交了
- [ ] 本地跑过 `python scripts/validate_data.py`，没有报错
- [ ] 新条目的介绍三种语言都写了（只写一种也行，编辑器会自动复制到另外两种）
- [ ] 仓库地址写 `owner/repo`，或 GitLab / Gitee / Codeberg 等平台的完整 URL
- [ ] 官网和仓库是同一个页面时，官网留空
- [ ] 图标文件名和 `assets/icons/` 里的实际文件名大小写一致

---

只改 `data/`、`assets/icons/` 或 README 的 PR，会由 Actions 自动通过审查，并在「数据校验」通过后自动 squash 合并。
需要人工再看一眼时，给 PR 打上 `no-automerge` 标签。
