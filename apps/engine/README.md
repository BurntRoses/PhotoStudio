# PhotoStudio · Python Engine

FastAPI、OpenCV、NumPy、Pillow 驱动的本地处理引擎。主 API 在 `photorecipelab/app.py`，统一工作流分派在 `operations.py`，产品参数唯一真实源在 `parameters.py`；高位深实验路径在 `precision*.py`。

从**仓库根目录**执行：

```bash
python -m pip install -e './apps/engine[dev,raw]'
PYTHONPATH=apps/engine python -m pytest -q apps/engine/tests tests
./scripts/dev.sh
```

默认服务地址为 `http://127.0.0.1:8765`，主 UI 位于 `apps/studio-web`，`/legacy` 提供兼容界面。

高精度模式保留线性 RAW/TIFF 数据；具体输入与输出以各工具的参数和报告为准。验证要求见[验收标准](../../docs/quality/ACCEPTANCE_MATRIX.md)。
