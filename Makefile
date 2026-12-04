PYTHON ?= python3

.PHONY: setup generate test acceptance clean

setup:
	$(PYTHON) -m pip install -r requirements.txt

generate:
	$(PYTHON) scripts/generate_samples.py --force

test:
	$(PYTHON) -m unittest discover -s tests -v

acceptance:
	$(PYTHON) scripts/run_acceptance.py

clean:
	rm -rf artifacts/runs artifacts/tests artifacts/acceptance artifacts/acceptance-checkpoints

