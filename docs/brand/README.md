# PhotoStudio 标识

唯一图形源为 `apps/studio-web/assets/brand-mark.svg`。三组错位帧边汇聚至前景画幅，短对角线表示成像方向；中性深色底与单一蓝色沿用工作台色彩。图形、曲线及组合为本项目独立绘制。

网页内联标记、SVG 图标、PNG 和桌面 ICNS/ICO 均由 `scripts/generate_brand.mjs` 生成。不要手工替换某一个输出文件。标记在 16、20、32px 与大图标下检查，生成脚本使用浏览器渲染同一矢量源。

```bash
node scripts/generate_brand.mjs
```

脚本需要 Playwright 与 Python/Pillow；可通过 `PHOTOSTUDIO_PLAYWRIGHT_MODULE` 和 `PHOTOSTUDIO_PYTHON` 指定已安装运行时。

视觉比较参考 Adobe Photoshop/Lightroom 的字母标记、Pixelmator 的多色图形、Affinity 的三角构形、darktable 的光圈构形。当前标记采用错位帧边；没有复用这些软件的轮廓、图标、字标、配色组合或动画。比较记录用于设计追溯，不构成商标法律结论。

2026-10-24 检索与来源记录：

- [Adobe Design：应用图标设计](https://adobe.design/ideas/behind-the-design-adobe-s-updated-app-icons)：字母缩写与产品图标系统。
- [Apple：Pixelmator Pro](https://www.apple.com/pixelmator-pro/)：官方产品视觉；未复制其图标或界面资产。
- [Affinity](https://www.affinity.studio/)：官方现行品牌；此前三角形应用标记仅作为轮廓差异参照。
- [darktable 图标源](https://github.com/darktable-org/darktable/blob/master/data/pixmaps/scalable/darktable.svg)：可追溯的光圈式矢量源。

本项目的草图落在“错位矩形 → 共享前景 → 成像短线”上，最终使用三组开放帧边与一个前景画幅；影片入场沿同一汇聚方向。小尺寸目视样张保存在本轮制作工程 `film/brand-check.jpg`。本轮检索未使用第三方图标生成本项目资源。

The single vector source generates the browser, desktop and film marks. The independently drawn staggered frames express multi-image processing. Generated variants must stay in sync. Code and original brand artwork follow the repository MIT license; third-party photography retains its own license.
