PYTHON ?= python3
SEED ?= 20261130
OUT ?= samples/generated

.PHONY: test selfcheck verify incremental clean

test:
	$(PYTHON) -m unittest discover -s tests -v

selfcheck:
	$(PYTHON) -m sync_kernel selfcheck --out $(OUT) --seed $(SEED)

verify:
	$(PYTHON) -m sync_kernel verify \
		--project $(OUT)/project.json \
		--telemetry $(OUT)/telemetry.json \
		--out $(OUT)/verification-report.json

incremental:
	$(PYTHON) -m sync_kernel incremental \
		--project $(OUT)/project.json \
		--telemetry $(OUT)/telemetry.json \
		--baseline $(OUT)/verification-report.json \
		--patches $(OUT)/patch-sequence.json \
		--out $(OUT)/incremental-report.json

clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
