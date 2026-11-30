PYTHON ?= .venv/bin/python

.PHONY: setup generate demo test clean-reports

setup:
	python3 -m venv .venv || virtualenv .venv
	$(PYTHON) -m pip install -r requirements.txt

generate:
	$(PYTHON) generate_samples.py --output-dir data/generated

demo:
	$(PYTHON) demo.py --data-dir data/generated --reports-dir reports

test:
	$(PYTHON) -m unittest discover -s tests -v

clean-reports:
	find reports -type f -name '*.json' -delete
