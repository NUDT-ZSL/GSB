PYTHON ?= $(shell test -x .venv/bin/python && echo .venv/bin/python || echo python3)
VENV_PY := .venv/bin/python

.PHONY: help setup venv generate run evaluate verify test all clean

help:
	@echo "luxrehearsal 展厅调光风险排演内核（仅标准库）"
	@echo "  make setup    用 uv 准备 Python 3.11 虚拟环境 .venv"
	@echo "  make generate 固定种子生成 data/input 样本与 data/ground_truth.json"
	@echo "  make run      评估 data/input → reports/report.json (+ .md)"
	@echo "  make test     运行全部单元/手工推演测试"
	@echo "  make verify   端到端验收（真值核对 + 复现 + 测试）"
	@echo "  make all      generate → run → test → verify"

venv:
	uv python install 3.11
	uv venv --python 3.11 .venv

setup: venv
	$(VENV_PY) --version

generate:
	$(PYTHON) run.py generate

run: evaluate

evaluate:
	$(PYTHON) run.py evaluate --input data/input --output reports/report.json

test:
	$(PYTHON) -m unittest discover -s tests -t . -v

verify:
	$(PYTHON) scripts/verify.py

all: generate evaluate test verify

clean:
	rm -rf reports/report.json reports/report.md
