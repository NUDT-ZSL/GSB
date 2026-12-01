.PHONY: run test verify

run:
	python3 -m triscale run

test:
	python3 -m unittest discover -s tests -v

verify:
	python3 -m triscale verify
