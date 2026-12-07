PYTHON ?= python3

.PHONY: samples runs test selftest all

samples:
	$(PYTHON) -m tomato_edit generate --out data --overwrite

runs:
	$(PYTHON) -m tomato_edit run --data data/slow --out runs/slow --overwrite
	$(PYTHON) -m tomato_edit run --data data/fast --out runs/fast --overwrite
	$(PYTHON) -m tomato_edit run --data data/alignment_broken --out runs/alignment_broken --overwrite

test:
	$(PYTHON) -m unittest discover -s tests -t . -v

selftest:
	$(PYTHON) -m tomato_edit selftest

all: samples runs test
