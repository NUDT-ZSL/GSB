# Local wheelhouse

此目录用于 `pip --no-index --find-links local_wheelhouse` 的离线安装。

当前 wheel 集由 Python 3.14 / Linux x86_64 环境生成，包含：

- `numpy`
- `pandas`
- `scikit-learn`
- 传递依赖 `scipy`、`joblib`、`threadpoolctl`、`python-dateutil`、`tzdata` 等

在工作区根目录执行：

```bash
python -m pip install --no-index --find-links local_wheelhouse -r requirements.txt
```

若目标机是另一个 Python ABI（例如 Python 3.10），请在该机用相同命令先重建
`local_wheelhouse`，再执行离线安装：

```bash
python -m pip download --dest local_wheelhouse \
  --only-binary=:all: -r requirements.txt
```

