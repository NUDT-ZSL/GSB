.PHONY: test validate generate benchmark serve

test:
	python3 -m unittest discover -s tests -v

generate:
	python3 scripts/generate_corpus.py

validate:
	python3 scripts/validate.py

serve:
	python3 -m tide_platform.cli serve --result-dir validation/bench_base --host 127.0.0.1 --port 8000
