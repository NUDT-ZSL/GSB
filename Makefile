.PHONY: generate query baseline diagnose verify test demo

IMAGE := data/sample/shards.json
REQUEST := data/sample/query.json

generate:
	python3 generate.py

query: generate
	python3 query.py --image $(IMAGE) --query $(REQUEST) --output data/sample/result.json

baseline: generate
	python3 baseline.py --image $(IMAGE) --query $(REQUEST) --output data/sample/baseline.json

diagnose: generate
	python3 diagnose.py --image $(IMAGE) --query $(REQUEST) --blade-id 3 --point P03 --output data/sample/diagnostics.json

verify: generate
	python3 verify.py --image $(IMAGE) --query $(REQUEST) --output data/sample/verification.json

test:
	python3 -m unittest discover -s tests -v

demo: query baseline diagnose verify test
