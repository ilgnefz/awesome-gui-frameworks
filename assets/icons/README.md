# 框架图标放这里

这个目录用来放各框架自己的 logo（PNG / SVG / WebP / JPG / ICO 都行）。**图标需要你自己下载**，仓库里默认不附带第三方 logo，避免版权与许可问题。

## 怎么让图标显示出来

编辑对应的语言源文件 `data/languages/<lang>.json`，给那个框架加 `icon` 字段，然后重新构建：

```bash
python3 scripts/build_data.py      # Windows 用 py scripts/build_data.py
```

三种写法：

```jsonc
{ "icon": "egui.svg" }                                  // 本地文件 → ./assets/icons/egui.svg
{ "icon": "https://cdn.simpleicons.org/electron" }     // 远程图标，直接引用
{ "icon": "" }                                          // 留空 → 显示名称首字母的彩色占位块
```

- 不要直接改 `data/frameworks.json`：那是生成物，重新构建会被覆盖。
- 页面只读 `data/frameworks.json`，所以只改源文件不重建，图标不会出现。用 `python3 scripts/serve.py` 预览时它会自动重建，刷新即可；用 `python3 -m http.server` 就得自己跑一遍 `build_data.py`。
- 本地文件名只允许字母、数字、`_ . -` 和常见图片扩展名，不要用路径或 `../`；大小写要和磁盘上完全一致。
- 远程图标必须是 `http(s)://` 开头。
- 图片加载失败时会自动回退到首字母占位块，所以填错也不会出现破图。
- 纯白 / 纯黑的灰度 logo 不用准备两套：构建时会量一下图标亮度，在会「隐身」的主题里自动翻转——浅色主题翻转亮色 logo，深色主题翻转暗色 logo。彩色 logo 和自带底色的 logo（比如白字黑底的方图）不翻转，它们本来就有对比。
- 想手动指定或关掉翻转：在源文件里写 `"iconTone": "light"` / `"dark"`，或写 `"none"`。
- 建议用正方形、透明背景的 SVG/PNG，卡片里会按 26×26 缩放显示。

## 去哪儿找图标

1. 项目官网的 favicon 或品牌资源页（最准，注意各项目的商标使用规范）。
2. [Simple Icons](https://simpleicons.org/) —— 大量开源项目的单色 SVG，可通过 `https://cdn.simpleicons.org/<slug>` 直接引用，初始数据里已有几处示例。
3. 仓库里的 `logo.svg` / `docs/` 目录，或 GitHub 组织头像。
4. 自己画一个也完全可以。

> 图标版权归各自项目所有；用于索引类站点前请确认对方的商标/许可要求。若不确定，留空用占位块最稳妥。

## 批量下载（可选）

如果懒得一个个下，可以在本地临时跑个小脚本把远程 URL 存到本目录，再把 JSON 里的 `icon` 改成本地文件名。例如：

```bash
curl -L 'https://cdn.simpleicons.org/tauri' -o assets/icons/tauri.svg
```

改完文件后刷新页面即可，不需要重新构建。
