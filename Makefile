.PHONY: setup manifest sequence reset server import replay acceptance test clean chmod

PYTHON ?= python3
PORT ?= 8765
SEED ?= 20261205

setup:
	$(PYTHON) -m pip install -r requirements.txt

chmod:
	chmod +x scripts/*.sh scripts/*.py app.py

manifest:
	$(PYTHON) scripts/generate_manifest.py

sequence:
	$(PYTHON) scripts/generate_sequence.py --seed $(SEED)

reset:
	$(PYTHON) scripts/reset_data.py

server:
	$(PYTHON) app.py --port $(PORT)

import: manifest
	$(PYTHON) scripts/import_manifest.py data/manifest.json --port $(PORT)

replay:
	$(PYTHON) scripts/run_replay.py --seed $(SEED) --port $(PORT)

acceptance:
	$(PYTHON) scripts/acceptance.py --port $(PORT) --seed $(SEED)

test:
	$(PYTHON) -m pytest -q

clean:
	$(PYTHON) scripts/reset_data.py
	rm -rf .pytest_cache __pycache__ rvs/__pycache__ tests/__pycache__
