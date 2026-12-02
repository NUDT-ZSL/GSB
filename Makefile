PYTHON ?= python3
WORKSPACE ?= workspace

.PHONY: install generate validate run status test serve diagnostic

install:
	$(PYTHON) -m pip install -e .

generate:
	$(PYTHON) -m gate_wheel generate --workspace $(WORKSPACE) --seed 20261203 --reset-state

validate:
	$(PYTHON) -m gate_wheel validate --workspace $(WORKSPACE)

run:
	$(PYTHON) -m gate_wheel run --workspace $(WORKSPACE)

status:
	$(PYTHON) -m gate_wheel status --workspace $(WORKSPACE)

test:
	$(PYTHON) -m pytest -q

serve diagnostic: run
	$(PYTHON) -m gate_wheel serve --workspace $(WORKSPACE) --host 127.0.0.1 --port 5000

