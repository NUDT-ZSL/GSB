PYTHON ?= python3
SEED ?= 20261204
WS ?= workspace

.PHONY: install generate run verify test demo clean

install:
	$(PYTHON) -m pip install -e . --no-deps

generate:
	$(PYTHON) -m woodcraft generate --seed $(SEED) --out $(WS)/sample_seed_$(SEED)

run: generate
	$(PYTHON) -m woodcraft run-sample \
		--sample $(WS)/sample_seed_$(SEED) --seed $(SEED) \
		--out $(WS)/run_canonical --db $(WS)/woodcraft.db \
		--sample-id sample_seed_$(SEED)

verify:
	$(PYTHON) -m woodcraft verify --workspace $(WS)/acceptance

test:
	$(PYTHON) -m pytest -q

demo:
	bash run_demo.sh

clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf .pytest_cache woodcraft_traj.egg-info
