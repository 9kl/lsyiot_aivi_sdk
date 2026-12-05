# 发布

使用 `src/lsyiot_aivi_sdk/_version.py` 中的唯一版本号，更新 `CHANGELOG.md` 后测试并构建。
PyPI 已发布的相同版本文件不能覆盖。

```powershell
uv sync
uv run pytest
uv run ruff check .
uv build
uv run twine check --strict dist/*
```

在全新虚拟环境安装 wheel，检查导入和示例，再发布。`dist` 中只选择本次版本的 wheel 和 sdist。
发布凭据通过环境变量 `UV_PUBLISH_TOKEN` 提供，不写入仓库、命令参数或文档。

```powershell
$sdkVersion = uv run python -c "from lsyiot_aivi_sdk import __version__; print(__version__)"
uv publish --publish-url https://upload.pypi.org/legacy/ --trusted-publishing never "dist/lsyiot_aivi_sdk-$sdkVersion-py3-none-any.whl" "dist/lsyiot_aivi_sdk-$sdkVersion.tar.gz"
```

上传后核对 PyPI 项目版本和文件 SHA256，再从 `https://pypi.org/simple` 在全新环境安装验证。

平台接口变更后，用平台 Python 环境导出契约，再检查 SDK 方法与请求/响应测试；勿把平台配置、凭据、日志、真实视频地址打入分发包。

```powershell
uv run python tools/sync_contract.py --platform ../lsy_video_intelligence --check
```

去掉 `--check` 可更新测试契约、独立 API 清单和 README 接口表格；README 的调用示例和参数说明须同步核对。
SDK 不依赖平台项目，平台路径仅用于开发时对齐契约。
