.PHONY: demo test verify replay clean-generated

demo:
	python3 -m quota_kernel demo

test:
	python3 -m unittest discover -s tests -v

replay:
	python3 -m quota_kernel replay --input data/generated/input.json --out-dir data/generated/replay

verify:
	python3 -m quota_kernel verify --input data/generated/input.json --truth data/generated/truth.json --out data/generated/verification.json

clean-generated:
	python3 -c "from pathlib import Path; import shutil; p=Path('data/generated/replay'); shutil.rmtree(p, ignore_errors=True)"
