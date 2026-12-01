# 前端处方的组件采用

本轮依据用户本地「前端处方」3.21.2 的实际运行源码选择组件，设备范围保持电脑横屏。主要底座为 **Radix Themes 3.3.0**，动态使用 **Motion 14.7.1**。沿用 PhotoStudio 的原创图标和影像资产。

| 采用内容 | 处方中的入口 / 原稿 | 产品运行位置 | 采用方式 |
|---|---|---|---|
| 处理入口 Card / Slot、信息及任务中心分段 SegmentedControl | `src/components/atlas/system-runtime/themes-entry.tsx`；`@radix-ui/themes/src/components/card.tsx`、`segmented-control.tsx` 及对应 CSS | `ui/entry.js`、`src/workflow-shell.js`、`src/panels.js`、`src/app.js` | 直接运行原库组件和键盘模型；目录统一68px，分段使用原库完整表面指示器，方向键移动焦点、空格确认 |
| Select 的分组、勾选、禁用、键盘和焦点管理 | `src/components/atlas/system-runtime/themes-entry.tsx`；`@radix-ui/themes/src/components/select.tsx` | `ui/entry.js`、`src/select-menu.js` | 直接运行原库组件，原生 select 保留参数契约；按需创建和销毁 React 局部根；动态重挂载更新host与Portal，页面切换和控件隐藏关闭菜单 |
| 阶段导航、任务操作与任务中心 DropdownMenu | `@radix-ui/themes/src/components/dropdown-menu.tsx`、`dropdown-menu.css`、`_internal/base-menu.css` | `ui/entry.js` 的 `mountStageNavigation` / `mountActionMenu`、`src/task-menu.js`、`src/tab-strip.js`、`src/jobs-panel.js` | 直接运行原库菜单；统一240px，保留原有真实按钮作为锚点；当前勾选、禁用、方向键/Home/End、Escape 与碰撞由原库管理，焦点返回兼顾新浮层接管 |
| 格式多选 CheckboxItem | `@radix-ui/themes/src/components/dropdown-menu.tsx`、`dropdown-menu.css` | `ui/entry.js` 的 `mountFormatFilter`、`src/library.js` | 直接运行原库 CheckboxItem，勾选后保持打开；多个扩展名按 OR 查询，“所有格式”清空；沿用原库键盘模型与勾选反馈 |
| 处理图标的输入反馈 | 处方 `src/components/atlas/IconSpecimen.tsx`、`src/components/StudioControls.tsx`；`skill/references/icon-motion-feedback.md` | `src/method-icon-motion.js`、`src/module-icons.js` | 化用固定图标框、短时激活与可中断反馈；运行现有 Motion，26个本地图标轨道仅拆分并移动原sprite路径，悬停/焦点/按压按操作含义响应；详情、帮助和标记化用图标自身的fill/线重/前景状态，不统一铺按钮底色 |
| 样片信息 Popover | `@radix-ui/themes/src/components/popover.tsx`、`popover.css`；处方 `themes-entry.tsx` 的 Popover 入口 | `ui/entry.js` 的 `mountSampleInfo`、`src/examples.js` | 直接运行 Themes 3.3.0 Popover 及 `@radix-ui/react-popover` 1.3.1，MIT；320px有界浮层，碰撞、外点/Escape关闭与焦点返回由原库管理；所需空间、简短署名/许可/来源为本地布局，局部ref及可取消帧管理初始聚焦，保持列表位置；筛选隐藏卡片时关闭 |
| 原生命令的Tooltip输入规则 | 处方 `src/components/upstream/shadcn/ui/tooltip.tsx`、`@radix-ui/react-tooltip/dist/index.mjs` 的Trigger事件 | `src/help.js` | 本地事件适配采用pointer move打开、pointer down/click及blur关闭；自动焦点转移保持安静，Tab保留提示，导航/锚点销毁释放等待与aria描述 |
| 折叠入口标题、Chevron与开合反馈 | 处方 `src/components/upstream/shadcn/ui/accordion.tsx` | `src/motion.js`、`src/professional.css` | 化用标题与右侧16pxChevron结构；原生 details/summary运行，复用原创sprite与既有Motion高度弹簧，箭头随开合转180° |
| 单一模块导航与工作台工具组织 | 处方 `src/components/studio/WorkspaceToolbar.tsx`、`StudioNavigation.tsx`；`skill/references/aesthetic-standard.md` | `index.html`、`src/professional.css`、`src/library.js` | 本地结构化用：任务标签合入应用栏，处理名称与观察工具共用一栏，阶段菜单位于检查栏顶部；不将本地页面称作原库模板 |
| Button solid / soft / ghost、TextField surface、Slider 的层级及状态 | `@radix-ui/themes/src/components/_internal/base-button.css`、`text-field.css`、`slider.css` | `src/components.css` | 样式源码局部化用，映射项目中性灰/蓝色令牌及桌面紧凑尺寸；原生数值事务保留，不宣称这些原生控件是 React 原组件 |
| Spectrum compact 间距 8/16/32 与布局层级 | `src/data/foundations.ts`；`skill/references/foundations-module.md`、`grid-systems.md` | `src/tokens.css`、`src/professional.css` | 组件内、组间、区域间保持层级；照片/样片/候选按媒介保持比例和动作对齐 |
| 面板、选择、入场的物理参数 | 处方 `src/data/studio-motion.ts`：panel 310/38/.8，transition 430/34，enter .22s / [.22,1,.36,1] | `src/motion.js` 的 `motionTokens` | 采用处方参数，由 Motion 实际驱动弹簧和可中断过渡 |
| 选中表面移动、按压回位、主动作受理反馈 | 处方的可中断动态与反馈规则 | `src/component-motion.js`、`src/app.js` | 本地业务组合，运行引擎为 Motion；按真实选中、按压及异步状态驱动；分段只变表面，保持选中指示器测量基准 |
| 浮层归属、稳定尺寸与模态职责 | 处方 `aesthetic-standard.md`、`selection-workflow.md`、`icon-motion-feedback.md` | `src/floating.js`、`src/panels.js`、`src/motion.js`、共享CSS令牌 | 本地产品适配：原生dialog/popover管理顶层，Radix管理菜单；选中不套框，工作台焦点规则隔离Portal；紧凑/工具对话框460/560px，动作预留状态尺寸；本地提示按鼠标移动/Tab区分输入，导航、隐藏和锚点销毁释放等待及aria描述 |

Radix Themes 该版在处方中记录的上游提交为 `1faff10ac26ae17f09944d418c6949b93fc6b566`，MIT / Copyright 2023 WorkOS。Motion 为 MIT。完整运行依赖版本见 [runtime-packages.json](runtime-packages.json)，全部使用到的包的完整许可随 [prescription-ui.LICENSES.txt](../src/vendor/prescription-ui.LICENSES.txt) 发布。`license-supplements.json` 沿用处方已有的单独上游许可记录，补齐未随 npm 包分发 LICENSE 的依赖。

## 构建与发行

过程回看沿用同一套组件：运行版本直接使用现有 Radix Select 桥接；日志展开与真实阶段消息更新复用 `motion.js` 的处方参数及 Motion。`process-view.js` 的纵向记录为本地业务组合，展示引擎实际消息并连接现有人工检查；不作为新增的原库 Timeline 展品。保持原图标、一个主动作和紧凑次级回看入口。

有限入场/反馈直接使用Motion的`animateMini`原生帧驱动；弹簧数值继续用`animate`，参数沿用处方。完成与取消均恢复临时样式，避免动画缓存把已恢复可用的按钮继续画成禁用透明度；按压数值驱动并可立即反向。没有新增动态依赖。

按压表面覆盖普通按钮、链接、菜单项与折叠入口，紧凑命令沿用同一Motion回弹，原库菜单/分段、照片和长记录行保持几何，以表面响应按压。样片页面为本地业务布局，与图库共用导航、工具行、网格/列表和尺寸设置；Select/DropdownMenu只隐藏滚动条外观，仍运行完整原库浏览与选择。通用ghost样式降低优先级，避免覆盖真实选中状态。

```sh
cd apps/studio-web
pnpm install --frozen-lockfile
pnpm build:ui
```

依赖由 `package.json` 和 `pnpm-lock.yaml` 固定。构建自动生成自包含的 `src/vendor/prescription-ui.js`、`prescription-ui.css`、许可文件和实际入包版本清单。CSS 从原库完整样式构建，使用 Vite 已有的 PostCSS 保留 Theme/reset、Card、SegmentedControl、Select、DropdownMenu、Popover 及其 BaseMenu/ScrollArea/Popper 依赖规则；BaseMenu 是菜单实际样式依赖，须与 DropdownMenu 一并保留。提交生成运行时，Python 引擎和桌面包启动时无需 Node、外部 CDN 或在线取包。发行仍沿现有 `apps/studio-web` 整目录打包路径。

样式职责：`tokens.css` 统一语义令牌，`components.css` 负责组件适配/状态，`professional.css` 负责工作区布局和媒介比例；`.ps-radix-theme` 隔离原库子树；原生控件和各类原库控件分别适配无框焦点，以底色、文字或图标反馈，保留键盘行为。禁止底线、侧条、加粗边框或阴影框表示选中，使用完整表面、文字/图标和勾选。照片像素和主画布不施加入场模糊、缩放或持续扫描效果。系统减少动态时取消空间过渡和循环，保留焦点、选中和文字状态。完整产品约定见 [DESIGN.md](../DESIGN.md)。
