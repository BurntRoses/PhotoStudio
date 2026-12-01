# PhotoStudio 项目结构

- `apps/studio-web/`：浏览器和桌面共用的工作台。`intro/` 是独立静态页面，不依赖引擎。
- `apps/engine/photorecipelab/`：FastAPI、素材库和任务队列。`operations.py` 分派算法，`parameters.py` 管理参数，`catalog.py` 管理工具目录。
- `apps/desktop/`：原生窗口入口及应用图标。窗口启动独立的本机引擎，不向浏览器注入 Python 接口。
- `packages/contracts/`：算法、参数、可选模型和样片清单。更新参数后用 `scripts/export_contracts.py` 同步。
- `tests/` 和 `apps/engine/tests/`：应用及处理算法回归。

桌面工作台只经由本机 API 读写工作目录。原片只读；生成的照片、运行日志和缓存不进入源代码仓库。GitHub Pages 托管 Intro 和单张修图页；后者直接在浏览器内处理照片。
