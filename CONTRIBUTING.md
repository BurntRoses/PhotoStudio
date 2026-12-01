# 参与 PhotoStudio 开发

本地环境见[开发指南](docs/operations/LOCAL_DEV.md)。

## 提交前

1. 在独立分支完成单主题、可回滚的修改，保留已有工作并使用普通推送。
2. 新功能提供可操作的入口、实际产物和清晰的错误反馈。
3. 增删算法时同时调整引擎分派、catalog、参数唯一真实源及测试。更新 schema 执行 `python scripts/export_contracts.py`，并验证 `--check`。
4. 提交前完成全部回归、前端语法检查和相关浏览器验证，修复并记录发现的问题。
5. PR 记录设备、素材来源与许可证、分辨率和帧数、耗时、峰值内存及画质指标。
6. 原片、EXIF、凭据、模型权重、运行缓存、完整本地报告和虚拟环境保留在 Git 跟踪范围之外。

```bash
PYTHONPATH=apps/engine python -m pytest -q apps/engine/tests tests
python scripts/export_contracts.py --check
node --check apps/studio-web/src/app.js
```

在[验收矩阵](docs/quality/ACCEPTANCE_MATRIX.md)维护 `PASS`、`FAIL` 和 `NOT TESTED` 状态。第三方代码、模型与测试数据记录来源、许可证和分发条件。

## GitHub Actions 用量

先在本地完成修改与验证，再集中提交 PR。推送和 PR 不会自动启动 `core-ci`。

需要远端验证时手动运行 `core-ci`，默认 Python 3.12 与 Node；选择 `full_matrix` 才检查三个 Python 版本。`desktop-development` 每次只打包并检查一个平台，测试安装包保留 1 天。正式发布只上传需分发的文件，不上传中间构建目录。
