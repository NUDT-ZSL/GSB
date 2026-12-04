PYTHON ?= python3
CONFIG ?= configs/default.json

.PHONY: help env generate run reference compare restart test demo clean

help:
	@echo "Targets:"
	@echo "  make env        check Python 3 / sqlite3 stdlib environment"
	@echo "  make generate   generate fixed-seed trace files"
	@echo "  make run        run main kernel (fresh DB) -> data/output/main_report.json"
	@echo "  make reference  run independent reference -> data/output/reference_report.json"
	@echo "  make compare    compare reports + truth cross-check"
	@echo "  make restart    SQLite restart/crash continuation verification"
	@echo "  make test       run stdlib unittest suite"
	@echo "  make demo       full acceptance pipeline (all of the above)"
	@echo "  make clean      remove generated data artefacts"

env:
	bash scripts/check_env.sh

generate:
	$(PYTHON) -m rescue generate --config $(CONFIG)

run: generate
	$(PYTHON) -m rescue run --config $(CONFIG) --fresh --report data/output/main_report.json

reference: generate
	$(PYTHON) -m rescue reference --config $(CONFIG) --report data/output/reference_report.json

compare: run reference
	$(PYTHON) -m rescue compare \
		--main data/output/main_report.json \
		--reference data/output/reference_report.json \
		--out data/output/comparison.json \
		--truth data/generated/truth_summary.json

restart:
	$(PYTHON) -m rescue verify-restart --config $(CONFIG) \
		--report data/output/restart_verification.json

test:
	$(PYTHON) -m unittest discover -s tests -t . -v

demo: env generate run reference compare restart test
	@echo "=== DEMO / ACCEPTANCE PIPELINE PASSED ==="

clean:
	$(PYTHON) -c "import shutil, pathlib; [shutil.rmtree(p, ignore_errors=True) for p in [pathlib.Path('data/generated'), pathlib.Path('data/state'), pathlib.Path('data/output'), pathlib.Path('data/restart_check')] if p.exists()]; [shutil.rmtree(p, ignore_errors=True) for p in pathlib.Path('.').rglob('__pycache__')]; print('cleaned generated artefacts and __pycache__')"
