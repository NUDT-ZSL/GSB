.PHONY: run test clean

run:
	python3 -m interferometry all --data-dir data --out-dir outputs --run-id RUN-MAIN

test:
	python3 -m unittest discover -s tests -v

clean:
	python3 -c "import shutil; shutil.rmtree('outputs', ignore_errors=True)"
