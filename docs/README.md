# PhotoStudio 文档

- [开始使用](../README.md)
- [项目结构](architecture/TECHNICAL_BLUEPRINT.md)
- [本地开发](operations/LOCAL_DEV.md)
- [桌面运行与构建](operations/DESKTOP.md)
- [第三方许可](operations/DESKTOP_THIRD_PARTY.md)
- [验收标准](quality/ACCEPTANCE_MATRIX.md)

## 构建介绍页

```bash
python scripts/build_intro.py build/intro
```

`build/intro` 包含产品介绍、浏览器工作台和单文件离线版。更新站点时，在 GitHub Actions 手动运行 `Publish Intro`。
