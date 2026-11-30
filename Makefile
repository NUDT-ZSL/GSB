PYTHON ?= python3

.PHONY: init reset start stop restart status sample batch fault-demo audit test e2e demo clean

init:
	$(PYTHON) scripts/init_environment.py

reset:
	$(PYTHON) scripts/init_environment.py --reset

start:
	$(PYTHON) scripts/start_services.py start

stop:
	$(PYTHON) scripts/start_services.py stop

restart:
	$(PYTHON) scripts/start_services.py restart

status:
	$(PYTHON) scripts/start_services.py status

sample:
	$(PYTHON) scripts/generate_samples.py

batch:
	$(PYTHON) scripts/run_batch.py --sample-file data/samples.json

fault-demo:
	$(PYTHON) scripts/run_batch.py --batch-id FAULT-DEMO --count 12 --inject-fault

audit:
	$(PYTHON) scripts/audit.py --batch-id $(BATCH)

test:
	$(PYTHON) -m unittest tests.test_core -v

e2e:
	RUN_RAILWAY_E2E=1 $(PYTHON) -m unittest tests.test_e2e -v

demo: reset start sample batch
	@echo "报告: reports/metrics_*.json reports/audit_*.json"

clean:
	$(PYTHON) scripts/start_services.py stop
	$(PYTHON) scripts/init_environment.py --reset
