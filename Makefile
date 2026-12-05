PY ?= .venv/bin/python
SEED ?= 20261206

.PHONY: setup generate parse verify diagnose-all test demo clean

setup:
	bash setup_env.sh

generate:
	$(PY) run.py generate --seed $(SEED)

parse:
	$(PY) run.py parse

verify:
	$(PY) run.py verify

diagnose-all:
	$(PY) run.py diagnose --all

test:
	$(PY) -m unittest discover -s tests -v

demo:
	$(PY) run.py demo --seed $(SEED)

clean:
	$(PY) -c "import shutil,os; [shutil.rmtree(p, ignore_errors=True) for p in ('data','out','data_revised','lightcue/__pycache__','tests/__pycache__')]"
