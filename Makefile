.PHONY: setup sample run verify test

setup:
	python3 -m pip install -r requirements.txt

sample:
	python3 -m facepipe generate-sample --output-dir samples/synthetic --seed 20261204

run: sample
	python3 -m facepipe run --sample-dir samples/synthetic --output-dir out/run

verify:
	python3 -m facepipe verify --sample-dir samples/synthetic --output-dir out/run

test:
	python3 -m unittest discover -s tests -v
